"""
知识库管理 API
"""
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from sqlalchemy.orm import aliased
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.knowledge import KnowledgeBase, KnowledgeItem, DocumentChunk, QAPair
from app.models.approval import ApprovalWorkflow, ApprovalRequest
from app.models.user import User
from app.schemas import (
    KnowledgeBaseCreate, KnowledgeBaseUpdate, KnowledgeBaseResponse,
    KnowledgeItemCreate, KnowledgeItemUpdate, KnowledgeItemResponse,
    QAPairResponse, QAPairCreate, QAPairBatchImport, QAPairUpdate,
    ApiResponse, PaginatedResponse
)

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


# ==================== 知识库 CRUD ====================

@router.get("/bases", response_model=ApiResponse)
async def list_knowledge_bases(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识库列表"""
    creator = aliased(User)
    query = select(
        KnowledgeBase,
        creator.username.label("created_by_username"),
        creator.display_name.label("created_by_display"),
    ).outerjoin(creator, KnowledgeBase.created_by == creator.id)
    if status:
        query = query.where(KnowledgeBase.status == status)

    count_query = select(func.count()).select_from(KnowledgeBase)
    if status:
        count_query = count_query.where(KnowledgeBase.status == status)

    # S-5: 非超管只能查看本租户知识库
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_query = count_query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        # 无租户的非超管返回空集
        query = query.where(False)
        count_query = count_query.where(False)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeBase.created_at.desc()))
    rows = result.all()

    items = []
    for row in rows:
        kb = row[0]
        created_by_name = f"{row.created_by_display} {row.created_by_username}" if row.created_by_display else (row.created_by_username or None)
        items.append({
            "id": str(kb.id),
            "name": kb.name,
            "description": kb.description,
            "category": kb.category,
            "chunk_strategy": kb.chunk_strategy,
            "status": kb.status,
            "doc_count": kb.doc_count,
            "chunk_count": kb.chunk_count,
            "created_by_name": created_by_name,
            "created_at": kb.created_at.isoformat() if kb.created_at else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/bases", response_model=ApiResponse)
async def create_knowledge_base(
    data: KnowledgeBaseCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建知识库"""
    # S-5: 必须有所属租户
    if not current_user.get("tenant_id"):
        raise HTTPException(status_code=403, detail="当前用户无所属租户，无法创建知识库")
    kb = KnowledgeBase(
        tenant_id=uuid.UUID(current_user["tenant_id"]),
        name=data.name,
        description=data.description,
        category=data.category,
        chunk_strategy=data.chunk_strategy,
        embedding_model=data.embedding_model,
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(kb)
    await db.flush()
    return ApiResponse(message="知识库创建成功", data={"id": str(kb.id)})


@router.get("/bases/{kb_id}", response_model=ApiResponse)
async def get_knowledge_base(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识库详情"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)
    return ApiResponse(data=KnowledgeBaseResponse.model_validate(kb).model_dump(mode="json"))


@router.put("/bases/{kb_id}", response_model=ApiResponse)
async def update_knowledge_base(
    kb_id: uuid.UUID,
    data: KnowledgeBaseUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新知识库"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(kb, key, value)
    await db.flush()
    return ApiResponse(message="知识库更新成功")


@router.delete("/bases/{kb_id}", response_model=ApiResponse)
async def delete_knowledge_base(
    kb_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识库"""
    result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)
    await db.delete(kb)
    return ApiResponse(message="知识库已删除")


# ==================== 知识条目 CRUD ====================

@router.get("/items", response_model=ApiResponse)
async def list_knowledge_items(
    kb_id: Optional[uuid.UUID] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    status: Optional[str] = None,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识条目列表"""
    creator = aliased(User)
    updater = aliased(User)
    approver = aliased(User)

    query = select(
        KnowledgeItem,
        creator.username.label("created_by_username"),
        creator.display_name.label("created_by_display"),
        updater.username.label("updated_by_username"),
        updater.display_name.label("updated_by_display"),
        approver.username.label("approved_by_username"),
        approver.display_name.label("approved_by_display"),
    ).outerjoin(creator, KnowledgeItem.created_by == creator.id
    ).outerjoin(updater, KnowledgeItem.updated_by == updater.id
    ).outerjoin(approver, KnowledgeItem.approved_by == approver.id
    ).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id)

    count_base = select(func.count()).select_from(KnowledgeItem).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)
        count_base = count_base.where(KnowledgeItem.kb_id == kb_id)
    if status:
        query = query.where(KnowledgeItem.status == status)
        count_base = count_base.where(KnowledgeItem.status == status)

    # S-5: 非超管仅查看本租户知识条目
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeItem.created_at.desc()))
    rows = result.all()

    items = []
    for row in rows:
        item = row[0]
        created_by_name = f"{row.created_by_display} {row.created_by_username}" if row.created_by_display else (row.created_by_username or None)
        updated_by_name = f"{row.updated_by_display} {row.updated_by_username}" if row.updated_by_display else (row.updated_by_username or None)
        approved_by_name = f"{row.approved_by_display} {row.approved_by_username}" if row.approved_by_display else (row.approved_by_username or None)

        items.append({
            "id": str(item.id),
            "kb_id": str(item.kb_id),
            "title": item.title,
            "content": item.content,
            "content_type": item.content_type,
            "file_type": item.file_type,
            "file_size": item.file_size,
            "tags": item.tags or [],
            "status": item.status,
            "version": item.version,
            "created_by_name": created_by_name,
            "updated_by_name": updated_by_name,
            "approved_by_name": approved_by_name,
            "created_at": item.created_at.isoformat() if item.created_at else None,
            "updated_at": item.updated_at.isoformat() if item.updated_at else None,
        })

    return ApiResponse(data={
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/items", response_model=ApiResponse)
async def create_knowledge_item(
    data: KnowledgeItemCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建知识条目（手动录入）"""
    # S-5: 先校验目标知识库的租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == data.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    item = KnowledgeItem(
        kb_id=data.kb_id,
        title=data.title,
        content=data.content,
        content_type=data.content_type or "manual",
        tags=data.tags,
        extra_meta=data.extra_meta,
        created_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(item)
    await db.flush()

    # 更新知识库文档计数
    kb.doc_count = (kb.doc_count or 0) + 1

    return ApiResponse(message="知识条目创建成功", data={"id": str(item.id)})


@router.get("/items/{item_id}", response_model=ApiResponse)
async def get_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取知识条目详情"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    return ApiResponse(data=KnowledgeItemResponse.model_validate(item).model_dump(mode="json"))


@router.put("/items/{item_id}", response_model=ApiResponse)
async def update_knowledge_item(
    item_id: uuid.UUID,
    data: KnowledgeItemUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新知识条目"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(item, key, value)
    item.version += 1
    item.updated_by = uuid.UUID(current_user["user_id"])
    await db.flush()
    return ApiResponse(message="知识条目更新成功")


@router.delete("/items/{item_id}", response_model=ApiResponse)
async def delete_knowledge_item(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除知识条目"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    await db.delete(item)
    return ApiResponse(message="知识条目已删除")


# ==================== 文档上传 ====================

@router.post("/bases/{kb_id}/upload", response_model=ApiResponse)
async def upload_document(
    kb_id: uuid.UUID,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传文档到知识库"""
    # 验证知识库存在
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    # S-5: 租户归属校验
    _check_tenant_access(kb.tenant_id, current_user)

    # 验证文件扩展名
    from app.core.config import settings
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in settings.ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail=f"不支持的文件类型: {ext}")

    # 读取文件内容
    content_bytes = await file.read()
    if len(content_bytes) > settings.MAX_UPLOAD_SIZE:
        raise HTTPException(status_code=400, detail="文件大小超过限制(50MB)")

    # 解析文档内容
    text_content = await parse_document_content(content_bytes, ext, file.filename)

    # 创建知识条目
    item = KnowledgeItem(
        kb_id=kb_id,
        title=file.filename,
        content=text_content,
        content_type="document",
        file_type=ext,
        file_path=file.filename,
        file_size=len(content_bytes),
        created_by=uuid.UUID(current_user["user_id"]),
        status="pending_review",
    )
    db.add(item)
    await db.flush()

    # 自动创建审批请求
    wf_result = await db.execute(select(ApprovalWorkflow).limit(1))
    workflow = wf_result.scalar_one_or_none()
    if workflow:
        approval_req = ApprovalRequest(
            workflow_id=workflow.id,
            knowledge_id=item.id,
            submitter_id=uuid.UUID(current_user["user_id"]),
            status="pending",
            current_step=1,
        )
        db.add(approval_req)

    # 切片处理
    chunks = chunk_document(text_content, kb.chunk_strategy)
    for i, chunk_text in enumerate(chunks):
        chunk = DocumentChunk(
            knowledge_id=item.id,
            chunk_index=i,
            content=chunk_text,
            token_count=len(chunk_text),
        )
        db.add(chunk)

    kb.doc_count = (kb.doc_count or 0) + 1
    kb.chunk_count = (kb.chunk_count or 0) + len(chunks)
    await db.flush()

    return ApiResponse(
        message="文档上传成功",
        data={
            "item_id": str(item.id),
            "chunk_count": len(chunks),
            "file_size": len(content_bytes),
        }
    )


# ==================== 问答对 ====================

@router.get("/qa-pairs", response_model=ApiResponse)
async def list_qa_pairs(
    knowledge_id: Optional[uuid.UUID] = None,
    kb_id: Optional[uuid.UUID] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取问答对列表"""
    query = select(QAPair).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(QAPair).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if knowledge_id:
        query = query.where(QAPair.knowledge_id == knowledge_id)
        count_base = count_base.where(QAPair.knowledge_id == knowledge_id)
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)
        count_base = count_base.where(KnowledgeItem.kb_id == kb_id)

    # S-5: 非超管仅查看本租户问答对
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(QAPair.created_at.desc()))
    pairs = result.scalars().all()

    return ApiResponse(data={
        "items": [QAPairResponse.model_validate(p).model_dump(mode="json") for p in pairs],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/items/{item_id}/qa-pairs/generate", response_model=ApiResponse)
async def generate_qa_pairs(
    item_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """为知识条目生成问答对"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == item_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if not item.content:
        raise HTTPException(status_code=400, detail="知识条目内容为空")

    # 获取切片
    chunks_result = await db.execute(
        select(DocumentChunk).where(DocumentChunk.knowledge_id == item_id).order_by(DocumentChunk.chunk_index)
    )
    chunks = chunks_result.scalars().all()

    # 使用QAGenerator生成高质量问答对
    from app.rag.qa_generator import qa_generator
    generated_count = 0
    for chunk in chunks:
        metadata = {"title": item.title}
        pairs = await qa_generator.generate_qa_pairs(chunk.content, metadata)
        for pair in pairs:
            qa = QAPair(
                knowledge_id=item_id,
                question=pair["question"],
                answer=pair["answer"],
                qa_type='auto',
                quality_score=pair.get("quality_score", 0.7),
                source_chunk_id=chunk.id,
                status="pending_review",
            )
            db.add(qa)
            generated_count += 1

    await db.flush()
    return ApiResponse(message=f"已生成 {generated_count} 个问答对", data={"generated_count": generated_count})


@router.post("/qa-pairs", response_model=ApiResponse)
async def create_qa_pair(
    data: QAPairCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """手动创建问答对"""
    # 验证知识条目存在
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == data.knowledge_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    qa = QAPair(
        knowledge_id=data.knowledge_id,
        question=data.question,
        answer=data.answer,
        qa_type=data.qa_type or "manual",
        quality_score=0.8,
        status="pending_review",
    )
    db.add(qa)
    await db.flush()
    return ApiResponse(message="问答对创建成功", data={"id": str(qa.id)})


@router.post("/qa-pairs/batch", response_model=ApiResponse)
async def batch_import_qa_pairs(
    data: QAPairBatchImport,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量导入问答对"""
    result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == data.knowledge_id))
    item = result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    # S-5: 通过所属知识库校验租户归属
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识条目不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    count = 0
    for pair in data.pairs:
        qa = QAPair(
            knowledge_id=data.knowledge_id,
            question=pair.question,
            answer=pair.answer,
            qa_type='manual',
            quality_score=0.8,
            status="pending_review",
        )
        db.add(qa)
        count += 1

    await db.flush()
    return ApiResponse(message=f"成功导入 {count} 个问答对", data={"imported_count": count})


@router.put("/qa-pairs/{qa_id}", response_model=ApiResponse)
async def update_qa_pair(
    qa_id: uuid.UUID,
    data: QAPairUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新问答对"""
    result = await db.execute(select(QAPair).where(QAPair.id == qa_id))
    qa = result.scalar_one_or_none()
    if not qa:
        raise HTTPException(status_code=404, detail="问答对不存在")
    # S-5: 通过所属知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == qa.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="问答对不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="问答对不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    if data.question is not None:
        qa.question = data.question
    if data.answer is not None:
        qa.answer = data.answer
    if data.qa_type is not None:
        qa.qa_type = data.qa_type
    if data.status is not None:
        qa.status = data.status

    await db.commit()
    return ApiResponse(message="问答对更新成功")


@router.delete("/qa-pairs/{qa_id}", response_model=ApiResponse)
async def delete_qa_pair(
    qa_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除问答对"""
    result = await db.execute(select(QAPair).where(QAPair.id == qa_id))
    qa = result.scalar_one_or_none()
    if not qa:
        raise HTTPException(status_code=404, detail="问答对不存在")
    # S-5: 通过所属知识条目→知识库校验租户归属
    item_result = await db.execute(select(KnowledgeItem).where(KnowledgeItem.id == qa.knowledge_id))
    item = item_result.scalar_one_or_none()
    if not item:
        raise HTTPException(status_code=404, detail="问答对不存在")
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="问答对不存在")
    _check_tenant_access(kb.tenant_id, current_user)

    await db.delete(qa)
    await db.commit()
    return ApiResponse(message="问答对删除成功")


@router.post("/qa-pairs/batch-delete", response_model=ApiResponse)
async def batch_delete_qa_pairs(
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量删除问答对"""
    ids = data.get("ids", [])
    if not ids:
        raise HTTPException(status_code=400, detail="请提供要删除的问答对ID列表")
    # S-5: 通过知识条目→知识库过滤本租户的问答对
    query = select(QAPair).where(QAPair.id.in_([uuid.UUID(i) for i in ids])).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        # 非超管无租户：禁止删除任何记录
        return ApiResponse(message="成功删除 0 个问答对", data={"deleted_count": 0})
    result = await db.execute(query)
    pairs = result.scalars().all()
    for pair in pairs:
        await db.delete(pair)
    await db.commit()
    return ApiResponse(message=f"成功删除 {len(pairs)} 个问答对", data={"deleted_count": len(pairs)})


@router.get("/qa-pairs/search", response_model=ApiResponse)
async def search_qa_pairs(
    keyword: str = Query(..., min_length=1),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """搜索问答对"""
    query = select(QAPair).where(
        (QAPair.question.ilike(f"%{keyword}%")) | (QAPair.answer.ilike(f"%{keyword}%"))
    ).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    count_base = select(func.count()).select_from(QAPair).where(
        (QAPair.question.ilike(f"%{keyword}%")) | (QAPair.answer.ilike(f"%{keyword}%"))
    ).join(
        KnowledgeItem, QAPair.knowledge_id == KnowledgeItem.id
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )

    # S-5: 非超管仅搜索本租户问答对
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
        count_base = count_base.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)
        count_base = count_base.where(False)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(QAPair.ask_count.desc()))
    pairs = result.scalars().all()

    return ApiResponse(data={
        "items": [QAPairResponse.model_validate(p).model_dump(mode="json") for p in pairs],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/search", response_model=ApiResponse)
async def search_knowledge(
    keyword: str = Query(..., min_length=1),
    kb_id: Optional[uuid.UUID] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=50),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """知识搜索（关键词）"""
    query = select(KnowledgeItem).where(
        KnowledgeItem.title.ilike(f"%{keyword}%") | KnowledgeItem.content.ilike(f"%{keyword}%")
    ).join(
        KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
    )
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)

    # S-5: 非超管仅搜索本租户知识条目
    user_tenant = _user_tenant_filter(current_user)
    if user_tenant is not None:
        query = query.where(KnowledgeBase.tenant_id == user_tenant)
    elif current_user.get("role") != "super_admin":
        query = query.where(False)

    total = (await db.execute(select(func.count()).select_from(query.subquery()))).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size))
    items = result.scalars().all()

    return ApiResponse(data={
        "items": [KnowledgeItemResponse.model_validate(i).model_dump(mode="json") for i in items],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 辅助函数 ====================

async def parse_document_content(content_bytes: bytes, ext: str, filename: str) -> str:
    """解析文档内容为文本"""
    import io
    try:
        if ext == "pdf":
            import fitz
            doc = fitz.open(stream=content_bytes, filetype="pdf")
            text = "\n".join([page.get_text() for page in doc])
            doc.close()
            return text
        elif ext in ("docx", "doc"):
            from docx import Document
            doc = Document(io.BytesIO(content_bytes))
            return "\n".join([p.text for p in doc.paragraphs])
        elif ext in ("xlsx", "xls"):
            from openpyxl import load_workbook
            wb = load_workbook(io.BytesIO(content_bytes), data_only=True)
            texts = []
            for sheet in wb.worksheets:
                texts.append(f"## Sheet: {sheet.title}")
                for row in sheet.iter_rows(values_only=True):
                    texts.append(" | ".join([str(c) if c is not None else "" for c in row]))
            return "\n".join(texts)
        elif ext in ("txt", "csv"):
            return content_bytes.decode("utf-8", errors="ignore")
        else:
            return f"[二进制文件: {filename}]"
    except Exception as e:
        return f"[解析失败: {filename}, 错误: {str(e)}]"


def chunk_document(text: str, strategy: str = "default") -> list:
    """文档切片"""
    CHUNK_STRATEGIES = {
        "sop": {"chunk_size": 800, "chunk_overlap": 150},
        "technical_spec": {"chunk_size": 1000, "chunk_overlap": 200},
        "regulation": {"chunk_size": 600, "chunk_overlap": 100},
        "default": {"chunk_size": 800, "chunk_overlap": 150},
    }
    config = CHUNK_STRATEGIES.get(strategy, CHUNK_STRATEGIES["default"])
    chunk_size = config["chunk_size"]
    overlap = config["chunk_overlap"]

    chunks = []
    start = 0
    while start < len(text):
        end = min(start + chunk_size, len(text))
        chunks.append(text[start:end])
        if end >= len(text):
            break
        start = end - overlap
    return chunks