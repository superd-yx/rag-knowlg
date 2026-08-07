"""
数据看板与埋点 API
"""
import io
import json
import uuid
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, Integer, or_, text, distinct
from sqlalchemy.orm import aliased
from app.core.database import get_db, async_session_factory
from app.core.security import get_current_user
from app.core.config import settings
from app.models.analytics import TrackingEvent, AuditLog
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.chat import ChatSession, ChatMessage, ChatFeedback
from app.models.knowledge import KnowledgeBase, KnowledgeItem, DocumentChunk
from app.models.user import User
from app.schemas import ApiResponse, to_utc_iso
from app.metrics import approval_pending_count

router = APIRouter()

# 看板缓存 TTL（秒）
ANALYTICS_CACHE_TTL = 300


async def _get_redis():
    """获取 Redis 连接"""
    import redis.asyncio as aioredis
    return aioredis.from_url(settings.REDIS_URL, decode_responses=False)


async def _cache_get_or_set(cache_key: str, ttl: int = ANALYTICS_CACHE_TTL):
    """返回 (cache, set_fn) 元组。

    用法:
        cache, set_fn = await _cache_get_or_set("my_key")
        if cache is not None:
            return cache
        result = await expensive_query()
        await set_fn(result)
        return result
    """
    r = await _get_redis()
    try:
        cached = await r.get(cache_key)
        if cached:
            return json.loads(cached), None
    except Exception:
        pass

    async def set_fn(data):
        try:
            await r.setex(cache_key, ttl, json.dumps(data, default=str))
        except Exception:
            pass

    return None, set_fn


def _make_cache_key(prefix: str, **kwargs) -> str:
    """基于前缀和参数生成缓存键"""
    raw = json.dumps(kwargs, sort_keys=True, default=str)
    return f"analytics:{prefix}:{hashlib.md5(raw.encode()).hexdigest()}"


def _user_tenant_filter(current_user):
    """S-5: 获取当前用户的租户 UUID；非 super_admin 且无租户时返回 None（用于过滤空集）"""
    if current_user.get("role") == "super_admin":
        return None
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        return None
    return uuid.UUID(user_tenant)


def _tenant_or_empty(query, model_tenant_field, current_user):
    """S-5: 为查询附加租户过滤；非超管无租户时返回空集"""
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        return query.where(model_tenant_field == user_tenant)
    if current_user.get("role") != "super_admin":
        return query.where(False)
    return query


def _parse_date(s: Optional[str]) -> Optional[datetime]:
    """解析 YYYY-MM-DD 字符串为 naive datetime（数据库列无时区，避免 can't subtract offset-naive and offset-aware 错误）"""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except Exception:
        return None


def _compute_range(
    days: int,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
) -> tuple[Optional[datetime], Optional[datetime]]:
    """计算时间范围 [since, until)

    - 优先使用 start_date/end_date（精确到日，end_date 取当日 23:59:59）
    - 否则回退到 days（自当前时间向前 N 天）
    - 注意：数据库 created_at 列为 TIMESTAMP WITHOUT TIME ZONE，所有时间必须为 naive datetime
    """
    sd = _parse_date(start_date)
    ed = _parse_date(end_date)
    if sd or ed:
        since = sd if sd else (datetime.utcnow() - timedelta(days=365))
        if ed:
            until = ed.replace(hour=23, minute=59, second=59, microsecond=999999)
        else:
            until = None
        return since, until
    return datetime.utcnow() - timedelta(days=days), None


# ==================== 数据看板 ====================

@router.get("/overview", response_model=ApiResponse)
async def get_overview(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD，与 end_date 同时提供时覆盖 days"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取概览数据

    模块 B：新增 days / start_date / end_date 参数。
    - 知识库总数 / 条目总数 / 待审批数 / 用户总数 / 会话总数：全量统计，不随时间筛选刷新（累计值）
    - 今日消息数 / 质量指标（命中率/满意度/准确率/平均耗时）：随时间范围刷新
    """
    # 缓存检查
    cache_key = _make_cache_key("overview", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)
    # 知识库统计
    kb_count = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(KnowledgeBase), KnowledgeBase.tenant_id, current_user)
    )).scalar()
    item_count = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(KnowledgeItem).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id),
            KnowledgeBase.tenant_id, current_user
        )
    )).scalar()
    # 待审批电子流数：统计所有类型（knowledge_item + qa_pairs）的 pending 审批请求
    # 通过 workflow.tenant_id 实现租户过滤
    pending_count = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ApprovalRequest)
            .join(ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id)
            .where(ApprovalRequest.status == "pending"),
            ApprovalWorkflow.tenant_id, current_user
        )
    )).scalar() or 0

    # 更新待审批 Gauge
    try:
        _tenant = _user_tenant_filter(current_user)
        tenant_label = str(_tenant) if _tenant else "global"
        approval_pending_count.labels(tenant_id=tenant_label).set(pending_count)
    except Exception:
        pass

    # 对话统计
    session_count = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(ChatSession), ChatSession.tenant_id, current_user)
    )).scalar()
    # 模块 B：时间范围内的消息数（替换原 today_messages，但仍保留 today_messages 字段名以兼容前端）
    range_msg_query = (
        select(func.count()).select_from(ChatMessage)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        range_msg_query = range_msg_query.where(ChatMessage.created_at < until)
    range_messages = (await db.execute(
        _tenant_or_empty(range_msg_query, ChatSession.tenant_id, current_user)
    )).scalar()

    # 用户统计
    user_count = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(User), User.tenant_id, current_user)
    )).scalar()

    # 质量指标（模块 B：随时间范围刷新）
    # assistant 消息总数（命中率分母）
    asst_query = (
        select(func.count()).select_from(ChatMessage)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since)
    )
    if until is not None:
        asst_query = asst_query.where(ChatMessage.created_at < until)
    assistant_total = (await db.execute(
        _tenant_or_empty(asst_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0

    # 检索命中率 = 有引用来源(sources 非空)的 assistant 消息数 / 全部 assistant 消息数
    hit_query = (
        select(func.count()).select_from(ChatMessage)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatMessage.role == "assistant",
            ChatMessage.created_at >= since,
            func.json_array_length(ChatMessage.sources) > 0,
        )
    )
    if until is not None:
        hit_query = hit_query.where(ChatMessage.created_at < until)
    hit_messages = (await db.execute(
        _tenant_or_empty(hit_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0
    hit_rate = round(hit_messages / assistant_total, 4) if assistant_total > 0 else 0

    # 满意度 = (评分>=4 OR 点赞) 的反馈数 / 有反馈的消息数
    satisfied_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since, or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True))
    )
    if until is not None:
        satisfied_query = satisfied_query.where(ChatMessage.created_at < until)
    satisfied_messages = (await db.execute(
        _tenant_or_empty(satisfied_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0

    feedback_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        feedback_query = feedback_query.where(ChatMessage.created_at < until)
    total_feedback = (await db.execute(
        _tenant_or_empty(feedback_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0
    satisfaction_rate = round(satisfied_messages / total_feedback, 4) if total_feedback > 0 else 0
    # recall_rate 保留为 satisfaction_rate 别名（向后兼容）
    recall_rate = satisfaction_rate

    # 准确率 = 有帮助反馈数 / 总反馈数（沿用上面已计算的 total_feedback）
    helpful_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since, ChatFeedback.is_helpful == True)
    )
    if until is not None:
        helpful_query = helpful_query.where(ChatMessage.created_at < until)
    helpful_feedback = (await db.execute(
        _tenant_or_empty(helpful_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0
    accuracy_rate = round(helpful_feedback / total_feedback, 4) if total_feedback > 0 else 0

    # 平均回复耗时（仅 assistant 角色消息）
    avg_lat_query = (
        select(func.avg(ChatMessage.latency_ms))
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatMessage.role == "assistant",
            ChatMessage.created_at >= since,
            ChatMessage.latency_ms.isnot(None)
        )
    )
    if until is not None:
        avg_lat_query = avg_lat_query.where(ChatMessage.created_at < until)
    avg_latency = (await db.execute(
        _tenant_or_empty(avg_lat_query, ChatSession.tenant_id, current_user)
    )).scalar()
    avg_latency = round(avg_latency, 2) if avg_latency else 0

    # 平均首 token 耗时（仅统计 ttft_ms 非 NULL 的 assistant 消息）
    avg_ttft_query = (
        select(func.avg(ChatMessage.ttft_ms))
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(
            ChatMessage.role == "assistant",
            ChatMessage.created_at >= since,
            ChatMessage.ttft_ms.isnot(None)
        )
    )
    if until is not None:
        avg_ttft_query = avg_ttft_query.where(ChatMessage.created_at < until)
    avg_ttft = (await db.execute(
        _tenant_or_empty(avg_ttft_query, ChatSession.tenant_id, current_user)
    )).scalar()
    avg_ttft = round(avg_ttft, 2) if avg_ttft else 0

    result = {
        "knowledge": {
            "total_bases": kb_count,
            "total_items": item_count,
            "pending_review": pending_count,
        },
        "chat": {
            "total_sessions": session_count,
            "today_messages": range_messages,  # 模块 B：实际为时间范围内消息数，保留字段名兼容前端
            "range_start": to_utc_iso(since),
            "range_end": to_utc_iso(until),
        },
        "users": {
            "total_users": user_count,
        },
        "quality": {
            "recall_rate": recall_rate,
            "hit_rate": hit_rate,
            "satisfaction_rate": satisfaction_rate,
            "accuracy_rate": accuracy_rate,
            "avg_latency_ms": avg_latency,
            "avg_ttft_ms": avg_ttft,
        },
    }
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/knowledge", response_model=ApiResponse)
async def get_knowledge_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识库分析

    模块 B：新增 start_date/end_date，覆盖 days；daily_new 随时间范围刷新，
    type_distribution / status_distribution 为累计全量分布，不随时间刷新。
    """
    # 缓存检查
    cache_key = _make_cache_key("knowledge", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    # 每日新增知识
    daily_new_query = (
        select(
            func.date(KnowledgeItem.created_at).label("date"),
            func.count().label("count")
        ).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .where(KnowledgeItem.created_at >= since)
    )
    if until is not None:
        daily_new_query = daily_new_query.where(KnowledgeItem.created_at < until)
    daily_new_query = daily_new_query.group_by(func.date(KnowledgeItem.created_at)).order_by("date")
    daily_new = await db.execute(
        _tenant_or_empty(daily_new_query, KnowledgeBase.tenant_id, current_user)
    )
    new_items = [{"date": str(r.date), "count": r.count} for r in daily_new.all()]

    # 文档类型分布
    type_dist = await db.execute(
        _tenant_or_empty(
            select(KnowledgeItem.file_type, func.count()).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeItem.file_type.isnot(None)).group_by(KnowledgeItem.file_type),
            KnowledgeBase.tenant_id, current_user
        )
    )
    type_distribution = [{"type": r[0] or "manual", "count": r[1]} for r in type_dist.all()]

    # 状态分布
    status_dist = await db.execute(
        _tenant_or_empty(
            select(KnowledgeItem.status, func.count()).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).group_by(KnowledgeItem.status),
            KnowledgeBase.tenant_id, current_user
        )
    )
    status_distribution = [{"status": r[0], "count": r[1]} for r in status_dist.all()]

    result = {
        "daily_new": new_items,
        "type_distribution": type_distribution,
        "status_distribution": status_distribution,
    }
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/chat", response_model=ApiResponse)
async def get_chat_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对话分析

    模块 B：新增 start_date/end_date 覆盖 days；avg_latency / 满意度 / helpful_count 全部加上时间过滤，
    修复原先伪联动（仅 daily_messages 受 days 限制，其他子查询为全量统计）。
    """
    # 缓存检查
    cache_key = _make_cache_key("chat", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    # 每日对话量
    daily_chat_query = (
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("count")
        ).join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        daily_chat_query = daily_chat_query.where(ChatMessage.created_at < until)
    daily_chat_query = daily_chat_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
    daily_chat = await db.execute(
        _tenant_or_empty(daily_chat_query, ChatSession.tenant_id, current_user)
    )
    daily_messages = [{"date": str(r.date), "count": r.count} for r in daily_chat.all()]

    # 平均响应时间（模块 B：加时间过滤）
    avg_lat_query = (
        select(func.avg(ChatMessage.latency_ms))
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.latency_ms.isnot(None), ChatMessage.created_at >= since)
    )
    if until is not None:
        avg_lat_query = avg_lat_query.where(ChatMessage.created_at < until)
    avg_latency = (await db.execute(
        _tenant_or_empty(avg_lat_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0

    # 满意度统计（模块 B：加时间过滤）
    sat_query = (
        select(
            func.avg(ChatFeedback.rating),
            func.count()
        ).join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.rating.isnot(None), ChatMessage.created_at >= since)
    )
    if until is not None:
        sat_query = sat_query.where(ChatMessage.created_at < until)
    satisfaction = await db.execute(
        _tenant_or_empty(sat_query, ChatSession.tenant_id, current_user)
    )
    sat_row = satisfaction.one()
    avg_rating = float(sat_row[0]) if sat_row[0] else 0

    # helpful_count（模块 B：加时间过滤）
    helpful_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.is_helpful == True, ChatMessage.created_at >= since)
    )
    if until is not None:
        helpful_query = helpful_query.where(ChatMessage.created_at < until)
    helpful_count = (await db.execute(
        _tenant_or_empty(helpful_query, ChatSession.tenant_id, current_user)
    )).scalar()

    result = {
        "daily_messages": daily_messages,
        "total_messages": sum(d["count"] for d in daily_messages),
        "avg_latency_ms": round(avg_latency, 2),
        "avg_rating": round(avg_rating, 2),
        "helpful_count": helpful_count,
    }
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/quality", response_model=ApiResponse)
async def get_quality_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量分析

    模块 B：新增 days / start_date / end_date，所有子查询加时间过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("quality", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    # 反馈分布
    rating_query = (
        select(ChatFeedback.rating, func.count())
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.rating.isnot(None), ChatMessage.created_at >= since)
    )
    if until is not None:
        rating_query = rating_query.where(ChatMessage.created_at < until)
    rating_query = rating_query.group_by(ChatFeedback.rating)
    rating_dist = await db.execute(
        _tenant_or_empty(rating_query, ChatSession.tenant_id, current_user)
    )
    rating_distribution = [{"rating": r[0], "count": r[1]} for r in rating_dist.all()]

    # 有用/无用比
    total_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        total_query = total_query.where(ChatMessage.created_at < until)
    total_feedback = (await db.execute(
        _tenant_or_empty(total_query, ChatSession.tenant_id, current_user)
    )).scalar()
    helpful_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.is_helpful == True, ChatMessage.created_at >= since)
    )
    if until is not None:
        helpful_query = helpful_query.where(ChatMessage.created_at < until)
    helpful = (await db.execute(
        _tenant_or_empty(helpful_query, ChatSession.tenant_id, current_user)
    )).scalar()
    not_helpful_query = (
        select(func.count()).select_from(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.is_helpful == False, ChatMessage.created_at >= since)
    )
    if until is not None:
        not_helpful_query = not_helpful_query.where(ChatMessage.created_at < until)
    not_helpful = (await db.execute(
        _tenant_or_empty(not_helpful_query, ChatSession.tenant_id, current_user)
    )).scalar()

    result = {
        "rating_distribution": rating_distribution,
        "total_feedback": total_feedback,
        "helpful": helpful,
        "not_helpful": not_helpful,
        "helpful_rate": round(helpful / total_feedback * 100, 2) if total_feedback > 0 else 0,
    }
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/users", response_model=ApiResponse)
async def get_user_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户分析

    模块 B：新增 start_date/end_date 覆盖 days；active_users 随时间范围刷新。
    total_users / role_distribution 为累计全量统计，不随时间刷新。
    """
    # 缓存检查
    cache_key = _make_cache_key("users", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    total_users = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(User), User.tenant_id, current_user)
    )).scalar()
    # 活跃用户：时间范围内产生过消息的去重 user_id 数（与 workers/analytics_task.py 保持一致）
    # 注意：之前错误地统计了 distinct session_id（会话数），导致 active_users 可能 > total_users
    active_query = (
        select(func.count(func.distinct(ChatSession.user_id)))
        .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        active_query = active_query.where(ChatMessage.created_at < until)
    active_users = (await db.execute(
        _tenant_or_empty(active_query, ChatSession.tenant_id, current_user)
    )).scalar()

    # 角色分布
    role_dist = await db.execute(
        _tenant_or_empty(
            select(User.role, func.count()).group_by(User.role),
            User.tenant_id, current_user
        )
    )
    role_distribution = [{"role": r[0], "count": r[1]} for r in role_dist.all()]

    # 部门活跃度排行：按 User.department 分组，统计时间范围内产生过消息的去重用户数
    dept_activity_query = (
        select(
            User.department,
            func.count(distinct(ChatSession.user_id)).label("user_count"),
            func.count(ChatMessage.id).label("msg_count"),
        )
        .join(ChatSession, ChatSession.user_id == User.id)
        .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since, User.department.isnot(None))
    )
    if until is not None:
        dept_activity_query = dept_activity_query.where(ChatMessage.created_at < until)
    dept_activity_query = (
        _tenant_or_empty(dept_activity_query, ChatSession.tenant_id, current_user)
        .group_by(User.department)
        .order_by(func.count(distinct(ChatSession.user_id)).desc())
        .limit(10)
    )
    dept_result = await db.execute(dept_activity_query)
    dept_activity = [{"department": r[0] or "未分配", "user_count": r[1], "msg_count": r[2]} for r in dept_result.all()]

    # 用户留存率趋势：按周统计，计算每周活跃用户中下一周仍活跃的比例
    # 采样过去 12 周的数据
    total_weeks = 12
    week_start = (datetime.utcnow() - timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    # 对齐到周一
    week_start = week_start - timedelta(days=week_start.weekday())
    retention_trend = []
    for i in range(total_weeks - 1):
        w1_start = week_start + timedelta(weeks=i)
        w1_end = w1_start + timedelta(weeks=1)
        w2_start = w1_end
        w2_end = w2_start + timedelta(weeks=1)
        # 第 i 周活跃用户
        w1_users_query = (
            select(distinct(ChatSession.user_id))
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= w1_start, ChatMessage.created_at < w1_end)
        )
        w1_users_query = _tenant_or_empty(w1_users_query, ChatSession.tenant_id, current_user)
        w1_result = await db.execute(w1_users_query)
        w1_users = {r[0] for r in w1_result.all()}
        # 第 i+1 周活跃用户
        w2_users_query = (
            select(distinct(ChatSession.user_id))
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= w2_start, ChatMessage.created_at < w2_end)
        )
        w2_users_query = _tenant_or_empty(w2_users_query, ChatSession.tenant_id, current_user)
        w2_result = await db.execute(w2_users_query)
        w2_users = {r[0] for r in w2_result.all()}
        retained = len(w1_users & w2_users)
        rate = round(retained / len(w1_users), 4) if len(w1_users) > 0 else 0
        retention_trend.append({
            "week": w1_start.strftime("%m-%d"),
            "active_users": len(w1_users),
            "retained_users": retained,
            "retention_rate": rate,
        })

    result = {
        "total_users": total_users,
        "active_users": active_users,
        "role_distribution": role_distribution,
        "dept_activity": dept_activity,
        "retention_trend": retention_trend,
    }
    await set_cache(result)
    return ApiResponse(data=result)


# ==================== 扩展指标（真实 DB 数据） ====================

@router.get("/knowledge/hot", response_model=ApiResponse)
async def get_hot_knowledge(
    limit: int = Query(10, ge=1, le=50),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识热度 TOP10：按 document_chunks 被 chat_messages.sources 引用次数排序"""
    # 缓存检查
    cache_key = _make_cache_key("hot_knowledge", limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600)
    if cached:
        return ApiResponse(data=cached)

    # 取所有 assistant 消息的 sources（JSON 数组）
    msg_result = await db.execute(
        _tenant_or_empty(
            select(ChatMessage.sources)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                func.json_array_length(ChatMessage.sources) > 0,
            ),
            ChatSession.tenant_id, current_user
        )
    )
    # 在应用层聚合 chunk_id 引用次数（避免复杂 SQL JSON 解析）
    chunk_counter: dict = {}
    for (sources,) in msg_result.all():
        if not isinstance(sources, list):
            continue
        for s in sources:
            cid = s.get("chunk_id") if isinstance(s, dict) else None
            if cid:
                chunk_counter[cid] = chunk_counter.get(cid, 0) + 1

    if not chunk_counter:
        return ApiResponse(data={"items": [], "total": 0})

    # 取 TOP N chunk_id 并回查文档标题
    top_chunks = sorted(chunk_counter.items(), key=lambda x: x[1], reverse=True)[:limit]
    top_ids = [cid for cid, _ in top_chunks]
    try:
        import uuid as _uuid
        uuid_ids = [_uuid.UUID(str(cid)) for cid in top_ids]
    except Exception:
        uuid_ids = []

    title_map = {}
    if uuid_ids:
        rows = await db.execute(
            select(DocumentChunk.id, KnowledgeItem.title)
            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
            .where(DocumentChunk.id.in_(uuid_ids))
        )
        title_map = {str(r[0]): r[1] for r in rows.all()}

    items = [
        {"chunk_id": cid, "title": title_map.get(cid, "未知文档"), "ref_count": cnt}
        for cid, cnt in top_chunks
    ]
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/quality/trend", response_model=ApiResponse)
async def get_quality_trend(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量趋势：按日返回检索命中率 + 满意度

    模块 B：新增 start_date/end_date 覆盖 days。
    """
    # 缓存检查
    cache_key = _make_cache_key("quality_trend", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    # 按日 assistant 消息：总数 + 命中数
    daily_hit_query = (
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("total"),
            func.sum(
                cast(
                    func.json_array_length(ChatMessage.sources) > 0,
                    Integer,
                )
            ).label("hit"),
        )
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since)
    )
    if until is not None:
        daily_hit_query = daily_hit_query.where(ChatMessage.created_at < until)
    daily_hit_query = daily_hit_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
    daily_hit = await db.execute(
        _tenant_or_empty(daily_hit_query, ChatSession.tenant_id, current_user)
    )
    hit_map = {str(r.date): {"total": r.total, "hit": int(r.hit or 0)} for r in daily_hit.all()}

    # 按日满意度：(rating>=4 OR is_helpful=True) / 有反馈数
    daily_sat_query = (
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("feedback"),
            func.sum(cast(or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True), Integer)).label("satisfied"),
        )
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since, or_(ChatFeedback.rating.isnot(None), ChatFeedback.is_helpful.isnot(None)))
    )
    if until is not None:
        daily_sat_query = daily_sat_query.where(ChatMessage.created_at < until)
    daily_sat_query = daily_sat_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
    daily_sat = await db.execute(
        _tenant_or_empty(daily_sat_query, ChatSession.tenant_id, current_user)
    )
    sat_map = {str(r.date): {"feedback": r.feedback, "satisfied": int(r.satisfied or 0)} for r in daily_sat.all()}

    all_dates = sorted(set(list(hit_map.keys()) + list(sat_map.keys())))
    items = []
    for d in all_dates:
        h = hit_map.get(d, {"total": 0, "hit": 0})
        s = sat_map.get(d, {"feedback": 0, "satisfied": 0})
        items.append({
            "date": d,
            "hit_rate": round(h["hit"] / h["total"], 4) if h["total"] > 0 else 0,
            "satisfaction_rate": round(s["satisfied"] / s["feedback"], 4) if s["feedback"] > 0 else 0,
        })
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/chat/missed", response_model=ApiResponse)
async def get_missed_questions(
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """未命中问题 TOP20：assistant 消息 sources 为空时对应的 user 问题，按问题文本聚合统计出现次数

    返回 TOP N 个未命中问题（按出现次数倒序），每条包含：question / count / last_seen_at
    """
    # 缓存检查
    cache_key = _make_cache_key("missed_questions", limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600)
    if cached:
        return ApiResponse(data=cached)

    # 取所有 sources 为空的 assistant 消息，关联同会话上一条 user 消息
    result = await db.execute(
        _tenant_or_empty(
            select(ChatMessage.content, ChatMessage.session_id, ChatMessage.created_at)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                func.json_array_length(ChatMessage.sources) == 0,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(500),  # 取最近 500 条做聚合，避免全表扫描
            ChatSession.tenant_id, current_user
        )
    )
    missed = result.all()

    # 应用层聚合：按问题文本分组统计出现次数 + 记录最近一次出现时间
    question_stats: dict = {}
    for content, session_id, created_at in missed:
        user_msg = await db.execute(
            select(ChatMessage.content)
            .where(
                ChatMessage.session_id == session_id,
                ChatMessage.role == "user",
                ChatMessage.created_at < created_at,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        question = user_msg.scalar_one_or_none() or "(未找到问题)"
        if question not in question_stats:
            question_stats[question] = {
                "question": question,
                "count": 0,
                "last_seen_at": to_utc_iso(created_at),
                "latest_answer": content,
            }
        question_stats[question]["count"] += 1
        # 更新最近一次出现时间（missed 已按 created_at desc 排序，首次遇到即最新）
        if created_at:
            existing = question_stats[question].get("last_seen_at")
            if existing is None or to_utc_iso(created_at) > existing:
                question_stats[question]["last_seen_at"] = to_utc_iso(created_at)

    # 按出现次数倒序取 TOP N
    items = sorted(question_stats.values(), key=lambda x: x["count"], reverse=True)[:limit]
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/quality/low_dist", response_model=ApiResponse)
async def get_low_quality_distribution(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低质量分布：按 rating 1-5 分桶

    模块 B：新增 days / start_date / end_date，所有反馈按时间范围过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("low_quality", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)
    query = (
        select(ChatFeedback.rating, func.count())
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.rating.isnot(None), ChatMessage.created_at >= since)
    )
    if until is not None:
        query = query.where(ChatMessage.created_at < until)
    query = query.group_by(ChatFeedback.rating).order_by(ChatFeedback.rating)
    result = await db.execute(
        _tenant_or_empty(query, ChatSession.tenant_id, current_user)
    )
    items = [{"rating": r[0], "count": r[1]} for r in result.all()]
    result_data = {"items": items, "total": len(items)}
    await set_cache(result_data)
    return ApiResponse(data=result_data)


@router.get("/quality/ttft_top", response_model=ApiResponse)
async def get_ttft_top(
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """首 token 耗时 TOP20 排行：返回 ttft_ms 最大的 N 条 assistant 消息及其对应 user 问题

    用于质量分析定位"首 token 响应最慢"的问题，便于优化检索/生成链路。
    """
    # 缓存检查
    cache_key = _make_cache_key("ttft_top", limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600)
    if cached:
        return ApiResponse(data=cached)

    # 取 ttft_ms 最大的 N 条 assistant 消息
    result = await db.execute(
        _tenant_or_empty(
            select(ChatMessage.id, ChatMessage.session_id, ChatMessage.content, ChatMessage.ttft_ms, ChatMessage.latency_ms, ChatMessage.rag_ms, ChatMessage.created_at)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.ttft_ms.isnot(None),
            )
            .order_by(ChatMessage.ttft_ms.desc())
            .limit(limit),
            ChatSession.tenant_id, current_user
        )
    )
    rows = result.all()

    items = []
    for msg_id, session_id, content, ttft_ms, latency_ms, rag_ms, created_at in rows:
        # 回查同会话中早于 assistant 消息的最近一条 user 消息作为问题
        user_msg = await db.execute(
            select(ChatMessage.content)
            .where(
                ChatMessage.session_id == session_id,
                ChatMessage.role == "user",
                ChatMessage.created_at < created_at,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        question = user_msg.scalar_one_or_none()
        items.append({
            "message_id": str(msg_id),
            "question": question or "(未找到问题)",
            "answer": content,
            "ttft_ms": int(ttft_ms) if ttft_ms is not None else 0,
            "latency_ms": int(latency_ms) if latency_ms is not None else 0,
            "rag_ms": int(rag_ms) if rag_ms is not None else 0,
            "session_id": str(session_id),
            "created_at": to_utc_iso(created_at),
        })
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/feedback/negative", response_model=ApiResponse)
async def get_negative_feedback(
    limit: int = Query(100, ge=1, le=500),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """点踩/反馈意见列表：返回 is_helpful=false 或带 comment/correction 的反馈明细

    用于数据看板展示用户对回答的不满意见与文字反馈，便于持续优化 RAG 召回质量。
    返回字段：feedback_id / message_id / is_helpful / rating / comment / correction / question / answer / user_name / created_at
    """
    # 缓存检查
    cache_key = _make_cache_key("negative_feedback", limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600)
    if cached:
        return ApiResponse(data=cached)

    # JOIN ChatFeedback + ChatMessage（取 answer）+ ChatSession + User
    feedback_user = aliased(User)
    result = await db.execute(
        _tenant_or_empty(
            select(
                ChatFeedback.id,
                ChatFeedback.message_id,
                ChatFeedback.is_helpful,
                ChatFeedback.rating,
                ChatFeedback.comment,
                ChatFeedback.correction,
                ChatFeedback.created_at,
                ChatMessage.content.label("answer"),
                ChatMessage.session_id,
                ChatMessage.created_at.label("msg_created_at"),
                feedback_user.display_name.label("user_display"),
                feedback_user.username.label("user_username"),
            )
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .outerjoin(feedback_user, ChatFeedback.user_id == feedback_user.id)
            .where(
                or_(
                    ChatFeedback.is_helpful == False,
                    ChatFeedback.comment.isnot(None),
                    ChatFeedback.correction.isnot(None),
                )
            )
            .order_by(ChatFeedback.created_at.desc())
            .limit(limit),
            ChatSession.tenant_id, current_user
        )
    )
    rows = result.all()

    items = []
    for row in rows:
        # 回查同会话上一条 user 消息作为 question
        user_msg = await db.execute(
            select(ChatMessage.content)
            .where(
                ChatMessage.session_id == row.session_id,
                ChatMessage.role == "user",
                ChatMessage.created_at < row.msg_created_at,
            )
            .order_by(ChatMessage.created_at.desc())
            .limit(1)
        )
        question = user_msg.scalar_one_or_none()
        user_name = row.user_display or row.user_username or "未知用户"
        items.append({
            "feedback_id": str(row.id),
            "message_id": str(row.message_id),
            "is_helpful": row.is_helpful,
            "rating": row.rating,
            "comment": row.comment,
            "correction": row.correction,
            "question": question or "(未找到问题)",
            "answer": row.answer,
            "user_name": user_name,
            "created_at": to_utc_iso(row.created_at),
        })

    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/users/new_trend", response_model=ApiResponse)
async def get_new_user_trend(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按日新增用户趋势

    模块 B：新增 start_date/end_date 覆盖 days。
    """
    # 缓存检查
    cache_key = _make_cache_key("new_user_trend", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)
    query = (
        select(
            func.date(User.created_at).label("date"),
            func.count().label("count"),
        )
        .where(User.created_at >= since)
    )
    if until is not None:
        query = query.where(User.created_at < until)
    query = query.group_by(func.date(User.created_at)).order_by("date")
    result = await db.execute(
        _tenant_or_empty(query, User.tenant_id, current_user)
    )
    items = [{"date": str(r.date), "count": r.count} for r in result.all()]
    result_data = {"items": items, "total": len(items)}
    await set_cache(result_data)
    return ApiResponse(data=result_data)


# ==================== 埋点追踪 ====================

@router.post("/events", response_model=ApiResponse)
async def track_event(
    request: Request,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """记录埋点事件"""
    body = await request.json()
    event = TrackingEvent(
        event_type=body.get("event_type", "unknown"),
        user_id=uuid.UUID(current_user["user_id"]),
        tenant_id=uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None,
        session_id=body.get("session_id"),
        event_data=body.get("event_data", {}),
        client_info={
            "ip": request.client.host if request.client else None,
            "user_agent": request.headers.get("user-agent", ""),
        },
    )
    db.add(event)
    await db.flush()
    return ApiResponse(message="事件已记录")


@router.get("/events", response_model=ApiResponse)
async def query_events(
    event_type: Optional[str] = None,
    days: int = Query(7, ge=1, le=90),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """查询埋点事件"""
    since = datetime.utcnow() - timedelta(days=days)
    query = select(TrackingEvent).where(TrackingEvent.created_at >= since)
    count_query = select(func.count()).select_from(TrackingEvent).where(TrackingEvent.created_at >= since)

    if event_type:
        query = query.where(TrackingEvent.event_type == event_type)
        count_query = count_query.where(TrackingEvent.event_type == event_type)

    # S-5: 非超管仅查询本租户事件
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(TrackingEvent.tenant_id == user_tenant)
        count_query = count_query.where(TrackingEvent.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_query = count_query.where(False)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.order_by(TrackingEvent.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    events = result.scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(e.id),
            "event_type": e.event_type,
            "user_id": str(e.user_id) if e.user_id else None,
            "event_data": e.event_data,
            "created_at": to_utc_iso(e.created_at),
        } for e in events],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 指标下钻 ====================

@router.get("/drilldown", response_model=ApiResponse)
async def drilldown_metric(
    metric: str = Query(..., description="下钻指标类型"),
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """指标下钻：点击指标卡片获取详细数据列表

    支持的 metric 类型：
    - knowledge_total: 知识条目列表
    - knowledge_today_new: 今日新增知识条目
    - knowledge_pending_review: 待审批条目列表
    - chat_total_sessions: 对话会话列表
    - chat_daily_avg: 每日消息明细
    - chat_avg_latency: 响应最慢的消息
    - quality_hit_rate: 检索命中/未命中明细
    - quality_accuracy: 反馈准确率明细
    - quality_satisfaction: 满意度明细
    - quality_avg_latency: 回复耗时分布
    - quality_avg_ttft: 首token耗时分布
    - users_active: 活跃用户列表
    - users_new: 新增用户列表
    - users_total: 用户总数明细
    """
    # 缓存检查
    cache_key = _make_cache_key("drilldown", metric=metric, days=days, start_date=start_date, end_date=end_date, limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=120)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)

    # ---- 知识库指标 ----
    if metric == "knowledge_total":
        result = await db.execute(
            _tenant_or_empty(
                select(KnowledgeItem.id, KnowledgeItem.title, KnowledgeItem.status, KnowledgeItem.file_type, KnowledgeItem.created_at)
                .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
                .order_by(KnowledgeItem.created_at.desc())
                .limit(limit),
                KnowledgeBase.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "title": r[1], "status": r[2], "file_type": r[3] or "manual", "created_at": to_utc_iso(r[4])} for r in result.all()]
        columns = [
            {"title": "标题", "dataIndex": "title", "key": "title", "ellipsis": True},
            {"title": "状态", "dataIndex": "status", "key": "status", "width": 100},
            {"title": "类型", "dataIndex": "file_type", "key": "file_type", "width": 100},
            {"title": "创建时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "knowledge_today_new":
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        result = await db.execute(
            _tenant_or_empty(
                select(KnowledgeItem.id, KnowledgeItem.title, KnowledgeItem.status, KnowledgeItem.file_type, KnowledgeItem.created_at)
                .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
                .where(KnowledgeItem.created_at >= today_start)
                .order_by(KnowledgeItem.created_at.desc())
                .limit(limit),
                KnowledgeBase.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "title": r[1], "status": r[2], "file_type": r[3] or "manual", "created_at": to_utc_iso(r[4])} for r in result.all()]
        columns = [
            {"title": "标题", "dataIndex": "title", "key": "title", "ellipsis": True},
            {"title": "状态", "dataIndex": "status", "key": "status", "width": 100},
            {"title": "类型", "dataIndex": "file_type", "key": "file_type", "width": 100},
            {"title": "创建时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "knowledge_pending_review":
        result = await db.execute(
            _tenant_or_empty(
                select(ApprovalRequest.id, ApprovalRequest.status, ApprovalRequest.created_at, KnowledgeItem.title)
                .join(ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id)
                .outerjoin(KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id)
                .where(ApprovalRequest.status == "pending")
                .order_by(ApprovalRequest.created_at.desc())
                .limit(limit),
                ApprovalWorkflow.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "status": r[1], "title": r[3] or "未知条目", "created_at": to_utc_iso(r[2])} for r in result.all()]
        columns = [
            {"title": "条目", "dataIndex": "title", "key": "title", "ellipsis": True},
            {"title": "状态", "dataIndex": "status", "key": "status", "width": 100},
            {"title": "提交时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    # ---- 对话指标 ----
    elif metric == "chat_total_sessions":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatSession.id, ChatSession.title, ChatSession.status, ChatSession.created_at, User.display_name)
                .outerjoin(User, ChatSession.user_id == User.id)
                .order_by(ChatSession.created_at.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "title": r[1] or "未命名会话", "status": r[2], "user_name": r[4] or "未知", "created_at": to_utc_iso(r[3])} for r in result.all()]
        columns = [
            {"title": "会话标题", "dataIndex": "title", "key": "title", "ellipsis": True},
            {"title": "用户", "dataIndex": "user_name", "key": "user_name", "width": 120},
            {"title": "状态", "dataIndex": "status", "key": "status", "width": 100},
            {"title": "创建时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "chat_daily_avg":
        result = await db.execute(
            _tenant_or_empty(
                select(func.date(ChatMessage.created_at).label("date"), func.count().label("count"))
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.created_at >= since)
                .group_by(func.date(ChatMessage.created_at)).order_by("date"),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"date": str(r[0]), "count": r[1]} for r in result.all()]
        columns = [
            {"title": "日期", "dataIndex": "date", "key": "date", "width": 120},
            {"title": "消息数", "dataIndex": "count", "key": "count", "width": 100},
        ]

    elif metric == "chat_avg_latency":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatMessage.id, ChatMessage.content, ChatMessage.latency_ms, ChatMessage.created_at, ChatSession.title)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.role == "assistant", ChatMessage.latency_ms.isnot(None), ChatMessage.created_at >= since)
                .order_by(ChatMessage.latency_ms.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "content": (r[1] or "")[:100], "latency_ms": r[2], "session_title": r[4] or "未命名", "created_at": to_utc_iso(r[3])} for r in result.all()]
        columns = [
            {"title": "回答摘要", "dataIndex": "content", "key": "content", "ellipsis": True},
            {"title": "耗时(ms)", "dataIndex": "latency_ms", "key": "latency_ms", "width": 100},
            {"title": "会话", "dataIndex": "session_title", "key": "session_title", "width": 120},
            {"title": "时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    # ---- 质量指标 ----
    elif metric == "quality_hit_rate":
        asst_query = (
            select(func.count()).select_from(ChatMessage)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since)
        )
        if until is not None:
            asst_query = asst_query.where(ChatMessage.created_at < until)
        assistant_total = (await db.execute(_tenant_or_empty(asst_query, ChatSession.tenant_id, current_user))).scalar() or 0
        hit_query = (
            select(func.count()).select_from(ChatMessage)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since, func.json_array_length(ChatMessage.sources) > 0)
        )
        if until is not None:
            hit_query = hit_query.where(ChatMessage.created_at < until)
        hit_total = (await db.execute(_tenant_or_empty(hit_query, ChatSession.tenant_id, current_user))).scalar() or 0
        items = [
            {"category": "命中（有引用来源）", "count": hit_total},
            {"category": "未命中（无引用来源）", "count": assistant_total - hit_total},
        ]
        columns = [
            {"title": "分类", "dataIndex": "category", "key": "category"},
            {"title": "数量", "dataIndex": "count", "key": "count", "width": 100},
        ]

    elif metric == "quality_accuracy":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatFeedback.is_helpful, ChatFeedback.rating, ChatFeedback.comment, ChatFeedback.created_at, User.display_name)
                .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .outerjoin(User, ChatFeedback.user_id == User.id)
                .where(ChatMessage.created_at >= since)
                .order_by(ChatFeedback.created_at.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"is_helpful": r[0], "rating": r[1], "comment": r[2] or "-", "user_name": r[4] or "未知", "created_at": to_utc_iso(r[3])} for r in result.all()]
        columns = [
            {"title": "有帮助", "dataIndex": "is_helpful", "key": "is_helpful", "width": 80,
             "render": "is_helpful === true ? '是' : is_helpful === false ? '否' : '-'"},
            {"title": "评分", "dataIndex": "rating", "key": "rating", "width": 80},
            {"title": "评论", "dataIndex": "comment", "key": "comment", "ellipsis": True},
            {"title": "用户", "dataIndex": "user_name", "key": "user_name", "width": 120},
            {"title": "时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "quality_satisfaction":
        # 按日统计满意度
        result = await db.execute(
            _tenant_or_empty(
                select(
                    func.date(ChatMessage.created_at).label("date"),
                    func.count().label("total"),
                    func.sum(cast(or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True), Integer)).label("satisfied"),
                )
                .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.created_at >= since)
                .group_by(func.date(ChatMessage.created_at)).order_by("date"),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"date": str(r[0]), "total": r[1], "satisfied": int(r[2] or 0), "rate": round(int(r[2] or 0) / r[1] * 100, 1) if r[1] > 0 else 0} for r in result.all()]
        columns = [
            {"title": "日期", "dataIndex": "date", "key": "date", "width": 120},
            {"title": "反馈总数", "dataIndex": "total", "key": "total", "width": 100},
            {"title": "满意数", "dataIndex": "satisfied", "key": "satisfied", "width": 100},
            {"title": "满意度", "dataIndex": "rate", "key": "rate", "width": 100, "render": "rate + '%'"},
        ]

    elif metric == "quality_avg_latency":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatMessage.id, ChatMessage.content, ChatMessage.latency_ms, ChatMessage.created_at)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.role == "assistant", ChatMessage.latency_ms.isnot(None), ChatMessage.created_at >= since)
                .order_by(ChatMessage.latency_ms.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "content": (r[1] or "")[:100], "latency_ms": r[2], "created_at": to_utc_iso(r[3])} for r in result.all()]
        columns = [
            {"title": "回答摘要", "dataIndex": "content", "key": "content", "ellipsis": True},
            {"title": "耗时(ms)", "dataIndex": "latency_ms", "key": "latency_ms", "width": 100},
            {"title": "时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "quality_avg_ttft":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatMessage.id, ChatMessage.content, ChatMessage.ttft_ms, ChatMessage.latency_ms, ChatMessage.rag_ms, ChatMessage.created_at)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.role == "assistant", ChatMessage.ttft_ms.isnot(None), ChatMessage.created_at >= since)
                .order_by(ChatMessage.ttft_ms.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "content": (r[1] or "")[:100], "ttft_ms": r[2], "latency_ms": r[3], "rag_ms": r[4], "created_at": to_utc_iso(r[5])} for r in result.all()]
        columns = [
            {"title": "回答摘要", "dataIndex": "content", "key": "content", "ellipsis": True},
            {"title": "首token(ms)", "dataIndex": "ttft_ms", "key": "ttft_ms", "width": 110},
            {"title": "检索(ms)", "dataIndex": "rag_ms", "key": "rag_ms", "width": 100},
            {"title": "总耗时(ms)", "dataIndex": "latency_ms", "key": "latency_ms", "width": 110},
            {"title": "时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    # ---- 用户指标 ----
    elif metric == "users_active":
        active_users_query = (
            select(User.id, User.username, User.display_name, User.email, User.role, func.count(ChatMessage.id).label("msg_count"))
            .join(ChatSession, ChatSession.user_id == User.id)
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since)
        )
        if until is not None:
            active_users_query = active_users_query.where(ChatMessage.created_at < until)
        active_users_query = (
            _tenant_or_empty(active_users_query, ChatSession.tenant_id, current_user)
            .group_by(User.id, User.username, User.display_name, User.email, User.role)
            .order_by(func.count(ChatMessage.id).desc())
            .limit(limit)
        )
        result = await db.execute(active_users_query)
        items = [{"id": str(r[0]), "username": r[1], "display_name": r[2] or r[1], "email": r[3] or "-", "role": r[4], "msg_count": r[5]} for r in result.all()]
        columns = [
            {"title": "用户名", "dataIndex": "username", "key": "username", "width": 120},
            {"title": "显示名称", "dataIndex": "display_name", "key": "display_name", "width": 120},
            {"title": "邮箱", "dataIndex": "email", "key": "email", "width": 150},
            {"title": "角色", "dataIndex": "role", "key": "role", "width": 100},
            {"title": "消息数", "dataIndex": "msg_count", "key": "msg_count", "width": 80},
        ]

    elif metric == "users_new":
        result = await db.execute(
            _tenant_or_empty(
                select(User.id, User.username, User.display_name, User.email, User.role, User.created_at)
                .where(User.created_at >= since)
                .order_by(User.created_at.desc())
                .limit(limit),
                User.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "username": r[1], "display_name": r[2] or r[1], "email": r[3] or "-", "role": r[4], "created_at": to_utc_iso(r[5])} for r in result.all()]
        columns = [
            {"title": "用户名", "dataIndex": "username", "key": "username", "width": 120},
            {"title": "显示名称", "dataIndex": "display_name", "key": "display_name", "width": 120},
            {"title": "邮箱", "dataIndex": "email", "key": "email", "width": 150},
            {"title": "角色", "dataIndex": "role", "key": "role", "width": 100},
            {"title": "注册时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    elif metric == "users_total":
        result = await db.execute(
            _tenant_or_empty(
                select(User.id, User.username, User.display_name, User.email, User.role, User.status, User.created_at, User.last_login_at)
                .order_by(User.created_at.desc())
                .limit(limit),
                User.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "username": r[1], "display_name": r[2] or r[1], "email": r[3] or "-", "role": r[4], "status": r[5], "created_at": to_utc_iso(r[6]), "last_login_at": to_utc_iso(r[7])} for r in result.all()]
        columns = [
            {"title": "用户名", "dataIndex": "username", "key": "username", "width": 120},
            {"title": "显示名称", "dataIndex": "display_name", "key": "display_name", "width": 120},
            {"title": "邮箱", "dataIndex": "email", "key": "email", "width": 150},
            {"title": "角色", "dataIndex": "role", "key": "role", "width": 100},
            {"title": "状态", "dataIndex": "status", "key": "status", "width": 80},
            {"title": "注册时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    else:
        return ApiResponse(data={"items": [], "columns": [], "total": 0, "message": f"未知指标类型: {metric}"})

    result = {"items": items, "columns": columns, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


# ==================== 数据导出（Excel） ====================

@router.get("/export")
async def export_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    end_date: Optional[str] = Query(None, description="YYYY-MM-DD"),
    tabs: Optional[str] = Query(None, description="逗号分隔的 tab 名称，如 knowledge,chat,quality,users,system"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """导出数据看板为 Excel（openpyxl）

    支持的 tabs：knowledge, chat, quality, users, system（默认全部）
    """
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, PatternFill, Border, Side
    from fastapi.responses import StreamingResponse

    since, until = _compute_range(days, start_date, end_date)
    requested = [t.strip() for t in (tabs or "").split(",") if t.strip()]
    if not requested:
        requested = ["knowledge", "chat", "quality", "users", "system"]

    wb = Workbook()
    wb.remove(wb.active)

    header_font = Font(bold=True, size=12)
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_font_white = Font(bold=True, size=12, color="FFFFFF")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    def _write_headers(ws, row, headers: list):
        for col_idx, h in enumerate(headers, 1):
            cell = ws.cell(row=row, column=col_idx, value=h)
            cell.font = header_font_white
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")
            cell.border = thin_border

    def _write_rows(ws, start_row: int, rows: list):
        for r_idx, row in enumerate(rows):
            for c_idx, val in enumerate(row, 1):
                cell = ws.cell(row=start_row + r_idx, column=c_idx, value=val)
                cell.border = thin_border
                cell.alignment = Alignment(vertical="center")

    def _write_section(ws, title: str, headers: list, rows: list, cur_row: int) -> int:
        ws.cell(row=cur_row, column=1, value=title).font = header_font
        cur_row += 1
        _write_headers(ws, cur_row, headers)
        cur_row += 1
        _write_rows(ws, cur_row, rows)
        return cur_row + len(rows) + 2

    # ---- 知识库概览 ----
    if "knowledge" in requested:
        ws = wb.create_sheet("知识库概览")
        kb_count = (await db.execute(
            _tenant_or_empty(select(func.count()).select_from(KnowledgeBase), KnowledgeBase.tenant_id, current_user)
        )).scalar()
        item_count = (await db.execute(
            _tenant_or_empty(
                select(func.count()).select_from(KnowledgeItem).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id),
                KnowledgeBase.tenant_id, current_user
            )
        )).scalar()
        type_dist = await db.execute(
            _tenant_or_empty(
                select(KnowledgeItem.file_type, func.count()).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeItem.file_type.isnot(None)).group_by(KnowledgeItem.file_type),
                KnowledgeBase.tenant_id, current_user
            )
        )
        type_rows = [[r[0] or "manual", r[1]] for r in type_dist.all()]
        status_dist = await db.execute(
            _tenant_or_empty(
                select(KnowledgeItem.status, func.count()).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).group_by(KnowledgeItem.status),
                KnowledgeBase.tenant_id, current_user
            )
        )
        status_rows = [[r[0], r[1]] for r in status_dist.all()]
        daily_new_query = (
            select(func.date(KnowledgeItem.created_at).label("date"), func.count().label("count"))
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(KnowledgeItem.created_at >= since)
        )
        if until is not None:
            daily_new_query = daily_new_query.where(KnowledgeItem.created_at < until)
        daily_new_query = daily_new_query.group_by(func.date(KnowledgeItem.created_at)).order_by("date")
        daily_new = await db.execute(_tenant_or_empty(daily_new_query, KnowledgeBase.tenant_id, current_user))
        daily_rows = [[str(r.date), r.count] for r in daily_new.all()]

        r = 1
        _write_headers(ws, r, ["指标", "值"]); r += 1
        _write_rows(ws, r, [["知识库总数", kb_count], ["知识条目总数", item_count]])
        r += 3
        r = _write_section(ws, "文档类型分布", ["类型", "数量"], type_rows, r)
        r = _write_section(ws, "知识状态分布", ["状态", "数量"], status_rows, r)
        _write_section(ws, "每日新增知识", ["日期", "新增数量"], daily_rows, r)
        ws.column_dimensions["A"].width = 25
        ws.column_dimensions["B"].width = 15

    # ---- 对话分析 ----
    if "chat" in requested:
        ws = wb.create_sheet("对话分析")
        daily_chat_query = (
            select(func.date(ChatMessage.created_at).label("date"), func.count().label("count"))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since)
        )
        if until is not None:
            daily_chat_query = daily_chat_query.where(ChatMessage.created_at < until)
        daily_chat_query = daily_chat_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
        daily_chat = await db.execute(_tenant_or_empty(daily_chat_query, ChatSession.tenant_id, current_user))
        chat_rows = [[str(r.date), r.count] for r in daily_chat.all()]
        total_msgs = sum(r[1] for r in chat_rows)
        r = 1
        _write_headers(ws, r, ["指标", "值"]); r += 1
        _write_rows(ws, r, [["时间范围内消息总数", total_msgs], ["日均消息数", total_msgs // max(1, days)]])
        r += 3
        _write_section(ws, "每日对话量", ["日期", "消息数"], chat_rows, r)
        ws.column_dimensions["A"].width = 25
        ws.column_dimensions["B"].width = 15

    # ---- 质量分析 ----
    if "quality" in requested:
        ws = wb.create_sheet("质量分析")
        rating_query = (
            select(ChatFeedback.rating, func.count())
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.rating.isnot(None), ChatMessage.created_at >= since)
        )
        if until is not None:
            rating_query = rating_query.where(ChatMessage.created_at < until)
        rating_query = rating_query.group_by(ChatFeedback.rating)
        rating_dist = await db.execute(_tenant_or_empty(rating_query, ChatSession.tenant_id, current_user))
        rating_rows = [[r[0], r[1]] for r in rating_dist.all()]
        daily_hit_query = (
            select(func.date(ChatMessage.created_at).label("date"), func.count().label("total"),
                   func.sum(cast(func.json_array_length(ChatMessage.sources) > 0, Integer)).label("hit"))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since)
        )
        if until is not None:
            daily_hit_query = daily_hit_query.where(ChatMessage.created_at < until)
        daily_hit_query = daily_hit_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
        daily_hit = await db.execute(_tenant_or_empty(daily_hit_query, ChatSession.tenant_id, current_user))
        trend_rows = [[str(r.date), r.total, int(r.hit or 0), round(int(r.hit or 0) / r.total * 100, 1) if r.total > 0 else 0] for r in daily_hit.all()]
        r = _write_section(ws, "反馈评分分布", ["评分", "数量"], rating_rows, 1)
        _write_section(ws, "每日检索命中率趋势", ["日期", "总数", "命中数", "命中率(%)"], trend_rows, r)
        ws.column_dimensions["A"].width = 25
        ws.column_dimensions["B"].width = 15
        ws.column_dimensions["C"].width = 15
        ws.column_dimensions["D"].width = 15

    # ---- 用户分析 ----
    if "users" in requested:
        ws = wb.create_sheet("用户分析")
        total_users = (await db.execute(_tenant_or_empty(select(func.count()).select_from(User), User.tenant_id, current_user))).scalar()
        active_query = (
            select(func.count(func.distinct(ChatSession.user_id)))
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since)
        )
        if until is not None:
            active_query = active_query.where(ChatMessage.created_at < until)
        active_users = (await db.execute(_tenant_or_empty(active_query, ChatSession.tenant_id, current_user))).scalar()
        role_dist = await db.execute(_tenant_or_empty(select(User.role, func.count()).group_by(User.role), User.tenant_id, current_user))
        role_rows = [[r[0], r[1]] for r in role_dist.all()]
        r = 1
        _write_headers(ws, r, ["指标", "值"]); r += 1
        _write_rows(ws, r, [["用户总数", total_users], ["活跃用户数", active_users]])
        r += 3
        _write_section(ws, "角色分布", ["角色", "数量"], role_rows, r)
        ws.column_dimensions["A"].width = 25
        ws.column_dimensions["B"].width = 15

    # ---- 系统监控 ----
    if "system" in requested:
        ws = wb.create_sheet("系统监控")
        _write_headers(ws, 1, ["指标", "值"])
        _write_rows(ws, 2, [
            ["导出时间", datetime.now().strftime("%Y-%m-%d %H:%M:%S")],
            ["时间范围", f"{since.strftime('%Y-%m-%d') if since else 'N/A'} ~ {until.strftime('%Y-%m-%d') if until else '至今'}"],
            ["说明", "系统监控指标（CPU/内存/磁盘/网络）请通过 Grafana 导出或运维管控页面查看"],
        ])
        ws.column_dimensions["A"].width = 30
        ws.column_dimensions["B"].width = 30

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"analytics_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ==================== 时段对比 ====================

@router.get("/compare", response_model=ApiResponse)
async def get_compare(
    start_a: str = Query(..., description="时段 A 起始日期 YYYY-MM-DD"),
    end_a: str = Query(..., description="时段 A 结束日期 YYYY-MM-DD"),
    start_b: str = Query(..., description="时段 B 起始日期 YYYY-MM-DD"),
    end_b: str = Query(..., description="时段 B 结束日期 YYYY-MM-DD"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """时段对比分析：对比两个时间段的核心指标

    返回两个时段的关键指标对比，包括：
    - 知识条目：新增数、总数
    - 对话：会话数、消息数、平均响应时间
    - 质量：命中率、满意度、准确率
    - 用户：活跃用户数、新增用户数
    """
    def _parse(s: str) -> datetime:
        return datetime.strptime(s, "%Y-%m-%d")

    def _range(s: str, e: str) -> tuple:
        return _parse(s), _parse(e) + timedelta(days=1)

    since_a, until_a = _range(start_a, end_a)
    since_b, until_b = _range(start_b, end_b)

    tenant_filter = _user_tenant_filter(current_user)

    async def _stats_for_range(since: datetime, until: datetime) -> dict:
        """计算指定时间范围内的核心指标"""
        # 知识条目统计
        kb_query = _tenant_or_empty(
            select(func.count()).select_from(KnowledgeItem)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id),
            KnowledgeBase.tenant_id, current_user,
        )
        kb_total = (await db.execute(kb_query)).scalar() or 0

        kb_new_q = _tenant_or_empty(
            select(func.count()).select_from(KnowledgeItem)
            .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
            .where(KnowledgeItem.created_at >= since, KnowledgeItem.created_at < until),
            KnowledgeBase.tenant_id, current_user,
        )
        kb_new = (await db.execute(kb_new_q)).scalar() or 0

        # 对话统计：会话数
        session_q = _tenant_or_empty(
            select(func.count(ChatSession.id)).where(
                ChatSession.created_at >= since, ChatSession.created_at < until,
            ),
            ChatSession.tenant_id, current_user,
        )
        chat_sessions = (await db.execute(session_q)).scalar() or 0

        # 消息数
        msg_q = _tenant_or_empty(
            select(func.count(ChatMessage.id))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since, ChatMessage.created_at < until),
            ChatSession.tenant_id, current_user,
        )
        chat_messages = (await db.execute(msg_q)).scalar() or 0

        # 平均响应时间（仅 assistant 消息）
        avg_resp_q = _tenant_or_empty(
            select(func.avg(ChatMessage.latency_ms))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.latency_ms.isnot(None),
                ChatMessage.created_at >= since,
                ChatMessage.created_at < until,
            ),
            ChatSession.tenant_id, current_user,
        )
        avg_resp = (await db.execute(avg_resp_q)).scalar()
        chat_avg_resp = round(float(avg_resp), 2) if avg_resp else 0

        # 质量统计：检索命中率 = 有 sources 的 assistant 消息 / 全部 assistant 消息
        asst_q = _tenant_or_empty(
            select(func.count(ChatMessage.id))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.created_at >= since,
                ChatMessage.created_at < until,
            ),
            ChatSession.tenant_id, current_user,
        )
        asst_total = (await db.execute(asst_q)).scalar() or 0

        hit_q = _tenant_or_empty(
            select(func.count(ChatMessage.id))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.created_at >= since,
                ChatMessage.created_at < until,
                func.json_array_length(ChatMessage.sources) > 0,
            ),
            ChatSession.tenant_id, current_user,
        )
        hit_messages = (await db.execute(hit_q)).scalar() or 0
        hit_rate = round(hit_messages / asst_total, 4) if asst_total > 0 else 0

        # 满意度：评分>=4 或点赞的反馈 / 总反馈
        fb_q = _tenant_or_empty(
            select(func.count(ChatFeedback.id))
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since, ChatMessage.created_at < until),
            ChatSession.tenant_id, current_user,
        )
        total_feedback = (await db.execute(fb_q)).scalar() or 0

        sat_q = _tenant_or_empty(
            select(func.count(ChatFeedback.id))
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.created_at >= since,
                ChatMessage.created_at < until,
                or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True),
            ),
            ChatSession.tenant_id, current_user,
        )
        satisfied = (await db.execute(sat_q)).scalar() or 0
        satisfaction = round(satisfied / total_feedback, 4) if total_feedback > 0 else 0

        # 准确率：有帮助的反馈 / 总反馈
        acc_q = _tenant_or_empty(
            select(func.count(ChatFeedback.id))
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.created_at >= since,
                ChatMessage.created_at < until,
                ChatFeedback.is_helpful == True,
            ),
            ChatSession.tenant_id, current_user,
        )
        helpful = (await db.execute(acc_q)).scalar() or 0
        accuracy = round(helpful / total_feedback, 4) if total_feedback > 0 else 0

        # 用户统计
        user_q = _tenant_or_empty(
            select(func.count(distinct(ChatSession.user_id))).where(
                ChatSession.created_at >= since, ChatSession.created_at < until,
            ),
            ChatSession.tenant_id, current_user,
        )
        active_users = (await db.execute(user_q)).scalar() or 0

        new_users_q = _tenant_or_empty(
            select(func.count()).select_from(User).where(
                User.created_at >= since, User.created_at < until,
            ),
            User.tenant_id, current_user,
        )
        new_users = (await db.execute(new_users_q)).scalar() or 0

        return {
            "kb_total": kb_total,
            "kb_new": kb_new,
            "chat_sessions": chat_sessions,
            "chat_messages": chat_messages,
            "chat_avg_resp_ms": chat_avg_resp,
            "hit_rate": hit_rate,
            "satisfaction_rate": satisfaction,
            "accuracy_rate": accuracy,
            "active_users": active_users,
            "new_users": new_users,
        }

    result_a = await _stats_for_range(since_a, until_a)
    result_b = await _stats_for_range(since_b, until_b)

    # 计算变化百分比
    def _delta(a_val, b_val) -> float:
        if b_val == 0:
            return 100.0 if a_val > 0 else 0.0
        return round((a_val - b_val) / b_val * 100, 2)

    return ApiResponse(data={
        "period_a": {
            "start": start_a,
            "end": end_a,
            "stats": result_a,
        },
        "period_b": {
            "start": start_b,
            "end": end_b,
            "stats": result_b,
        },
        "delta": {
            "kb_new": _delta(result_a["kb_new"], result_b["kb_new"]),
            "chat_sessions": _delta(result_a["chat_sessions"], result_b["chat_sessions"]),
            "chat_messages": _delta(result_a["chat_messages"], result_b["chat_messages"]),
            "chat_avg_resp_ms": -_delta(result_a["chat_avg_resp_ms"], result_b["chat_avg_resp_ms"]),
            "hit_rate": _delta(result_a["hit_rate"], result_b["hit_rate"]),
            "satisfaction_rate": _delta(result_a["satisfaction_rate"], result_b["satisfaction_rate"]),
            "accuracy_rate": _delta(result_a["accuracy_rate"], result_b["accuracy_rate"]),
            "active_users": _delta(result_a["active_users"], result_b["active_users"]),
            "new_users": _delta(result_a["new_users"], result_b["new_users"]),
        },
    })