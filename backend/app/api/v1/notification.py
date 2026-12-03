"""
统一通知系统 API
聚合审批通知、系统通知、技能/Agent 上下架通知等
"""
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.security import get_current_user
from app.models.approval import ApprovalNotification
from app.schemas import ApiResponse

router = APIRouter()

NOTIFICATION_TYPE_LABELS = {
    "info": "系统通知",
    "approval_pending": "待审批",
    "approval_approved": "审批通过",
    "approval_rejected": "审批驳回",
    "approval_delegated": "审批转审",
    "approval_timeout_warning": "审批超时预警",
    "approval_timeout": "审批超时",
    "skill_published": "技能上架",
    "skill_unpublished": "技能下架",
    "agent_published": "Agent上架",
    "agent_unpublished": "Agent下架",
    "system_alert": "系统告警",
    "system_health": "系统健康",
    # Task5：到期/过期通知
    "doc_due": "条目即将到期",
    "doc_expired": "条目已过期",
    "qa_due": "问答即将到期",
    "qa_expired": "问答已过期",
}


@router.get("/notifications", response_model=ApiResponse)
async def list_notifications(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    unread_only: bool = Query(False),
    notification_type: str | None = Query(None, description="按类型筛选"),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取通知列表（聚合所有通知源）"""
    user_id = uuid.UUID(current_user["user_id"])

    # 构建查询
    conditions = [ApprovalNotification.user_id == user_id]
    if unread_only:
        conditions.append(ApprovalNotification.is_read == False)
    if notification_type:
        conditions.append(ApprovalNotification.notification_type == notification_type)

    # 总数
    count_q = select(func.count(ApprovalNotification.id)).where(*conditions)
    total = (await db.execute(count_q)).scalar() or 0

    # 分页查询
    items_q = (
        select(ApprovalNotification)
        .where(*conditions)
        .order_by(desc(ApprovalNotification.created_at))
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(items_q)
    notifications = result.scalars().all()

    # 未读数量
    unread_q = select(func.count(ApprovalNotification.id)).where(
        ApprovalNotification.user_id == user_id,
        ApprovalNotification.is_read == False,
    )
    unread_count = (await db.execute(unread_q)).scalar() or 0

    items = [
        {
            "id": str(n.id),
            "title": n.title,
            "content": n.content,
            "notification_type": n.notification_type,
            "type_label": NOTIFICATION_TYPE_LABELS.get(n.notification_type, "通知"),
            "is_read": n.is_read,
            "request_id": str(n.request_id) if n.request_id else None,
            "created_at": n.created_at.isoformat() if n.created_at else None,
        }
        for n in notifications
    ]

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "unread_count": unread_count,
    })


@router.get("/notifications/unread-count", response_model=ApiResponse)
async def get_unread_count(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取未读通知数量"""
    user_id = uuid.UUID(current_user["user_id"])
    count_q = select(func.count(ApprovalNotification.id)).where(
        ApprovalNotification.user_id == user_id,
        ApprovalNotification.is_read == False,
    )
    count = (await db.execute(count_q)).scalar() or 0
    return ApiResponse(data={"unread_count": count})


@router.post("/notifications/{notification_id}/read", response_model=ApiResponse)
async def mark_notification_read(
    notification_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """标记单条通知为已读（仅可操作自己的通知：owner 校验——查询强制 user_id 归属）"""
    user_id = uuid.UUID(current_user["user_id"])
    result = await db.execute(
        select(ApprovalNotification).where(
            ApprovalNotification.id == notification_id,
            ApprovalNotification.user_id == user_id,
        )
    )
    notification = result.scalar_one_or_none()
    if not notification:
        # 不存在或非本人通知：统一 404，不泄露他人通知是否存在
        raise HTTPException(status_code=404, detail="通知不存在")
    notification.is_read = True
    await db.commit()
    return ApiResponse(message="已标记为已读")


@router.post("/notifications/read-all", response_model=ApiResponse)
async def mark_all_notifications_read(
    notification_type: str | None = Query(None),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """全部标记为已读（可选按类型）"""
    user_id = uuid.UUID(current_user["user_id"])
    conditions = [
        ApprovalNotification.user_id == user_id,
        ApprovalNotification.is_read == False,
    ]
    if notification_type:
        conditions.append(ApprovalNotification.notification_type == notification_type)

    result = await db.execute(
        select(ApprovalNotification).where(*conditions)
    )
    notifications = result.scalars().all()
    for n in notifications:
        n.is_read = True
    await db.commit()
    return ApiResponse(message=f"已标记 {len(notifications)} 条通知为已读")
