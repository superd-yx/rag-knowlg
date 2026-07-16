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


# ==================== 数据看板 ====================

@router.get("/overview", response_model=ApiResponse)
async def get_overview(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取概览数据"""
    # 知识库统计
    kb_count = (await db.execute(select(func.count()).select_from(KnowledgeBase))).scalar()
    item_count = (await db.execute(select(func.count()).select_from(KnowledgeItem))).scalar()
    pending_count = (await db.execute(
        select(func.count()).select_from(KnowledgeItem).where(KnowledgeItem.status == "pending_review")
    )).scalar()

    # 对话统计
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    session_count = (await db.execute(select(func.count()).select_from(ChatSession))).scalar()
    today_messages = (await db.execute(
        select(func.count()).select_from(ChatMessage).where(ChatMessage.created_at >= today)
    )).scalar()

    # 用户统计
    user_count = (await db.execute(select(func.count()).select_from(User))).scalar()

    # 质量指标
    total_messages = (await db.execute(
        select(func.count()).select_from(ChatMessage)
    )).scalar() or 0

    # 召回率 = 有反馈且评分>=4的消息数 / 总消息数
    rated_messages = (await db.execute(
        select(func.count()).select_from(ChatFeedback).where(ChatFeedback.rating >= 4)
    )).scalar() or 0
    recall_rate = round(rated_messages / total_messages, 4) if total_messages > 0 else 0

    # 准确率 = 有帮助反馈数 / 总反馈数
    total_feedback = (await db.execute(
        select(func.count()).select_from(ChatFeedback)
    )).scalar() or 0
    helpful_feedback = (await db.execute(
        select(func.count()).select_from(ChatFeedback).where(ChatFeedback.is_helpful == True)
    )).scalar() or 0
    accuracy_rate = round(helpful_feedback / total_feedback, 4) if total_feedback > 0 else 0

    # 平均回复耗时（仅 assistant 角色消息）
    avg_latency = (await db.execute(
        select(func.avg(ChatMessage.latency_ms)).where(
            ChatMessage.role == "assistant",
            ChatMessage.latency_ms.isnot(None)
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
    since = datetime.now(timezone.utc) - timedelta(days=days)

    # 每日新增知识
    daily_new = await db.execute(
        select(
            func.date(KnowledgeItem.created_at).label("date"),
            func.count().label("count")
        ).where(KnowledgeItem.created_at >= since).group_by(func.date(KnowledgeItem.created_at)).order_by("date")
    )
    new_items = [{"date": str(r.date), "count": r.count} for r in daily_new.all()]

    # 文档类型分布
    type_dist = await db.execute(
        select(KnowledgeItem.file_type, func.count()).where(KnowledgeItem.file_type.isnot(None)).group_by(KnowledgeItem.file_type)
    )
    type_distribution = [{"type": r[0] or "manual", "count": r[1]} for r in type_dist.all()]

    # 状态分布
    status_dist = await db.execute(
        select(KnowledgeItem.status, func.count()).group_by(KnowledgeItem.status)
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
    since = datetime.now(timezone.utc) - timedelta(days=days)

    # 每日对话量
    daily_chat = await db.execute(
        select(
            func.date(ChatMessage.created_at).label("date"),
            func.count().label("count")
        ).where(ChatMessage.created_at >= since).group_by(func.date(ChatMessage.created_at)).order_by("date")
    )
    daily_messages = [{"date": str(r.date), "count": r.count} for r in daily_chat.all()]

    # 平均响应时间
    avg_latency = (await db.execute(
        select(func.avg(ChatMessage.latency_ms)).where(ChatMessage.latency_ms.isnot(None))
    )).scalar() or 0

    # 满意度统计
    satisfaction = await db.execute(
        select(
            func.avg(ChatFeedback.rating),
            func.count()
        ).where(ChatFeedback.rating.isnot(None))
    )
    sat_row = satisfaction.one()
    avg_rating = float(sat_row[0]) if sat_row[0] else 0

    helpful_count = (await db.execute(
        select(func.count()).select_from(ChatFeedback).where(ChatFeedback.is_helpful == True)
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
        select(ChatFeedback.rating, func.count()).where(ChatFeedback.rating.isnot(None)).group_by(ChatFeedback.rating)
    )
    rating_distribution = [{"rating": r[0], "count": r[1]} for r in rating_dist.all()]

    # 有用/无用比
    total_feedback = (await db.execute(select(func.count()).select_from(ChatFeedback))).scalar()
    helpful = (await db.execute(
        select(func.count()).select_from(ChatFeedback).where(ChatFeedback.is_helpful == True)
    )).scalar()
    not_helpful = (await db.execute(
        select(func.count()).select_from(ChatFeedback).where(ChatFeedback.is_helpful == False)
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
    since = datetime.now(timezone.utc) - timedelta(days=days)

    total_users = (await db.execute(select(func.count()).select_from(User))).scalar()
    active_users = (await db.execute(
        select(func.count(func.distinct(ChatMessage.session_id))).join(ChatSession).where(ChatMessage.created_at >= since)
    )).scalar()

    # 角色分布
    role_dist = await db.execute(
        select(User.role, func.count()).group_by(User.role)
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
    since = datetime.now(timezone.utc) - timedelta(days=days)
    query = select(TrackingEvent).where(TrackingEvent.created_at >= since)
    count_query = select(func.count()).select_from(TrackingEvent).where(TrackingEvent.created_at >= since)

    if event_type:
        query = query.where(TrackingEvent.event_type == event_type)
        count_query = count_query.where(TrackingEvent.event_type == event_type)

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