"""
审批系统 API
"""
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import aliased
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.approval import ApprovalWorkflow, ApprovalRequest, ApprovalRecord
from app.models.knowledge import KnowledgeItem
from app.models.user import User
from app.schemas import ApprovalRequestResponse, ApprovalActionRequest, ApiResponse

router = APIRouter()


@router.get("/pending", response_model=ApiResponse)
async def list_pending_approvals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取待审批列表"""
    submitter = aliased(User)

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        KnowledgeItem.title.label("knowledge_title"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    ).join(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).join(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).where(ApprovalRequest.status == "pending")

    count_query = select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.status == "pending")

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(ApprovalRequest.created_at.desc())
    )
    rows = result.all()

    items = []
    for row in rows:
        req = row[0]
        submitter_name = f"{row.submitter_display} {row.submitter_username}" if row.submitter_display else row.submitter_username
        knowledge_title = row.knowledge_title

        # 获取当前步骤名称
        steps = row.workflow_steps or []
        if req.current_step < len(steps):
            step_name = steps[req.current_step].get("name", f"步骤{req.current_step}")
        else:
            step_name = "已完成"

        items.append({
            "id": str(req.id),
            "workflow_id": str(req.workflow_id),
            "knowledge_id": str(req.knowledge_id),
            "submitter_id": str(req.submitter_id),
            "status": req.status,
            "current_step": req.current_step,
            "submitter_name": submitter_name,
            "knowledge_title": knowledge_title,
            "current_step_name": step_name,
            "created_at": req.created_at.isoformat() if req.created_at else None,
            "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/history", response_model=ApiResponse)
async def list_approval_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批历史"""
    user_id = uuid.UUID(current_user["user_id"])
    submitter = aliased(User)

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        KnowledgeItem.title.label("knowledge_title"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    ).join(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).join(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).where(ApprovalRequest.submitter_id == user_id)

    count_query = select(func.count()).select_from(ApprovalRequest).where(ApprovalRequest.submitter_id == user_id)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(ApprovalRequest.created_at.desc())
    )
    rows = result.all()

    items = []
    for row in rows:
        req = row[0]
        submitter_name = f"{row.submitter_display} {row.submitter_username}" if row.submitter_display else row.submitter_username
        knowledge_title = row.knowledge_title

        # 获取当前步骤名称
        steps = row.workflow_steps or []
        if req.current_step < len(steps):
            step_name = steps[req.current_step].get("name", f"步骤{req.current_step}")
        else:
            step_name = "已完成"

        items.append({
            "id": str(req.id),
            "workflow_id": str(req.workflow_id),
            "knowledge_id": str(req.knowledge_id),
            "submitter_id": str(req.submitter_id),
            "status": req.status,
            "current_step": req.current_step,
            "submitter_name": submitter_name,
            "knowledge_title": knowledge_title,
            "current_step_name": step_name,
            "created_at": req.created_at.isoformat() if req.created_at else None,
            "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/{request_id}/approve", response_model=ApiResponse)
async def approve_request(
    request_id: uuid.UUID,
    data: ApprovalActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过审批"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")

    # 更新审批状态
    approval_req.status = "approved"
    approval_req.current_step += 1

    # 记录审批操作
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="approve",
        comment=data.comment,
    )
    db.add(record)

    # 更新知识条目状态
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if item:
        item.status = "approved"
        item.approved_by = uuid.UUID(current_user["user_id"])

    await db.flush()
    return ApiResponse(message="审批已通过")


@router.post("/{request_id}/reject", response_model=ApiResponse)
async def reject_request(
    request_id: uuid.UUID,
    data: ApprovalActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """驳回审批"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")

    approval_req.status = "rejected"

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="reject",
        comment=data.comment,
    )
    db.add(record)

    # 更新知识条目状态
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if item:
        item.status = "rejected"

    await db.flush()
    return ApiResponse(message="审批已驳回")


@router.get("/workflows", response_model=ApiResponse)
async def list_workflows(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批流配置"""
    result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active"))
    workflows = result.scalars().all()
    return ApiResponse(data=[{"id": str(w.id), "name": w.name, "steps": w.steps, "auto_rules": w.auto_rules} for w in workflows])


@router.post("/submit/{knowledge_id}", response_model=ApiResponse)
async def submit_for_approval(
    knowledge_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交知识条目审批"""
    # 验证知识条目
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")

    if item.status not in ("draft", "rejected"):
        raise HTTPException(status_code=400, detail="当前状态不允许提交审批")

    # 获取默认审批流
    wf_result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1))
    workflow = wf_result.scalar_one_or_none()

    # 自动审核
    auto_check = await auto_check_item(item)

    # 创建审批请求
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=knowledge_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=0,
        auto_check_result=auto_check,
    )
    db.add(approval_req)

    item.status = "pending_review"
    await db.flush()

    return ApiResponse(message="已提交审批", data={"request_id": str(approval_req.id), "auto_check": auto_check})


async def auto_check_item(item: KnowledgeItem) -> dict:
    """自动审核知识条目"""
    issues = []
    warnings = []

    if not item.content or len(item.content) < 50:
        issues.append("内容过短，可能不完整")
    if not item.title:
        issues.append("缺少标题")
    if len(item.content or "") > 50000:
        warnings.append("内容较长，建议拆分")

    return {
        "passed": len(issues) == 0,
        "issues": issues,
        "warnings": warnings,
        "score": 1.0 if len(issues) == 0 else 0.5,
    }