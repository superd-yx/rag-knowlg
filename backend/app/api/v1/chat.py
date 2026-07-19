"""
对话 API 接口
"""
import uuid
import json
import time
import hashlib
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, get_redis
from app.models.chat import ChatSession, ChatMessage, ChatFeedback, HotQuestion
from app.schemas import (
    ChatSessionCreate, ChatMessageRequest, ChatSessionResponse,
    ChatMessageResponse, ChatFeedbackCreate, ChatSessionUpdate, ApiResponse
)
from app.core.logging import logger
from app.rag.retriever import HybridRetriever
from app.rag.generator import generator

router = APIRouter()


def _check_session_owner(session, current_user):
    """S-5: 会话归属校验，越权返回 404（不泄露存在性）"""
    if current_user.get("role") == "super_admin":
        return
    if session.user_id != uuid.UUID(current_user["user_id"]):
        raise HTTPException(status_code=404, detail="会话不存在")


async def _knowledge_fingerprint(db: AsyncSession, tenant_id: Optional[uuid.UUID]) -> str:
    """计算租户知识库版本指纹：MAX(updated_at) + 总 chunk 数

    知识库变更时指纹变化，自动失效缓存。
    super_admin（tenant_id 为 None）查全库。
    KnowledgeItem 无 tenant_id 字段，通过 JOIN KnowledgeBase 过滤租户。
    """
    from app.models.knowledge import KnowledgeItem, KnowledgeBase, DocumentChunk
    from sqlalchemy import select, func
    item_q = select(func.max(KnowledgeItem.updated_at), func.count()).select_from(KnowledgeItem)
    chunk_q = select(func.count()).select_from(DocumentChunk)
    if tenant_id is not None:
        # KnowledgeItem.tenant_id 在 KnowledgeBase 上，需 JOIN
        item_q = item_q.join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
        chunk_q = chunk_q.join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
    item_row = (await db.execute(item_q)).one()
    chunk_count = (await db.execute(chunk_q)).scalar() or 0
    max_updated = item_row[0].isoformat() if item_row[0] else "none"
    return f"{max_updated}_{chunk_count}"


def _cache_key(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str) -> str:
    """构造 Redis 缓存 key: chat:answer:{tenant_id}:{sha256(query+fingerprint)}"""
    tid = str(tenant_id) if tenant_id else "global"
    digest = hashlib.sha256(f"{query}|{fingerprint}".encode("utf-8")).hexdigest()[:32]
    return f"chat:answer:{tid}:{digest}"


async def _get_cached_answer(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str) -> Optional[dict]:
    """从 Redis 读取缓存的答案；未命中返回 None"""
    try:
        redis = await get_redis()
        key = _cache_key(tenant_id, query, fingerprint)
        raw = await redis.get(key)
        if raw:
            import json as _json
            return _json.loads(raw)
    except Exception as e:
        logger.warning(f"读取答案缓存失败: {e}")
    return None


async def _set_cached_answer(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str, data: dict, ttl: int) -> None:
    """写入答案缓存到 Redis"""
    try:
        redis = await get_redis()
        key = _cache_key(tenant_id, query, fingerprint)
        import json as _json
        await redis.set(key, _json.dumps(data, ensure_ascii=False), ex=ttl)
    except Exception as e:
        logger.warning(f"写入答案缓存失败: {e}")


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
    # S-5: 会话归属校验
    _check_session_owner(session, current_user)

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
    # S-5: 会话归属校验
    _check_session_owner(session, current_user)
    await db.delete(session)
    return ApiResponse(message="会话已删除")


@router.put("/sessions/{session_id}", response_model=ApiResponse)
async def rename_session(
    session_id: uuid.UUID,
    data: ChatSessionUpdate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """重命名会话"""
    result = await db.execute(
        select(ChatSession).where(ChatSession.id == session_id)
    )
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    # S-5: 会话归属校验
    _check_session_owner(session, current_user)

    session.title = data.title
    await db.commit()
    return ApiResponse(message="会话重命名成功", data={"title": session.title})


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
    # S-5: 会话归属校验
    _check_session_owner(session, current_user)

    # 保存用户消息
    user_msg = ChatMessage(
        session_id=session_id,
        role="user",
        content=data.content,
    )
    db.add(user_msg)
    session.message_count = (session.message_count or 0) + 1
    # 首条消息自动命名会话
    if session.message_count == 1:
        session.title = data.content[:50]
    await db.flush()

    # 答案缓存：查询前先尝试命中
    tenant_id = session.tenant_id
    fingerprint = None
    cached = None
    if settings.CHAT_ANSWER_CACHE_ENABLED:
        fingerprint = await _knowledge_fingerprint(db, tenant_id)
        cached = await _get_cached_answer(tenant_id, data.content, fingerprint)

    if cached:
        # 缓存命中：跳过 RAG + LLM，直接流式回放缓存答案
        cached_answer = cached.get("answer", "")
        cached_sources = cached.get("sources", [])
        assistant_msg_id_cached = str(uuid.uuid4())

        async def replay_cached_stream():
            yield f"event: thinking\ndata: {json.dumps({'status': 'cache_hit', 'intent': 'knowledge_qa'})}\n\n"
            # 按字符块流式回放，前端体验接近真实流式
            chunk_size = 8
            for i in range(0, len(cached_answer), chunk_size):
                yield f"event: token\ndata: {json.dumps({'content': cached_answer[i:i+chunk_size], 'index': 0})}\n\n"
            # 保存 assistant 消息
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        id=assistant_msg_id_cached,
                        session_id=session_id,
                        role="assistant",
                        content=cached_answer,
                        sources=cached_sources,
                        intent="knowledge_qa",
                        tokens_used=len(cached_answer),
                        latency_ms=0,
                        ttft_ms=0,
                        rag_ms=0,
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                await save_session.commit()
            except Exception as e:
                logger.warning(f"保存缓存命中助手消息失败: {e}")
            yield f"event: done\ndata: {json.dumps({'message_id': assistant_msg_id_cached, 'sources': cached_sources, 'tokens_used': len(cached_answer), 'latency_ms': 0, 'ttft_ms': 0, 'rag_ms': 0, 'cache_hit': True})}\n\n"

        return StreamingResponse(replay_cached_stream(), media_type="text/event-stream")

    # 构建对话历史
    history_result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.desc()).limit(10)
    )
    history = history_result.scalars().all()
    history.reverse()

    # RAG 检索：向量 + 关键词混合检索（RRF 融合）
    rag_start = time.time()
    try:
        retrieved_docs = await HybridRetriever().retrieve(data.content, top_k=10)
    except Exception as e:
        logger.warning(f"RAG 检索失败: {e}")
        retrieved_docs = []
    rag_ms = int((time.time() - rag_start) * 1000)

    # 构建引用来源（供 SSE 推送与助手消息保存）
    # 使用 retriever 归一化后的 relevance_score，并透传 start_line/end_line
    sources = []
    for d in retrieved_docs:
        title = d.get("title")
        if not title:
            # 标记异常：retriever 应已通过 _enrich_content 补齐 title
            logger.warning(f"检索结果缺少 title，chunk_id={d.get('chunk_id')}")
            title = "未知文档"
        sources.append(
            {
                "title": title,
                "chunk_id": d.get("chunk_id") or d.get("id"),
                "content": d.get("content", ""),
                "chunk_index": d.get("chunk_index"),
                "relevance_score": d.get("relevance_score", d.get("score", 0.0)),
                "start_line": d.get("start_line"),
                "end_line": d.get("end_line"),
                "source": d.get("source", "document"),
            }
        )

    # 流式生成回复
    async def generate_stream():
        # 思考阶段（立即推送，无人工延迟）
        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'knowledge_qa'})}\n\n"

        # 检索阶段
        yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'sources_count': len(sources)})}\n\n"

        # 真流式生成：逐 chunk 推送 LLM 输出，首 token 即返回
        start_time = time.time()
        first_token_time = None
        full_response = ""
        history_dicts = [{"role": m.role, "content": m.content} for m in history]

        try:
            async for token_chunk in generator.generate_stream(
                data.content, sources, history_dicts
            ):
                if first_token_time is None:
                    first_token_time = time.time()
                full_response += token_chunk
                yield f"event: token\ndata: {json.dumps({'content': token_chunk, 'index': 0})}\n\n"
        except Exception as e:
            logger.warning(f"LLM 流式生成异常: {e}")
            if not full_response:
                full_response = "抱歉，回答生成失败，请稍后重试"
                yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"

        latency_ms = int((time.time() - start_time) * 1000)
        ttft_ms = int((first_token_time - start_time) * 1000) if first_token_time else latency_ms

        # 限制返回给前端的来源数为 RAG_FINAL_TOP_K（默认 3）
        sources_for_client = sources[:settings.RAG_FINAL_TOP_K]

        # 保存助手消息：使用独立 session（注入的 db 已随端点返回关闭）
        # 不持久化会导致点赞点踩 404、历史会话无 assistant 答案、对话历史缺失
        assistant_msg_id = str(uuid.uuid4())
        try:
            from app.core.database import async_session_factory
            async with async_session_factory() as save_session:
                assistant_msg = ChatMessage(
                    id=assistant_msg_id,
                    session_id=session_id,
                    role="assistant",
                    content=full_response,
                    sources=sources_for_client,
                    intent="knowledge_qa",
                    tokens_used=len(full_response),
                    latency_ms=latency_ms,
                    ttft_ms=ttft_ms,
                    rag_ms=rag_ms,
                )
                save_session.add(assistant_msg)
                # 更新会话消息计数
                sess_result = await save_session.execute(
                    select(ChatSession).where(ChatSession.id == session_id)
                )
                sess_obj = sess_result.scalar_one_or_none()
                if sess_obj:
                    sess_obj.message_count = (sess_obj.message_count or 0) + 1
                await save_session.commit()
        except Exception as e:
            logger.warning(f"保存助手消息失败: {e}")

        # 回写答案缓存
        if settings.CHAT_ANSWER_CACHE_ENABLED and fingerprint is not None and full_response:
            await _set_cached_answer(tenant_id, data.content, fingerprint, {
                "answer": full_response,
                "sources": sources_for_client,
            }, settings.CHAT_ANSWER_CACHE_TTL)

        yield f"event: done\ndata: {json.dumps({'message_id': assistant_msg_id, 'sources': sources_for_client, 'tokens_used': len(full_response), 'latency_ms': latency_ms, 'ttft_ms': ttft_ms, 'rag_ms': rag_ms})}\n\n"

    return StreamingResponse(generate_stream(), media_type="text/event-stream")


# ==================== 反馈 ====================

@router.post("/feedback", response_model=ApiResponse)
async def submit_feedback(
    data: ChatFeedbackCreate,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交对话反馈"""
    # S-5: 校验反馈目标消息所属会话归属当前用户
    msg_result = await db.execute(select(ChatMessage).where(ChatMessage.id == data.message_id))
    msg = msg_result.scalar_one_or_none()
    if not msg:
        raise HTTPException(status_code=404, detail="消息不存在")
    sess_result = await db.execute(select(ChatSession).where(ChatSession.id == msg.session_id))
    sess = sess_result.scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="消息不存在")
    _check_session_owner(sess, current_user)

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


# ==================== 热门问题 ====================

@router.get("/hot-questions", response_model=ApiResponse)
async def get_hot_questions(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取热门问题（按角色权限过滤）"""
    # 先从数据库查询
    result = await db.execute(
        select(HotQuestion)
        .where(HotQuestion.status == "active")
        .order_by(HotQuestion.sort_order)
        .limit(6)
    )
    questions = result.scalars().all()

    # 按角色过滤
    user_role = current_user.get("role", "viewer")
    filtered = []
    for q in questions:
        # role_scope 为空列表表示所有角色可见
        if not q.role_scope or user_role in q.role_scope:
            filtered.append({
                "id": str(q.id),
                "question": q.question,
                "category": q.category,
                "sort_order": q.sort_order,
            })

    # 若数据库无数据，返回默认制造业热门问题
    if not filtered:
        defaults = [
            "CNC数控机床日常维护要点有哪些？",
            "SMT贴片机常见故障如何排查？",
            "注塑成型工艺参数如何设置？",
            "设备故障诊断的标准流程是什么？",
            "制造业安全生产规范有哪些要求？",
            "如何提高生产线效率？",
        ]
        filtered = [
            {"id": f"default-{i}", "question": q, "category": "制造业通用", "sort_order": i}
            for i, q in enumerate(defaults)
        ]

    return ApiResponse(data={"items": filtered[:6]})