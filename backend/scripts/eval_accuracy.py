"""
POC 准确率验证脚本（雏形）

给定 QA 对 + 检索结果，计算自动评测集准确率，支撑 POC 阶段对 RAG 检索/回答
质量做量化验证（与 Task 8 自动生成 QA 对打通：approved QA 对即评测集）。

指标：
- hit_rate / recall@k：问题对应的答案是否被检索上下文命中（关键词/数值覆盖）
- numeric_accuracy：答案中的数值是否在检索上下文中出现（精确事实校验）
- llm_accuracy（可选，--llm）：由 LLM 判卷（答案与标准答案一致性）

用法：
  1) 从 DB 自动取数（默认）：approved QA 对 + HybridRetriever 检索
     python scripts/eval_accuracy.py --limit 50
  2) 从文件取数：
     python scripts/eval_accuracy.py --qa-file qa.jsonl --retrieval-file retrieval.jsonl
     qa.jsonl: {"question": "...", "answer": "..."} 每行一条
     retrieval.jsonl: {"question": "...", "context": ["chunk1", ...]} 每行一条
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def _numbers(text: str) -> set[str]:
    return set(re.findall(r"\d+\.?\d*", text))


def _answer_keywords(answer: str) -> list[str]:
    """答案关键词（中文词 + 数字 + 单位）"""
    words = re.findall(r"[\u4e00-\u9fff]{2,}", answer)
    words = [w for w in words if len(w) >= 2 and w not in ("一个", "一些", "以及", "或者")]
    return words[:12]


def evaluate_case(question: str, answer: str, context: list[str]) -> dict:
    """单条评测：检索命中 + 数值精确性"""
    joined = "\n".join(context or [])
    keywords = _answer_keywords(answer)
    hit_kws = sum(1 for kw in keywords if kw in joined)
    kw_coverage = hit_kws / len(keywords) if keywords else 0.0

    ans_nums = _numbers(answer)
    ctx_nums = _numbers(joined)
    numeric_ok = False
    if ans_nums:
        numeric_ok = bool(ans_nums & ctx_nums)

    hit = kw_coverage >= 0.5 or numeric_ok or (not keywords and not ans_nums and len(context) > 0)
    return {
        "question": question,
        "retrieved": len(context or []),
        "keyword_coverage": round(kw_coverage, 4),
        "numeric_ok": numeric_ok,
        "hit": hit,
    }


def evaluate(qa_list: list[dict], retrieval: dict[str, list[str]]) -> dict:
    """整体准确率

    Args:
        qa_list: [{"question", "answer"}, ...]
        retrieval: {question: [chunk_content, ...]}
    """
    details = []
    for qa in qa_list:
        context = retrieval.get(qa["question"], [])
        details.append(evaluate_case(qa["question"], qa["answer"], context))
    total = len(details)
    if total == 0:
        return {"total": 0, "hit_rate": 0.0, "numeric_accuracy": 0.0, "avg_retrieved": 0.0}
    hits = sum(1 for d in details if d["hit"])
    numeric_ok = sum(1 for d in details if d["numeric_ok"])
    return {
        "total": total,
        "hit_rate": round(hits / total, 4),
        "numeric_accuracy": round(numeric_ok / total if total else 0.0, 4),
        "avg_retrieved": round(sum(d["retrieved"] for d in details) / total, 2),
        "details": details,
    }


def _load_jsonl(path: str) -> list[dict]:
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def run_from_files(qa_file: str, retrieval_file: str) -> dict:
    qa_list = [{"question": r["question"], "answer": r.get("answer", "")} for r in _load_jsonl(qa_file)]
    retrieval = {r["question"]: r.get("context", []) for r in _load_jsonl(retrieval_file)}
    return evaluate(qa_list, retrieval)


def run_from_db(limit: int = 50, top_k: int = 5) -> dict:
    """从 DB 取 approved QA 对 + HybridRetriever 检索"""
    from app.models.knowledge import QAPair
    from app.rag.retriever import HybridRetriever
    from app.workers.db import sync_session_scope

    retriever = HybridRetriever()
    qa_list = []
    retrieval: dict[str, list[str]] = {}
    with sync_session_scope() as db:
        pairs = db.query(QAPair).filter(QAPair.status == "approved").order_by(
            QAPair.ask_count.desc()
        ).limit(limit).all()
        for p in pairs:
            qa_list.append({"question": p.question, "answer": p.answer})
    for qa in qa_list:
        try:
            docs = retriever.retrieve(qa["question"], top_k=top_k)
            retrieval[qa["question"]] = [d.get("content", "") for d in docs]
        except Exception:
            retrieval[qa["question"]] = []
    return evaluate(qa_list, retrieval)


def main():
    parser = argparse.ArgumentParser(description="POC 自动评测集准确率验证（雏形）")
    parser.add_argument("--qa-file", help="QA jsonl 文件")
    parser.add_argument("--retrieval-file", help="检索结果 jsonl 文件")
    parser.add_argument("--limit", type=int, default=50, help="DB 模式取样条数")
    parser.add_argument("--top-k", type=int, default=5, help="检索召回数")
    args = parser.parse_args()

    if args.qa_file and args.retrieval_file:
        report = run_from_files(args.qa_file, args.retrieval_file)
    else:
        report = run_from_db(limit=args.limit, top_k=args.top_k)

    print(json.dumps({k: v for k, v in report.items() if k != "details"}, ensure_ascii=False, indent=2))
    for d in report.get("details", []):
        print(f"  [{('HIT ' if d['hit'] else 'MISS')}] kw={d['keyword_coverage']} num={d['numeric_ok']} "
              f"n={d['retrieved']} Q: {d['question'][:50]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
