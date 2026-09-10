"""
数据看板与埋点 API
"""
import hashlib
import io
import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy import Integer, cast, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user
from app.metrics import approval_pending_count
from app.models.analytics import QARecord, TrackingEvent
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.chat import ChatFeedback, ChatMessage, ChatSession
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
from app.models.user import User
from app.schemas import ApiResponse, to_utc_iso

router = APIRouter()

# 看板缓存 TTL（秒）
ANALYTICS_CACHE_TTL = 300


async def _get_redis():
    """获取 Redis 连接"""
    import redis.asyncio as aioredis
    return aioredis.from_url(settings.REDIS_URL, decode_responses=False)


async def _cache_get_or_set(cache_key: str, ttl: int = ANALYTICS_CACHE_TTL, skip_read: bool = False):
    """返回 (cache, set_fn) 元组。

    用法:
        cache, set_fn = await _cache_get_or_set("my_key")
        if cache is not None:
            return cache
        result = await expensive_query()
        await set_fn(result)
        return result

    skip_read=True 时跳过缓存读取（强制重算并回写缓存），用于手动刷新强制拿最新数据。
    """
    r = await _get_redis()
    if not skip_read:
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


def _parse_date(s: str | None) -> datetime | None:
    """解析 YYYY-MM-DD 字符串为 naive datetime（数据库列无时区，避免 can't subtract offset-naive and offset-aware 错误）"""
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%d")
    except Exception:
        return None


def _compute_range(
    days: int,
    start_date: str | None = None,
    end_date: str | None = None,
) -> tuple[datetime | None, datetime | None]:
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
    start_date: str | None = Query(None, description="YYYY-MM-DD，与 end_date 同时提供时覆盖 days"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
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
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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

    # --- 高保真 KPI 口径对齐补充指标 ---
    # 平均轮次 avg_rounds = 时间范围内消息总数 / 出现消息的会话数
    range_session_query = (
        select(func.count(func.distinct(ChatSession.id)))
        .select_from(ChatMessage)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since)
    )
    if until is not None:
        range_session_query = range_session_query.where(ChatMessage.created_at < until)
    range_session_count = (await db.execute(
        _tenant_or_empty(range_session_query, ChatSession.tenant_id, current_user)
    )).scalar() or 0
    avg_rounds = round(range_messages / range_session_count, 2) if range_session_count > 0 else 0

    # 满意度分制（0-5）：有评分的反馈平均分
    rating_ov_query = (
        select(func.avg(ChatFeedback.rating)).join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.rating.isnot(None), ChatMessage.created_at >= since)
    )
    if until is not None:
        rating_ov_query = rating_ov_query.where(ChatMessage.created_at < until)
    _rating_avg = (await db.execute(
        _tenant_or_empty(rating_ov_query, ChatSession.tenant_id, current_user)
    )).scalar()
    satisfaction_score = round(float(_rating_avg), 2) if _rating_avg else 0

    # DAU / WAU / MAU：截至 until（或 since）的 1/7/30 天活跃去重用户数
    async def _active_in_days(n: int) -> int:
        end = until if until is not None else since
        start = end - timedelta(days=n - 1)
        q = (
            select(func.count(func.distinct(ChatSession.user_id)))
            .select_from(ChatSession)
            .where(ChatSession.created_at >= start, ChatSession.user_id.isnot(None))
        )
        if until is not None:
            q = q.where(ChatSession.created_at < until)
        return (await db.execute(
            _tenant_or_empty(q, ChatSession.tenant_id, current_user)
        )).scalar() or 0

    dau = await _active_in_days(1)
    wau = await _active_in_days(7)
    mau = await _active_in_days(30)

    # 数据作用域提示：供前端区分「无权限/无租户」与「本周期无数据」
    # - global   ：super_admin 全局视角
    # - tenant   ：普通用户，仅可见本租户数据
    # - no_tenant：非超管且无租户 → 所有查询返回空集
    _scope = "global"
    if current_user.get("role") != "super_admin":
        _scope = "tenant" if _user_tenant_filter(current_user) is not None else "no_tenant"

    result = {
        "_scope": _scope,
        "knowledge": {
            "total_bases": kb_count,
            "total_items": item_count,
            "pending_review": pending_count,
        },
        "chat": {
            "total_sessions": session_count,
            "today_messages": range_messages,  # 模块 B：实际为时间范围内消息数，保留字段名兼容前端
            "avg_rounds": avg_rounds,          # 平均轮次（消息/会话）
            "avg_rating": satisfaction_score,  # 满意度分制（0-5）
            "range_start": to_utc_iso(since),
            "range_end": to_utc_iso(until),
        },
        "users": {
            "total_users": user_count,
            "dau": dau,
            "wau": wau,
            "mau": mau,
        },
        "quality": {
            "recall_rate": recall_rate,
            "hit_rate": hit_rate,
            "satisfaction_rate": satisfaction_rate,
            "accuracy_rate": accuracy_rate,
            "avg_latency_ms": avg_latency,
            "avg_ttft_ms": avg_ttft,
            "adoption_rate": accuracy_rate,      # 采纳率=有帮助反馈占比（同准确率）
            "coverage_rate": hit_rate,           # 溯源覆盖率=有来源 assistant 消息占比（同命中率）
            "feedback_coverage": round(total_feedback / assistant_total, 4) if assistant_total > 0 else 0,  # 反馈覆盖率=有反馈的 assistant 消息占比（评估样本充足度）
            "hallucination_rate": round(1 - hit_rate, 4),  # 幻觉率=无引用来源的 assistant 消息占比（近似评估）
            "satisfaction_score": satisfaction_score,  # 满意度分制（0-5）
            # 质量雷达五维（0-100，可解释映射，均基于真实统计）
            "quality_radar": [
                {"dim": "准确性", "value": round(accuracy_rate * 100, 1)},
                {"dim": "完整性", "value": round(hit_rate * 100, 1)},
                {"dim": "相关性", "value": round(hit_rate * 100, 1)},
                {"dim": "时效性", "value": round(max(0.0, min(100.0, 100 - avg_latency / 40)), 1) if avg_latency else 0},
                {"dim": "可读性", "value": round(satisfaction_rate * 100, 1)},
            ],
        },
    }
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/knowledge", response_model=ApiResponse)
async def get_knowledge_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识库分析

    模块 B：新增 start_date/end_date，覆盖 days；daily_new 随时间范围刷新，
    type_distribution / status_distribution 为累计全量分布，不随时间刷新。
    """
    # 缓存检查
    cache_key = _make_cache_key("knowledge", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对话分析

    模块 B：新增 start_date/end_date 覆盖 days；avg_latency / 满意度 / helpful_count 全部加上时间过滤，
    修复原先伪联动（仅 daily_messages 受 days 限制，其他子查询为全量统计）。
    """
    # 缓存检查
    cache_key = _make_cache_key("chat", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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

    # 每日智能对话量（AI 回答消息，role=assistant）—— 对话趋势双线（总对话 vs 智能对话）
    daily_ai_query = (
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("count")
        ).join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.role == "assistant", ChatMessage.created_at >= since)
    )
    if until is not None:
        daily_ai_query = daily_ai_query.where(ChatMessage.created_at < until)
    daily_ai_query = daily_ai_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
    daily_ai = await db.execute(
        _tenant_or_empty(daily_ai_query, ChatSession.tenant_id, current_user)
    )
    ai_counts = {str(r.date): r.count for r in daily_ai.all()}
    daily_ai_messages = [
        {"date": d["date"], "count": ai_counts.get(d["date"], 0)}
        for d in daily_messages
    ]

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
        "daily_ai_messages": daily_ai_messages,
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量分析

    模块 B：新增 days / start_date / end_date，所有子查询加时间过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("quality", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户分析

    模块 B：新增 start_date/end_date 覆盖 days；active_users 随时间范围刷新。
    total_users / role_distribution 为累计全量统计，不随时间刷新。
    """
    # 缓存检查
    cache_key = _make_cache_key("users", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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

    # 每日 DAU / MAU 活跃趋势（活跃趋势双折线；最多计算最近 30 天，避免逐日扫描大范围）
    active_trend = []
    try:
        # DAU：按日去重用户数（一次 group by）
        dau_rows = (await db.execute(
            _tenant_or_empty(
                select(
                    func.date(ChatSession.created_at).label("date"),
                    func.count(func.distinct(ChatSession.user_id)).label("dau"),
                )
                .where(ChatSession.created_at >= since, ChatSession.user_id.isnot(None))
                .group_by(func.date(ChatSession.created_at)).order_by("date"),
                ChatSession.tenant_id, current_user
            )
        )).all()
        dau_by_date = {str(r[0]): r[1] for r in dau_rows}
        # MAU：最近 30 天窗口逐日去重用户数（滑动窗口）
        trend_end = until if until is not None else datetime.utcnow()
        for i in range(min(days, 31) - 1, -1, -1):
            d = trend_end - timedelta(days=i)
            d_start = d.replace(hour=0, minute=0, second=0, microsecond=0)
            d_end = d_start + timedelta(days=1)
            mau_start = d_start - timedelta(days=29)
            q = (
                select(func.count(func.distinct(ChatSession.user_id)))
                .select_from(ChatSession)
                .where(
                    ChatSession.created_at >= mau_start,
                    ChatSession.created_at < d_end,
                    ChatSession.user_id.isnot(None),
                )
            )
            mau = (await db.execute(_tenant_or_empty(q, ChatSession.tenant_id, current_user))).scalar() or 0
            active_trend.append({
                "date": d_start.strftime("%Y-%m-%d"),
                "dau": dau_by_date.get(d_start.strftime("%Y-%m-%d"), 0),
                "mau": mau,
            })
        active_trend = list(reversed(active_trend))
    except Exception:
        active_trend = []

    result = {
        "total_users": total_users,
        "active_users": active_users,
        "role_distribution": role_distribution,
        "dept_activity": dept_activity,
        "retention_trend": retention_trend,
        "active_trend": active_trend,
    }
    await set_cache(result)
    return ApiResponse(data=result)


# ==================== 扩展指标（真实 DB 数据） ====================

@router.get("/knowledge/hot", response_model=ApiResponse)
async def get_hot_knowledge(
    limit: int = Query(10, ge=1, le=50),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识热度 TOP10：按 document_chunks 被 chat_messages.sources 引用次数排序"""
    # 缓存检查
    cache_key = _make_cache_key("hot_knowledge", limit=limit, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600, skip_read=refresh)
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
                chunk_counter[str(cid)] = chunk_counter.get(str(cid), 0) + 1

    if not chunk_counter:
        return ApiResponse(data={"items": [], "total": 0})

    # 将 chunk 引用聚合到知识条目（knowledge item）：同一文档的多个 chunk 归并为一个条目，
    # 避免"热门知识排行"出现同一文档多 chunk 各自计次导致重复上榜
    kid_map: dict = {}   # chunk_id -> knowledge_id
    title_by_kid: dict = {}
    try:
        uuid_ids = {uuid.UUID(cid) for cid in chunk_counter}
    except Exception:
        uuid_ids = set()
    if uuid_ids:
        rows = await db.execute(
            select(DocumentChunk.id, DocumentChunk.knowledge_id, KnowledgeItem.title)
            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
            .where(DocumentChunk.id.in_(uuid_ids))
        )
        for cid, kid, title in rows.all():
            kid_map[str(cid)] = str(kid)
            title_by_kid[str(kid)] = title

    item_counter: dict = {}
    for cid, cnt in chunk_counter.items():
        kid = kid_map.get(cid)
        if kid:
            item_counter[kid] = item_counter.get(kid, 0) + cnt

    # 极端兜底：若 chunk 均为非 UUID 无法归并，则退回按 chunk 统计（标题去重展示）
    if not item_counter:
        item_counter = chunk_counter
        title_by_kid = {}

    top_items = sorted(item_counter.items(), key=lambda x: x[1], reverse=True)[:limit]
    items = [
        {"knowledge_id": kid, "title": title_by_kid.get(kid, "未知文档"), "ref_count": cnt}
        for kid, cnt in top_items
    ]
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/quality/trend", response_model=ApiResponse)
async def get_quality_trend(
    days: int = Query(30, ge=1, le=365),
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量趋势：按日返回检索命中率 + 满意度

    模块 B：新增 start_date/end_date 覆盖 days。
    """
    # 缓存检查
    cache_key = _make_cache_key("quality_trend", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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

    # 按日采纳率（每日 helpful 反馈数 / 反馈总数）—— 质量三线趋势（准确率/采纳率/幻觉率）用
    daily_adopt_query = (
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("feedback"),
            func.sum(cast(ChatFeedback.is_helpful == True, Integer)).label("helpful"),
        )
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatMessage.created_at >= since, ChatFeedback.is_helpful.isnot(None))
    )
    if until is not None:
        daily_adopt_query = daily_adopt_query.where(ChatMessage.created_at < until)
    daily_adopt_query = daily_adopt_query.group_by(func.date(ChatMessage.created_at)).order_by("date")
    daily_adopt = await db.execute(
        _tenant_or_empty(daily_adopt_query, ChatSession.tenant_id, current_user)
    )
    adopt_map = {str(r.date): {"feedback": r.feedback, "helpful": int(r.helpful or 0)} for r in daily_adopt.all()}

    all_dates = sorted(set(list(hit_map.keys()) + list(sat_map.keys()) + list(adopt_map.keys())))
    items = []
    for d in all_dates:
        h = hit_map.get(d, {"total": 0, "hit": 0})
        s = sat_map.get(d, {"feedback": 0, "satisfied": 0})
        a = adopt_map.get(d, {"feedback": 0, "helpful": 0})
        hit_rate_d = round(h["hit"] / h["total"], 4) if h["total"] > 0 else 0
        items.append({
            "date": d,
            "hit_rate": hit_rate_d,
            "satisfaction_rate": round(s["satisfied"] / s["feedback"], 4) if s["feedback"] > 0 else 0,
            "adoption_rate": round(a["helpful"] / a["feedback"], 4) if a["feedback"] > 0 else 0,
            "hallucination_rate": round(1 - hit_rate_d, 4),
        })
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/chat/missed", response_model=ApiResponse)
async def get_missed_questions(
    limit: int = Query(20, ge=1, le=100),
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """未命中问题 TOP20：assistant 消息 sources 为空时对应的 user 问题，按问题文本聚合统计出现次数

    返回 TOP N 个未命中问题（按出现次数倒序），每条包含：question / count / last_seen_at
    支持 start_date/end_date 按时间段过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("missed_questions", limit=limit, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600, skip_read=refresh)
    if cached:
        return ApiResponse(data=cached)

    since = until = None
    if start_date or end_date:
        since, until = _compute_range(days=30, start_date=start_date, end_date=end_date)
    missed_where = [ChatMessage.role == "user"]
    if since is not None:
        missed_where.append(ChatMessage.created_at >= since)
    if until is not None:
        missed_where.append(ChatMessage.created_at <= until)

    # 取最近 N 条 user 消息（intent/attachments 用于判定来源渠道）
    user_rows = (await db.execute(
        _tenant_or_empty(
            select(ChatMessage.id, ChatMessage.content, ChatMessage.session_id, ChatMessage.intent, ChatMessage.attachments, ChatMessage.created_at)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(*missed_where)
            .order_by(ChatMessage.created_at.desc())
            .limit(1000),
            ChatSession.tenant_id, current_user
        )
    )).all()

    # 批量取这些会话的全部 assistant 消息，用于判断每个问题是否命中（有来源）
    session_ids = {r[2] for r in user_rows}
    asst_map: dict = {}
    if session_ids:
        asst_rows = (await db.execute(
            _tenant_or_empty(
                select(ChatMessage.session_id, ChatMessage.created_at, func.json_array_length(ChatMessage.sources))
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.role == "assistant", ChatMessage.session_id.in_(session_ids))
                .order_by(ChatMessage.created_at),
                ChatSession.tenant_id, current_user
            )
        )).all()
        for sid, created_at, src_len in asst_rows:
            asst_map.setdefault(str(sid), []).append((created_at, src_len or 0))

    def _channel_of(intent, atts):
        if atts:
            return "文件问答"
        if intent in ("skill", "skill_not_found", "skill_permission_denied"):
            return "技能调用"
        if intent == "agent":
            return "Agent 执行"
        if not intent:
            return "智能助手"
        return "其他"

    # 应用层聚合：按问题文本分组统计出现次数 / 命中数 / 最近出现时间 / 来源渠道
    question_stats: dict = {}
    for msg_id, content, session_id, intent, atts, created_at in user_rows:
        question = content or "(空问题)"
        # 找该会话中晚于当前 user 消息的第一条 assistant 消息
        hit = 0
        for a_created, a_src_len in asst_map.get(str(session_id), []):
            if a_created > created_at:
                hit = 1 if a_src_len > 0 else 0
                break
        if question not in question_stats:
            question_stats[question] = {
                "question": question,
                "count": 0,
                "hit_count": 0,
                "last_seen_at": to_utc_iso(created_at),
                "source": _channel_of(intent, atts),
            }
        question_stats[question]["count"] += 1
        question_stats[question]["hit_count"] += hit
        if created_at:
            existing = question_stats[question].get("last_seen_at")
            if existing is None or to_utc_iso(created_at) > existing:
                question_stats[question]["last_seen_at"] = to_utc_iso(created_at)

    # 按出现次数倒序取 TOP N，计算命中率
    items = sorted(question_stats.values(), key=lambda x: x["count"], reverse=True)[:limit]
    for it in items:
        it["hit_rate"] = round(it["hit_count"] / it["count"], 4) if it["count"] > 0 else 0
    result = {"items": items, "total": len(items)}
    await set_cache(result)
    return ApiResponse(data=result)


@router.get("/quality/low_dist", response_model=ApiResponse)
async def get_low_quality_distribution(
    days: int = Query(30, ge=1, le=365),
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低质量分布：按 rating 1-5 分桶

    模块 B：新增 days / start_date / end_date，所有反馈按时间范围过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("low_quality", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """首 token 耗时 TOP20 排行：返回 ttft_ms 最大的 N 条 assistant 消息及其对应 user 问题

    用于质量分析定位"首 token 响应最慢"的问题，便于优化检索/生成链路。
    支持 start_date/end_date 按时间段过滤。
    """
    # 缓存检查
    cache_key = _make_cache_key("ttft_top", limit=limit, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600, skip_read=refresh)
    if cached:
        return ApiResponse(data=cached)

    since = until = None
    if start_date or end_date:
        since, until = _compute_range(days=30, start_date=start_date, end_date=end_date)
    ttft_where = [ChatMessage.role == "assistant", ChatMessage.ttft_ms.isnot(None)]
    if since is not None:
        ttft_where.append(ChatMessage.created_at >= since)
    if until is not None:
        ttft_where.append(ChatMessage.created_at <= until)

    # 取 ttft_ms 最大的 N 条 assistant 消息
    result = await db.execute(
        _tenant_or_empty(
            select(ChatMessage.id, ChatMessage.session_id, ChatMessage.content, ChatMessage.ttft_ms, ChatMessage.latency_ms, ChatMessage.rag_ms, ChatMessage.created_at)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(*ttft_where)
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """点踩/反馈意见列表：返回 is_helpful=false 或带 comment/correction 的反馈明细

    用于数据看板展示用户对回答的不满意见与文字反馈，便于持续优化 RAG 召回质量。
    支持 start_date/end_date 按反馈时间过滤。
    返回字段：feedback_id / message_id / is_helpful / rating / comment / correction / question / answer / user_name / created_at
    """
    # 缓存检查
    cache_key = _make_cache_key("negative_feedback", limit=limit, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, ttl=600, skip_read=refresh)
    if cached:
        return ApiResponse(data=cached)

    since = until = None
    if start_date or end_date:
        since, until = _compute_range(days=30, start_date=start_date, end_date=end_date)
    neg_where = [
        or_(
            ChatFeedback.is_helpful == False,
            ChatFeedback.comment.isnot(None),
            ChatFeedback.correction.isnot(None),
        )
    ]
    if since is not None:
        neg_where.append(ChatFeedback.created_at >= since)
    if until is not None:
        neg_where.append(ChatFeedback.created_at <= until)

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
            .where(*neg_where)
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按日新增用户趋势

    模块 B：新增 start_date/end_date 覆盖 days。
    """
    # 缓存检查
    cache_key = _make_cache_key("new_user_trend", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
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


# ==================== 补充图表数据集（高保真设计稿缺图补齐） ====================

_DURATION_BUCKETS = [
    ("<1分钟", 0, 60),
    ("1-5分钟", 60, 300),
    ("5-15分钟", 300, 900),
    ("15-30分钟", 900, 1800),
    ("30-60分钟", 1800, 3600),
    (">1小时", 3600, None),
]


@router.get("/extra", response_model=ApiResponse)
async def get_extra_analytics(
    days: int = Query(30, ge=1, le=365),
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    refresh: bool = Query(False, description="为 true 时跳过 Redis 缓存强制重算，用于手动刷新"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """高保真设计稿缺失图表的补充数据集（一次下发，前端各 Tab 复用）

    - search_keywords: 热门检索关键词/意图 TOP10（user 消息 intent 聚合）
    - conversation_source: 对话来源分布（带附件=文件问答 / 纯文本问答）
    - conversation_duration: 对话时长分布（会话 created_at→updated_at 时长分桶）
    - activity_heatmap: 使用时段热力图（周一~周日 × 0~23 点，消息量）
    - active_users: 活跃用户排名（会话数 + 消息数，TOP10）
    - kb_quality_rank: 知识库质量排名（assistant 消息引用片段归属的知识库，按命中量/平均耗时）
    """
    cache_key = _make_cache_key("extra", days=days, start_date=start_date, end_date=end_date, tenant_id=str(current_user.get("tenant_id", "")))
    cached, set_cache = await _cache_get_or_set(cache_key, skip_read=refresh)
    if cached:
        return ApiResponse(data=cached)

    since, until = _compute_range(days, start_date, end_date)
    range_where = [ChatMessage.created_at >= since]
    sess_where = [ChatSession.created_at >= since]
    if until is not None:
        range_where.append(ChatMessage.created_at < until)
        sess_where.append(ChatSession.created_at < until)

    # 1) 热门检索关键词/意图 TOP10（user 消息按 intent 聚合）
    kw_rows = []
    try:
        kw_query = (
            select(ChatMessage.intent, func.count())
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "user", ChatMessage.intent.isnot(None), *range_where)
            .group_by(ChatMessage.intent)
            .order_by(func.count().desc())
            .limit(10)
        )
        kw_rows = (await db.execute(_tenant_or_empty(kw_query, ChatSession.tenant_id, current_user))).all()
    except Exception:
        kw_rows = []
    search_keywords = [{"keyword": r[0], "count": r[1]} for r in kw_rows]

    # 2) 对话来源分布：按渠道维度统计（智能助手/技能调用/Agent 执行/文件问答/其他）
    #    依据 user 消息的 intent（skill/agent 等，见 chat.py）与 attachments（文件问答）归类
    #    普通问答默认 intent=knowledge_qa（亦可能有 other/chitchat），归入"智能助手"
    channel_buckets = {"智能助手": 0, "技能调用": 0, "Agent 执行": 0, "文件问答": 0, "其他": 0}
    _GENERAL_INTENTS = ("knowledge_qa", "other", "chitchat")
    try:
        ch_query = (
            select(ChatMessage.intent, ChatMessage.attachments)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "user", *range_where)
            # 直接取 (intent, attachments) 在内存聚合，避免对 json 列做 GROUP BY：
            # PG 的 json 类型无等值/分组运算符，而 SQLite 又不支持 JSONB cast，故不走 SQL 分组
        )
        ch_rows = (await db.execute(_tenant_or_empty(ch_query, ChatSession.tenant_id, current_user))).all()
        for intent, atts in ch_rows:
            atts = atts if isinstance(atts, list) else (json.loads(atts) if atts else [])
            if atts:
                channel_buckets["文件问答"] += 1
            elif intent in ("skill", "skill_not_found", "skill_permission_denied"):
                channel_buckets["技能调用"] += 1
            elif intent == "agent":
                channel_buckets["Agent 执行"] += 1
            elif (not intent) or intent in _GENERAL_INTENTS:
                channel_buckets["智能助手"] += 1
            else:
                channel_buckets["其他"] += 1
    except Exception:
        channel_buckets = {}
    conversation_source = [
        {"name": k, "value": v}
        for k, v in channel_buckets.items() if v > 0
    ]

    # 3) 对话时长分布（会话 created→updated 时长分桶）
    duration_buckets = {label: 0 for label, _, _ in _DURATION_BUCKETS}
    try:
        dur_query = (
            select(ChatSession.created_at, ChatSession.updated_at)
            .where(*sess_where)
        )
        dur_rows = (await db.execute(_tenant_or_empty(dur_query, ChatSession.tenant_id, current_user))).all()
        for cr, up in dur_rows:
            secs = int((up - cr).total_seconds()) if up and cr and up > cr else 0
            for label, lo, hi in _DURATION_BUCKETS:
                if hi is None:
                    if secs >= lo:
                        duration_buckets[label] += 1
                    break
                if lo <= secs < hi:
                    duration_buckets[label] += 1
                    break
    except Exception:
        duration_buckets = {}
    conversation_duration = [{"name": k, "count": v} for k, v in duration_buckets.items() if v > 0]

    # 4) 使用时段热力图（day-of-week × hour，Mon=0 ~ Sun=6）
    heat_rows = []
    try:
        hm_query = (
            select(
                func.extract("dow", ChatMessage.created_at).label("dow"),
                func.extract("hour", ChatMessage.created_at).label("hour"),
                func.count(),
            )
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(*range_where)
            .group_by("dow", "hour")
        )
        hm_rows = (await db.execute(_tenant_or_empty(hm_query, ChatSession.tenant_id, current_user))).all()
        heat_rows = [
            {"weekday": (int(r[0]) + 6) % 7, "hour": int(r[1]), "count": r[2]}
            for r in hm_rows
        ]
    except Exception:
        heat_rows = []

    # 5) 活跃用户排名 TOP10（会话数 + 消息数 + 部门 + 活跃度）
    active_users = []
    try:
        au_query = (
            select(
                User.id,
                func.coalesce(User.display_name, User.username).label("name"),
                User.department,
                func.count(func.distinct(ChatSession.id)).label("sessions"),
                func.count(ChatMessage.id).label("messages"),
            )
            .select_from(ChatSession)
            .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
            .join(User, User.id == ChatSession.user_id)
            .where(*sess_where)
            .group_by(User.id, User.username, User.display_name, User.department)
            .order_by(func.count(ChatMessage.id).desc())
            .limit(10)
        )
        au_rows = (await db.execute(_tenant_or_empty(au_query, ChatSession.tenant_id, current_user))).all()
        max_msg = max((r[4] or 0) for r in au_rows) if au_rows else 0
        active_users = [
            {
                "id": str(r[0]),
                "name": r[1] or "未知用户",
                "department": r[2] or "-",
                "sessions": r[3],
                "messages": r[4],
                "activity": round((r[4] or 0) / max_msg * 100, 1) if max_msg else 0,
            }
            for r in au_rows
        ]
    except Exception:
        active_users = []

    # 6) 知识库质量排名：从 assistant 消息 sources JSON 归集命中 KB，按命中量 + 平均耗时
    kb_rank = {}
    try:
        kbq = (
            select(ChatMessage.sources, ChatMessage.latency_ms)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "assistant", ChatMessage.sources.isnot(None), *range_where)
        )
        kb_rows = (await db.execute(_tenant_or_empty(kbq, ChatSession.tenant_id, current_user))).all()
        # 归一化每个引用到知识库：优先取 sources 内嵌的 kb_id；
        # 历史数据 sources 仅含 chunk_id，缺失 kb_id 时通过 chunk_id 反查 documents_chunks → kb
        raw_groups = {}          # key: "kb:{id}" 或 "ck:{chunk_id}" -> {"kb_id","chunk_id","lats"}
        explicit_kb_ids = set()
        chunk_ids = set()
        for src, lat in kb_rows:
            if not src:
                continue
            src_list = src if isinstance(src, list) else (json.loads(src) if isinstance(src, str) else [])
            for s in src_list:
                if not isinstance(s, dict):
                    continue
                kb_id = s.get("kb_id") or s.get("knowledge_base_id") or s.get("knowledge_id")
                cid = s.get("chunk_id")
                if kb_id:
                    key = f"kb:{str(kb_id)}"
                    explicit_kb_ids.add(str(kb_id))
                    raw_groups.setdefault(key, {"kb_id": str(kb_id), "chunk_id": None, "lats": []})
                elif cid:
                    key = f"ck:{str(cid)}"
                    chunk_ids.add(str(cid))
                    raw_groups.setdefault(key, {"kb_id": None, "chunk_id": str(cid), "lats": []})
                else:
                    continue
                raw_groups[key]["lats"].append(lat)

        name_by_id = {}
        # 1) sources 已内嵌 kb_id → 直接取知识库名称
        if explicit_kb_ids:
            kb_meta = (await db.execute(
                select(KnowledgeBase.id, KnowledgeBase.name).where(
                    KnowledgeBase.id.in_([uuid.UUID(k) for k in explicit_kb_ids if _is_uuid(k)]))
            )).all()
            for rid, rname in kb_meta:
                name_by_id[str(rid)] = rname
        # 2) chunk_id → kb_id/kb_name 反查（覆盖历史未带 kb 字段的 sources）
        chunk_kb_map: dict = {}
        if chunk_ids:
            ck_uuid = {uuid.UUID(c) for c in chunk_ids if _is_uuid(c)}
            if ck_uuid:
                ck_rows = (await db.execute(
                    select(DocumentChunk.id, KnowledgeItem.kb_id, KnowledgeBase.name)
                    .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                    .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
                    .where(DocumentChunk.id.in_(ck_uuid))
                )).all()
                for cid, kbid, kbname in ck_rows:
                    chunk_kb_map[str(cid)] = str(kbid)
                    name_by_id.setdefault(str(kbid), kbname)

        hits_by_kb: dict = {}
        for key, g in raw_groups.items():
            kb_key = g["kb_id"] or chunk_kb_map.get(g["chunk_id"]) or None
            if not kb_key:
                continue
            hits_by_kb.setdefault(kb_key, []).extend(g["lats"])
        # 全局采纳率（helpful 反馈占比）作为各 KB 采纳率近似
        adopt_total = (await db.execute(
            _tenant_or_empty(
                select(func.count()).select_from(ChatFeedback)
                .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.created_at >= since, ChatFeedback.is_helpful.isnot(None)),
                ChatSession.tenant_id, current_user
            )
        )).scalar() or 0
        adopt_help = (await db.execute(
            _tenant_or_empty(
                select(func.count()).select_from(ChatFeedback)
                .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.created_at >= since, ChatFeedback.is_helpful == True),
                ChatSession.tenant_id, current_user
            )
        )).scalar() or 0
        global_adoption = round(adopt_help / adopt_total * 100, 1) if adopt_total > 0 else 0
        total_hits = sum(len(v) for v in hits_by_kb.values()) or 1
        for kb_key, lats in hits_by_kb.items():
            valid_lats = [x for x in lats if x]
            avg_lat = round(sum(valid_lats) / len(valid_lats), 1) if valid_lats else 0
            items_count = len(lats)
            # 检索率 = 该 KB 命中次数 / 全部命中次数（反映被检索/采纳频率）
            retrieval_rate = round(items_count / total_hits * 100, 1)
            # 质量分 = 100 * 耗时因子(响应越快越高) * 样本量因子(样本少惩罚)，0-100
            latency_factor = max(0.0, 1 - min(1.0, avg_lat / 10000))
            sample_factor = min(1.0, items_count / 5)
            quality_score = round(100 * latency_factor * (0.6 + 0.4 * sample_factor), 1)
            kb_rank[kb_key] = {
                "kb_name": name_by_id.get(kb_key, kb_key[:8]),
                "items": items_count,
                "avg_latency_ms": avg_lat,
                "quality_score": quality_score,
                "retrieval_rate": retrieval_rate,
                "adoption_rate": global_adoption,
            }
        kb_quality_rank = sorted(kb_rank.values(), key=lambda x: x["items"], reverse=True)[:10]
    except Exception:
        kb_quality_rank = []

    result_data = {
        "search_keywords": search_keywords,
        "conversation_source": conversation_source,
        "conversation_duration": conversation_duration,
        "activity_heatmap": heat_rows,
        "active_users": active_users,
        "kb_quality_rank": kb_quality_rank,
    }
    await set_cache(result_data)
    return ApiResponse(data=result_data)


@router.get("/ops/dist", response_model=ApiResponse)
async def get_ops_distribution(
    current_user: dict = Depends(get_current_user),
):
    """系统服务调用分布 + 错误类型分布（Prometheus http_requests_total）

    - service_dist: 按请求路径聚合的调用分布 TOP10（柱状）
    - error_types: 按状态码分类的错误分布（2xx/3xx/4xx/5xx，横向条形）
    Prometheus 不可达时返回空列表（前端空态占位）。
    """
    import httpx as _httpx

    async def _q(query: str) -> list:
        try:
            async with _httpx.AsyncClient(timeout=5.0) as client:
                resp = await client.get(
                    f"{settings.PROMETHEUS_URL}/api/v1/query",
                    params={"query": query},
                )
                resp.raise_for_status()
                data = resp.json()
                if data.get("status") != "success":
                    return []
                return data["data"].get("result", [])
        except Exception:
            return []

    from app.metrics import ENGINE_LABELS, ERROR_CAUSE_LABELS

    # 1) 服务调用分布：优先统计应用级 rag_service_calls_total（对话/检索/入库/向量/技能/Agent 6 维），
    #    未采集时回退按 http_requests_total 的路径映射到 6 大引擎，保证面板有数据
    service_dist = []
    try:
        svc_result = await _q('sum by (engine) (rag_service_calls_total)')
        buckets = {e: 0.0 for e in ENGINE_LABELS}
        has_svc = False
        for item in svc_result:
            eng = str(item.get("metric", {}).get("engine", ""))
            try:
                v = float(item.get("value", [0, 0])[1])
            except (ValueError, TypeError, IndexError):
                v = 0.0
            if eng and eng in buckets:
                buckets[eng] += v
                has_svc = True
        if not has_svc:
            _PATH_ENGINE = [
                ("/api/v1/chat", "对话引擎"),
                ("/api/v1/search", "检索引擎"),
                ("/api/v1/knowledge/retri", "检索引擎"),
                ("/api/v1/knowledge/search", "检索引擎"),
                ("/api/v1/skill", "技能执行"),
                ("/api/v1/agent", "Agent调度"),
                ("/api/v1/knowledge", "知识入库"),
            ]
            http_result = await _q('sum by (handler) (http_requests_total)')
            for item in http_result:
                path = str(item.get("metric", {}).get("handler", "") or item.get("metric", {}).get("path", ""))
                try:
                    v = float(item.get("value", [0, 0])[1])
                except (ValueError, TypeError, IndexError):
                    v = 0.0
                for part, eng in _PATH_ENGINE:
                    if part in path:
                        buckets[eng] += v
                        break
        service_dist = [{"service": k, "count": round(v, 2)} for k, v in buckets.items() if v > 0]
        service_dist.sort(key=lambda x: x["count"], reverse=True)
    except Exception:
        service_dist = []

    # 2) 错误类型分布：优先应用级 rag_errors_total（API超时/数据库连接失败/向量检索失败/服务不可用/权限不足/其他），
    #    未采集时按 HTTP 状态码回退归因
    error_types = []
    try:
        cause_result = await _q('sum by (cause) (rag_errors_total)')
        ebuckets = {c: 0.0 for c in ERROR_CAUSE_LABELS}
        has_err = False
        for item in cause_result:
            cause = str(item.get("metric", {}).get("cause", ""))
            try:
                v = float(item.get("value", [0, 0])[1])
            except (ValueError, TypeError, IndexError):
                v = 0.0
            if cause and cause in ebuckets:
                ebuckets[cause] += v
                has_err = True
        if not has_err:
            _STATUS_CAUSE = {
                "408": "API超时", "504": "API超时",
                "500": "服务不可用", "502": "服务不可用", "503": "服务不可用",
                "401": "权限不足", "403": "权限不足",
            }
            status_result = await _q('sum by (status) (http_requests_total)')
            for item in status_result:
                try:
                    v = float(item.get("value", [0, 0])[1])
                except (ValueError, TypeError, IndexError):
                    continue
                status = str(item.get("metric", {}).get("status", ""))
                # 仅归类 4xx/5xx 错误，成功流量(2xx/3xx)不进入错误分布
                if status[:1] not in ("4", "5"):
                    continue
                ebuckets[_STATUS_CAUSE.get(status, "其他")] = ebuckets.get(_STATUS_CAUSE.get(status, "其他"), 0.0) + v
        error_types = [
            {"type": k, "count": round(v, 2)}
            for k, v in ebuckets.items() if v > 0
        ]
    except Exception:
        error_types = []

    return ApiResponse(data={
        "service_dist": service_dist,
        "error_types": error_types,
    })


def _is_uuid(s: str) -> bool:
    try:
        uuid.UUID(s)
        return True
    except Exception:
        return False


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
    event_type: str | None = None,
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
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
    elif metric in ("quality_hit_rate", "knowledge_hit_rate"):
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

    elif metric in ("quality_accuracy", "quality_adoption"):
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

    elif metric in ("quality_satisfaction", "chat_satisfaction"):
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

    # ---- 溯源覆盖率（有来源的 assistant 消息明细） ----
    elif metric == "quality_coverage":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatMessage.id, ChatMessage.content, ChatMessage.created_at, ChatSession.title)
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(ChatMessage.role == "assistant", func.json_array_length(ChatMessage.sources) > 0, ChatMessage.created_at >= since)
                .order_by(ChatMessage.created_at.desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "content": (r[1] or "")[:100], "session_title": r[3] or "未命名", "created_at": to_utc_iso(r[2])} for r in result.all()]
        columns = [
            {"title": "回答摘要", "dataIndex": "content", "key": "content", "ellipsis": True},
            {"title": "会话", "dataIndex": "session_title", "key": "session_title", "width": 120},
            {"title": "时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    # ---- 本月新增知识条目（D 批补充） ----
    elif metric == "knowledge_month_new":
        month_start = datetime.utcnow().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        result = await db.execute(
            _tenant_or_empty(
                select(KnowledgeItem.id, KnowledgeItem.title, KnowledgeItem.status, KnowledgeItem.file_type, KnowledgeItem.created_at)
                .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
                .where(KnowledgeItem.created_at >= month_start)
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

    # ---- 知识库列表（D 批补充） ----
    elif metric == "knowledge_total_bases":
        result = await db.execute(
            _tenant_or_empty(
                select(KnowledgeBase.id, KnowledgeBase.name, KnowledgeBase.description, KnowledgeBase.created_at,
                       func.count(KnowledgeItem.id).label("item_count"))
                .outerjoin(KnowledgeItem, KnowledgeItem.kb_id == KnowledgeBase.id)
                .group_by(KnowledgeBase.id)
                .order_by(KnowledgeBase.created_at.desc())
                .limit(limit),
                KnowledgeBase.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "name": r[1], "description": r[2] or "-", "item_count": r[4], "created_at": to_utc_iso(r[3])} for r in result.all()]
        columns = [
            {"title": "知识库", "dataIndex": "name", "key": "name", "ellipsis": True},
            {"title": "描述", "dataIndex": "description", "key": "description", "ellipsis": True},
            {"title": "条目数", "dataIndex": "item_count", "key": "item_count", "width": 100},
            {"title": "创建时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
        ]

    # ---- 会话轮次明细（D 批补充） ----
    elif metric == "chat_avg_rounds":
        result = await db.execute(
            _tenant_or_empty(
                select(ChatSession.id, ChatSession.title, func.count(ChatMessage.id).label("msg_count"), User.display_name, ChatSession.created_at)
                .join(ChatMessage, ChatMessage.session_id == ChatSession.id)
                .outerjoin(User, ChatSession.user_id == User.id)
                .where(ChatMessage.created_at >= since)
                .group_by(ChatSession.id, ChatSession.title, User.display_name, ChatSession.created_at)
                .order_by(func.count(ChatMessage.id).desc())
                .limit(limit),
                ChatSession.tenant_id, current_user
            )
        )
        items = [{"id": str(r[0]), "title": r[1] or "未命名会话", "msg_count": r[2], "user_name": r[3] or "未知", "created_at": to_utc_iso(r[4])} for r in result.all()]
        columns = [
            {"title": "会话标题", "dataIndex": "title", "key": "title", "ellipsis": True},
            {"title": "消息数", "dataIndex": "msg_count", "key": "msg_count", "width": 100},
            {"title": "用户", "dataIndex": "user_name", "key": "user_name", "width": 120},
            {"title": "创建时间", "dataIndex": "created_at", "key": "created_at", "width": 170},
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
    start_date: str | None = Query(None, description="YYYY-MM-DD"),
    end_date: str | None = Query(None, description="YYYY-MM-DD"),
    tabs: str | None = Query(None, description="逗号分隔的 tab 名称，如 knowledge,chat,quality,users,system"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """导出数据看板为 Excel（openpyxl）

    支持的 tabs：knowledge, chat, quality, users, system（默认全部）
    """
    from fastapi.responses import StreamingResponse
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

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

    _user_tenant_filter(current_user)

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


# ==================== 运营周报导出（v2） ====================

def _report_to_dict(r) -> dict:
    return {
        "id": str(r.id),
        "report_type": r.report_type,
        "period_start": to_utc_iso(r.period_start),
        "period_end": to_utc_iso(r.period_end),
        "summary": r.summary or {},
        "template_name": r.template_name,
        "format": r.format,
        "file_path": r.file_path,
        "status": r.status,
        "error_message": r.error_message,
        "created_at": to_utc_iso(r.created_at),
    }


@router.post("/reports/generate", response_model=ApiResponse)
async def generate_weekly_report(
    report_type: str = Query("weekly", description="daily|weekly|monthly"),
    start_date: str = Query(..., description="YYYY-MM-DD"),
    end_date: str = Query(..., description="YYYY-MM-DD"),
    template_name: str | None = Query(None, description="模板名 simple|standard|detailed"),
    format: str = Query("docx", description="docx|pptx|pdf|png"),
    scope: str | None = Query(None, description="数据范围多选，逗号分隔：knowledge,chat,quality,user,system"),
    include: str | None = Query(None, description="包含内容勾选，逗号分隔：kpi,charts,top,detail"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建运营周报生成任务（异步 Celery 执行）

    - 记录到 weekly_reports 表（status=pending）
    - scope/include/template 记录于 summary._config，生成任务据此筛选内容
    - 派发 celery 任务 weekly_report_generate
    - 前端轮询列表接口查看状态
    """
    from app.models.analytics import WeeklyReport
    from app.workers.analytics_task import generate_weekly_report_task

    try:
        since = datetime.strptime(start_date, "%Y-%m-%d")
        until = datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
    except ValueError:
        raise HTTPException(status_code=400, detail="日期格式应为 YYYY-MM-DD")
    if until <= since:
        raise HTTPException(status_code=400, detail="结束日期需晚于起始日期")
    if format not in ("docx", "pptx", "pdf", "png", "xlsx"):
        raise HTTPException(status_code=400, detail="format 仅支持 docx/pptx/pdf/png/xlsx")
    if report_type not in ("daily", "weekly", "monthly"):
        raise HTTPException(status_code=400, detail="report_type 仅支持 daily/weekly/monthly")

    # 模板决定数据范围与内容深度（优先于手工 scope/include）：
    # - simple 简洁版：仅含 知识分析/对话分析/质量评估/用户活跃 4 个标签页的主要指标
    # - standard 标准版：上述 4 个 + 系统指标，包含主要指标与列表数据
    if template_name == "simple":
        _scope = ["knowledge", "chat", "quality", "user"]
        _include = ["kpi"]
    elif template_name == "standard":
        _scope = ["knowledge", "chat", "quality", "user", "system"]
        _include = ["kpi", "detail"]
    else:
        _scope = [s.strip() for s in (scope or "").split(",") if s.strip()] or ["knowledge", "chat", "quality", "user", "system"]
        _include = [s.strip() for s in (include or "").split(",") if s.strip()] or ["kpi", "charts", "top", "detail"]
    report = WeeklyReport(
        report_type=report_type,
        period_start=since,
        period_end=until - timedelta(days=1),
        template_name=template_name or "standard",
        format=format,
        status="pending",
        generated_by=uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None,
        summary={"_config": {"scope": _scope, "include": _include, "template": template_name or "standard"}},
    )
    db.add(report)
    await db.commit()
    await db.refresh(report)

    # 派发异步任务
    generate_weekly_report_task.delay(str(report.id))

    return ApiResponse(data={"report_id": str(report.id), "status": "pending"})


@router.get("/reports", response_model=ApiResponse)
async def list_weekly_reports(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    report_type: str | None = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """运营周报历史列表"""
    from app.models.analytics import WeeklyReport

    q = select(WeeklyReport)
    count_q = select(func.count()).select_from(WeeklyReport)
    if report_type:
        q = q.where(WeeklyReport.report_type == report_type)
        count_q = count_q.where(WeeklyReport.report_type == report_type)

    total = (await db.execute(count_q)).scalar() or 0
    rows = (
        await db.execute(
            q.order_by(WeeklyReport.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_report_to_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/reports/{report_id}/download")
async def download_weekly_report(
    report_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """下载运营周报文件"""
    from fastapi.responses import FileResponse

    from app.models.analytics import WeeklyReport

    try:
        rid = uuid.UUID(report_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的 report_id")

    report = (await db.execute(
        select(WeeklyReport).where(WeeklyReport.id == rid)
    )).scalar_one_or_none()
    if not report:
        raise HTTPException(status_code=404, detail="周报不存在")
    if report.status != "success" or not report.file_path:
        raise HTTPException(status_code=400, detail="周报尚未生成完成")

    fpath = Path(report.file_path)
    if not fpath.exists():
        raise HTTPException(status_code=404, detail="周报文件不存在")

    media_map = {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "pdf": "application/pdf",
        "png": "image/png",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    }
    return FileResponse(
        str(fpath),
        media_type=media_map.get(report.format, "application/octet-stream"),
        filename=fpath.name,
    )


# ==================== P0-04: 问答级推理链审计 ====================

def _qa_record_to_dict(rec) -> dict:
    """QARecord → API dict（列表与详情共用）"""
    return {
        "id": str(rec.id),
        "tenant_id": str(rec.tenant_id) if rec.tenant_id else None,
        "user_id": str(rec.user_id) if rec.user_id else None,
        "user_name": rec.user_name,
        "session_id": str(rec.session_id) if rec.session_id else None,
        "message_id": str(rec.message_id) if rec.message_id else None,
        "question": rec.question,
        "intent_route": rec.intent_route,
        "hit_documents": rec.hit_documents or [],
        "hit_chunks": rec.hit_chunks or [],
        "answer": rec.answer,
        "citations": rec.citations or [],
        "chain_trace": rec.chain_trace or {},
        "feedback": rec.feedback,
        "retention_hold": rec.retention_hold,
        "retention_until": to_utc_iso(rec.retention_until),
        "created_at": to_utc_iso(rec.created_at),
    }


@router.get("/qa-records", response_model=ApiResponse)
async def list_qa_records(
    user_id: str | None = Query(None, description="按提问人 user_id 过滤"),
    start_date: str | None = Query(None, description="YYYY-MM-DD（起始）"),
    end_date: str | None = Query(None, description="YYYY-MM-DD（截止）"),
    keyword: str | None = Query(None, description="问题/答案关键词过滤"),
    page: int = Query(1, ge=1, description="页码（从 1 起）"),
    page_size: int = Query(20, ge=1, le=100, description="每页条数"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """P0-04 问答级推理链审计：列表（支持 user/租户/时间/关键词过滤）

    鉴权复用现有 analytics 模式（get_current_user + 租户作用域 _tenant_or_empty）。
    权限隔离：仅 super_admin/admin 可查看当前租户下全部用户记录；
    其他角色强制仅查看自己提问的记录（忽略传入的 user_id，防越权枚举他人问答）。
    返回每条记录的问题/提问人/意图路由/命中文档(版本)/时间，供前端审计追溯页使用。
    """
    where = []
    # 权限隔离：非系统管理员只能查看自己提问的记录（证据链/审计追溯列表共用）
    is_admin = current_user.get("role") in ("super_admin", "admin")
    if user_id and is_admin:
        try:
            where.append(QARecord.user_id == uuid.UUID(user_id))
        except (ValueError, TypeError, AttributeError):
            pass
    elif not is_admin and current_user.get("user_id"):
        where.append(QARecord.user_id == uuid.UUID(current_user["user_id"]))
    if start_date or end_date:
        since, until = _compute_range(days=30, start_date=start_date, end_date=end_date)
        if since is not None:
            where.append(QARecord.created_at >= since)
        if until is not None:
            where.append(QARecord.created_at <= until)
    if keyword:
        kw = f"%{keyword}%"
        where.append(or_(
            QARecord.question.ilike(kw),
            QARecord.answer.ilike(kw),
            QARecord.user_name.ilike(kw),
        ))

    query = _tenant_or_empty(select(QARecord), QARecord.tenant_id, current_user)
    if where:
        query = query.where(*where)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar() or 0
    rows = (
        await db.execute(
            query.order_by(QARecord.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    ).scalars().all()

    return ApiResponse(data={
        "items": [_qa_record_to_dict(r) for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.get("/qa-records/{record_id}", response_model=ApiResponse)
async def get_qa_record(
    record_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """P0-04 问答级推理链审计：详情（完整回溯链路）

    返回完整记录：提问人 → 问题 → 意图路由 → 命中文档(版本) → 命中段落(高亮行号)
    → 答案 → 证据链引用 → chain_trace（检索/推理全链路）。
    """
    try:
        rid = uuid.UUID(record_id)
    except (ValueError, TypeError, AttributeError):
        raise HTTPException(status_code=404, detail="记录不存在")

    query = _tenant_or_empty(
        select(QARecord).where(QARecord.id == rid),
        QARecord.tenant_id,
        current_user,
    )
    # 权限隔离：非系统管理员仅可查看自己提问的记录
    if current_user.get("role") not in ("super_admin", "admin") and current_user.get("user_id"):
        query = query.where(QARecord.user_id == uuid.UUID(current_user["user_id"]))
    rec = (await db.execute(query)).scalar_one_or_none()
    if rec is None:
        raise HTTPException(status_code=404, detail="记录不存在")

    return ApiResponse(data=_qa_record_to_dict(rec))


# ==================== P2-10 (Task 16): 知识库健康度仪表盘 ====================
@router.get("/kb-health", response_model=ApiResponse)
async def kb_health(
    days: int = Query(30, ge=1, le=365, description="反馈/问答统计窗口（天）"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识库健康度仪表盘（P2-10 效果量化运营闭环）

    KPI：
    - knowledge：知识总量 / 已过期 / 生效中（过期率）
    - feedback：反馈总数 / 满意度 / 四类问题占比（缺失/检索失败/生成错误/权限，Task 16 自动归类）
    - quality：问答命中率（有命中文档）/ 平均生成时延 / 问答总量（窗口内）
    """
    now = datetime.utcnow()
    since = now - timedelta(days=days)

    # ---- 知识资产（通过 KnowledgeBase 关联租户过滤） ----
    item_q = (
        select(KnowledgeItem)
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
    )
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        item_q = item_q.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        item_q = item_q.where(False)

    total_items = (await db.execute(select(func.count()).select_from(item_q.subquery()))).scalar() or 0
    expired = (await db.execute(
        select(func.count()).select_from(
            item_q.where(
                KnowledgeItem.expire_at.isnot(None),
                KnowledgeItem.expire_at < now,
            ).subquery()
        )
    )).scalar() or 0
    active_items = (await db.execute(
        select(func.count()).select_from(
            item_q.where(
                KnowledgeItem.expire_at.is_(None) | (KnowledgeItem.expire_at >= now),
                KnowledgeItem.effective_at.is_(None) | (KnowledgeItem.effective_at <= now),
            ).subquery()
        )
    )).scalar() or 0

    # ---- 反馈聚合（窗口内，按消息所属会话租户过滤） ----
    fb_q = (
        select(ChatFeedback)
        .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
        .join(ChatSession, ChatMessage.session_id == ChatSession.id)
        .where(ChatFeedback.created_at >= since)
    )
    fb_q = _tenant_or_empty(fb_q, ChatSession.tenant_id, current_user)
    feedbacks = (await db.execute(fb_q)).scalars().all()
    total_feedback = len(feedbacks)
    satisfied = sum(1 for f in feedbacks if f.is_helpful is True or (f.rating or 0) >= 4)
    category_counts = {"missing": 0, "retrieval_failed": 0, "generation_error": 0, "permission": 0, "unclassified": 0}
    for f in feedbacks:
        cat = f.category
        if cat and cat in category_counts:
            category_counts[cat] += 1
        else:
            category_counts["unclassified"] += 1
    # 未归类反馈：触发一次同步归类（轻量，批量 >50 时交给 Celery 定时任务）
    if category_counts["unclassified"] > 0:
        try:
            from app.workers.feedback_task import classify_single

            msg_ids = {f.message_id for f in feedbacks if not f.category}
            msgs = {
                m.id: m
                for m in (await db.execute(select(ChatMessage).where(ChatMessage.id.in_(msg_ids)))).scalars()
            }
            for f in feedbacks:
                if not f.category:
                    f.category = classify_single(f, msgs.get(f.message_id), None)
            await db.commit()
            category_counts = {k: 0 for k in category_counts}
            for f in feedbacks:
                cat = f.category or "unclassified"
                category_counts[cat] = category_counts.get(cat, 0) + 1
        except Exception:  # noqa: BLE001
            pass

    # ---- 问答质量（窗口内 QARecord） ----
    qa_q = _tenant_or_empty(
        select(QARecord).where(QARecord.created_at >= since),
        QARecord.tenant_id,
        current_user,
    )
    qa_records = (await db.execute(qa_q)).scalars().all()
    total_qa = len(qa_records)
    hit_qa = sum(1 for r in qa_records if r.hit_documents)
    latency_ms_list = [r.chain_trace.get("generation", {}).get("duration_ms") if isinstance(r.chain_trace, dict) else None for r in qa_records]
    latency_ms = [v for v in latency_ms_list if isinstance(v, (int, float))]
    avg_latency_ms = round(sum(latency_ms) / len(latency_ms)) if latency_ms else None

    return ApiResponse(
        data={
            "knowledge": {
                "total_items": total_items,
                "expired_items": expired,
                "active_items": active_items,
                "expiry_rate": round(expired / total_items, 4) if total_items else 0,
            },
            "feedback": {
                "total": total_feedback,
                "satisfaction_rate": round(satisfied / total_feedback, 4) if total_feedback else 0,
                "categories": category_counts,
            },
            "quality": {
                "total_qa": total_qa,
                "hit_rate": round(hit_qa / total_qa, 4) if total_qa else 0,
                "avg_latency_ms": avg_latency_ms,
            },
            "window_days": days,
        }
    )
