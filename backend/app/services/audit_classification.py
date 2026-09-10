"""
M7: 审计强化——密级维度统一审计写入 helper（密级隔离安全加固工程 Phase 1）

所有密级相关埋点（retrieve / document_access_attempt / token_issued / token_used /
token_revoked / classification_change / member_change）统一经本模块写入 AuditLog，
写入失败静默（try/except 不阻断业务），与现有 data_security.audit_log_async 降级语义一致。

detail 密级字段规范（文档约定）：
    {"classification": "secret", "kb_id": "...", "item_id": "...",
     "access_type": "preview", "allowed": true, "filtered_count": 3,
     "reason": "no_membership|need_approval|token_revoked"}

设计要点：
- 默认使用独立 session 提交（不依赖调用方业务事务），保证 403 拦截等可能被
  get_db 回滚的路径审计必落；测试可 monkeypatch app.core.database.async_session_factory。
- 也支持传入已有 session（session 参数），由调用方负责 commit（用于已提交事务内路径）。
"""
import random
import uuid

from app.core.config import settings
from app.core.logging import logger
from app.models.analytics import AuditLog

# ==================== 密级维度 action 取值（M7） ====================
ACTION_RETRIEVE = "retrieve"
ACTION_DOCUMENT_ACCESS_ATTEMPT = "document_access_attempt"
ACTION_TOKEN_ISSUED = "token_issued"
ACTION_TOKEN_USED = "token_used"
ACTION_TOKEN_REVOKED = "token_revoked"
ACTION_CLASSIFICATION_CHANGE = "classification_change"
ACTION_MEMBER_CHANGE = "member_change"
# M5: 输出侧防护新增 action（组合攻击降级告警 / 输出敏感重叠拦截）
ACTION_COMBINATION_ATTACK = "combination_attack"
ACTION_OUTPUT_LEAK_BLOCKED = "output_leak_blocked"
# M8: 编辑留痕 / 复核到期 action
ACTION_ITEM_EDIT = "item_edit"
ACTION_ITEM_REVIEW_OVERDUE = "item_review_overdue"

# 敏感密级（规则/报表关注范围）
SENSITIVE_CLASSIFICATIONS = ("confidential", "secret")

# document_access_attempt 拦截 reason 取值（文档约定）
REASON_NO_MEMBERSHIP = "no_membership"
REASON_NEED_APPROVAL = "need_approval"
REASON_TOKEN_REVOKED = "token_revoked"


def should_sample_retrieve(rate: float | None = None) -> bool:
    """retrieve 埋点采样判断：rate 缺省时读配置 AUDIT_RETRIEVE_SAMPLE_RATE（默认 1.0）"""
    r = settings.AUDIT_RETRIEVE_SAMPLE_RATE if rate is None else rate
    if r is None or r >= 1.0:
        return True
    if r <= 0.0:
        return False
    return random.random() < r


def _to_uuid(val):
    """转 UUID，失败返回 None（AuditLog 中 user_id / tenant_id / resource_id 均可空）"""
    if val is None or isinstance(val, uuid.UUID):
        return val
    try:
        return uuid.UUID(str(val))
    except Exception:
        return None


async def audit_classification_event(
    *,
    action: str,
    user_id=None,
    tenant_id=None,
    resource_type: str | None = None,
    resource_id=None,
    detail: dict | None = None,
    ip_address: str | None = None,
    session=None,
) -> None:
    """写入密级维度审计日志（M7 统一入口）。失败静默，不阻断业务。

    - session 为 None：内部使用独立 session 提交（403 拦截等可能被回滚的路径必落审计）。
    - session 非 None：仅 add，由调用方负责 commit（用于业务事务最终提交的路径）。
    """
    if not getattr(settings, "AUDIT_LOG_ENABLED", True):
        return
    log = AuditLog(
        user_id=_to_uuid(user_id),
        tenant_id=_to_uuid(tenant_id),
        action=action,
        resource_type=resource_type or "knowledge",
        resource_id=_to_uuid(resource_id),
        detail=detail or {},
        ip_address=ip_address,
    )
    try:
        if session is not None:
            session.add(log)
            return
        from app.core.database import async_session_factory

        async with async_session_factory() as s:
            s.add(log)
            await s.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[M7] 审计日志写入失败（静默跳过） action={action}: {exc}")


def build_document_access_detail(
    *,
    classification: str,
    kb_id,
    item_id,
    access_type: str,
    allowed: bool,
    reason: str | None = None,
    filtered_count: int | None = None,
) -> dict:
    """构建 document_access_attempt 的 detail（遵循文档密级字段规范）"""
    detail = {
        "classification": classification,
        "kb_id": str(kb_id) if kb_id else None,
        "item_id": str(item_id) if item_id else None,
        "access_type": access_type,
        "allowed": allowed,
    }
    if reason:
        detail["reason"] = reason
    if filtered_count is not None:
        detail["filtered_count"] = int(filtered_count)
    return detail


def build_token_detail(
    *,
    token_behavior: str,
    classification: str | None = None,
    kb_id=None,
    item_id=None,
    access_type: str | None = None,
    reason: str | None = None,
    count: int | None = None,
) -> dict:
    """构建 token_issued / token_used / token_revoked 的 detail"""
    detail = {"token_behavior": token_behavior}
    if classification:
        detail["classification"] = classification
    if kb_id:
        detail["kb_id"] = str(kb_id)
    if item_id:
        detail["item_id"] = str(item_id)
    if access_type:
        detail["access_type"] = access_type
    if reason:
        detail["reason"] = reason
    if count is not None:
        detail["count"] = int(count)
    return detail
