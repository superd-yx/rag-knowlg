"""
审批系统 API
"""
import hashlib
import uuid
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_, delete
from sqlalchemy.orm import aliased
from app.core.database import get_db
from app.core.security import get_current_user, create_file_access_token
from app.core.logging import logger
from app.core.item_status_machine import transition_status, InvalidTransitionError
from app.models.approval import ApprovalWorkflow, ApprovalRequest, ApprovalRecord, ApprovalAssignee
from app.models.knowledge import KnowledgeItem, KnowledgeBase, QAPair
from app.models.user import User
from app.schemas import ApprovalRequestResponse, ApprovalActionRequest, ApiResponse, to_utc_iso

router = APIRouter()


def _trigger_qa_vectorization(knowledge_id: uuid.UUID, qa_ids: list) -> None:
    """审批通过后异步触发 QA 对向量化（失败不阻塞审批流程）"""
    try:
        from app.workers.embedding_task import embed_qa_pairs_task
        embed_qa_pairs_task.delay(str(knowledge_id), [str(qid) for qid in qa_ids])
        logger.info(f"已触发 QA 向量化: knowledge_id={knowledge_id}, qa_ids={qa_ids}")
    except Exception as e:
        logger.warning(f"触发 QA 向量化失败（不阻塞审批）: {e}")


def _trigger_chunks_vectorization(knowledge_id: uuid.UUID) -> None:
    """审批通过后异步触发文档切片向量化（失败不阻塞审批流程）

    若文档已在上传时向量化过（status='indexed'），重复执行 embed_chunks_task 会重复写入向量。
    当前实现接受这一重复（检索去重由 RRF 融合 + chunk_id 唯一性兜底），优先保证审批通过后内容一定可被检索。
    """
    try:
        from app.workers.embedding_task import embed_chunks_task
        embed_chunks_task.delay(str(knowledge_id))
        logger.info(f"已触发文档向量化: knowledge_id={knowledge_id}")
    except Exception as e:
        logger.warning(f"触发文档向量化失败（不阻塞审批）: {e}")


def _trigger_graph_build(knowledge_id: uuid.UUID, title: str, tags: Optional[list] = None) -> None:
    """审批通过后异步触发知识图谱构建（失败不阻塞审批流程）

    从 KnowledgeItem.title + tags 抽取实体写入 Neo4j，
    使知识图谱检索（RAG 第三路）能够召回该知识项。
    与 _trigger_chunks_vectorization 同模式，仅触发不等待。
    """
    try:
        from app.workers.graph_builder import trigger_graph_build
        trigger_graph_build(knowledge_id, title, tags or [])
        logger.info(f"已触发知识图谱构建: knowledge_id={knowledge_id}")
    except Exception as e:
        logger.warning(f"触发知识图谱构建失败（不阻塞审批）: {e}")


class DelegateRequest(BaseModel):
    """Part B: 转审请求体"""
    delegate_to_id: str = Field(..., description="目标审批人 user_id")
    reason: str = Field(..., min_length=1, max_length=500, description="转审理由")


def _generate_ticket_id(request_id: str, created_at: Optional[datetime]) -> str:
    """根据 request_id 和 created_at 生成可读的审批电子流 ID

    格式: APR{YYYYMMDDHHmmss}{6位hash大写}，如 APR20260718143025AB12CD
    """
    ts = created_at.strftime('%Y%m%d%H%M%S') if created_at else '00000000000000'
    hash_part = hashlib.md5(str(request_id).encode()).hexdigest()[:6].upper()
    return f'APR{ts}{hash_part}'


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


async def _check_approver_permission(db: AsyncSession, approval_req: ApprovalRequest, current_user: dict) -> bool:
    """Part B: 校验当前用户是否是当前步骤的审批人

    - super_admin 直接放行（管理需要）
    - 否则要求 current_assignee_id == 当前用户 OR 在 approval_assignees 中
    """
    if current_user.get("role") == "super_admin":
        return True
    user_id = uuid.UUID(current_user["user_id"])
    if approval_req.current_assignee_id == user_id:
        return True
    result = await db.execute(
        select(ApprovalAssignee).where(
            ApprovalAssignee.request_id == approval_req.id,
            ApprovalAssignee.user_id == user_id,
        )
    )
    return result.scalars().first() is not None


async def _resolve_next_assignees(
    db: AsyncSession, workflow_steps: list, next_step: int, tenant_id: Optional[uuid.UUID]
) -> tuple[Optional[uuid.UUID], list[uuid.UUID]]:
    """Part B: 解析下一步审批人，返回 (current_assignee_id, [assignee_user_ids])

    - 优先用 step.approver_ids（多人审批）
    - 兜底按 step.role 查 active 用户
    - 都没有则 (None, [])
    """
    if next_step >= len(workflow_steps) or next_step < 0:
        return None, []
    step_cfg = workflow_steps[next_step] or {}
    approver_ids = step_cfg.get("approver_ids") or []
    if approver_ids:
        user_ids = []
        for uid in approver_ids:
            try:
                user_ids.append(uuid.UUID(str(uid)))
            except (ValueError, TypeError):
                continue
        return (user_ids[0] if user_ids else None), user_ids
    role = step_cfg.get("role")
    if role:
        query = select(User).where(User.role == role, User.status == "active")
        if tenant_id is not None:
            query = query.where(User.tenant_id == tenant_id)
        result = await db.execute(query)
        users = result.scalars().all()
        if users:
            user_ids = [u.id for u in users]
            return user_ids[0], user_ids
    return None, []


async def _rebuild_assignees(
    db: AsyncSession, request_id: uuid.UUID, step: int, user_ids: list[uuid.UUID]
) -> None:
    """Part B: 重建审批指派记录——删除当前请求的全部 assignees，插入新 step 的 user_ids"""
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))
    for uid in user_ids:
        db.add(ApprovalAssignee(
            request_id=request_id,
            step=step,
            user_id=uid,
        ))


def _find_first_manual_step(steps: list) -> int:
    """Part B: 找到第一个 manual 步骤的索引，用于提交审批时跳过 auto 步骤；找不到返回 -1"""
    for i, s in enumerate(steps or []):
        if (s or {}).get("type") == "manual":
            return i
    return -1


@router.get("/pending", response_model=ApiResponse)
async def list_pending_approvals(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取待审批列表

    Task 10.1 (BREAKING): 仅返回当前用户是 current_assignee_id 或在 approval_assignees 中的请求；
    super_admin 可见全部。
    Task 10.2: 响应追加 current_assignee_name / current_assignee_employee_no。
    """
    submitter = aliased(User)
    current_assignee = aliased(User)

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        current_assignee.display_name.label("current_assignee_name"),
        current_assignee.employee_no.label("current_assignee_employee_no"),
        current_assignee.username.label("current_assignee_username"),
        KnowledgeItem.title.label("knowledge_title"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    ).join(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).join(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).outerjoin(
        current_assignee, ApprovalRequest.current_assignee_id == current_assignee.id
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

    # Task 10.1: 非超管仅返回当前用户是处理人的请求（current_assignee_id 命中 OR 在 approval_assignees 中）
    if current_user.get("role") != "super_admin":
        user_id = uuid.UUID(current_user["user_id"])
        assignee_exists = select(ApprovalAssignee).where(
            ApprovalAssignee.request_id == ApprovalRequest.id,
            ApprovalAssignee.user_id == user_id,
        ).exists()
        assignee_filter = or_(
            ApprovalRequest.current_assignee_id == user_id,
            assignee_exists,
        )
        query = query.where(assignee_filter)
        count_query = count_query.where(assignee_filter)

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
        # 模块 A：document_access 类型提取 access_type / classification / item_title
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None
        access_type = auto_result.get("access_type") if isinstance(auto_result, dict) else None
        doc_classification = auto_result.get("classification") if isinstance(auto_result, dict) else None
        doc_item_title = auto_result.get("item_title") if isinstance(auto_result, dict) else None

        items.append({
            "id": str(req.id),
            "ticket_id": _generate_ticket_id(str(req.id), req.created_at),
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
            "access_type": access_type,
            "doc_classification": doc_classification,
            "doc_item_title": doc_item_title,
            "current_assignee_id": str(req.current_assignee_id) if req.current_assignee_id else None,
            "current_assignee_name": row.current_assignee_name or row.current_assignee_username,
            "current_assignee_employee_no": row.current_assignee_employee_no,
            "created_at": to_utc_iso(req.created_at),
            "updated_at": to_utc_iso(req.updated_at),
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
    """获取审批历史

    Task 10.2: 响应追加 current_assignee_name / current_assignee_employee_no。
    """
    submitter = aliased(User)
    current_assignee = aliased(User)

    query = select(
        ApprovalRequest,
        submitter.username.label("submitter_username"),
        submitter.display_name.label("submitter_display"),
        current_assignee.display_name.label("current_assignee_name"),
        current_assignee.employee_no.label("current_assignee_employee_no"),
        current_assignee.username.label("current_assignee_username"),
        KnowledgeItem.title.label("knowledge_title"),
        ApprovalWorkflow.steps.label("workflow_steps"),
        ApprovalWorkflow.name.label("workflow_name"),
    ).join(
        submitter, ApprovalRequest.submitter_id == submitter.id
    ).join(
        KnowledgeItem, ApprovalRequest.knowledge_id == KnowledgeItem.id
    ).join(
        ApprovalWorkflow, ApprovalRequest.workflow_id == ApprovalWorkflow.id
    ).outerjoin(
        current_assignee, ApprovalRequest.current_assignee_id == current_assignee.id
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
        # 模块 A：document_access 类型提取 access_type / classification / item_title
        auto_result = req.auto_check_result or {}
        qa_count = auto_result.get("qa_count") if isinstance(auto_result, dict) else None
        access_type = auto_result.get("access_type") if isinstance(auto_result, dict) else None
        doc_classification = auto_result.get("classification") if isinstance(auto_result, dict) else None
        doc_item_title = auto_result.get("item_title") if isinstance(auto_result, dict) else None

        items.append({
            "id": str(req.id),
            "ticket_id": _generate_ticket_id(str(req.id), req.created_at),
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
            "access_type": access_type,
            "doc_classification": doc_classification,
            "doc_item_title": doc_item_title,
            "current_assignee_id": str(req.current_assignee_id) if req.current_assignee_id else None,
            "current_assignee_name": row.current_assignee_name or row.current_assignee_username,
            "current_assignee_employee_no": row.current_assignee_employee_no,
            "created_at": to_utc_iso(req.created_at),
            "updated_at": to_utc_iso(req.updated_at),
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
                "created_at": to_utc_iso(qa.created_at),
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
    """获取审批请求关联的内容（供审批人查看）

    按 request_type 分流：
    - knowledge_item / document_access：返回知识条目完整内容
    - qa_pairs：返回待审批 QA 对列表 + 所属知识条目信息（仅作上下文展示）
    - qa_deletion：返回待删除 QA 对列表 + 所属知识条目信息（仅作上下文展示，不删除条目）
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # 查询知识条目 + 知识库名（qa_pairs / qa_deletion 也需要所属条目作为上下文）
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

    # qa_pairs / qa_deletion 类型：返回 QA 对列表 + 所属知识条目信息
    # 审批对象是 QA 对，知识条目仅作为上下文（不会删除知识条目）
    if approval_req.request_type in ("qa_pairs", "qa_deletion"):
        # qa_deletion 只查 pending_deletion 状态；qa_pairs 查关联的所有 QA 对
        if approval_req.request_type == "qa_deletion":
            qa_query = select(QAPair).where(
                QAPair.approval_request_id == request_id,
                QAPair.status == "pending_deletion",
            )
        else:
            qa_query = select(QAPair).where(
                QAPair.approval_request_id == request_id,
            )
        qa_result = await db.execute(qa_query.order_by(QAPair.created_at))
        qa_pairs = qa_result.scalars().all()
        return ApiResponse(data={
            "request_type": approval_req.request_type,
            "knowledge_item": {
                "id": str(item.id),
                "title": item.title,
                "kb_name": kb_name,
                "kb_id": str(item.kb_id),
                "version": item.version,
                "status": item.status,
                "file_type": item.file_type,
            },
            "qa_pairs": [
                {
                    "id": str(qa.id),
                    "knowledge_id": str(qa.knowledge_id),
                    "question": qa.question,
                    "answer": qa.answer,
                    "qa_type": qa.qa_type,
                    "quality_score": qa.quality_score,
                    "status": qa.status,
                    "created_at": to_utc_iso(qa.created_at),
                }
                for qa in qa_pairs
            ],
            "qa_count": len(qa_pairs),
        })

    # 其他类型（knowledge_item / document_access）：返回知识条目完整内容
    # Generate a short-lived file access token for the approver to preview the file
    file_url = None
    if item.file_path:
        try:
            file_token = create_file_access_token(uuid.UUID(current_user["user_id"]))
            file_url = f"/api/v1/knowledge/items/{item.id}/file?token={file_token}"
        except Exception:
            file_url = f"/api/v1/knowledge/items/{item.id}/file"

    return ApiResponse(data={
        "id": str(item.id),
        "title": item.title,
        "content": item.content,
        "file_type": item.file_type,
        "file_size": item.file_size,
        "file_url": file_url,
        "kb_name": kb_name,
        "kb_id": str(item.kb_id),
        "version": item.version,
        "status": item.status,
        "tags": item.tags or [],
        "created_at": to_utc_iso(item.created_at),
        "updated_at": to_utc_iso(item.updated_at),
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

    Task 10.3: 校验当前用户是 current_assignee_id 或在 approval_assignees 中，否则 403；
    推进步骤时根据 workflow.steps[next_step] 设置新 current_assignee_id 并重建 approval_assignees。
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

    # Task 10.3: 权限校验——必须是当前步骤审批人
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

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
        approval_req.current_assignee_id = None
        # 流程完成：清理全部 assignees
        await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))
        msg = "审批已通过（流程完成）"
        # Phase D: 根据 request_type 决定更新哪个对象的状态
        if approval_req.request_type == "qa_pairs":
            # QA 对批量审批：把所有关联 QAPair 置为 approved
            qa_result = await db.execute(
                select(QAPair).where(QAPair.approval_request_id == request_id)
            )
            approved_qa_ids = []
            for qa in qa_result.scalars().all():
                qa.status = "approved"
                approved_qa_ids.append(qa.id)
            # 触发 QA 对向量化（异步，不阻塞审批响应）
            if approved_qa_ids:
                _trigger_qa_vectorization(approval_req.knowledge_id, approved_qa_ids)
        elif approval_req.request_type == "qa_deletion":
            # QA 删除审批通过：批量删除所有关联的 pending_deletion 状态 QA 对
            # 仅删除 QA 对本身，不删除关联的知识条目
            qa_result = await db.execute(
                select(QAPair).where(
                    QAPair.approval_request_id == request_id,
                    QAPair.status == "pending_deletion",
                )
            )
            deleted_qa_count = 0
            for qa_to_delete in qa_result.scalars().all():
                await db.delete(qa_to_delete)
                deleted_qa_count += 1
            msg = f"审批已通过（流程完成），已删除 {deleted_qa_count} 个问答对"
        elif approval_req.request_type == "document_access":
            # 模块 A：文档访问审批通过，生成 30 分钟有效的 DocumentAccessToken
            from app.models.knowledge import DocumentAccessToken
            acr = approval_req.auto_check_result or {}
            access_type = acr.get("access_type", "preview")
            from datetime import timedelta
            token = DocumentAccessToken(
                request_id=approval_req.id,
                user_id=approval_req.submitter_id,
                knowledge_id=approval_req.knowledge_id,
                access_type=access_type,
                expires_at=datetime.utcnow() + timedelta(minutes=30),
                status="active",
            )
            db.add(token)
            msg = "访问审批已通过，已发放 30 分钟访问令牌"
            # 不修改 item.status（与 knowledge_item 类型不同）
        else:
            # 知识条目审批：更新 KnowledgeItem 状态
            try:
                item.status = transition_status(item.status, "approved")
            except InvalidTransitionError as e:
                raise HTTPException(status_code=409, detail=f"知识条目状态不允许审批通过: {e}")
            item.approved_by = uuid.UUID(current_user["user_id"])
            # 触发文档切片向量化（异步，不阻塞审批响应）
            _trigger_chunks_vectorization(approval_req.knowledge_id)
            # 触发知识图谱构建（异步，从 title+tags 抽取实体写入 Neo4j）
            _trigger_graph_build(item.id, item.title, getattr(item, "tags", None) or [])
    else:
        # 多步流转：保持 pending 状态
        approval_req.status = "pending"
        # Task 10.3: 解析下一步审批人并重建 assignees
        new_assignee_id, new_assignee_ids = await _resolve_next_assignees(
            db, steps, next_step, kb.tenant_id
        )
        approval_req.current_assignee_id = new_assignee_id
        await _rebuild_assignees(db, request_id, next_step, new_assignee_ids)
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
            "current_assignee_id": str(approval_req.current_assignee_id) if approval_req.current_assignee_id else None,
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
    """驳回审批

    Task 10.4: 校验当前用户是 current_assignee_id 或在 approval_assignees 中，否则 403。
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

    # Task 10.4: 权限校验——必须是当前步骤审批人
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    approval_req.status = "rejected"
    approval_req.current_assignee_id = None
    # 流程终止：清理全部 assignees
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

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
    elif approval_req.request_type == "qa_deletion":
        # QA 删除审批驳回：恢复关联 QA 对状态为 approved（取消删除标记）
        # 仅恢复 QA 对状态，不修改知识条目
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            qa.status = "approved"
            # 清除审批请求关联，避免后续混淆
            qa.approval_request_id = None
    else:
        # 知识条目审批：更新 KnowledgeItem 状态
        try:
            item.status = transition_status(item.status, "rejected")
        except InvalidTransitionError as e:
            raise HTTPException(status_code=409, detail=f"知识条目状态不允许驳回: {e}")

    await db.flush()
    return ApiResponse(message="审批已驳回")


@router.post("/{request_id}/delegate", response_model=ApiResponse)
async def delegate_approval(
    request_id: uuid.UUID,
    body: DelegateRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """转审：将当前审批任务转给其他用户

    Task 10.5:
    - 校验请求存在 + pending
    - 校验当前用户权限（is current_assignee or in assignees）
    - 校验 delegate_to_id 用户存在 + 同租户 + status=active
    - 更新 current_assignee_id = delegate_to_id
    - 重建 approval_assignees：仅保留 delegate_to_id
    - 写 ApprovalRecord(action="delegate", delegate_to_id, delegate_reason)
    """
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理")

    # S-5: 校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # 校验当前用户权限
    if not await _check_approver_permission(db, approval_req, current_user):
        raise HTTPException(status_code=403, detail="您不是当前步骤的审批人")

    # 解析并校验 delegate_to_id
    try:
        delegate_to_id = uuid.UUID(body.delegate_to_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="delegate_to_id 格式无效")

    current_user_id = uuid.UUID(current_user["user_id"])
    if delegate_to_id == current_user_id:
        raise HTTPException(status_code=400, detail="不能转审给自己")

    target_result = await db.execute(select(User).where(User.id == delegate_to_id))
    target_user = target_result.scalar_one_or_none()
    if not target_user:
        raise HTTPException(status_code=404, detail="目标用户不存在")
    if target_user.status != "active":
        raise HTTPException(status_code=400, detail="目标用户不可用")
    # 同租户校验（super_admin 可跨租户转审）
    if current_user.get("role") != "super_admin":
        user_tenant = current_user.get("tenant_id")
        if user_tenant is None or str(target_user.tenant_id) != str(user_tenant):
            raise HTTPException(status_code=403, detail="仅可转审给本租户用户")

    # 更新 current_assignee_id
    approval_req.current_assignee_id = delegate_to_id

    # 重建 approval_assignees：仅保留 delegate_to_id
    await _rebuild_assignees(db, request_id, approval_req.current_step, [delegate_to_id])

    # 写 ApprovalRecord
    record = ApprovalRecord(
        request_id=request_id,
        approver_id=current_user_id,
        step=approval_req.current_step,
        action="delegate",
        delegate_to_id=delegate_to_id,
        delegate_reason=body.reason,
    )
    db.add(record)

    await db.flush()
    return ApiResponse(message="转审成功", data={
        "request_id": str(approval_req.id),
        "current_assignee_id": str(delegate_to_id),
    })


class WithdrawRequest(BaseModel):
    comment: Optional[str] = None


@router.post("/{request_id}/withdraw", response_model=ApiResponse)
async def withdraw_request(
    request_id: uuid.UUID,
    data: WithdrawRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """撤回/终止审批请求（仅提交人可操作，仅 pending 状态可撤回）"""
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    if approval_req.status != "pending":
        raise HTTPException(status_code=400, detail="该审批已处理，无法撤回")
    # 仅提交人或 super_admin 可撤回
    if (approval_req.submitter_id != uuid.UUID(current_user["user_id"])
            and current_user.get("role") != "super_admin"):
        raise HTTPException(status_code=403, detail="仅提交人可撤回审批请求")

    approval_req.status = "withdrawn"
    approval_req.current_assignee_id = None
    # 清理审批人列表
    await db.execute(delete(ApprovalAssignee).where(ApprovalAssignee.request_id == request_id))

    record = ApprovalRecord(
        request_id=request_id,
        approver_id=uuid.UUID(current_user["user_id"]),
        step=approval_req.current_step,
        action="withdraw",
        comment=data.comment or "提交人撤回审批",
    )
    db.add(record)

    # 恢复关联 QA 对状态（如果是 QA 审批）
    if approval_req.request_type in ("qa_pairs", "qa_deletion"):
        qa_result = await db.execute(
            select(QAPair).where(QAPair.approval_request_id == request_id)
        )
        for qa in qa_result.scalars().all():
            if approval_req.request_type == "qa_deletion":
                # 删除审批撤回：恢复 QA 状态为 approved（取消删除标记）
                qa.status = "approved"
            else:
                # QA 审批撤回：恢复为 pending_review
                qa.status = "pending_review"
            # 清除审批请求关联
            qa.approval_request_id = None

    await db.flush()
    return ApiResponse(message="审批已撤回")


@router.get("/{request_id}/records", response_model=ApiResponse)
async def list_approval_records(
    request_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批记录列表

    Task 10.6: 返回审批记录列表（含审批人姓名+工号+动作+评论+时间），
    JOIN users 获取 approver 和 delegate_to 的姓名+工号，按 created_at 升序。
    """
    # 校验请求存在
    result = await db.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id))
    approval_req = result.scalar_one_or_none()
    if not approval_req:
        raise HTTPException(status_code=404, detail="审批请求不存在")

    # S-5: 租户校验
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == approval_req.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="审批请求不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    # JOIN users 获取 approver 和 delegate_to 的姓名+工号
    approver_user = aliased(User)
    delegate_user = aliased(User)
    query = select(
        ApprovalRecord,
        approver_user.display_name.label("approver_display"),
        approver_user.username.label("approver_username"),
        approver_user.employee_no.label("approver_employee_no"),
        delegate_user.display_name.label("delegate_to_display"),
        delegate_user.username.label("delegate_to_username"),
        delegate_user.employee_no.label("delegate_to_employee_no"),
    ).outerjoin(
        approver_user, ApprovalRecord.approver_id == approver_user.id
    ).outerjoin(
        delegate_user, ApprovalRecord.delegate_to_id == delegate_user.id
    ).where(
        ApprovalRecord.request_id == request_id
    ).order_by(ApprovalRecord.created_at.asc())

    records_result = await db.execute(query)
    rows = records_result.all()

    items = []
    for row in rows:
        record = row[0]
        approver_name = row.approver_display or row.approver_username
        delegate_to_name = None
        if row.delegate_to_display or row.delegate_to_username:
            delegate_to_name = row.delegate_to_display or row.delegate_to_username

        items.append({
            "id": str(record.id),
            "approver_id": str(record.approver_id),
            "approver_name": approver_name,
            "approver_employee_no": row.approver_employee_no,
            "step": record.step,
            "action": record.action,
            "comment": record.comment,
            "delegate_to_id": str(record.delegate_to_id) if record.delegate_to_id else None,
            "delegate_to_name": delegate_to_name,
            "delegate_to_employee_no": row.delegate_to_employee_no,
            "delegate_reason": record.delegate_reason,
            "created_at": to_utc_iso(record.created_at),
        })

    return ApiResponse(data={"items": items, "total": len(items)})


@router.get("/workflows", response_model=ApiResponse)
async def list_workflows(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取审批流配置

    Task 10.8: steps 中每个 step 追加 approvers: [{id, name, employee_no}]，
    通过 JOIN users 把 approver_ids 解析为用户详情。
    """
    query = select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active")
    # S-5: 非超管仅查看本租户审批流
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(ApprovalWorkflow.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
    result = await db.execute(query)
    workflows = result.scalars().all()

    # Task 10.8: 批量查询所有 steps 中引用的 approver_ids 对应用户
    all_user_ids: set[uuid.UUID] = set()
    for w in workflows:
        for step in (w.steps or []):
            for uid in (step.get("approver_ids") or []):
                try:
                    all_user_ids.add(uuid.UUID(str(uid)))
                except (ValueError, TypeError):
                    continue
    users_map: dict[str, dict] = {}
    if all_user_ids:
        users_result = await db.execute(select(User).where(User.id.in_(all_user_ids)))
        for u in users_result.scalars().all():
            users_map[str(u.id)] = {
                "id": str(u.id),
                "name": u.display_name or u.username,
                "employee_no": u.employee_no,
            }

    data = []
    for w in workflows:
        enriched_steps = []
        for step in (w.steps or []):
            step_dict = dict(step) if step else {}
            approver_ids = step_dict.get("approver_ids") or []
            step_dict["approvers"] = [
                users_map[str(uid)] for uid in approver_ids if str(uid) in users_map
            ]
            enriched_steps.append(step_dict)
        data.append({
            "id": str(w.id),
            "name": w.name,
            "steps": enriched_steps,
            "auto_rules": w.auto_rules,
        })
    return ApiResponse(data=data)


@router.post("/submit/{knowledge_id}", response_model=ApiResponse)
async def submit_for_approval(
    knowledge_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交知识条目审批

    Task 10.7: 提交时根据 workflow.steps 初始化 current_assignee_id 和 approval_assignees。
    若第一步是 auto，直接推进到第一个 manual step 并初始化其 assignees。
    """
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

    # Task 10.7: 确定初始步骤——跳过 auto 步骤，定位到第一个 manual step
    steps: list = list(workflow.steps) if (workflow and workflow.steps) else []
    initial_step = 0
    if steps:
        first_manual = _find_first_manual_step(steps)
        if first_manual >= 0:
            initial_step = first_manual

    # 创建审批请求
    approval_req = ApprovalRequest(
        workflow_id=workflow.id if workflow else None,
        knowledge_id=knowledge_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=initial_step,
        auto_check_result=auto_check,
    )
    db.add(approval_req)

    item.status = transition_status(item.status, "pending_review")
    await db.flush()

    # Task 10.7: 初始化当前步骤的 current_assignee_id 和 approval_assignees
    if steps:
        current_assignee_id, assignee_user_ids = await _resolve_next_assignees(
            db, steps, initial_step, kb.tenant_id
        )
        approval_req.current_assignee_id = current_assignee_id
        for uid in assignee_user_ids:
            db.add(ApprovalAssignee(
                request_id=approval_req.id,
                step=initial_step,
                user_id=uid,
            ))

    return ApiResponse(message="已提交审批", data={
        "request_id": str(approval_req.id),
        "auto_check": auto_check,
        "current_step": approval_req.current_step,
        "current_assignee_id": str(approval_req.current_assignee_id) if approval_req.current_assignee_id else None,
    })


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