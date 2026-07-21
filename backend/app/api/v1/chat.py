"""
对话 API 接口
"""
import asyncio
import uuid
import json
import time
import hashlib
from typing import Optional, List
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func
from app.core.config import settings
from app.core.database import get_db
from app.core.security import get_current_user, get_redis
from app.models.chat import ChatSession, ChatMessage, ChatFeedback, HotQuestion
from app.models.knowledge import QueryCache
from app.schemas import (
    ChatSessionCreate, ChatMessageRequest, ChatSessionResponse,
    ChatMessageResponse, ChatFeedbackCreate, ChatSessionUpdate, ApiResponse
)
from app.core.logging import logger
from app.rag.retriever import HybridRetriever
from app.rag.generator import generator
from app.rag.embedding import embedding_manager
from app.metrics import (
    rag_ttft_seconds, chat_cache_hits_total, chat_messages_total,
    chat_cache_requests_total,
)

router = APIRouter()


# ==================== 对话链路追踪 ====================

class _TraceCollector:
    """对话链路追踪采集器：在 send_message 各节点前后记录耗时与状态

    所有写入操作用 try/except 包裹，失败仅记录 warning，不影响主对话流程。
    trace_id 串联一次请求的所有节点；status ∈ {success, failed, skipped}。
    """

    # 13 个必经数据节点定义：(node_name, node_label, node_order)
    NODE_DEFINITIONS = [
        ("session_check", "会话校验", 1),
        ("intent_recognition", "意图识别", 2),
        ("cache_exact", "精确缓存查询", 3),
        ("cache_semantic", "语义缓存查询", 4),
        ("query_rewrite", "查询改写", 5),
        ("embedding", "Query 向量化", 6),
        ("vector_search", "向量检索", 7),
        ("keyword_search", "关键词检索", 8),
        ("graph_search", "知识图谱检索", 9),
        ("rerank", "重排", 10),
        ("rag_retrieval", "RAG 检索汇总", 11),
        ("llm_generate", "LLM 流式生成", 12),
        ("persist", "持久化+缓存回写", 13),
    ]

    def __init__(self, session_id: uuid.UUID, tenant_id: Optional[uuid.UUID], user_id: Optional[uuid.UUID]):
        self.trace_id = uuid.uuid4()
        self.session_id = session_id
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.user_query: Optional[str] = None  # 由 send_message 设置（用户原始问题）
        self.intent: Optional[str] = None      # 由 send_message 设置（意图识别结果）
        self.records: List[dict] = []
        self._node_map = {name: (label, order) for name, label, order in self.NODE_DEFINITIONS}

    async def record(
        self,
        node_name: str,
        status: str,
        duration_ms: Optional[int] = None,
        error_message: Optional[str] = None,
        metadata: Optional[dict] = None,
    ):
        """记录一个节点（仅存内存，不立即写库）"""
        if node_name not in self._node_map:
            return
        label, order = self._node_map[node_name]
        self.records.append({
            "trace_id": self.trace_id,
            "session_id": self.session_id,
            "user_id": self.user_id,
            "tenant_id": self.tenant_id,
            "node_name": node_name,
            "node_label": label,
            "node_order": order,
            "status": status,
            "duration_ms": duration_ms,
            "error_message": error_message,
            "node_metadata": metadata,
            "user_query": self.user_query,
            "intent": self.intent,
        })

    async def flush(self, message_id: Optional[uuid.UUID] = None):
        """批量写入 chat_traces 表（独立 session，失败仅 warning）"""
        if not self.records:
            return
        try:
            from app.core.database import async_session_factory
            from app.models.chat import ChatTrace
            async with async_session_factory() as db:
                for rec in self.records:
                    if message_id is not None:
                        rec["message_id"] = message_id
                    db.add(ChatTrace(**rec))
                await db.commit()
        except Exception as e:
            logger.warning(f"[trace] 写入 chat_traces 失败: {e}")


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

    A1 优化：Redis 短 TTL 缓存（30s），避免每请求两次 DB 查询；异常时降级到 DB。
    """
    # A1: 先查 Redis 缓存
    cache_key = f"kb:fp:{tenant_id if tenant_id else 'global'}"
    try:
        redis = await get_redis()
        cached_fp = await redis.get(cache_key)
        if cached_fp:
            return cached_fp
    except Exception as e:
        logger.warning(f"读取 fingerprint 缓存失败: {e}")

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
    fp = f"{max_updated}_{chunk_count}"

    # A1: 写回 Redis 缓存（30s TTL，知识库变更后最长 30s 失效）
    try:
        redis = await get_redis()
        await redis.set(cache_key, fp, ex=30)
    except Exception as e:
        logger.warning(f"写入 fingerprint 缓存失败: {e}")
    return fp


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


def _negative_cache_key(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str) -> str:
    """A1: 构造负缓存 key: chat:neg:{tenant_id}:{sha256(query+fingerprint)}

    与精确缓存 key 区分（chat:answer:* vs chat:neg:*），避免命名空间冲突。
    """
    tid = str(tenant_id) if tenant_id else "global"
    digest = hashlib.sha256(f"{query}|{fingerprint}".encode("utf-8")).hexdigest()[:32]
    return f"chat:neg:{tid}:{digest}"


async def _get_negative_cache(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str) -> bool:
    """A1: 查询负缓存标记。命中返回 True（表示近期该 query 已被标记为 miss），未命中返回 False"""
    try:
        redis = await get_redis()
        key = _negative_cache_key(tenant_id, query, fingerprint)
        return bool(await redis.exists(key))
    except Exception as e:
        logger.warning(f"读取负缓存失败: {e}")
        return False


async def _set_negative_cache(tenant_id: Optional[uuid.UUID], query: str, fingerprint: str, ttl: int) -> None:
    """A1: 写入负缓存标记。RAG 召回为空或 LLM 异常时调用，TTL 内相同 query 直接返回降级响应"""
    try:
        redis = await get_redis()
        key = _negative_cache_key(tenant_id, query, fingerprint)
        await redis.set(key, "1", ex=ttl)
    except Exception as e:
        logger.warning(f"写入负缓存失败: {e}")


async def _get_tenant_cache_threshold(db: AsyncSession, tenant_id: Optional[uuid.UUID]) -> float:
    """A3: 获取租户级语义缓存相似度阈值

    优先级：租户配置（Tenant.semantic_cache_threshold） > 全局 settings.SEMANTIC_CACHE_THRESHOLD
    使用 Redis 缓存（5 分钟 TTL）避免每请求查 DB；异常或 tenant_id 为 None 时回退全局默认。
    """
    global_threshold = settings.SEMANTIC_CACHE_THRESHOLD
    if tenant_id is None:
        return global_threshold

    # 先查 Redis 缓存
    cache_key = f"tenant:cache_threshold:{tenant_id}"
    try:
        redis = await get_redis()
        cached_val = await redis.get(cache_key)
        if cached_val is not None:
            try:
                val = float(cached_val)
                # "null" 字符串表示租户未配置，用全局默认
                return val if val > 0 else global_threshold
            except (ValueError, TypeError):
                pass
    except Exception as e:
        logger.warning(f"读取租户缓存阈值失败: {e}")

    # 查 DB
    try:
        from app.models.user import Tenant
        result = await db.execute(select(Tenant.semantic_cache_threshold).where(Tenant.id == tenant_id))
        threshold = result.scalar()
        effective = float(threshold) if threshold is not None else global_threshold

        # 写回 Redis 缓存（5 分钟 TTL；NULL 时存 "null" 标记避免反复查 DB）
        try:
            redis = await get_redis()
            await redis.set(cache_key, str(effective) if threshold is not None else "null", ex=300)
        except Exception as e:
            logger.warning(f"写入租户缓存阈值失败: {e}")

        return effective
    except Exception as e:
        logger.warning(f"查询租户缓存阈值失败: {e}")
        return global_threshold


async def _semantic_cache_lookup(
    db: AsyncSession, tenant_id: Optional[uuid.UUID], query_embedding: List[float],
    fingerprint: str, threshold: float, ttl: int
) -> Optional[dict]:
    """语义缓存查询：在 query_cache 表中按 tenant+fingerprint 过滤后 KNN 检索 top-1

    余弦相似度 = 1 - pgvector <=> 距离，>= threshold 返回结果，否则 None

    租户隔离策略（A3 加固）：
    - super_admin (tenant_id is None) 仅查询 tenant_id IS NULL 的全局缓存
    - 普通租户仅查询 tenant_id = :tid 的本租户缓存
    避免普通租户读到 super_admin 的全局缓存造成跨租户数据泄漏。
    """
    try:
        from sqlalchemy import text
        # 用原生 SQL 走 ivfflat 索引
        emb_str = "[" + ",".join(str(float(x)) for x in query_embedding) + "]"
        # 严格租户隔离：super_admin 查全局缓存，普通租户只查自己
        if tenant_id is None:
            tenant_filter = "tenant_id IS NULL"
            params = {"fp": fingerprint, "emb": emb_str}
        else:
            tenant_filter = "tenant_id = CAST(:tid AS uuid)"
            params = {"tid": str(tenant_id), "fp": fingerprint, "emb": emb_str}
        sql = text(f"""
            SELECT answer, sources, ttft_ms, rag_ms,
                   1 - (query_embedding <=> CAST(:emb AS vector)) AS similarity
            FROM query_cache
            WHERE {tenant_filter}
              AND fingerprint = :fp
              AND expires_at > NOW()
            ORDER BY query_embedding <=> CAST(:emb AS vector)
            LIMIT 1
        """)
        result = await db.execute(sql, params)
        row = result.first()
        if row and row.similarity is not None and row.similarity >= threshold:
            import json as _json
            sources = row.sources
            if isinstance(sources, str):
                sources = _json.loads(sources)
            return {
                "answer": row.answer,
                "sources": sources or [],
                "ttft_ms": row.ttft_ms,
                "rag_ms": row.rag_ms,
                "similarity": float(row.similarity),
            }
    except Exception as e:
        logger.warning(f"语义缓存查询失败: {e}")
        # 缓存查询失败不应污染主事务，否则后续 SQL 会进入 aborted 状态
        try:
            await db.rollback()
        except Exception:
            pass
    return None


async def _semantic_cache_store(
    db: AsyncSession, tenant_id: Optional[uuid.UUID], query: str,
    query_embedding: List[float], answer: str, sources, fingerprint: str,
    ttft_ms: Optional[int], rag_ms: Optional[int], ttl: int,
    max_entries: int = 10000,
) -> None:
    """写入语义缓存到 query_cache 表

    写入前强制 LRU 限制：若当前 tenant+fingerprint 下记录数 >= max_entries，
    按 created_at ASC 删除最老的 (count - max_entries + 1) 条，腾出配额。
    """
    try:
        from datetime import datetime, timedelta
        from sqlalchemy import text

        # 严格租户隔离（A3）：super_admin 操作 tenant_id IS NULL，普通租户操作 tenant_id = :tid
        if tenant_id is None:
            tenant_filter = "tenant_id IS NULL"
            lru_params = {"fp": fingerprint}
        else:
            tenant_filter = "tenant_id = CAST(:tid AS uuid)"
            lru_params = {"fp": fingerprint, "tid": str(tenant_id)}

        # LRU 配额管控：超量时删除最老记录
        if max_entries > 0:
            count_sql = text(
                f"SELECT COUNT(*) FROM query_cache "
                f"WHERE fingerprint = :fp AND {tenant_filter}"
            )
            count_result = await db.execute(count_sql, lru_params)
            current_count = count_result.scalar() or 0
            if current_count >= max_entries:
                evict_n = current_count - max_entries + 1
                delete_sql = text(
                    "DELETE FROM query_cache WHERE id IN ("
                    "  SELECT id FROM query_cache "
                    f"  WHERE fingerprint = :fp AND {tenant_filter} "
                    "  ORDER BY created_at ASC LIMIT :n"
                    ")"
                )
                delete_params = dict(lru_params)
                delete_params["n"] = evict_n
                await db.execute(delete_sql, delete_params)
                logger.info(f"语义缓存 LRU 淘汰 {evict_n} 条 (tenant={tenant_id}, fp={fingerprint[:16]})")

        # A6: 全局配额保护（跨 fingerprint），防止知识库频繁更新导致旧 fingerprint 记录累积
        global_max = settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES
        if global_max > 0:
            global_count_sql = text(f"SELECT COUNT(*) FROM query_cache WHERE {tenant_filter}")
            global_count_result = await db.execute(global_count_sql, lru_params)
            global_count = global_count_result.scalar() or 0
            if global_count >= global_max:
                evict_n = global_count - global_max + 1
                global_delete_sql = text(
                    "DELETE FROM query_cache WHERE id IN ("
                    "  SELECT id FROM query_cache "
                    f"  WHERE {tenant_filter} "
                    "  ORDER BY created_at ASC LIMIT :n"
                    ")"
                )
                global_delete_params = dict(lru_params)
                global_delete_params["n"] = evict_n
                await db.execute(global_delete_sql, global_delete_params)
                logger.info(f"语义缓存全局配额淘汰 {evict_n} 条 (tenant={tenant_id})")

        cache_entry = QueryCache(
            tenant_id=tenant_id,
            query_text=query,
            query_embedding=query_embedding,
            answer=answer,
            sources=sources if isinstance(sources, (dict, list)) else None,
            fingerprint=fingerprint,
            ttft_ms=ttft_ms,
            rag_ms=rag_ms,
            expires_at=datetime.utcnow() + timedelta(seconds=ttl),
        )
        db.add(cache_entry)
        await db.flush()
    except Exception as e:
        logger.warning(f"写入语义缓存失败: {e}")


async def _refresh_cache_ttl(
    tenant_id: Optional[uuid.UUID], query: str, fingerprint: str, ttl: int
) -> None:
    """A2: 异步刷新缓存 TTL，防止热点 key 过期触发 cache stampede

    同时刷新 Redis 精确缓存和 pgvector 语义缓存的过期时间。
    仅在 similarity >= SEMANTIC_CACHE_THRESHOLD + 0.02 的高质量命中场景调用。
    使用独立 session，避免影响主请求的 db 生命周期。
    """
    # 1. 刷新 Redis 精确缓存 TTL
    try:
        redis = await get_redis()
        key = _cache_key(tenant_id, query, fingerprint)
        await redis.expire(key, ttl)
    except Exception as e:
        logger.warning(f"刷新 Redis 缓存 TTL 失败: {e}")

    # 2. 刷新 pgvector 语义缓存 TTL（同 tenant+fingerprint+query 的最近一条）
    try:
        from sqlalchemy import text as sa_text
        from app.core.database import async_session_factory
        if tenant_id is None:
            tenant_filter = "tenant_id IS NULL"
            params = {"fp": fingerprint, "q": query, "ttl_sec": ttl}
        else:
            tenant_filter = "tenant_id = CAST(:tid AS uuid)"
            params = {"tid": str(tenant_id), "fp": fingerprint, "q": query, "ttl_sec": ttl}
        sql = sa_text(f"""
            UPDATE query_cache
            SET expires_at = NOW() + make_interval(secs => :ttl_sec)
            WHERE id IN (
                SELECT id FROM query_cache
                WHERE {tenant_filter}
                  AND fingerprint = :fp
                  AND query_text = :q
                ORDER BY created_at DESC LIMIT 1
            )
        """)
        async with async_session_factory() as cache_db:
            await cache_db.execute(sql, params)
            await cache_db.commit()
    except Exception as e:
        logger.warning(f"刷新语义缓存 TTL 失败: {e}")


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
    # ===== 链路追踪：节点 1 session_check =====
    trace = _TraceCollector(
        session_id=session_id,
        tenant_id=None,  # 回填：session 加载后设置
        user_id=uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None,
    )
    sc_start = time.time()
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        await trace.record("session_check", "failed", duration_ms=int((time.time() - sc_start) * 1000),
                           error_message="会话不存在")
        await trace.flush()
        raise HTTPException(status_code=404, detail="会话不存在")
    # S-5: 会话归属校验
    try:
        _check_session_owner(session, current_user)
        trace.tenant_id = session.tenant_id
        await trace.record("session_check", "success", duration_ms=int((time.time() - sc_start) * 1000),
                           metadata={"session_title": session.title})
    except HTTPException as e:
        trace.tenant_id = session.tenant_id
        await trace.record("session_check", "failed", duration_ms=int((time.time() - sc_start) * 1000),
                           error_message=f"归属校验失败: {e.detail}")
        await trace.flush()
        raise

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
    chat_messages_total.labels(tenant_id=str(session.tenant_id) if session.tenant_id else "global", role="user").inc()

    # ===== 链路追踪：节点 2 intent_recognition =====
    # 提前查 history（供意图识别 + 查询改写 + LLM 生成复用）
    history_result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.desc()).limit(10)
    )
    history = history_result.scalars().all()
    history.reverse()
    history_dicts = [{"role": m.role, "content": m.content} for m in history if m.id != user_msg.id]

    intent_result = None
    # 提前 import，确保 except 分支也能使用
    from app.rag.intent import intent_classifier, INTENT_CHITCHAT, INTENT_OTHER, INTENT_KNOWLEDGE_QA
    try:
        ir_start = time.time()
        intent_result = await intent_classifier.classify(data.content, history_dicts)
        await trace.record("intent_recognition", "success",
                           duration_ms=intent_result.duration_ms,
                           metadata={
                               "intent": intent_result.intent,
                               "confidence": intent_result.confidence,
                               "source": intent_result.source,
                           })
    except Exception as e:
        ir_start = ir_start if 'ir_start' in locals() else time.time()
        await trace.record("intent_recognition", "failed",
                           duration_ms=int((time.time() - ir_start) * 1000),
                           error_message=str(e))
        # 降级：默认 knowledge_qa
        intent_result = type('IntentResult', (), {
            'intent': INTENT_KNOWLEDGE_QA, 'confidence': 0.0, 'source': 'default', 'duration_ms': 0
        })()

    intent_label = intent_result.intent

    # 设置 trace 的 user_query 和 intent（供列表页展示与筛选）
    trace.user_query = data.content
    trace.intent = intent_label

    # ===== chitchat/other 链路：跳过 RAG，直接返回固定兜底话术 =====
    # INTENT_OTHER 也走兜底：other 是模糊意图，走 RAG 风险大（可能返回不相关文档），
    # 走兜底话术更安全，引导用户明确提问
    if intent_result.intent in (INTENT_CHITCHAT, INTENT_OTHER):
        # 标记后续 RAG 节点为 skipped（reason=intent_chitchat）
        await trace.record("cache_exact", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("cache_semantic", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("query_rewrite", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("embedding", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("vector_search", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("keyword_search", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("graph_search", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("rerank", "skipped", metadata={"reason": "intent_chitchat"})
        await trace.record("rag_retrieval", "skipped", metadata={"reason": "intent_chitchat"})

        async def chitchat_stream():
            """闲聊链路：直接返回固定兜底话术，不调 LLM 生成

            设计要点：
            - 不调 LLM 生成，TTFT <50ms（极快）
            - 统一兜底话术，回复稳定一致，避免 LLM 闲聊回复质量不稳定
            - 引导用户提出制造业知识库相关问题
            """
            # 闲聊固定兜底话术
            full_response = (
                "您好！我无法回答您的问题。我可以提供制造业相关的知识问答、"
                "设备维护规程查询和工艺流程咨询等服务。\n\n"
                "请问您有什么关于制造业的知识库相关问题吗？"
            )

            # 推送 thinking 事件
            yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': intent_label})}\n\n"

            # 一次性推送兜底话术（模拟 token 流，保持前端体验一致）
            llm_start = time.time()
            yield f"event: token\ndata: {json.dumps({'content': full_response})}\n\n"
            ttft_ms = int((time.time() - llm_start) * 1000)
            await trace.record("llm_generate", "skipped",
                               duration_ms=ttft_ms,
                               metadata={"reason": "chitchat_fallback",
                                         "ttft_ms": ttft_ms,
                                         "tokens_used": len(full_response),
                                         "intent": intent_label})

            # ===== 链路追踪：节点 13 persist =====
            try:
                ps_start = time.time()
                assistant_msg = ChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=full_response,
                    sources=[],
                    intent=intent_label,
                    tokens_used=len(full_response),
                )
                db.add(assistant_msg)
                session.message_count = (session.message_count or 0) + 1
                await db.flush()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id)})
                await trace.flush(message_id=assistant_msg.id)
            except Exception as e:
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000) if 'ps_start' in locals() else 0,
                                   error_message=str(e))
                await trace.flush()

            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label})}\n\n"

        return StreamingResponse(chitchat_stream(), media_type="text/event-stream")

    # 答案缓存：查询前先尝试命中
    tenant_id = session.tenant_id
    fingerprint = None
    cached = None
    query_embedding = None
    tenant_label = str(tenant_id) if tenant_id else "global"
    if settings.CHAT_ANSWER_CACHE_ENABLED:
        fingerprint = await _knowledge_fingerprint(db, tenant_id)
        # ===== 链路追踪：节点 2 cache_exact =====
        ce_start = time.time()
        cached = await _get_cached_answer(tenant_id, data.content, fingerprint)
        ce_status = "success" if cached else "skipped"
        await trace.record("cache_exact", ce_status,
                           duration_ms=int((time.time() - ce_start) * 1000),
                           metadata={"cache_hit": bool(cached), "hit_type": "exact" if cached else None})
        if cached is None and settings.SEMANTIC_CACHE_ENABLED:
            # 精确未命中 → 语义缓存
            # ===== 链路追踪：节点 4 embedding（语义缓存路径）=====
            emb_start = time.time()
            try:
                query_embedding = await embedding_manager.embed_query(data.content)
                await trace.record("embedding", "success",
                                   duration_ms=int((time.time() - emb_start) * 1000),
                                   metadata={"path": "semantic_cache"})
            except Exception as e:
                await trace.record("embedding", "failed",
                                   duration_ms=int((time.time() - emb_start) * 1000),
                                   error_message=str(e))
                query_embedding = None
            # A3: 优先使用租户配置的相似度阈值，回退到全局 settings.SEMANTIC_CACHE_THRESHOLD
            cache_threshold = await _get_tenant_cache_threshold(db, tenant_id)
            # ===== 链路追踪：节点 3 cache_semantic =====
            cs_start = time.time()
            cached = await _semantic_cache_lookup(
                db, tenant_id, query_embedding, fingerprint,
                cache_threshold, settings.CHAT_ANSWER_CACHE_TTL,
            )
            cs_status = "success" if cached else "skipped"
            await trace.record("cache_semantic", cs_status,
                               duration_ms=int((time.time() - cs_start) * 1000),
                               metadata={"cache_hit": bool(cached), "hit_type": "semantic" if cached else None,
                                         "similarity": cached.get("similarity") if cached else None})
            if cached:
                cached["_semantic_hit"] = True
                cached["_effective_threshold"] = cache_threshold  # 供 refresh_cache_ttl 阈值判断
        else:
            # 语义缓存未启用或精确命中 → 标记 cache_semantic 为 skipped
            await trace.record("cache_semantic", "skipped",
                               metadata={"reason": "exact_hit" if cached else "semantic_cache_disabled"})
    else:
        # 缓存未启用
        await trace.record("cache_exact", "skipped", metadata={"reason": "cache_disabled"})
        await trace.record("cache_semantic", "skipped", metadata={"reason": "cache_disabled"})

    # A1: 负缓存检查 - 精确+语义未命中时，若近期该 query 已被标记为 miss，直接返回降级响应
    # 避免 RAG 召回为空或 LLM 异常时热点 query 反复触发全链路
    negative_hit = False
    if cached is None and settings.CHAT_NEGATIVE_CACHE_ENABLED and fingerprint is not None:
        negative_hit = await _get_negative_cache(tenant_id, data.content, fingerprint)

    # A3: 缓存请求埋点（exact_hit / semantic_hit / miss / negative_hit）
    if cached:
        cache_result_label = "semantic_hit" if cached.get("_semantic_hit") else "exact_hit"
    elif negative_hit:
        cache_result_label = "miss"  # 负缓存命中本质是 miss 的优化路径，仍计入 miss
    else:
        cache_result_label = "miss"
    chat_cache_requests_total.labels(tenant_id=tenant_label, result=cache_result_label).inc()

    if cached:
        # 缓存命中：跳过 RAG + LLM，直接流式回放缓存答案
        cached_answer = cached.get("answer", "")
        cached_sources = cached.get("sources", [])
        cached_similarity = cached.get("similarity")
        cache_hit_value = cached.get("_semantic_hit") and "semantic" or True
        assistant_msg_id_cached = str(uuid.uuid4())
        # 缓存命中埋点
        cache_type_label = "semantic" if cached.get("_semantic_hit") else "exact"
        chat_cache_hits_total.labels(tenant_id=tenant_label, cache_type=cache_type_label).inc()

        # 缓存命中场景：标记 RAG/LLM 节点为 skipped
        await trace.record("embedding", "skipped", metadata={"reason": "cache_hit"} if not query_embedding else {"reason": "already_computed_for_semantic"})
        await trace.record("vector_search", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("keyword_search", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("query_rewrite", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("graph_search", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("rerank", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("rag_retrieval", "skipped", metadata={"reason": "cache_hit"})
        await trace.record("llm_generate", "skipped", metadata={"reason": "cache_hit"})

        # A2: 高质量命中异步刷新 TTL（防 cache stampede）
        # 仅对 similarity >= threshold + 0.02 的高相似度命中刷新，避免低质量命中续期污染缓存
        # A3: 使用实际生效阈值（可能为租户配置），回退到全局配置
        effective_threshold = cached.get("_effective_threshold") or settings.SEMANTIC_CACHE_THRESHOLD
        refresh_threshold = effective_threshold + 0.02
        if cached_similarity is None or cached_similarity >= refresh_threshold:
            asyncio.create_task(_refresh_cache_ttl(
                tenant_id, data.content, fingerprint, settings.CHAT_ANSWER_CACHE_TTL,
            ))

        async def replay_cached_stream():
            yield f"event: thinking\ndata: {json.dumps({'status': 'cache_hit', 'intent': intent_label})}\n\n"
            # 按字符块流式回放，前端体验接近真实流式
            chunk_size = 8
            for i in range(0, len(cached_answer), chunk_size):
                yield f"event: token\ndata: {json.dumps({'content': cached_answer[i:i+chunk_size], 'index': 0})}\n\n"
            # 保存 assistant 消息
            # ===== 链路追踪：节点 10 persist（缓存命中路径）=====
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        id=assistant_msg_id_cached,
                        session_id=session_id,
                        role="assistant",
                        content=cached_answer,
                        sources=cached_sources,
                        intent=intent_label,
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
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"cache_hit": True, "tokens_used": len(cached_answer)})
            except Exception as e:
                logger.warning(f"保存缓存命中助手消息失败: {e}")
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   error_message=str(e))
            await trace.flush(message_id=uuid.UUID(assistant_msg_id_cached))
            done_payload = {
                "message_id": assistant_msg_id_cached,
                "sources": cached_sources,
                "tokens_used": len(cached_answer),
                "latency_ms": 0,
                "ttft_ms": 0,
                "rag_ms": 0,
                "cache_hit": cache_hit_value,
            }
            if cached_similarity is not None:
                done_payload["similarity"] = cached_similarity
            yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"

        return StreamingResponse(replay_cached_stream(), media_type="text/event-stream")

    # A1: 负缓存命中 - 直接返回降级响应，跳过 RAG + LLM
    if negative_hit:
        negative_answer = "抱歉，我暂时无法回答这个问题，请稍后重试或换个方式提问。"
        assistant_msg_id_neg = str(uuid.uuid4())

        # 负缓存场景：标记 RAG/LLM 节点为 skipped
        await trace.record("embedding", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("vector_search", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("keyword_search", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("query_rewrite", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("graph_search", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("rerank", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("rag_retrieval", "skipped", metadata={"reason": "negative_cache_hit"})
        await trace.record("llm_generate", "skipped", metadata={"reason": "negative_cache_hit"})

        async def replay_negative_stream():
            yield f"event: thinking\ndata: {json.dumps({'status': 'negative_cache_hit', 'intent': intent_label})}\n\n"
            yield f"event: token\ndata: {json.dumps({'content': negative_answer, 'index': 0})}\n\n"
            # 保存 assistant 消息
            # ===== 链路追踪：节点 10 persist（负缓存路径）=====
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        id=assistant_msg_id_neg,
                        session_id=session_id,
                        role="assistant",
                        content=negative_answer,
                        sources=[],
                        intent=intent_label,
                        tokens_used=len(negative_answer),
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
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"negative_cache_hit": True})
            except Exception as e:
                logger.warning(f"保存负缓存命中助手消息失败: {e}")
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   error_message=str(e))
            await trace.flush(message_id=uuid.UUID(assistant_msg_id_neg))
            yield f"event: done\ndata: {json.dumps({'message_id': assistant_msg_id_neg, 'sources': [], 'tokens_used': len(negative_answer), 'latency_ms': 0, 'ttft_ms': 0, 'rag_ms': 0, 'cache_hit': False, 'negative_cache_hit': True})}\n\n"

        return StreamingResponse(replay_negative_stream(), media_type="text/event-stream")

    # ===== 链路追踪：节点 5 query_rewrite（仅多轮 + knowledge_qa 触发）=====
    # history_dicts 已在 intent_recognition 节点提前查询（行 617-622），此处直接复用
    # TTFT 优化：若 embedding 未在 cache_semantic 路径计算（query_embedding is None），
    # 则与 query_rewrite 并行执行（节省 ~80ms embedding 耗时）
    search_query = data.content  # 默认用原 query
    need_rewrite = (bool(history_dicts) and intent_label == "knowledge_qa"
                    and settings.QUERY_REWRITE_ENABLED)
    need_embedding = query_embedding is None  # cache_semantic 未启用或未触发时为 True

    if need_rewrite and need_embedding:
        # 并行执行 embedding + query_rewrite（TTFT 优化）
        from app.rag.query_rewrite import query_rewriter
        parallel_start = time.time()
        emb_task = embedding_manager.embed_query(data.content)
        rewrite_task = query_rewriter.rewrite(data.content, history_dicts)
        emb_result, rewrite_result = await asyncio.gather(
            emb_task, rewrite_task, return_exceptions=True
        )
        parallel_duration = int((time.time() - parallel_start) * 1000)

        # 处理 embedding 结果
        if isinstance(emb_result, Exception):
            await trace.record("embedding", "failed",
                               duration_ms=parallel_duration,
                               error_message=str(emb_result))
            query_embedding = None  # retriever 内部会兜底计算
        else:
            query_embedding = emb_result
            await trace.record("embedding", "success",
                               duration_ms=parallel_duration,
                               metadata={"path": "parallel_with_rewrite"})

        # 处理 rewrite 结果
        if isinstance(rewrite_result, Exception):
            await trace.record("query_rewrite", "failed",
                               duration_ms=parallel_duration,
                               error_message=str(rewrite_result))
        else:
            await trace.record("query_rewrite",
                               "success" if rewrite_result.changed else "skipped",
                               duration_ms=rewrite_result.duration_ms,
                               metadata={"original": data.content,
                                         "rewritten": rewrite_result.rewritten_query,
                                         "changed": rewrite_result.changed,
                                         "source": rewrite_result.source,
                                         "cached": rewrite_result.cached})
            if rewrite_result.changed:
                search_query = rewrite_result.rewritten_query

    elif need_rewrite:
        # 仅 query_rewrite（embedding 已在 cache_semantic 路径计算）
        from app.rag.query_rewrite import query_rewriter
        qr_start = time.time()
        try:
            rewrite_result = await query_rewriter.rewrite(data.content, history_dicts)
            await trace.record("query_rewrite",
                               "success" if rewrite_result.changed else "skipped",
                               duration_ms=rewrite_result.duration_ms,
                               metadata={"original": data.content,
                                         "rewritten": rewrite_result.rewritten_query,
                                         "changed": rewrite_result.changed,
                                         "source": rewrite_result.source,
                                         "cached": rewrite_result.cached})
            if rewrite_result.changed:
                search_query = rewrite_result.rewritten_query
        except Exception as e:
            await trace.record("query_rewrite", "failed",
                               duration_ms=int((time.time() - qr_start) * 1000),
                               error_message=str(e))

    else:
        # 不需要改写（首轮或非 knowledge_qa）
        await trace.record("query_rewrite", "skipped",
                           metadata={"reason": "first_turn_or_non_knowledge_qa"})

    # RAG 检索：向量 + 关键词混合检索（RRF 融合）
    # 注：embedding 用原 query 计算（保持语义缓存一致性），改写仅影响关键词检索与图谱实体抽取
    rag_start = time.time()
    retriever_inst = HybridRetriever()
    try:
        retrieved_docs = await retriever_inst.retrieve(search_query, top_k=10, query_embedding=query_embedding)
        rag_status = "success" if retrieved_docs else "success"  # 召回为空不算失败
    except Exception as e:
        logger.warning(f"RAG 检索失败: {e}")
        retrieved_docs = []
        rag_status = "failed"
        await trace.record("rag_retrieval", "failed",
                           duration_ms=int((time.time() - rag_start) * 1000),
                           error_message=str(e))
    rag_ms = int((time.time() - rag_start) * 1000)

    # ===== 链路追踪：节点 4-8 从 retriever.last_trace 读取子步骤 =====
    # 若 embedding 已在语义缓存路径计算，则节点 4 已记录，此处不覆盖
    sub_trace = getattr(retriever_inst, "last_trace", {}) or {}
    emb_trace = sub_trace.get("embedding")
    if emb_trace and emb_trace.get("status") != "skipped":
        # retriever 内部计算的 embedding（query_embedding 为 None 时）
        await trace.record("embedding", emb_trace["status"],
                           duration_ms=emb_trace.get("duration_ms"),
                           error_message=emb_trace.get("error"),
                           metadata={"path": "rag_retrieval"})
    elif not query_embedding:
        # 未经过缓存路径也未经过 retriever 计算（异常情况）
        await trace.record("embedding", "skipped", metadata={"reason": "not_triggered"})

    vs_trace = sub_trace.get("vector_search", {})
    await trace.record("vector_search", vs_trace.get("status", "skipped"),
                       duration_ms=vs_trace.get("duration_ms"),
                       error_message=vs_trace.get("error"),
                       metadata={"count": vs_trace.get("count", 0)})

    ks_trace = sub_trace.get("keyword_search", {})
    await trace.record("keyword_search", ks_trace.get("status", "skipped"),
                       duration_ms=ks_trace.get("duration_ms"),
                       error_message=ks_trace.get("error"),
                       metadata={"count": ks_trace.get("count", 0)})

    rr_trace = sub_trace.get("rerank", {})
    await trace.record("rerank", rr_trace.get("status", "skipped"),
                       duration_ms=rr_trace.get("duration_ms"),
                       error_message=rr_trace.get("error"))

    gs_trace = sub_trace.get("graph_search", {})
    await trace.record("graph_search", gs_trace.get("status", "skipped"),
                       duration_ms=gs_trace.get("duration_ms"),
                       error_message=gs_trace.get("error"),
                       metadata={"count": gs_trace.get("count", 0)})

    # 节点 8 rag_retrieval（总耗时）
    if rag_status != "failed":
        await trace.record("rag_retrieval", "success",
                           duration_ms=rag_ms,
                           metadata={"retrieved_count": len(retrieved_docs)})

    # A1: RAG 召回为空时写入负缓存，TTL 内相同 query 直接返回降级响应，避免热点 miss 雪崩
    if not retrieved_docs and settings.CHAT_NEGATIVE_CACHE_ENABLED and fingerprint is not None:
        await _set_negative_cache(tenant_id, data.content, fingerprint, settings.CHAT_NEGATIVE_CACHE_TTL)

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
        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': intent_label})}\n\n"

        # 检索阶段
        yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'sources_count': len(sources)})}\n\n"

        # ===== 兜底 1：RAG 检索为空时，直接返回统一兜底话术，不让 LLM 基于空 context 幻觉 =====
        if not sources:
            llm_start = time.time()
            # 统一兜底话术（与 chitchat 链路一致）
            full_response = (
                "您好！我无法回答您的问题。我可以提供制造业相关的知识问答、"
                "设备维护规程查询和工艺流程咨询等服务。\n\n"
                "请问您有什么关于制造业的知识库相关问题吗？"
            )
            yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            ttft_ms = int((time.time() - llm_start) * 1000)
            await trace.record("llm_generate", "skipped",
                               duration_ms=ttft_ms,
                               metadata={"reason": "empty_sources_fallback",
                                         "ttft_ms": ttft_ms, "tokens_used": len(full_response)})
            # 持久化
            ps_start = time.time()
            try:
                assistant_msg = ChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=full_response,
                    sources=[],
                    intent=intent_label,
                    tokens_used=len(full_response),
                )
                db.add(assistant_msg)
                session.message_count = (session.message_count or 0) + 1
                await db.flush()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id)})
                await trace.flush(message_id=assistant_msg.id)
            except Exception as e:
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000) if 'ps_start' in locals() else 0,
                                   error_message=str(e))
                await trace.flush()
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label})}\n\n"
            return

        # 真流式生成：逐 chunk 推送 LLM 输出，首 token 即返回
        # ===== 链路追踪：节点 9 llm_generate =====
        llm_start = time.time()
        start_time = time.time()
        first_token_time = None
        full_response = ""
        llm_failed = False
        llm_error = None
        # history_dicts 已在 intent_recognition 节点查询并构造（闭包复用）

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
            llm_failed = True
            llm_error = str(e)
            if not full_response:
                full_response = "抱歉，回答生成失败，请稍后重试"
                yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"

        latency_ms = int((time.time() - start_time) * 1000)
        ttft_ms = int((first_token_time - start_time) * 1000) if first_token_time else latency_ms
        llm_duration = int((time.time() - llm_start) * 1000)

        await trace.record("llm_generate",
                           "failed" if llm_failed else "success",
                           duration_ms=llm_duration,
                           error_message=llm_error,
                           metadata={"tokens_used": len(full_response),
                                     "ttft_ms": ttft_ms, "latency_ms": latency_ms})

        # 限制返回给前端的来源数为 RAG_FINAL_TOP_K（默认 3）
        sources_for_client = sources[:settings.RAG_FINAL_TOP_K]

        # ===== 链路追踪：节点 10 persist =====
        ps_start = time.time()
        persist_failed = False
        persist_error = None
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
                    intent=intent_label,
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
            persist_failed = True
            persist_error = str(e)

        # 回写答案缓存
        if settings.CHAT_ANSWER_CACHE_ENABLED and fingerprint is not None and full_response:
            await _set_cached_answer(tenant_id, data.content, fingerprint, {
                "answer": full_response,
                "sources": sources_for_client,
            }, settings.CHAT_ANSWER_CACHE_TTL)

        # 语义缓存回写（A1：使用独立 session，避免使用已随端点返回关闭的注入 db）
        if settings.CHAT_ANSWER_CACHE_ENABLED and settings.SEMANTIC_CACHE_ENABLED and fingerprint is not None and full_response:
            # 若 send_message 阶段已计算 query_embedding 则复用，否则现在计算
            emb_to_store = query_embedding if query_embedding is not None else await embedding_manager.embed_query(data.content)
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as cache_db:
                    await _semantic_cache_store(
                        cache_db, tenant_id, data.content, emb_to_store, full_response,
                        sources_for_client, fingerprint, ttft_ms, rag_ms,
                        settings.CHAT_ANSWER_CACHE_TTL, settings.SEMANTIC_CACHE_MAX_ENTRIES,
                    )
                    await cache_db.commit()
            except Exception as e:
                logger.warning(f"语义缓存写入失败: {e}")

        await trace.record("persist",
                           "failed" if persist_failed else "success",
                           duration_ms=int((time.time() - ps_start) * 1000),
                           error_message=persist_error,
                           metadata={"tokens_used": len(full_response),
                                     "cache_writeback": settings.CHAT_ANSWER_CACHE_ENABLED and bool(fingerprint)})

        # flush 所有 trace 记录到 chat_traces 表
        await trace.flush(message_id=uuid.UUID(assistant_msg_id))

        # TTFT 埋点 + assistant 消息计数
        try:
            tenant_label = str(tenant_id) if tenant_id else "global"
            if ttft_ms is not None and ttft_ms > 0:
                rag_ttft_seconds.labels(tenant_id=tenant_label).observe(ttft_ms / 1000.0)
            chat_messages_total.labels(tenant_id=tenant_label, role="assistant").inc()
        except Exception as e:
            logger.warning(f"埋点上报失败: {e}")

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