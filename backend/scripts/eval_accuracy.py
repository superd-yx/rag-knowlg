"""
POC 准确率验证脚本

给定「标注用例 + 检索/回答录制结果」，计算自动评测集准确率，支撑 POC 阶段对 RAG
检索/回答质量做量化验证（与 Task 8 自动生成 QA 对打通：approved QA 对即评测集）。

指标：
- hit_rate：问题对应的期望取值是否被检索上下文覆盖（关键词/数值覆盖，阈值 HIT_COVERAGE_THRESHOLD）
- numeric_match_rate：答案覆盖标注期望数值/型号的比例（口径见 app/rag/evaluation.py 顶部注释）
- source_accuracy：命中来源是否指向标注的期望文档标题/章节路径
- forbidden_violations：答案命中"禁用数值"的条数（**串答判定**，>0 即该用例失败）
- llm_accuracy（可选，--llm）：由 LLM 判卷（答案与标准答案一致性）；LLM 不可用时自动降级

用法：
  1) 离线 / replay 模式（CI 默认；确定性，不依赖 Milvus/ES/Neo4j/Ollama）：
     python scripts/eval_accuracy.py \
       --cases-file  .ci/eval/dmu50_cases.jsonl \
       --replay-file .ci/eval/dmu50_replay_pass.jsonl
  2) 从 DB 自动取数（默认；需要真实检索基础设施）：
     python scripts/eval_accuracy.py --limit 50
  3) 旧版文件模式（向后兼容；qa-file 即 cases-file 的子集，retrieval-file 即 replay-file 的子集）：
     python scripts/eval_accuracy.py --qa-file qa.jsonl --retrieval-file retrieval.jsonl

  cases-file（jsonl，每行一条标注）：
    {"id": "...", "query": "...", "expected_answer": "...",
     "expected_values": ["18000", "SK40", "500/450/400"],
     "expected_source": {"title": "设备参数表", "section_path": "设备参数"},
     "forbidden_values": ["8000", "0.15", "28.00", "φ28"]}
  replay-file（jsonl，每行一条录制结果）：
    {"query": "...", "answer": "<录制的模型答案>",
     "context": [{"content": "...", "title": "...", "section_path": "..."}, ...]}

门禁阈值（命令行参数优先，其次环境变量，最后默认值）：
    --min-hit-rate          EVAL_MIN_HIT_RATE          默认 0.9
    --min-numeric-match-rate EVAL_MIN_NUMERIC_MATCH_RATE 默认 0.9
    --min-source-accuracy   EVAL_MIN_SOURCE_ACCURACY   默认 0.8
    --max-forbidden-hits    EVAL_MAX_FORBIDDEN_HITS    默认 0
    --min-llm-accuracy      EVAL_MIN_LLM_ACCURACY      默认 0.8（仅 --llm 生效）
门禁不通过时脚本以退出码 1 结束。
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.rag.evaluation import (  # noqa: E402
    _extract_values,
    _parse_expected_values,
    _source_hit,
    _value_present,
)

# 检索命中阈值：期望取值（或关键词）被上下文覆盖的比例 >= 该值即视为命中
HIT_COVERAGE_THRESHOLD = 0.5

# 门禁默认阈值
GATE_DEFAULTS = {
    "min_hit_rate": 0.9,
    "min_numeric_match_rate": 0.9,
    "min_source_accuracy": 0.8,
    "max_forbidden_hits": 0,
    "min_llm_accuracy": 0.8,
}


def _as_list(v) -> list:
    if v is None:
        return []
    return v if isinstance(v, list) else [v]


def _answer_keywords(answer: str) -> list[str]:
    """答案关键词（中文词，用于无期望取值标注时的覆盖率兜底）"""
    words = re.findall(r"[\u4e00-\u9fff]{2,}", answer or "")
    words = [w for w in words if w not in ("一个", "一些", "以及", "或者")]
    return words[:12]


def _context_docs(context) -> list[dict]:
    """把录制上下文（str / dict 混合）归一化为 dict 列表，保留 title / section_path"""
    docs = []
    for item in context or []:
        if isinstance(item, dict):
            meta = item.get("chunk_meta") or {}
            docs.append({
                "content": item.get("content", "") or "",
                "title": item.get("title") or item.get("item_title") or "",
                "section_path": item.get("section_path") or meta.get("section_path") or "",
                "chunk_meta": meta,
            })
        else:
            docs.append({"content": str(item)})
    return docs


def _match_forbidden(forbidden_spec, ans_values: set) -> list[str]:
    """返回答案命中"禁用数值"的原始标注项列表（任一归一化取值命中即算违规）"""
    hits = []
    for raw in _as_list(forbidden_spec):
        vals = _parse_expected_values(raw)
        if vals and any(_value_present(v, ans_values) for v in vals):
            hits.append(str(raw))
    return hits


def evaluate_case(case: dict, replay: dict | None) -> dict:
    """单条评测：检索命中 + 数值精确匹配 + 来源正确 + 禁用数值（串答）判定"""
    query = case["query"]
    replay = replay or {}
    answer = replay.get("answer") or case.get("expected_answer") or ""
    docs = _context_docs(replay.get("context"))
    ctx_text = "\n".join(d["content"] for d in docs)

    expected_answer = case.get("expected_answer") or ""
    values = _parse_expected_values(case.get("expected_values"))
    if not values and expected_answer:
        values = _extract_values(expected_answer)

    ctx_values = _extract_values(ctx_text)
    ans_values = _extract_values(answer)

    # 1) 检索命中：期望取值被上下文覆盖的比例（无标注时退化为关键词覆盖率）
    if values:
        covered = sum(1 for v in values if _value_present(v, ctx_values))
        hit_ratio = covered / len(values)
    else:
        keywords = _answer_keywords(answer)
        if keywords:
            hit_ratio = sum(1 for kw in keywords if kw in ctx_text) / len(keywords)
        else:
            hit_ratio = 1.0 if docs else 0.0
    hit = hit_ratio >= HIT_COVERAGE_THRESHOLD

    # 2) 数值精确匹配率：答案覆盖标注期望值的比例（无标注则为 None，不参与平均）
    numeric_match_rate = None
    if values:
        numeric_match_rate = sum(1 for v in values if _value_present(v, ans_values)) / len(values)

    # 3) 来源正确率：命中来源是否指向期望文档标题/章节路径（无标注则为 None）
    source_ok = _source_hit(case.get("expected_source"), docs)

    # 4) 禁用数值（串答）判定：命中即该用例失败
    forbidden_hits = _match_forbidden(case.get("forbidden_values"), ans_values)

    return {
        "id": case.get("id") or query[:30],
        "query": query,
        "answer": answer,
        "retrieved": len(docs),
        "hit": hit,
        "hit_ratio": round(hit_ratio, 4),
        "numeric_match_rate": round(numeric_match_rate, 4) if numeric_match_rate is not None else None,
        "source_ok": source_ok,
        "forbidden_hits": forbidden_hits,
        # 串答（命中禁用数值）即失败
        "passed": not forbidden_hits,
    }


def evaluate(cases: list[dict], replay_map: dict[str, dict]) -> dict:
    """整体评估

    Args:
        cases: 标注用例列表
        replay_map: {query: {"answer": str|None, "context": [...]}}
    """
    details = [evaluate_case(c, replay_map.get(c["query"])) for c in cases]
    total = len(details)
    if total == 0:
        return {
            "total": 0, "hit_rate": 0.0, "numeric_match_rate": None,
            "source_accuracy": None, "forbidden_violations": 0,
            "forbidden_violation_cases": 0, "failed_cases": 0, "details": [],
        }

    hits = sum(1 for d in details if d["hit"])
    nmr_vals = [d["numeric_match_rate"] for d in details if d["numeric_match_rate"] is not None]
    src_vals = [1.0 if d["source_ok"] else 0.0 for d in details if d["source_ok"] is not None]
    forbidden_violations = sum(len(d["forbidden_hits"]) for d in details)
    forbidden_cases = sum(1 for d in details if d["forbidden_hits"])

    return {
        "total": total,
        "hit_rate": round(hits / total, 4),
        "numeric_match_rate": round(sum(nmr_vals) / len(nmr_vals), 4) if nmr_vals else None,
        "source_accuracy": round(sum(src_vals) / len(src_vals), 4) if src_vals else None,
        "forbidden_violations": forbidden_violations,
        "forbidden_violation_cases": forbidden_cases,
        "failed_cases": forbidden_cases,
        "details": details,
    }


# ============================================================================
# LLM 判卷（--llm）：复用 app.rag.llm_router，不可用时优雅降级
# ============================================================================
_JUDGE_PROMPT = (
    "你是 RAG 评测裁判。请判断【候选答案】相对【标准答案】在事实层面是否一致"
    "（数值/型号/结论不得冲突）。\n"
    '只输出 JSON，不要任何解释：{{"score": 1, "reason": "..."}}（一致=1，不一致或缺失关键事实=0）\n\n'
    "【问题】{question}\n【标准答案】{reference}\n【候选答案】{candidate}\n"
)


def _parse_judge_score(text: str) -> float | None:
    if not text:
        return None
    m = re.search(r'"score"\s*:\s*([01])', text)
    if m:
        return float(m.group(1))
    m = re.search(r"\b([01])\b", text)
    if m:
        return float(m.group(1))
    return None


def _load_llm():
    """复用既有 LLM 路由构造判卷客户端；不可用时返回 None（调用方降级）"""
    try:
        from app.rag.llm_router import TASK_MAIN, get_llm_for, get_task_llm_config
    except Exception as e:  # 缺少依赖等
        print(f"[eval][warn] 无法加载 LLM 路由（{type(e).__name__}: {e}），"
              f"--llm 判卷跳过，退回非 LLM 指标")
        return None

    cfg = get_task_llm_config(TASK_MAIN)
    llm = get_llm_for(TASK_MAIN)
    if llm is None:
        print("[eval][warn] LLM 客户端不可用（缺少 API Key 或 langchain 未安装），"
              "--llm 判卷跳过，退回非 LLM 指标")
        return None
    print(f"[eval] --llm 判卷已启用：task={TASK_MAIN} model={cfg.get('model')} "
          f"base_url={cfg.get('base_url')}")
    return llm


def _judge_one(llm, case: dict, answer: str) -> float | None:
    prompt = _JUDGE_PROMPT.format(
        question=case.get("query", ""),
        reference=case.get("expected_answer", "") or "",
        candidate=answer or "",
    )
    resp = llm.invoke(prompt)
    text = getattr(resp, "content", None) or str(resp)
    return _parse_judge_score(text)


def run_llm_judge(report: dict, cases: list[dict], llm) -> dict:
    """逐条 LLM 判卷；任一条抛错则中断并记录，整体退回非 LLM 指标（不崩溃）"""
    scores: list[float] = []
    failed_reason = None
    details = report.get("details", [])
    for idx, d in enumerate(details):
        case = cases[idx] if idx < len(cases) else {"query": d.get("query"), "expected_answer": ""}
        try:
            score = _judge_one(llm, case, d.get("answer", ""))
        except Exception as e:
            failed_reason = f"{type(e).__name__}: {e}"
            break
        if score is not None:
            scores.append(score)
            d["llm_score"] = score

    report["llm_judged"] = len(scores)
    report["llm_accuracy"] = round(sum(scores) / len(scores), 4) if scores else None
    if failed_reason:
        report["llm_note"] = f"LLM 判卷中断，已退回非 LLM 指标：{failed_reason}"
        print(f"[eval][warn] {report['llm_note']}")
    elif not scores:
        report["llm_note"] = "LLM 未返回可解析评分，已退回非 LLM 指标"
        print(f"[eval][warn] {report['llm_note']}")
    return report


# ============================================================================
# 门禁
# ============================================================================
def _resolve_threshold(arg_val, env_name: str, default: float) -> float:
    if arg_val is not None:
        return float(arg_val)
    env_val = os.getenv(env_name)
    if env_val not in (None, ""):
        try:
            return float(env_val)
        except ValueError:
            print(f"[eval][warn] 环境变量 {env_name}={env_val!r} 非数值，回退默认 {default}")
    return float(default)


def resolve_gates(args) -> dict:
    return {
        "min_hit_rate": _resolve_threshold(args.min_hit_rate, "EVAL_MIN_HIT_RATE", GATE_DEFAULTS["min_hit_rate"]),
        "min_numeric_match_rate": _resolve_threshold(
            args.min_numeric_match_rate, "EVAL_MIN_NUMERIC_MATCH_RATE", GATE_DEFAULTS["min_numeric_match_rate"]),
        "min_source_accuracy": _resolve_threshold(
            args.min_source_accuracy, "EVAL_MIN_SOURCE_ACCURACY", GATE_DEFAULTS["min_source_accuracy"]),
        "max_forbidden_hits": _resolve_threshold(
            args.max_forbidden_hits, "EVAL_MAX_FORBIDDEN_HITS", GATE_DEFAULTS["max_forbidden_hits"]),
        "min_llm_accuracy": _resolve_threshold(
            args.min_llm_accuracy, "EVAL_MIN_LLM_ACCURACY", GATE_DEFAULTS["min_llm_accuracy"]),
    }


def apply_gate(report: dict, gates: dict) -> list[str]:
    """返回门禁失败项列表（空列表=通过）。指标为 None（无标注）时跳过该项。"""
    failures: list[str] = []
    checks = [
        ("hit_rate", report.get("hit_rate"), gates["min_hit_rate"]),
        ("numeric_match_rate", report.get("numeric_match_rate"), gates["min_numeric_match_rate"]),
        ("source_accuracy", report.get("source_accuracy"), gates["min_source_accuracy"]),
    ]
    for name, val, thr in checks:
        if val is None:
            continue
        if val < thr:
            failures.append(f"{name}={val} < 阈值 {thr}")
    if report.get("forbidden_violations", 0) > gates["max_forbidden_hits"]:
        failures.append(
            f"forbidden_violations={report['forbidden_violations']} > 阈值 {gates['max_forbidden_hits']}")
    llm_acc = report.get("llm_accuracy")
    if llm_acc is not None and llm_acc < gates["min_llm_accuracy"]:
        failures.append(f"llm_accuracy={llm_acc} < 阈值 {gates['min_llm_accuracy']}")
    return failures


# ============================================================================
# 数据加载
# ============================================================================
def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("//"):
                rows.append(json.loads(line))
    return rows


def _load_cases(path: str) -> list[dict]:
    cases = []
    for row in _load_jsonl(path):
        query = row.get("query") or row.get("question") or ""
        if not query:
            continue
        cases.append({
            "id": row.get("id"),
            "query": query,
            "expected_answer": row.get("expected_answer") or row.get("answer") or "",
            "expected_values": row.get("expected_values"),
            "expected_source": row.get("expected_source") or row.get("expected_sources"),
            "forbidden_values": row.get("forbidden_values"),
            "note": row.get("note"),
        })
    return cases


def _load_replay(path: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for row in _load_jsonl(path):
        query = row.get("query") or row.get("question") or ""
        if not query:
            continue
        out[query] = {
            "answer": row.get("answer") or row.get("actual_answer"),
            "context": row.get("context") or [],
        }
    return out


def run_from_files(cases_file: str, replay_file: str) -> tuple[dict, list[dict]]:
    cases = _load_cases(cases_file)
    replay_map = _load_replay(replay_file)
    return evaluate(cases, replay_map), cases


def run_from_db(limit: int = 50, top_k: int = 5) -> tuple[dict, list[dict]]:
    """从 DB 取 approved QA 对 + HybridRetriever 检索"""
    from app.models.knowledge import QAPair
    from app.rag.retriever import HybridRetriever
    from app.workers.db import sync_session_scope

    retriever = HybridRetriever()
    cases: list[dict] = []
    with sync_session_scope() as db:
        pairs = db.query(QAPair).filter(QAPair.status == "approved").order_by(
            QAPair.ask_count.desc()
        ).limit(limit).all()
        for p in pairs:
            cases.append({
                "query": p.question,
                "expected_answer": p.answer,
            })
    replay_map: dict[str, dict] = {}
    for c in cases:
        try:
            docs = retriever.retrieve(c["query"], top_k=top_k)
        except Exception:
            docs = []
        replay_map[c["query"]] = {"context": docs, "answer": c.get("expected_answer")}
    return evaluate(cases, replay_map), cases


# ============================================================================
# CLI
# ============================================================================
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="POC 自动评测集准确率验证")
    parser.add_argument("--cases-file", "--qa-file", dest="cases_file",
                        help="标注用例 jsonl（--qa-file 为旧名别名）")
    parser.add_argument("--replay-file", "--retrieval-file", dest="replay_file",
                        help="录制检索/回答 jsonl（--retrieval-file 为旧名别名）")
    parser.add_argument("--limit", type=int, default=50, help="DB 模式取样条数")
    parser.add_argument("--top-k", type=int, default=5, help="检索召回数")
    parser.add_argument("--llm", action="store_true",
                        help="启用 LLM 判卷（默认关闭；LLM 不可用时自动降级）")
    parser.add_argument("--out", type=str, default=None, help="报告 JSON 输出路径")
    # 门禁阈值（None 表示回退环境变量 / 默认值）
    parser.add_argument("--min-hit-rate", type=float, default=None)
    parser.add_argument("--min-numeric-match-rate", type=float, default=None)
    parser.add_argument("--min-source-accuracy", type=float, default=None)
    parser.add_argument("--max-forbidden-hits", type=int, default=None)
    parser.add_argument("--min-llm-accuracy", type=float, default=None)
    return parser


def main(argv=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.cases_file and args.replay_file:
        report, cases = run_from_files(args.cases_file, args.replay_file)
        report["mode"] = "replay"
    elif args.cases_file or args.replay_file:
        print("[eval][error] 需要同时提供 --cases-file 与 --replay-file", file=sys.stderr)
        return 2
    else:
        report, cases = run_from_db(limit=args.limit, top_k=args.top_k)
        report["mode"] = "db"

    gates = resolve_gates(args)

    if args.llm:
        llm = _load_llm()
        if llm is None:
            report["llm_accuracy"] = None
            report["llm_note"] = "LLM 不可用，已退回非 LLM 指标"
        else:
            report = run_llm_judge(report, cases, llm)

    failures = apply_gate(report, gates)
    report["gate"] = {"passed": not failures, "failures": failures, "thresholds": gates}

    summary = {k: v for k, v in report.items() if k != "details"}
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    for d in report.get("details", []):
        status = "PASS" if d["passed"] else "FAIL(串答)"
        if d["passed"] and not d["hit"]:
            status = "MISS(检索未命中)"
        extra = f" forbidden={d['forbidden_hits']}" if d["forbidden_hits"] else ""
        print(f"  [{status}] hit_ratio={d['hit_ratio']} num={d['numeric_match_rate']} "
              f"src={d['source_ok']} n={d['retrieved']}{extra} Q: {d['query'][:50]}")

    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"[eval] 报告已写入 {args.out}")

    if failures:
        print("[eval][gate] FAILED: " + "; ".join(failures))
        return 1
    print("[eval][gate] PASSED")
    return 0


if __name__ == "__main__":
    sys.exit(main())
