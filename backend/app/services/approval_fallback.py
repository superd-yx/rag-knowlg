"""高风险项审批兜底（加工产物确认链路联动）

常规项（内部密级、置信度达标）→ 治理确认队列处置，不建审批；
高风险条件命中（高密级 / 低置信 / 跨文档冲突）→ 自动创建 ApprovalRequest
（request_type=qa_pairs，同一知识条目/批次合并为一条审批流）并回填
QAPair.approval_request_id，加工确认队列中标注「已转审批」。

审批结果回写由既有审批链路完成（approval.py：approve→approved / reject→rejected），
队列项即 QAPair，两处状态天然一致。

开关：GOVERNANCE_RISK_FALLBACK_ENABLED（默认开）。
"""
import uuid
from datetime import datetime

from app.core.logging import logger


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def detect_high_risk_reasons(
    classification: str | None,
    confidence: float | None,
    low_confidence_threshold: float,
    has_high_conflict: bool = False,
) -> list[str]:
    """返回命中的高风险原因列表（空列表 = 常规项）

    - 高密级：classification ∈ {confidential, secret}
    - 低置信：confidence < 统一低置信阈值
    - 跨文档冲突：存在高严重级冲突
    """
    reasons: list[str] = []
    if classification in ("confidential", "secret"):
        reasons.append("high_classification")
    if confidence is not None and confidence < low_confidence_threshold:
        reasons.append("low_confidence")
    if has_high_conflict:
        reasons.append("conflict")
    return reasons


def create_approval_for_risk_items(
    db,
    knowledge_id,
    run_id: str | None,
    qa_rows: list,
    item_classification: str | None,
    low_confidence_threshold: float,
    has_high_conflict: bool = False,
    actor_id=None,
    tenant_id=None,
) -> dict:
    """对高风险 QA 批量创建 ApprovalRequest 并回填 approval_request_id（同步，流水线上下文）

    同一知识条目 + 同一批次合并为一条 qa_pairs 审批流；已关联审批的 QA 跳过。

    Returns:
        {"created": bool, "approval_request_id": str | None, "qa_count": int, "reasons": [...]}
    """
    from app.models.approval import ApprovalRequest
    from app.models.knowledge import QAPair
    from app.services.review_actions import record_review_action

    try:
        from app.core.config import settings
        if not getattr(settings, "GOVERNANCE_RISK_FALLBACK_ENABLED", True):
            return {"created": False, "approval_request_id": None, "qa_count": 0, "reasons": []}
    except Exception:
        pass

    # 命中高风险的 QA（尚未关联审批）
    risk_pairs = []
    all_reasons: set[str] = set()
    for p in qa_rows:
        reasons = detect_high_risk_reasons(
            item_classification, p.quality_score, low_confidence_threshold, has_high_conflict,
        )
        if reasons and not p.approval_request_id:
            risk_pairs.append(p)
            all_reasons.update(reasons)
    if not risk_pairs:
        return {"created": False, "approval_request_id": None, "qa_count": 0, "reasons": sorted(all_reasons)}

    submitter = _to_uuid(actor_id)
    req = ApprovalRequest(
        knowledge_id=_to_uuid(knowledge_id),
        submitter_id=submitter or _to_uuid("00000000-0000-0000-0000-000000000000"),
        status="pending",
        request_type="qa_pairs",
        auto_check_result={
            "qa_count": len(risk_pairs),
            "risk_reasons": sorted(all_reasons),
            "run_id": run_id,
            "source": "governance_fallback",
        },
    )
    db.add(req)
    db.flush()
    for p in risk_pairs:
        p.approval_request_id = req.id
        record_review_action(
            db, "qa", p.id, "to_approval",
            actor_id=submitter, run_id=run_id, tenant_id=tenant_id,
            enqueued_at=p.created_at,
            note="高风险自动转审批：" + ",".join(sorted(all_reasons)),
        )
    logger.info(
        f"[approval-fallback] 高风险 QA 转审批 run_id={run_id} qa_count={len(risk_pairs)} "
        f"reasons={sorted(all_reasons)} request_id={req.id}"
    )
    return {
        "created": True,
        "approval_request_id": str(req.id),
        "qa_count": len(risk_pairs),
        "reasons": sorted(all_reasons),
    }


def high_conflict_present(conflicts: list) -> bool:
    """冲突列表中是否存在高严重级项（conflict_detector 报告 to_dict）"""
    for c in conflicts or []:
        if not isinstance(c, dict):
            continue
        severity = str(c.get("severity") or "").lower()
        if not severity:
            # 兼容旧报告结构：按结论差异/数值冲突推断
            severity = "high" if c.get("conclusion_diff") else "medium"
        if severity in ("high", "critical"):
            return True
    return False
