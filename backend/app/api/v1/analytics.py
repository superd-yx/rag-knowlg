"""
数据看板与埋点 API
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.analytics import TrackingEvent, AuditLog
from app.models.chat import ChatSession, ChatMessage, ChatFeedback
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import User
from app.schemas import ApiResponse

router = APIRouter()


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


# ==================== 数据看板 ====================

@router.get("/overview", response_model=ApiResponse)
async def get_overview(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取概览数据"""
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
    pending_count = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(KnowledgeItem).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeItem.status == "pending_review"),
            KnowledgeBase.tenant_id, current_user
        )
    )).scalar()

    # 对话统计
    today = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    session_count = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(ChatSession), ChatSession.tenant_id, current_user)
    )).scalar()
    today_messages = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatMessage).join(ChatSession, ChatMessage.session_id == ChatSession.id).where(ChatMessage.created_at >= today),
            ChatSession.tenant_id, current_user
        )
    )).scalar()

    # 用户统计
    user_count = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(User), User.tenant_id, current_user)
    )).scalar()

    # 质量指标
    total_messages = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatMessage).join(ChatSession, ChatMessage.session_id == ChatSession.id),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0

    # 召回率 = 有反馈且评分>=4的消息数 / 总消息数
    rated_messages = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.rating >= 4),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    recall_rate = round(rated_messages / total_messages, 4) if total_messages > 0 else 0

    # 准确率 = 有帮助反馈数 / 总反馈数
    total_feedback = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    helpful_feedback = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.is_helpful == True),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    accuracy_rate = round(helpful_feedback / total_feedback, 4) if total_feedback > 0 else 0

    # 平均回复耗时（仅 assistant 角色消息）
    avg_latency = (await db.execute(
        _tenant_or_empty(
            select(func.avg(ChatMessage.latency_ms))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.latency_ms.isnot(None)
            ),
            ChatSession.tenant_id, current_user
        )
    )).scalar()
    avg_latency = round(avg_latency, 2) if avg_latency else 0

    # 平均首token时间（暂用 latency_ms/2 估算）
    avg_ttft = round(avg_latency / 2, 2) if avg_latency > 0 else 0

    return ApiResponse(data={
        "knowledge": {
            "total_bases": kb_count,
            "total_items": item_count,
            "pending_review": pending_count,
        },
        "chat": {
            "total_sessions": session_count,
            "today_messages": today_messages,
        },
        "users": {
            "total_users": user_count,
        },
        "quality": {
            "recall_rate": recall_rate,
            "accuracy_rate": accuracy_rate,
            "avg_latency_ms": avg_latency,
            "avg_ttft_ms": avg_ttft,
        },
    })


@router.get("/knowledge", response_model=ApiResponse)
async def get_knowledge_analytics(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识库分析"""
    since = datetime.utcnow() - timedelta(days=days)

    # 每日新增知识
    daily_new = await db.execute(
        _tenant_or_empty(
            select(
                func.date(KnowledgeItem.created_at).label("date"),
                func.count().label("count")
            ).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeItem.created_at >= since).group_by(func.date(KnowledgeItem.created_at)).order_by("date"),
            KnowledgeBase.tenant_id, current_user
        )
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

    return ApiResponse(data={
        "daily_new": new_items,
        "type_distribution": type_distribution,
        "status_distribution": status_distribution,
    })


@router.get("/chat", response_model=ApiResponse)
async def get_chat_analytics(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """对话分析"""
    since = datetime.utcnow() - timedelta(days=days)

    # 每日对话量
    daily_chat = await db.execute(
        _tenant_or_empty(
            select(
                func.date(ChatMessage.created_at).label("date"),
                func.count().label("count")
            ).join(ChatSession, ChatMessage.session_id == ChatSession.id).where(ChatMessage.created_at >= since).group_by(func.date(ChatMessage.created_at)).order_by("date"),
            ChatSession.tenant_id, current_user
        )
    )
    daily_messages = [{"date": str(r.date), "count": r.count} for r in daily_chat.all()]

    # 平均响应时间
    avg_latency = (await db.execute(
        _tenant_or_empty(
            select(func.avg(ChatMessage.latency_ms)).join(ChatSession, ChatMessage.session_id == ChatSession.id).where(ChatMessage.latency_ms.isnot(None)),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0

    # 满意度统计
    satisfaction = await db.execute(
        _tenant_or_empty(
            select(
                func.avg(ChatFeedback.rating),
                func.count()
            ).join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.rating.isnot(None)),
            ChatSession.tenant_id, current_user
        )
    )
    sat_row = satisfaction.one()
    avg_rating = float(sat_row[0]) if sat_row[0] else 0

    helpful_count = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.is_helpful == True),
            ChatSession.tenant_id, current_user
        )
    )).scalar()

    return ApiResponse(data={
        "daily_messages": daily_messages,
        "total_messages": sum(d["count"] for d in daily_messages),
        "avg_latency_ms": round(avg_latency, 2),
        "avg_rating": round(avg_rating, 2),
        "helpful_count": helpful_count,
    })


@router.get("/quality", response_model=ApiResponse)
async def get_quality_analytics(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量分析"""
    # 反馈分布
    rating_dist = await db.execute(
        _tenant_or_empty(
            select(ChatFeedback.rating, func.count())
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.rating.isnot(None)).group_by(ChatFeedback.rating),
            ChatSession.tenant_id, current_user
        )
    )
    rating_distribution = [{"rating": r[0], "count": r[1]} for r in rating_dist.all()]

    # 有用/无用比
    total_feedback = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id),
            ChatSession.tenant_id, current_user
        )
    )).scalar()
    helpful = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.is_helpful == True),
            ChatSession.tenant_id, current_user
        )
    )).scalar()
    not_helpful = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.is_helpful == False),
            ChatSession.tenant_id, current_user
        )
    )).scalar()

    return ApiResponse(data={
        "rating_distribution": rating_distribution,
        "total_feedback": total_feedback,
        "helpful": helpful,
        "not_helpful": not_helpful,
        "helpful_rate": round(helpful / total_feedback * 100, 2) if total_feedback > 0 else 0,
    })


@router.get("/users", response_model=ApiResponse)
async def get_user_analytics(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """用户分析"""
    since = datetime.utcnow() - timedelta(days=days)

    total_users = (await db.execute(
        _tenant_or_empty(select(func.count()).select_from(User), User.tenant_id, current_user)
    )).scalar()
    active_users = (await db.execute(
        _tenant_or_empty(
            select(func.count(func.distinct(ChatMessage.session_id))).join(ChatSession, ChatMessage.session_id == ChatSession.id).where(ChatMessage.created_at >= since),
            ChatSession.tenant_id, current_user
        )
    )).scalar()

    # 角色分布
    role_dist = await db.execute(
        _tenant_or_empty(
            select(User.role, func.count()).group_by(User.role),
            User.tenant_id, current_user
        )
    )
    role_distribution = [{"role": r[0], "count": r[1]} for r in role_dist.all()]

    return ApiResponse(data={
        "total_users": total_users,
        "active_users": active_users,
        "role_distribution": role_distribution,
    })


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
            "created_at": e.created_at.isoformat() if e.created_at else None,
        } for e in events],
        "total": total,
        "page": page,
        "page_size": page_size,
    })