"""
对话 API 接口
"""
import uuid
import json
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.database import get_db
from app.core.security import get_current_user
from app.models.chat import ChatSession, ChatMessage, ChatFeedback
from app.schemas import (
    ChatSessionCreate, ChatMessageRequest, ChatSessionResponse,
    ChatMessageResponse, ChatFeedbackCreate, ApiResponse
)
from app.core.logging import logger

router = APIRouter()


# ==================== 会话管理 ====================

@router.post("/sessions", response_model=ApiResponse)
async def create_session(
    data: ChatSessionCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """创建对话会话"""
    session = ChatSession(
        user_id=uuid.UUID(current_user["user_id"]),
        tenant_id=uuid.UUID(current_user["tenant_id"]) if current_user.get("tenant_id") else None,
        title=data.title or "新对话",
    )
    db.add(session)
    await db.flush()
    return ApiResponse(message="会话创建成功", data={"session_id": str(session.id)})


@router.get("/sessions", response_model=ApiResponse)
async def list_sessions(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取会话列表"""
    user_id = uuid.UUID(current_user["user_id"])
    query = select(ChatSession).where(ChatSession.user_id == user_id)
    count_query = select(func.count()).select_from(ChatSession).where(ChatSession.user_id == user_id)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(ChatSession.updated_at.desc())
    )
    sessions = result.scalars().all()

    return ApiResponse(data={
        "items": [ChatSessionResponse.model_validate(s).model_dump(mode="json") for s in sessions],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/sessions/{session_id}", response_model=ApiResponse)
async def get_session(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取会话详情及消息"""
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    messages_result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at)
    )
    messages = messages_result.scalars().all()

    return ApiResponse(data={
        "session": ChatSessionResponse.model_validate(session).model_dump(mode="json"),
        "messages": [ChatMessageResponse.model_validate(m).model_dump(mode="json") for m in messages],
    })


@router.delete("/sessions/{session_id}", response_model=ApiResponse)
async def delete_session(
    session_id: uuid.UUID,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """删除会话"""
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    await db.delete(session)
    return ApiResponse(message="会话已删除")


# ==================== 消息发送 ====================

@router.post("/sessions/{session_id}/messages")
async def send_message(
    session_id: uuid.UUID,
    data: ChatMessageRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """发送消息（SSE 流式响应）"""
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")

    # 保存用户消息
    user_msg = ChatMessage(
        session_id=session_id,
        role="user",
        content=data.content,
    )
    db.add(user_msg)
    session.message_count = (session.message_count or 0) + 1
    await db.flush()

    # 构建对话历史
    history_result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.desc()).limit(10)
    )
    history = history_result.scalars().all()
    history.reverse()

    # 模拟 RAG 检索
    retrieved_docs = await retrieve_relevant_docs(data.content, db)

    # 流式生成回复
    async def generate_stream():
        import time
        import asyncio

        # 思考阶段
        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'knowledge_qa'})}\n\n"
        await asyncio.sleep(0.3)

        # 检索阶段
        yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'sources_count': len(retrieved_docs)})}\n\n"
        await asyncio.sleep(0.3)

        # 生成回答（模拟流式输出）
        sources = [{"title": d["title"], "chunk_id": d["id"], "relevance_score": d["score"]} for d in retrieved_docs]

        response_text = await generate_response(data.content, retrieved_docs, history)
        tokens = list(response_text)
        for i, token in enumerate(tokens):
            yield f"event: token\ndata: {json.dumps({'content': token, 'index': i})}\n\n"
            await asyncio.sleep(0.02)

        # 保存助手消息
        assistant_msg = ChatMessage(
            session_id=session_id,
            role="assistant",
            content=response_text,
            sources=sources,
            intent="knowledge_qa",
            tokens_used=len(tokens),
            latency_ms=1200,
        )
        db.add(assistant_msg)
        session.message_count = (session.message_count or 0) + 1
        await db.flush()

        yield f"event: done\ndata: {json.dumps({'message_id': str(assistant_msg.id), 'sources': sources, 'tokens_used': len(tokens), 'latency_ms': 1200})}\n\n"

    return StreamingResponse(generate_stream(), media_type="text/event-stream")


# ==================== 反馈 ====================

@router.post("/feedback", response_model=ApiResponse)
async def submit_feedback(
    data: ChatFeedbackCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交对话反馈"""
    feedback = ChatFeedback(
        message_id=data.message_id,
        user_id=uuid.UUID(current_user["user_id"]),
        rating=data.rating,
        is_helpful=data.is_helpful,
        correction=data.correction,
        comment=data.comment,
    )
    db.add(feedback)
    await db.flush()
    return ApiResponse(message="反馈已提交")


@router.get("/history", response_model=ApiResponse)
async def get_chat_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取对话历史"""
    user_id = uuid.UUID(current_user["user_id"])
    query = select(ChatMessage).join(ChatSession).where(ChatSession.user_id == user_id)
    count_query = select(func.count()).select_from(ChatMessage).join(ChatSession).where(ChatSession.user_id == user_id)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.order_by(ChatMessage.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    messages = result.scalars().all()

    return ApiResponse(data={
        "items": [ChatMessageResponse.model_validate(m).model_dump(mode="json") for m in messages],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


# ==================== RAG 辅助函数 ====================

async def retrieve_relevant_docs(query: str, db: AsyncSession) -> list:
    """检索相关文档（简化版关键词匹配）"""
    from app.models.knowledge import KnowledgeItem, DocumentChunk
    result = await db.execute(
        select(DocumentChunk).where(DocumentChunk.content.ilike(f"%{query[:20]}%")).limit(5)
    )
    chunks = result.scalars().all()

    if not chunks:
        result = await db.execute(select(DocumentChunk).limit(3))
        chunks = result.scalars().all()

    docs = []
    for chunk in chunks[:5]:
        docs.append({
            "id": str(chunk.id),
            "title": f"文档片段 #{chunk.chunk_index}",
            "content": chunk.content[:200],
            "score": 0.8,
        })
    return docs


async def generate_response(query: str, docs: list, history: list) -> str:
    """生成回复（简化版，实际应调用 LLM）"""
    if not docs:
        return "抱歉，我暂时没有找到与您问题相关的知识。请尝试换个方式提问，或者联系管理员补充相关知识。"

    top_doc = docs[0]
    return f'根据知识库中的相关内容，关于您的问题\u201c{query[:30]}\u201d...，我找到了以下信息：\n\n{top_doc["content"][:300]}\n\n这来自于知识库中的相关文档。如果您需要更详细的信息，请告诉我具体想了解哪方面。'