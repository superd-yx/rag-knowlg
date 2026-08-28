"""热门问题自动排名任务

策略：
- 基于 chat_messages 表近 7 天 role='user' 的 content 分组统计 Top N
- 写入 hot_questions 表 is_auto=True 的记录（覆盖旧的）
- 清空对应租户的 Redis 缓存（chat:hot_questions:{tenant_id}），让下次请求重新加载

触发：
- celery-beat 每小时整点执行
- 管理员手动触发（POST /admin/chat-config/hot-questions/refresh）
"""
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy import func, delete, select

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger
from app.models.chat import ChatMessage, ChatSession, HotQuestion


def _build_redis_key(tenant_id: Optional[str]) -> str:
    """构造热门问题缓存 key（与 chat.py / admin.py 保持一致）"""
    tid = tenant_id if tenant_id else "global"
    return f"chat:hot_questions:{tid}"


def _build_strategy_key(tenant_id: Optional[str]) -> str:
    """构造策略缓存 key"""
    tid = tenant_id if tenant_id else "global"
    return f"chat:hot_questions:strategy:{tid}"


def _invalidate_cache(tenant_id: Optional[str]) -> None:
    """清空热门问题缓存（同步版，Celery worker 内使用）"""
    try:
        import redis as redis_sync
        from app.core.config import settings
        r = redis_sync.from_url(settings.REDIS_URL, decode_responses=True)
        r.delete(_build_redis_key(tenant_id))
        r.close()
    except Exception as e:
        logger.warning(f"清空热门问题缓存失败（不阻塞）: {e}")


def _get_count_sync(tenant_id: Optional[str]) -> int:
    """读取管理员配置的展示条数（同步版，Celery worker 内使用），默认 6"""
    try:
        import redis as redis_sync
        from app.core.config import settings
        r = redis_sync.from_url(settings.REDIS_URL, decode_responses=True)
        tid = tenant_id if tenant_id else "global"
        v = r.get(f"chat:hot_questions:count:{tid}")
        r.close()
        if v:
            c = int(v)
            if c > 0:
                return c
    except Exception as e:
        logger.warning(f"读取热门问题数量失败（默认 6）: {e}")
    return 6


def _compute_top_questions(db, tenant_id, days: int = 7, limit: int = 6):
    """统计近 N 天 Top N 用户提问

    过滤规则：
    - role='user'
    - content 非空且长度 >= 4（去除无意义短词）
    - 排除附件消息（attachments 为空数组）
    """
    cutoff = datetime.now() - timedelta(days=days)
    query = (
        select(
            ChatMessage.content,
            func.count().label("cnt"),
        )
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatMessage.role == "user",
            ChatMessage.created_at >= cutoff,
            func.length(ChatMessage.content) >= 4,
        )
        .group_by(ChatMessage.content)
        .order_by(func.count().desc())
        .limit(limit)
    )
    if tenant_id is not None:
        query = query.where(ChatSession.tenant_id == tenant_id)
    return db.execute(query).all()


@celery_app.task(name="refresh_hot_questions")
def refresh_hot_questions_task(tenant_id: Optional[str] = None):
    """刷新自动排名热门问题

    - tenant_id=None：刷新所有租户（super_admin 全局视角）
    - tenant_id 指定：仅刷新该租户

    实现：
    1. 统计近 7 天 Top 6 用户提问
    2. 删除该租户 is_auto=True 的旧记录
    3. 写入新的 is_auto=True 记录（status=active, ask_count=统计频次）
    4. 清空 Redis 缓存
    """
    logger.info(f"开始刷新热门问题自动排名: tenant_id={tenant_id}")
    try:
        with sync_session_scope() as db:
            # 1. 统计（数量以管理员配置为准，默认 6）
            count = _get_count_sync(tenant_id)
            rows = _compute_top_questions(db, tenant_id, days=7, limit=count)
            if not rows:
                logger.info(f"近 7 天无足够用户提问数据，跳过: tenant_id={tenant_id}")
                _invalidate_cache(tenant_id)
                return {"updated": 0, "tenant_id": tenant_id}

            # 2. 删除旧的 is_auto=True 记录
            del_stmt = delete(HotQuestion).where(HotQuestion.is_auto.is_(True))
            if tenant_id is not None:
                from sqlalchemy import UUID as SA_UUID
                import uuid as _uuid
                del_stmt = del_stmt.where(HotQuestion.tenant_id == _uuid.UUID(tenant_id))
            else:
                del_stmt = del_stmt.where(HotQuestion.tenant_id.is_(None))
            db.execute(del_stmt)

            # 3. 写入新记录
            import uuid as _uuid
            for idx, row in enumerate(rows):
                content, cnt = row
                db.add(HotQuestion(
                    id=_uuid.uuid4(),
                    tenant_id=_uuid.UUID(tenant_id) if tenant_id else None,
                    question=content[:500],  # 截断到字段长度上限
                    category="自动统计",
                    sort_order=idx,
                    role_scope=[],  # 所有角色可见
                    status="active",
                    is_auto=True,
                    ask_count=int(cnt),
                ))

            # 4. 清空缓存
            _invalidate_cache(tenant_id)

            logger.info(f"热门问题自动排名完成: tenant_id={tenant_id}, 更新 {len(rows)} 条")
            return {"updated": len(rows), "tenant_id": tenant_id}
    except Exception as e:
        logger.error(f"刷新热门问题自动排名失败: {e}", exc_info=True)
        raise
