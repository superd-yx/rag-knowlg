"""
知识库管理 API
"""
import uuid
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.knowledge import KnowledgeBase, KnowledgeItem, DocumentChunk, QAPair
from app.models.user import User
from app.schemas import (
    KnowledgeBaseCreate, KnowledgeBaseUpdate, KnowledgeBaseResponse,
    KnowledgeItemCreate, KnowledgeItemUpdate, KnowledgeItemResponse,
    QAPairResponse, ApiResponse, PaginatedResponse
)

router = APIRouter()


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
    query = select(KnowledgeBase)
    if status:
        query = query.where(KnowledgeBase.status == status)

    count_query = select(func.count()).select_from(KnowledgeBase)
    if status:
        count_query = count_query.where(KnowledgeBase.status == status)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeBase.created_at.desc()))
    bases = result.scalars().all()

    return ApiResponse(data={
        "items": [KnowledgeBaseResponse.model_validate(b).model_dump(mode="json") for b in bases],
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
    kb = KnowledgeBase(
        name=data.name,
        description=data.description,
        category=data.category,
        chunk_strategy=data.chunk_strategy,
        embedding_model=data.embedding_model,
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
    query = select(KnowledgeItem)
    count_base = select(func.count()).select_from(KnowledgeItem)
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)
        count_base = count_base.where(KnowledgeItem.kb_id == kb_id)
    if status:
        query = query.where(KnowledgeItem.status == status)
        count_base = count_base.where(KnowledgeItem.status == status)

    total = (await db.execute(count_base)).scalar()
    result = await db.execute(query.offset((page - 1) * page_size).limit(page_size).order_by(KnowledgeItem.created_at.desc()))
    items = result.scalars().all()

    return ApiResponse(data={
        "items": [KnowledgeItemResponse.model_validate(i).model_dump(mode="json") for i in items],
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
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == data.kb_id))
    kb = kb_result.scalar_one_or_none()
    if kb:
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

    update_data = data.model_dump(exclude_unset=True)
    for key, value in update_data.items():
        setattr(item, key, value)
    item.version += 1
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
        status="draft",
    )
    db.add(item)
    await db.flush()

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
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取问答对列表"""
    query = select(QAPair)
    count_base = select(func.count()).select_from(QAPair)
    if knowledge_id:
        query = query.where(QAPair.knowledge_id == knowledge_id)
        count_base = count_base.where(QAPair.knowledge_id == knowledge_id)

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

    if not item.content:
        raise HTTPException(status_code=400, detail="知识条目内容为空")

    # 获取切片
    chunks_result = await db.execute(
        select(DocumentChunk).where(DocumentChunk.knowledge_id == item_id).order_by(DocumentChunk.chunk_index)
    )
    chunks = chunks_result.scalars().all()

    # 简单问答对生成（基于内容拆分）
    generated_count = 0
    for chunk in chunks:
        # 基于切片内容生成简单问答对
        qa = QAPair(
            knowledge_id=item_id,
            question=f"关于 {item.title} 的内容摘要",
            answer=chunk.content[:500],
            qa_type="factual",
            quality_score=0.7,
            source_chunk_id=chunk.id,
            status="pending_review",
        )
        db.add(qa)
        generated_count += 1

    await db.flush()
    return ApiResponse(message=f"已生成 {generated_count} 个问答对", data={"generated_count": generated_count})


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
    )
    if kb_id:
        query = query.where(KnowledgeItem.kb_id == kb_id)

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