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
from app.models.knowledge import KnowledgeItem, KnowledgeBase, QAPair
from app.models.user import User
from app.schemas import ApprovalRequestResponse, ApprovalActionRequest, ApiResponse

router = APIRouter()


def _check_tenant_access(resource_tenant_id, current_user):
    """S-5: 租户归属校验，越权返回 404（不泄露存在性）"""
    if current_user.get("role") == "super_admin":
        return
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None or str(resource_tenant_id) != str(user_tenant):
        raise HTTPException(status_code=404, detail="资源不存在")


def _user_tenant_filter(current_user):
    """S-5: 获取当前用户的租户 UUID；非 super_admin 且无租户时返回 None（用于过滤空集）"""
    if current_user.get("role") == "super_admin":
        return None
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        return None
    return uuid.UUID(user_tenant)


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

    # S-5: 非超管仅查看本租户提交的审批
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(submitter.tenant_id == user_tenant)
        count_query = count_query.join(submitter, ApprovalRequest.submitter_id == submitter.id).where(
            submitter.tenant_id == user_tenant
        )
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_query = count_query.where(False)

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

        # Phase D: 从 auto_check_result 提取 qa_count
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None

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
            "workflow_steps": steps,
            "workflow_name": row.workflow_name,
            "request_type": req.request_type,
            "qa_count": qa_count,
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
    )

    count_query = select(func.count()).select_from(ApprovalRequest)

    # S-5: 非超管仅查看本人提交的审批历史（保留原有 user_id 过滤，已防止跨租户越权）
    if current_user.get("role") != "super_admin":
        user_id = uuid.UUID(current_user["user_id"])
        query = query.where(ApprovalRequest.submitter_id == user_id)
        count_query = count_query.where(ApprovalRequest.submitter_id == user_id)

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

        # Phase D: 从 auto_check_result 提取 qa_count
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None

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
            "workflow_steps": steps,
            "workflow_name": row.workflow_name,
            "request_type": req.request_type,
            "qa_count": qa_count,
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


@router.get("/{request_id}/qa-pairs", response_model=ApiResponse)
async def list_request_qa_pairs(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Phase D: 获取审批请求关联的所有 QA 对（用于审批人查看明细）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # S-5: 通过知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    qa_result = await db.execute(
        select(QAPair).where(QAPair.approval_request_id == request_id).order_by(QAPair.created_at)
    )
    qa_pairs = qa_result.scalars().all()

    return ApiResponse(data={
        "items": [
            {
                "id": str(qa.id),
                "knowledge_id": str(qa.knowledge_id),
                "question": qa.question,
                "answer": qa.answer,
                "qa_type": qa.qa_type,
                "quality_score": qa.quality_score,
                "status": qa.status,
                "ask_count": qa.ask_count,
                "created_at": qa.created_at.isoformat() if qa.created_at else None,
            }
            for qa in qa_pairs
        ],
        "total": len(qa_pairs),
    })


@router.get("/{request_id}/item", response_model=ApiResponse)
async def get_request_knowledge_item(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批请求关联的知识条目完整内容（供审批人查看）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # 查询知识条目 + 知识库名
    item_result = await db.execute(
        select(KnowledgeItem, KnowledgeBase.name.label("kb_name"))
        .join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)
        .where(KnowledgeItem.id == approval_req.knowledge_id)
    )
    row = item_result.first()
    if not row:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    item, kb_name = row

    # S-5: 租户归属校验
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    return ApiResponse(data={
        "id": str(item.id),
        "title": item.title,
        "content": item.content,
        "file_type": item.file_type,
        "kb_name": kb_name,
        "kb_id": str(item.kb_id),
        "version": item.version,
        "status": item.status,
        "tags": item.tags or [],
        "created_at": item.created_at.isoformat() if item.created_at else None,
        "updated_at": item.updated_at.isoformat() if item.updated_at else None,
    })


@router.post("/{request_id}/approve", response_model=ApiResponse)
async def approve_request(
    request_id: uuid.UUID,
    data: ApprovalActionRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过审批（Task 12: 支持多级审批流转）

    - 读取 ApprovalWorkflow.steps 判断是否还有下一步
    - 多步流转: current_step += 1, status 保持 pending, 仅记录 ApprovalRecord
    - 最后一步（或无 workflow / steps 为空）: 置 approved, 更新 KnowledgeItem.status
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")

    # S-5: 校验审批请求对应知识条目所属知识库的租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # Task 12.1: 读取 workflow.steps 判断是否还有下一步
    steps: list = []
    workflow = None
    if approval_req.workflow_id:
        wf_result = await db.execute(
            select(ApprovalWorkflow).where(ApprovalWorkflow.id == approval_req.workflow_id)
        )
        workflow = wf_result.scalar_one_or_none()
        if workflow and workflow.steps:
            steps = list(workflow.steps)

    next_step = approval_req.current_step + 1
    # 兼容 workflow.steps 为空或 workflow 不存在的情况：单步审批直接 approved
    is_final = (len(steps) == 0) or (next_step >= len(steps))

    # Task 12.2 / 12.3: 推进 current_step；最后一步才置 approved
    approval_req.current_step = next_step
    if is_final:
        approval_req.status = "approved"
        msg = "审批已通过（流程完成）"
        # Phase D: 根据 request_type 决定更新哪个对象的状态
        if approval_req.request_type == "qa_pairs":
            # QA 对批量审批：把所有关联 QAPair 置为 approved
            qa_result = await db.execute(
                select(QAPair).where(QAPair.approval_request_id == request_id)
            )
            for qa in qa_result.scalars().all():
                qa.status = "approved"
        else:
            # 知识条目审批：更新 KnowledgeItem 状态
            item.status = "approved"
            item.approved_by = uuid.UUID(current_user["user_id"])
    else:
        # 多步流转：保持 pending 状态
        approval_req.status = "pending"
        msg = f"已通过当前步骤，进入下一步（步骤 {next_step + 1}/{len(steps)}）"

    # 记录审批操作（step 用推进后的值，便于回溯）
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="approve",
        comment=data.comment,
    )
    db.add(record)

    await db.flush()
    return ApiResponse(
        message=msg,
        data={
            "request_id": str(approval_req.id),
            "status": approval_req.status,
            "current_step": approval_req.current_step,
            "workflow_steps": steps,
            "is_final": is_final,
            "request_type": approval_req.request_type,
        },
    )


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

    # S-5: 校验审批请求对应知识条目所属知识库的租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    approval_req.status = "rejected"

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="reject",
        comment=data.comment,
    )
    db.add(record)

    # Phase D: 根据 request_type 决定更新哪个对象的状态
    if approval_req.request_type == "qa_pairs":
        # QA 对批量驳回：把所有关联 QAPair 置为 rejected
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            qa.status = "rejected"
    else:
        # 知识条目审批：更新 KnowledgeItem 状态
        item.status = "rejected"

    await db.flush()
    return ApiResponse(message="审批已驳回")


@router.get("/workflows", response_model=ApiResponse)
async def list_workflows(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批流配置"""
    query = select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active")
    # S-5: 非超管仅查看本租户审批流
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(ApprovalWorkflow.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
    result = await db.execute(query)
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
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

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