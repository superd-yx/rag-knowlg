"""统一处置留痕服务（review_action_records）

加工确认队列每次确认/驳回/编辑/转审批动作写入留痕：
处置人、处置时间（created_at）、动作、处置耗时、来源批次、编辑差异。

供审计追溯页（audit）与成效度量（/governance/metrics 处置平均时效）查询。
写入失败仅告警，不阻塞主流程。
"""
import uuid
from datetime import datetime

from app.core.logging import logger

VALID_ACTIONS = {"approve", "reject", "edit_approve", "to_approval", "attributed", "mark_document_issue"}
VALID_ITEM_TYPES = {"qa", "document_issue", "graph", "conflict"}


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def record_review_action(
    db,
    item_type: str,
    item_id,
    action: str,
    actor_id=None,
    run_id: str | None = None,
    tenant_id=None,
    enqueued_at: datetime | None = None,
    edit_diff: dict | None = None,
    note: str | None = None,
) -> bool:
    """同步写处置留痕（Celery / pipeline 上下文；失败仅告警）

    Args:
        db: 同步 session（可为 None：独立开 session 写入）
        item_type: qa / document_issue / graph / conflict
        item_id: 队列项对象 ID（QAPair.id / KnowledgeItem.id / ConflictRecord.id）
        action: approve / reject / edit_approve / to_approval
        enqueued_at: 入队时间（计算处置耗时 duration_ms）
        edit_diff: 编辑差异 {"field": {"before": ..., "after": ...}}
    """
    from app.models.governance import ReviewActionRecord

    if item_type not in VALID_ITEM_TYPES or action not in VALID_ACTIONS:
        logger.warning(f"[review-action] 非法留痕参数 item_type={item_type} action={action}")
        return False
    duration_ms = None
    if enqueued_at is not None:
        try:
            duration_ms = max(0, int((datetime.utcnow() - enqueued_at).total_seconds() * 1000))
        except Exception:
            duration_ms = None

    def _write(session):
        session.add(ReviewActionRecord(
            tenant_id=_to_uuid(tenant_id),
            item_type=item_type,
            item_id=_to_uuid(item_id),
            run_id=run_id,
            action=action,
            actor_id=_to_uuid(actor_id),
            duration_ms=duration_ms,
            edit_diff=edit_diff,
            note=note,
        ))

    try:
        if db is not None:
            _write(db)
            return True
        from app.workers.db import sync_session_scope
        with sync_session_scope() as session:
            _write(session)
        return True
    except Exception as e:
        logger.warning(f"[review-action] 写入处置留痕失败 item={item_id} action={action}: {e}")
        return False


async def record_review_action_async(
    db,
    item_type: str,
    item_id,
    action: str,
    actor_id=None,
    run_id: str | None = None,
    tenant_id=None,
    enqueued_at: datetime | None = None,
    edit_diff: dict | None = None,
    note: str | None = None,
) -> bool:
    """异步写处置留痕（API 上下文；失败仅告警，不阻塞响应）"""
    from app.models.governance import ReviewActionRecord

    if item_type not in VALID_ITEM_TYPES or action not in VALID_ACTIONS:
        logger.warning(f"[review-action] 非法留痕参数 item_type={item_type} action={action}")
        return False
    duration_ms = None
    if enqueued_at is not None:
        try:
            duration_ms = max(0, int((datetime.utcnow() - enqueued_at).total_seconds() * 1000))
        except Exception:
            duration_ms = None
    try:
        db.add(ReviewActionRecord(
            tenant_id=_to_uuid(tenant_id),
            item_type=item_type,
            item_id=_to_uuid(item_id),
            run_id=run_id,
            action=action,
            actor_id=_to_uuid(actor_id),
            duration_ms=duration_ms,
            edit_diff=edit_diff,
            note=note,
        ))
        return True
    except Exception as e:
        logger.warning(f"[review-action] 写入处置留痕失败 item={item_id} action={action}: {e}")
        return False
