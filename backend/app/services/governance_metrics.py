"""治理成效度量服务（治理工作台 Task 1.6）

统一计算 8 项治理成效指标，供 `/governance/metrics` 使用；`/governance/roi` 与
`/governance/health` 复用本实现（以 `metrics`/`values` 字段嵌入，原响应字段保持不变）。

指标口径（每项随返回值给出 description，禁止前端硬编码口径）：
- automation_rate                加工自动化率
- low_confidence_interception_rate 低置信拦截率
- manual_hours_saved             人工确认节省工时（自动通过项数 × manual_review_minutes_per_item）
- doc_quality_pass_rate          文档质量合格率（分母排除 pending）
- review_timely_rate             复核及时率
- expired_doc_ratio              过期文档占比
- feedback_closed_loop_rate      反馈回流闭环率
- avg_review_action_duration     治理处置平均时效（ReviewActionRecord.duration_ms）

周期：start/end 均提供时按周期过滤并计算环比（同长度前一周期）；缺省为「全量」口径（无过滤、无环比）。
所有 DB 异常静默降级为空/None，不阻塞调用方。
"""
import json
import uuid
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger
from app.services.doc_quality import document_quality_pass_rate
from app.services.document_lifecycle import REVIEW_OVERDUE, STAGE_EXPIRED
from app.services.thresholds import get_thresholds_async


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def parse_targets(raw: str | None) -> dict:
    """解析目标值查询参数（JSON 字符串，如 {"automation_rate": 0.8}）；非法输入返回空 dict"""
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _ratio(num, den):
    if not den:
        return None
    return round(num / den, 4)


async def _count(db: AsyncSession, stmt) -> int:
    return int((await db.execute(stmt)).scalar_one() or 0)


async def _collect(db: AsyncSession, tenant_id, start: datetime | None, end: datetime | None) -> dict:
    """采集一个周期的原始计数（周期为 None 时不做时间过滤）"""
    from app.models.analytics import QARecord
    from app.models.governance import DocumentQuality, ReviewActionRecord
    from app.models.knowledge import KnowledgeBase, KnowledgeItem, QAPair

    th = await get_thresholds_async(db, tenant_id)
    low_th = float(th["low_confidence_threshold"])
    scope = _to_uuid(tenant_id)

    # ---- QA 加工产出（QA / 图谱确认项）----
    qa_join = (
        select(func.count())
        .select_from(QAPair)
        .join(KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    qa_conds = []
    if scope is not None:
        qa_conds.append(KnowledgeBase.tenant_id == scope)
    if start is not None:
        qa_conds.append(QAPair.created_at >= start)
    if end is not None:
        qa_conds.append(QAPair.created_at <= end)

    def _qa(extra):
        stmt = qa_join
        for c in qa_conds + extra:
            stmt = stmt.where(c)
        return stmt

    qa_total = await _count(db, _qa([]))
    qa_auto = await _count(db, _qa([
        QAPair.quality_score.isnot(None), QAPair.quality_score >= low_th,
    ]))

    # ---- 处置留痕（时效）----
    ra_conds = []
    if scope is not None:
        ra_conds.append(or_(ReviewActionRecord.tenant_id.is_(None), ReviewActionRecord.tenant_id == scope))
    if start is not None:
        ra_conds.append(ReviewActionRecord.created_at >= start)
    if end is not None:
        ra_conds.append(ReviewActionRecord.created_at <= end)

    def _ra(extra):
        stmt = select(func.count()).select_from(ReviewActionRecord)
        for c in ra_conds + extra:
            stmt = stmt.where(c)
        return stmt

    action_count = await _count(db, _ra([]))
    avg_stmt = select(func.avg(ReviewActionRecord.duration_ms)).select_from(ReviewActionRecord)
    for c in ra_conds + [ReviewActionRecord.duration_ms.isnot(None)]:
        avg_stmt = avg_stmt.where(c)
    avg_action_ms = (await db.execute(avg_stmt)).scalar_one()
    avg_action_ms = round(float(avg_action_ms), 2) if avg_action_ms is not None else None

    # ---- 知识条目（生命周期 / 复核）----
    item_join = (
        select(func.count())
        .select_from(KnowledgeItem)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    item_conds = []
    if scope is not None:
        item_conds.append(KnowledgeBase.tenant_id == scope)
    if start is not None:
        item_conds.append(KnowledgeItem.created_at >= start)
    if end is not None:
        item_conds.append(KnowledgeItem.created_at <= end)

    def _item(extra):
        stmt = item_join
        for c in item_conds + extra:
            stmt = stmt.where(c)
        return stmt

    item_total = await _count(db, _item([]))
    item_expired = await _count(db, _item([KnowledgeItem.lifecycle_stage == STAGE_EXPIRED]))
    item_scheduled = await _count(db, _item([KnowledgeItem.next_review_at.isnot(None)]))
    item_overdue = await _count(db, _item([
        KnowledgeItem.next_review_at.isnot(None),
        KnowledgeItem.review_status == REVIEW_OVERDUE,
    ]))

    # ---- 文档质量合格率（分母排除 pending）----
    dq_stmt = (
        select(DocumentQuality)
        .join(KnowledgeItem, DocumentQuality.knowledge_id == KnowledgeItem.id)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    if scope is not None:
        dq_stmt = dq_stmt.where(KnowledgeBase.tenant_id == scope)
    if start is not None:
        dq_stmt = dq_stmt.where(DocumentQuality.updated_at >= start)
    if end is not None:
        dq_stmt = dq_stmt.where(DocumentQuality.updated_at <= end)
    dq_rows = (await db.execute(dq_stmt)).scalars().all()
    pass_info = document_quality_pass_rate(dq_rows, th)

    # ---- 反馈回流闭环率（问答记录）----
    qr_join = select(func.count()).select_from(QARecord)
    qr_conds = []
    if scope is not None:
        qr_conds.append(or_(QARecord.tenant_id.is_(None), QARecord.tenant_id == scope))
    if start is not None:
        qr_conds.append(QARecord.created_at >= start)
    if end is not None:
        qr_conds.append(QARecord.created_at <= end)

    def _qr(extra):
        stmt = qr_join
        for c in qr_conds + extra:
            stmt = stmt.where(c)
        return stmt

    qr_total = await _count(db, _qr([]))
    qr_feedback = await _count(db, _qr([QARecord.feedback.isnot(None)]))

    return {
        "low_confidence_threshold": low_th,
        "manual_review_minutes_per_item": int(th["manual_review_minutes_per_item"]),
        "qa_total": qa_total,
        "qa_auto": qa_auto,
        "action_count": action_count,
        "avg_action_ms": avg_action_ms,
        "item_total": item_total,
        "item_expired": item_expired,
        "item_scheduled": item_scheduled,
        "item_overdue": item_overdue,
        "dq_pass_rate": pass_info["pass_rate"],
        "dq_evaluated": pass_info["evaluated"],
        "dq_passed": pass_info["passed"],
        "qr_total": qr_total,
        "qr_feedback": qr_feedback,
    }


def _build_metrics(raw: dict, targets: dict) -> list[dict]:
    """原始计数 → 8 项指标（含口径说明、目标对比与默认 trend=None）"""
    baseline = raw["manual_review_minutes_per_item"]
    qa_auto = raw["qa_auto"]
    qa_manual = max(0, raw["qa_total"] - qa_auto)

    def _target(key):
        return targets.get(key) if key in targets else None

    def _m(key, name, value, unit, description, **extra):
        item = {
            "key": key, "name": name, "value": value, "unit": unit,
            "description": description, "target": _target(key), "trend": None,
        }
        item.update(extra)
        return item

    saved_minutes = qa_auto * baseline
    metrics = [
        _m(
            "automation_rate", "加工自动化率",
            _ratio(qa_auto, raw["qa_total"]), "ratio",
            "加工自动化率 = 置信度达标项数（quality_score ≥ 低置信阈值）÷ 加工产出总项数；与低置信拦截率互补。",
            numerator=qa_auto, denominator=raw["qa_total"],
        ),
        _m(
            "low_confidence_interception_rate", "低置信拦截率",
            _ratio(qa_manual, raw["qa_total"]), "ratio",
            "低置信拦截率 = 需人工确认项数（无分数或 quality_score < 低置信阈值）÷ 加工产出总项数。",
            numerator=qa_manual, denominator=raw["qa_total"],
            low_confidence_threshold=raw["low_confidence_threshold"],
        ),
        _m(
            "manual_hours_saved", "人工确认节省工时",
            round(saved_minutes / 60, 2), "hour",
            "人工确认节省工时 = 自动通过项数 × manual_review_minutes_per_item（当前基线 "
            f"{baseline} 分钟/条）÷ 60；基线取值来自治理阈值配置（thresholds）。",
            baseline_minutes_per_item=baseline,
            saved_minutes=saved_minutes,
            auto_passed_items=qa_auto,
        ),
        _m(
            "doc_quality_pass_rate", "文档质量合格率",
            raw["dq_pass_rate"], "ratio",
            "文档质量合格率 = 合格文档数 ÷ 已评估文档数（分母排除待加工 pending，即 total_score 为空）。",
            evaluated=raw["dq_evaluated"], passed=raw["dq_passed"],
        ),
        _m(
            "review_timely_rate", "复核及时率",
            _ratio(max(0, raw["item_scheduled"] - raw["item_overdue"]), raw["item_scheduled"]), "ratio",
            "复核及时率 = 未逾期复核项数 ÷ 已排期复核项数（next_review_at 非空；review_status=overdue 视为逾期）。",
            scheduled=raw["item_scheduled"], overdue=raw["item_overdue"],
        ),
        _m(
            "expired_doc_ratio", "过期文档占比",
            _ratio(raw["item_expired"], raw["item_total"]), "ratio",
            "过期文档占比 = 生命周期阶段为 expired 的文档数 ÷ 文档总数。",
            expired=raw["item_expired"], total=raw["item_total"],
        ),
        _m(
            "feedback_closed_loop_rate", "反馈回流闭环率",
            _ratio(raw["qr_feedback"], raw["qr_total"]), "ratio",
            "反馈回流闭环率 = 有反馈（feedback 非空）的问答记录数 ÷ 问答记录总数。",
            feedback=raw["qr_feedback"], total=raw["qr_total"],
        ),
        _m(
            "avg_review_action_duration", "治理处置平均时效",
            raw["avg_action_ms"], "ms",
            "治理处置平均时效 = ReviewActionRecord.duration_ms（入队时间到处置时间）均值；"
            "无耗时字段记录的项不计入分母。",
            action_count=raw["action_count"],
            hours=round(raw["avg_action_ms"] / 3600000, 4) if raw["avg_action_ms"] is not None else None,
        ),
    ]
    return metrics


async def compute_governance_metrics(
    db: AsyncSession,
    tenant_id,
    *,
    start: datetime | None = None,
    end: datetime | None = None,
    targets: dict | None = None,
) -> dict:
    """计算治理成效指标

    Returns:
        {"period": {"start","end"}, "baseline": {...}, "metrics": [...], "values": {key: value}}
    """
    targets = targets or {}
    try:
        cur = await _collect(db, tenant_id, start, end)
    except Exception as e:  # noqa: BLE001
        logger.warning("[governance-metrics] 指标采集失败，返回空指标: {}", e)
        cur = {
            "low_confidence_threshold": None, "manual_review_minutes_per_item": 0,
            "qa_total": 0, "qa_auto": 0, "action_count": 0, "avg_action_ms": None,
            "item_total": 0, "item_expired": 0, "item_scheduled": 0, "item_overdue": 0,
            "dq_pass_rate": None, "dq_evaluated": 0, "dq_passed": 0,
            "qr_total": 0, "qr_feedback": 0,
        }
    metrics = _build_metrics(cur, targets)

    # 环比：仅当提供完整周期时计算（同长度前一周期）
    if start is not None and end is not None:
        try:
            span = end - start
            prev = await _collect(db, tenant_id, start - span, start)
            prev_values = {m["key"]: m["value"] for m in _build_metrics(prev, {})}
            for m in metrics:
                pv = prev_values.get(m["key"])
                if m["value"] is not None and pv is not None:
                    m["trend"] = {"previous": pv, "delta": round(m["value"] - pv, 4)}
        except Exception as e:  # noqa: BLE001
            logger.warning("[governance-metrics] 环比计算跳过: {}", e)

    return {
        "period": {
            "start": start.isoformat() if start is not None else None,
            "end": end.isoformat() if end is not None else None,
        },
        "baseline": {"manual_review_minutes_per_item": cur["manual_review_minutes_per_item"]},
        "metrics": metrics,
        "values": {m["key"]: m["value"] for m in metrics},
    }
