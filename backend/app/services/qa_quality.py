"""QA 可配置质量评估服务（治理整改 Task 5 / 整改项 21）

对加工流水线生成的 QA 对（一条 QA 行 + qa_quality 规则 config）做质量评估，
输出质量分 / 分档 / 问题项；供 QA 生成链路重算 quality_score 并据此决策
是否置 pending_review（待人工确认）。

设计要点（与 doc_quality 分层）：
- 输入：单条 QA 行（含 question/answer/qa_type/confidence 或 quality_score，
  可选 source_chunk 来源切片文本）+ qa_quality 规则 config + 治理阈值。
- 输出：{"status","score","grade","pass","issues","rule_applied"}。
- 支持键：low_confidence_threshold / accept_threshold / answer_min_len /
  question_max_len / dedup_key / must_contain_chunk / category。
- 防御式：规则缺失/类型异常/内部异常均不向上抛出，返回 status=error 的可判别
  结果（默认 pass=True，不阻断主流程）；仅对 legal 字段重算 quality_score。
"""
import re

from app.core.logging import logger

# qa_quality 规则默认配置（与 DB 规则深合并）
DEFAULT_QA_QUALITY_RULES: dict = {
    "low_confidence_threshold": 0.6,   # 基础置信度低于此视为低置信
    "accept_threshold": 0.7,           # 质量分 ≥ 此阈值视为达标（否则进入待确认）
    "answer_min_len": 5,               # 答案最小长度（字符）
    "question_max_len": 200,           # 问题最大长度（字符）
    "dedup_key": "question",           # 去重归一键（同一键值多条视为重复）
    "must_contain_chunk": True,        # 答案须包含来源切片片段（有据可循）
    "category": [],                    # qa_type 命中过滤；空=不限制
}

# 问题类型 → 默认扣分（与 doc_quality._SEVERITY_DEDUCTION 同风格）
_PENALTY: dict[str, float] = {
    "low_confidence": 0.25,
    "answer_too_short": 0.40,
    "question_too_long": 0.20,
    "no_chunk_evidence": 0.50,
    "duplicate_key": 0.30,
    "category_not_allowed": 0.60,
}

_SEV: dict[str, str] = {
    "low_confidence": "medium",
    "answer_too_short": "medium",
    "question_too_long": "low",
    "no_chunk_evidence": "high",
    "duplicate_key": "medium",
    "category_not_allowed": "high",
}


def load_qa_quality_rules(db=None, tenant_id=None) -> dict:
    """加载启用的 qa_quality 规则并与默认深合并（DB 不可用静默降级默认）"""
    rules = dict(DEFAULT_QA_QUALITY_RULES)

    def _deep_merge(base: dict, patch: dict) -> None:
        for k, v in patch.items():
            if isinstance(v, dict) and isinstance(base.get(k), dict):
                _deep_merge(base[k], v)
            else:
                base[k] = v

    try:
        from app.models.governance import GovernanceRule
        from sqlalchemy import select

        def _run(session):
            q = select(GovernanceRule).where(
                GovernanceRule.enabled.is_(True),
                GovernanceRule.rule_type == "qa_quality",
            )
            if tenant_id is not None:
                q = q.where(
                    (GovernanceRule.tenant_id.is_(None))
                    | (GovernanceRule.tenant_id == _to_uuid(tenant_id))
                )
            return list(session.execute(q.order_by(GovernanceRule.version.desc())).scalars().all())

        if db is not None:
            rows = _run(db)
        else:
            from app.workers.db import sync_session_scope
            with sync_session_scope() as s:
                rows = _run(s)
        for r in rows:
            _deep_merge(rules, r.config_json or {})
    except Exception as e:  # noqa: BLE001
        logger.warning("[qa_quality] 加载规则失败，降级默认: {}", e)
    return rules


def _to_uuid(value):
    import uuid

    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _float(rules: dict, key: str, default: float) -> float:
    try:
        return float(rules.get(key, default))
    except (TypeError, ValueError):
        return default


def _int(rules: dict, key: str, default: int) -> int:
    try:
        return int(rules.get(key, default))
    except (TypeError, ValueError):
        return default


def _grade(score, thresholds: dict | None) -> str:
    if score is None:
        return "pending"
    high = _float(thresholds or {}, "quality_high_threshold", 0.9)
    medium = _float(thresholds or {}, "quality_medium_threshold", 0.6)
    if score >= high:
        return "high"
    if score >= medium:
        return "medium"
    return "low"


def _chunk_fragments(chunk: str) -> list[str]:
    """从来源切片抽取可判定的句子片段（长度 ≥ 4 的连续片段）"""
    if not chunk:
        return []
    parts = [p.strip() for p in re.split(r"[，。；、.,!?！？\n]+", chunk) if p.strip()]
    return [p for p in parts if len(p) >= 4]


def evaluate_qa_quality(qa_row: dict, config: dict | None = None,
                        thresholds: dict | None = None,
                        source_chunk: str | None = None) -> dict:
    """评估单条 QA 行（防御式，异常不抛出）

    Returns:
        {"status","score","grade","pass","issues","rule_applied",
         "duplicate"?:bool}
    """
    base = 0.5
    try:
        rules: dict = dict(DEFAULT_QA_QUALITY_RULES)
        if isinstance(config, dict):
            for k, v in config.items():
                if v is not None:
                    rules[k] = v

        q = str(qa_row.get("question") or "").strip()
        a = str(qa_row.get("answer") or "").strip()
        raw = qa_row.get("quality_score")
        if raw is None:
            raw = qa_row.get("confidence")
        base = float(raw) if raw is not None else 0.5

        score = base
        issues: list[dict] = []

        def _penalize(score_local, itype, message):
            nonlocal score
            issues.append({
                "type": itype,
                "severity": _SEV.get(itype, "low"),
                "message": message,
                "deduction": _PENALTY.get(itype, 0.2),
            })
            score = score_local - _PENALTY.get(itype, 0.2)

        # 低置信（基础置信度低于低置信阈值）
        low_th = _float(rules, "low_confidence_threshold", 0.6)
        if base < low_th:
            _penalize(score, "low_confidence", f"基础置信度 {base:.2f} < 低置信阈值 {low_th}")

        # 答案过短
        answer_min = _int(rules, "answer_min_len", 5)
        if len(a) < answer_min:
            _penalize(score, "answer_too_short", f"答案过短（{len(a)} 字符 < {answer_min}）")

        # 问题过长
        question_max = _int(rules, "question_max_len", 200)
        if len(q) > question_max:
            _penalize(score, "question_too_long", f"问题过长（{len(q)} 字符 > {question_max}）")

        # 答案须含来源切片片段
        if rules.get("must_contain_chunk"):
            if not source_chunk or not str(source_chunk).strip():
                _penalize(score, "no_chunk_evidence", "缺少来源切片，无法核验答案有据性")
            else:
                frags = _chunk_fragments(str(source_chunk))
                if frags and not any(f in a for f in frags):
                    _penalize(score, "no_chunk_evidence", "答案未包含任何来源切片片段")

        # category 命中过滤
        cats = rules.get("category") or []
        if cats:
            allowed = {str(c) for c in cats}
            if str(qa_row.get("qa_type") or "") not in allowed and str(qa_row.get("category") or "") not in allowed:
                _penalize(score, "category_not_allowed",
                          f"qa_type 不在允许分类内（{sorted(allowed)}）")

        score = round(max(0.0, min(1.0, score)), 4)
        accept_th = _float(rules, "accept_threshold", 0.7)
        return {
            "status": "success",
            "score": score,
            "grade": _grade(score, thresholds),
            "pass": bool(score >= accept_th),
            "passed": bool(score >= accept_th),
            "issues": issues,
            "rule_applied": "qa_quality",
            "duplicate": False,
        }
    except Exception as e:  # noqa: BLE001
        logger.warning("[qa_quality] 单条评估失败（跳过）: {}", e)
        return {
            "status": "error", "score": base, "grade": "pending",
            "pass": True, "passed": True, "issues": [],
            "rule_applied": "qa_quality", "error": str(e),
        }


def apply_qa_quality_rules(qa_rows: list[dict], config: dict | None = None,
                           thresholds: dict | None = None,
                           chunks: list[str] | None = None) -> dict:
    """批量评估 QA 行并按 qa_quality 规则重算 quality_score / 决策 pending_review

    就地增强每个 qa_row（dict）：
      - quality_score      重算覆盖后的质量分
      - qa_quality_meta    {"grade","pass","issues","rule"}（落 QAPair.extra_meta）
      - pending_review     True=不达标需人工确认；False=达标可直接发布（随审批）

    dedup_key：同一键值在本次批次内出现多条 → 后出现的判为重复并扣分（防御式，
    键值非法/缺失时不判重）。异常不向上抛出，config 为空/异常时走默认阈值。

    Returns:
        {"evaluated","passed","failed","errors"}
    """
    if not qa_rows:
        return {"evaluated": 0, "passed": 0, "failed": 0, "errors": 0}
    chunks = list(chunks or [])
    passed = failed = errors = 0

    # dedup 归一键在批内判重
    seen: set = set()
    dedup_key = None
    if isinstance(config, dict) and config.get("dedup_key"):
        dedup_key = str(config["dedup_key"])

    for row in qa_rows:
        if not isinstance(row, dict):
            continue
        # 来源切片文本映射（QA 行带 source_chunk_index）
        idx = row.get("source_chunk_index")
        source_chunk = ""
        if isinstance(idx, int) and 0 <= idx < len(chunks):
            source_chunk = chunks[idx]

        try:
            res = evaluate_qa_quality(row, config, thresholds, source_chunk=source_chunk)
        except Exception as e:  # noqa: BLE001
            logger.warning("[qa_quality] 评估异常（跳过）: {}", e)
            errors += 1
            row["pending_review"] = True
            row["qa_quality_meta"] = {"grade": "pending", "pass": False, "issues": [], "rule": "qa_quality"}
            continue

        # 批内去重：同一 dedup_key 值在多条中出现 → 重复，判为待确认并扣分
        dup = False
        if dedup_key:
            k = str(row.get(dedup_key) or "").strip()
            if k:
                dup = k in seen
                seen.add(k)
                if dup:
                    res = dict(res)
                    res["duplicate"] = True
                    res["score"] = round(max(0.0, (res.get("score") or 0) - _PENALTY["duplicate_key"]), 4)
                    accept_th = _float(config or {}, "accept_threshold", 0.7)
                    res["pass"] = res["passed"] = bool(res["score"] >= accept_th)
                    res["grade"] = _grade(res["score"], thresholds)
                    res["issues"] = list(res.get("issues") or []) + [{
                        "type": "duplicate_key", "severity": "medium",
                        "message": f"多条 QA 共享同一 {dedup_key}（判定为重复）", "deduction": _PENALTY["duplicate_key"],
                    }]

        row["quality_score"] = res.get("score")
        row["qa_quality_meta"] = {
            "grade": res.get("grade"),
            "pass": bool(res.get("pass")),
            "issues": res.get("issues") or [],
            "rule": res.get("rule_applied"),
            "duplicate": bool(res.get("duplicate")),
        }
        # 达标才随审批发布；不达标置待确认
        row["pending_review"] = not bool(res.get("pass"))
        if row["pending_review"]:
            failed += 1
        else:
            passed += 1

    return {"evaluated": len(qa_rows), "passed": passed, "failed": failed, "errors": errors}