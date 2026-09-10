"""
M6: KB 权限变更闭环——用户 KB 访问缓存失效 + 文档访问令牌联动吊销

- invalidate_user_kb_access: 删除 Redis 缓存 `user:kb_access:{user_id}`
  （key 与 chat.py `_build_user_context` 完全一致，5min TTL）
- invalidate_kb_members_access: KB 成员/密级策略变更时，批量失效该 KB 全部成员的访问缓存
- revoke_kb_member_tokens: 成员移除时吊销该成员在该 KB 下所有条目的 active 访问令牌
- revoke_item_access_tokens: 条目密级变更时吊销该条目相关全部 active 访问令牌
  （status 新增 revoked 为应用层状态，_get_active_access_token 仅查 active，天然失效）

M7: 两个 revoke 函数均落 token_revoked 审计（独立 session，失败静默）。
"""
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger


async def invalidate_user_kb_access(user_id) -> None:
    """删除单个用户的 KB 访问上下文缓存（Redis key 与 chat.py 完全一致）

    权限变更（成员增删改/全局角色变更）后调用，使下次 `_build_user_context` 重查 DB。
    Redis 不可用时静默降级（缓存 5min TTL 自愈，不阻塞权限变更主流程）。
    """
    if user_id is None:
        return
    cache_key = f"user:kb_access:{user_id}"
    try:
        from app.core.security import get_redis
        redis = await get_redis()
        await redis.delete(cache_key)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"M6: 失效用户 KB 访问缓存失败 key={cache_key}: {e}")


async def invalidate_kb_members_access(db: AsyncSession, kb_id) -> None:
    """KB 成员/密级策略/条目密级变更后，批量失效该 KB 全部成员的访问缓存"""
    try:
        from app.models.knowledge import KnowledgeBaseMember
        result = await db.execute(
            select(KnowledgeBaseMember.user_id).where(KnowledgeBaseMember.kb_id == kb_id)
        )
        for (user_id,) in result.all():
            await invalidate_user_kb_access(user_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"M6: 批量失效 KB 成员缓存失败 kb_id={kb_id}: {e}")


async def revoke_kb_member_tokens(db: AsyncSession, kb_id, user_id) -> int:
    """成员移除/降权时，吊销该成员在该 KB 下所有条目的 active 访问令牌

    返回吊销条数；已 revoked/used/expired 的令牌不受影响。
    """
    try:
        from app.models.knowledge import DocumentAccessToken, KnowledgeItem
        result = await db.execute(
            update(DocumentAccessToken)
            .where(
                DocumentAccessToken.user_id == user_id,
                DocumentAccessToken.status == "active",
                DocumentAccessToken.knowledge_id.in_(
                    select(KnowledgeItem.id).where(KnowledgeItem.kb_id == kb_id)
                ),
            )
            .values(status="revoked")
        )
        revoked = result.rowcount or 0
        if revoked > 0:
            # M7: 令牌吊销审计（成员移除/降权 → 成员资格失效）
            from app.services.audit_classification import (
                audit_classification_event,
                build_token_detail,
            )
            await audit_classification_event(
                action="token_revoked",
                user_id=user_id,
                tenant_id=None,
                resource_type="document_access_token",
                resource_id=None,
                detail=build_token_detail(
                    token_behavior="document_access",
                    kb_id=kb_id,
                    reason="no_membership",
                    count=revoked,
                ),
            )
        return revoked
    except Exception as e:  # noqa: BLE001
        logger.warning(f"M6: 吊销 KB 成员访问令牌失败 kb_id={kb_id} user_id={user_id}: {e}")
        return 0


async def revoke_item_access_tokens(db: AsyncSession, item_id) -> int:
    """条目密级变更时，吊销该条目相关全部 active 访问令牌（权限收紧后旧令牌立即失效）"""
    try:
        from app.models.knowledge import DocumentAccessToken
        result = await db.execute(
            update(DocumentAccessToken)
            .where(
                DocumentAccessToken.knowledge_id == item_id,
                DocumentAccessToken.status == "active",
            )
            .values(status="revoked")
        )
        revoked = result.rowcount or 0
        if revoked > 0:
            # M7: 令牌吊销审计（条目密级变更 → 旧令牌失效）
            from app.services.audit_classification import (
                audit_classification_event,
                build_token_detail,
            )
            await audit_classification_event(
                action="token_revoked",
                user_id=None,
                tenant_id=None,
                resource_type="document_access_token",
                resource_id=None,
                detail=build_token_detail(
                    token_behavior="document_access",
                    item_id=item_id,
                    reason="classification_changed",
                    count=revoked,
                ),
            )
        return revoked
    except Exception as e:  # noqa: BLE001
        logger.warning(f"M6: 吊销条目访问令牌失败 item_id={item_id}: {e}")
        return 0
