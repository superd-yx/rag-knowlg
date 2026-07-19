"""
数据看板与埋点 API
"""
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, cast, Integer, or_
from sqlalchemy.orm import aliased
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.analytics import TrackingEvent, AuditLog
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.chat import ChatSession, ChatMessage, ChatFeedback
from app.models.knowledge import KnowledgeBase, KnowledgeItem, DocumentChunk
from app.models.user import User
from app.schemas import ApiResponse
from app.metrics import approval_pending_count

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

    # assistant 消息总数（命中率分母）
    assistant_total = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatMessage)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.role == "assistant"),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0

    # 检索命中率 = 有引用来源(sources 非空)的 assistant 消息数 / 全部 assistant 消息数
    hit_messages = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatMessage)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                func.json_array_length(ChatMessage.sources) > 0,
            ),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    hit_rate = round(hit_messages / assistant_total, 4) if assistant_total > 0 else 0

    # 满意度 = (评分>=4 OR 点赞) 的反馈数 / 有反馈的消息数
    satisfied_messages = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True)),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    total_feedback = (await db.execute(
        _tenant_or_empty(
            select(func.count()).select_from(ChatFeedback)
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id),
            ChatSession.tenant_id, current_user
        )
    )).scalar() or 0
    satisfaction_rate = round(satisfied_messages / total_feedback, 4) if total_feedback > 0 else 0
    # recall_rate 保留为 satisfaction_rate 别名（向后兼容）
    recall_rate = satisfaction_rate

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

    # 平均首 token 耗时（仅统计 ttft_ms 非 NULL 的 assistant 消息）
    avg_ttft = (await db.execute(
        _tenant_or_empty(
            select(func.avg(ChatMessage.ttft_ms))
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(
                ChatMessage.role == "assistant",
                ChatMessage.ttft_ms.isnot(None)
            ),
            ChatSession.tenant_id, current_user
        )
    )).scalar()
    avg_ttft = round(avg_ttft, 2) if avg_ttft else 0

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
            "hit_rate": hit_rate,
            "satisfaction_rate": satisfaction_rate,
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


# ==================== 扩展指标（真实 DB 数据） ====================

@router.get("/knowledge/hot", response_model=ApiResponse)
async def get_hot_knowledge(
    limit: int = Query(10, ge=1, le=50),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识热度 TOP10：按 document_chunks 被 chat_messages.sources 引用次数排序"""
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
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/quality/trend", response_model=ApiResponse)
async def get_quality_trend(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """质量趋势：按日返回检索命中率 + 满意度"""
    since = datetime.utcnow() - timedelta(days=days)

    # 按日 assistant 消息：总数 + 命中数
    daily_hit = await db.execute(
        _tenant_or_empty(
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
            .group_by(func.date(ChatMessage.created_at))
            .order_by("date"),
            ChatSession.tenant_id, current_user
        )
    )
    hit_map = {str(r.date): {"total": r.total, "hit": int(r.hit or 0)} for r in daily_hit.all()}

    # 按日满意度：(rating>=4 OR is_helpful=True) / 有反馈数
    daily_sat = await db.execute(
        _tenant_or_empty(
            select(
                func.date(ChatMessage.created_at).label("date"),
                func.count().label("feedback"),
                func.sum(cast(or_(ChatFeedback.rating >= 4, ChatFeedback.is_helpful == True), Integer)).label("satisfied"),
            )
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatMessage.created_at >= since, or_(ChatFeedback.rating.isnot(None), ChatFeedback.is_helpful.isnot(None)))
            .group_by(func.date(ChatMessage.created_at))
            .order_by("date"),
            ChatSession.tenant_id, current_user
        )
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
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/chat/missed", response_model=ApiResponse)
async def get_missed_questions(
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """未命中问题 TOP20：assistant 消息 sources 为空时对应的 user 问题，按问题文本聚合统计出现次数

    返回 TOP N 个未命中问题（按出现次数倒序），每条包含：question / count / last_seen_at
    """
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
                "last_seen_at": created_at.isoformat() if created_at else None,
                "latest_answer": content,
            }
        question_stats[question]["count"] += 1
        # 更新最近一次出现时间（missed 已按 created_at desc 排序，首次遇到即最新）
        if created_at:
            existing = question_stats[question].get("last_seen_at")
            if existing is None or created_at.isoformat() > existing:
                question_stats[question]["last_seen_at"] = created_at.isoformat()

    # 按出现次数倒序取 TOP N
    items = sorted(question_stats.values(), key=lambda x: x["count"], reverse=True)[:limit]
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/quality/low_dist", response_model=ApiResponse)
async def get_low_quality_distribution(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """低质量分布：按 rating 1-5 分桶"""
    result = await db.execute(
        _tenant_or_empty(
            select(ChatFeedback.rating, func.count())
            .join(ChatMessage, ChatFeedback.message_id == ChatMessage.id)
            .join(ChatSession, ChatMessage.session_id == ChatSession.id)
            .where(ChatFeedback.rating.isnot(None))
            .group_by(ChatFeedback.rating)
            .order_by(ChatFeedback.rating),
            ChatSession.tenant_id, current_user
        )
    )
    items = [{"rating": r[0], "count": r[1]} for r in result.all()]
    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/quality/ttft_top", response_model=ApiResponse)
async def get_ttft_top(
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """首 token 耗时 TOP20 排行：返回 ttft_ms 最大的 N 条 assistant 消息及其对应 user 问题

    用于质量分析定位"首 token 响应最慢"的问题，便于优化检索/生成链路。
    """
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
            "created_at": created_at.isoformat() if created_at else None,
        })
    return ApiResponse(data={"items": items, "total": len(items)})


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
            "created_at": row.created_at.isoformat() if row.created_at else None,
        })

    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/users/new_trend", response_model=ApiResponse)
async def get_new_user_trend(
    days: int = Query(30, ge=1, le=365),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """按日新增用户趋势"""
    since = datetime.utcnow() - timedelta(days=days)
    result = await db.execute(
        _tenant_or_empty(
            select(
                func.date(User.created_at).label("date"),
                func.count().label("count"),
            )
            .where(User.created_at >= since)
            .group_by(func.date(User.created_at))
            .order_by("date"),
            User.tenant_id, current_user
        )
    )
    items = [{"date": str(r.date), "count": r.count} for r in result.all()]
    return ApiResponse(data={"items": items, "total": len(items)})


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