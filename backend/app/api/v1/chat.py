"""
对话 API 接口
"""
import asyncio
import hashlib
import json
import os
import re
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import async_session_factory, get_db
from app.core.item_status_machine import InvalidTransitionError, transition_status
from app.core.logging import logger
from app.core.security import get_current_user, get_redis
from app.metrics import (
    chat_cache_hits_total,
    chat_cache_requests_total,
    chat_messages_total,
    rag_ttft_seconds,
)
from app.models.agent import AgentTemplate
from app.models.chat import ChatAttachment, ChatFeedback, ChatMessage, ChatSession
from app.models.knowledge import QueryCache
from app.models.skill import Skill
from app.models.user import User
from app.rag.attr_normalizer import normalize_attribute
from app.rag.embedding import embedding_manager
from app.rag.generator import generator
from app.rag.retriever import HybridRetriever, detect_device_models, should_use_multi_query
from app.rag.skill_engine import SkillProgressEvent, skill_engine
# M10: 端到端血缘组装（QARecord.source_chain）
from app.services.evidence import build_database_evidence
from app.services.lineage import build_source_chain
from app.schemas import (
    ApiResponse,
    ChatFeedbackCreate,
    ChatMessageRequest,
    ChatMessageResponse,
    ChatSessionCreate,
    ChatSessionResponse,
    ChatSessionUpdate,
)

# P1-08: 活数据检索（Text-to-SQL）
from app.rag import text_to_sql
from app.rag.data_source_engine import data_source_engine

router = APIRouter()

# 技能命令正则：/skill_name input_text
_SKILL_COMMAND_PATTERN = re.compile(r'^/(\S+)\s*(.*)$', re.DOTALL)


# ==================== 对话链路追踪 ====================

class _TraceCollector:
    """对话链路追踪采集器：在 send_message 各节点前后记录耗时与状态

    所有写入操作用 try/except 包裹，失败仅记录 warning，不影响主对话流程。
    trace_id 串联一次请求的所有节点；status ∈ {success, failed, skipped}。
    """

    # 13 个必经数据节点定义：(node_name, node_label, node_order)
    # 扩展 Agent 节点（14-17），当请求携带 agent_template_id 时使用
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
        # Agent 扩展节点
        ("agent_planning", "Agent 规划", 14),
        ("agent_tool_call", "Agent 工具调用", 15),
        ("agent_memory_read", "Agent 记忆读取", 16),
        ("agent_memory_write", "Agent 记忆写入", 17),
    ]

    def __init__(self, session_id: uuid.UUID, tenant_id: uuid.UUID | None, user_id: uuid.UUID | None):
        self.trace_id = uuid.uuid4()
        self.session_id = session_id
        self.tenant_id = tenant_id
        self.user_id = user_id
        self.user_query: str | None = None  # 由 send_message 设置（用户原始问题）
        self.intent: str | None = None      # 由 send_message 设置（意图识别结果）
        # P0-03: 完整检索/推理链 JSON（由 send_message 设置，仅写在 rag_retrieval 节点上）
        self.chain_trace: dict | None = None
        self.records: list[dict] = []
        self._node_map = {name: (label, order) for name, label, order in self.NODE_DEFINITIONS}

    async def record(
        self,
        node_name: str,
        status: str,
        duration_ms: int | None = None,
        error_message: str | None = None,
        metadata: dict | None = None,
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

    async def flush(self, message_id: uuid.UUID | None = None):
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
                    # P0-03: 检索/推理链仅写在 rag_retrieval 汇总节点上，避免全量复制
                    if rec.get("node_name") == "rag_retrieval" and self.chain_trace is not None:
                        rec["chain_trace"] = self.chain_trace
                    db.add(ChatTrace(**rec))
                await db.commit()
        except Exception as e:
            logger.warning(f"[trace] 写入 chat_traces 失败: {e}")


# ==================== P0-04: 问答级推理链审计（QARecord） ====================

def _minimal_chain_trace(question: str, route: str) -> dict:
    """构造最小检索链结构（缓存命中/负缓存/闲聊等未走 RAG 检索的路径）

    结构对齐 retriever.chain_trace：{question, route, recall, fusion, rerank, generation}
    """
    return {
        "question": question,
        "route": route,
        "recall": [],
        "fusion": None,
        "rerank": {"enabled": False, "count": 0, "status": "skipped"},
        "generation": None,
    }


def _build_qa_record_payload(
    *,
    session_id: uuid.UUID | None,
    message_id: uuid.UUID | str | None,
    tenant_id: uuid.UUID | str | None,
    user_id: uuid.UUID | str | None,
    question: str,
    intent_route: str | None,
    answer: str | None,
    sources: list,
    chain_trace: dict | None,
    database_evidence: dict | None = None,
) -> dict:
    """P0-04: 从一次对话回答的上下文构建 QARecord 落库 payload

    完整链路：提问人 → 问题 → 意图路由 → 命中文档(版本) → 命中段落 → 答案 → 证据链引用 → chain_trace
    - hit_chunks:   命中段落（含原文摘要/高亮行号/来源/相关度）
    - hit_documents:按 (item_id, title) 去重后的命中文档（含当前版本）
    - citations:    证据链引用（供前端引用列表/审计追溯）
    """
    def _to_uuid(v) -> uuid.UUID | None:
        if v is None:
            return None
        try:
            return uuid.UUID(str(v))
        except (ValueError, TypeError, AttributeError):
            return None

    hit_chunks = []
    hit_documents = []
    citations = []
    seen_docs: set[tuple] = set()
    for s in sources or []:
        if not isinstance(s, dict):
            continue
        hit_chunks.append({
            "chunk_id": s.get("chunk_id"),
            "paragraph": (s.get("content") or "")[:500],  # 内容摘要（原文快照截断）
            "start_line": s.get("start_line"),
            "end_line": s.get("end_line"),
            "source": s.get("source", "document"),
            "relevance_score": s.get("relevance_score"),
        })
        citations.append({
            "chunk_id": s.get("chunk_id"),
            "title": s.get("title"),
            "start_line": s.get("start_line"),
            "end_line": s.get("end_line"),
            "source": s.get("source", "document"),
            "relevance_score": s.get("relevance_score"),
            "version": s.get("version"),
        })
        doc_key = (str(s.get("item_id") or ""), str(s.get("title") or ""))
        if doc_key in seen_docs:
            continue
        seen_docs.add(doc_key)
        hit_documents.append({
            "item_id": s.get("item_id"),
            "title": s.get("title"),
            "version": s.get("version"),
        })

    return {
        "tenant_id": _to_uuid(tenant_id),
        "user_id": _to_uuid(user_id),
        "user_name": None,  # 由 _write_qa_record_async 异步回查 users 表补齐
        "session_id": _to_uuid(session_id),
        "message_id": _to_uuid(message_id),
        "question": question,
        "intent_route": intent_route,
        "hit_documents": hit_documents,
        "hit_chunks": hit_chunks,
        "answer": answer,
        "citations": citations,
        "chain_trace": chain_trace,
        # M10: 端到端血缘（用户→会话→片段→条目），从检索结果 + 检索链组装
        # 证据链泛化：混入数据库证据（问数 data_query）→ source_chain.hits 含两类证据
        "source_chain": build_source_chain(
            question=question,
            session_id=session_id,
            sources=sources,
            chain_trace=chain_trace,
            database_evidence=database_evidence,
        ),
        "feedback": None,
    }


async def _write_qa_record_async(payload: dict) -> None:
    """P0-04: fire-and-forget 写入 QARecord（独立 session，失败仅 warning，不阻塞对话）

    M10: 幂等——按 message_id 匹配已存在记录时更新血缘/答案/检索链，
    避免重试/重复触发导致同一条问答产生多行审计记录。

    性能：由调用方 asyncio.create_task 触发，独立 DB session；
    复用现有 audit 写入"失败仅告警"的容错模式。
    """
    try:
        from app.core.database import async_session_factory
        from app.models.analytics import QARecord
        from app.models.user import User
        async with async_session_factory() as db:
            # M10: 幂等更新（同 message_id 已存在则仅更新可变更字段）
            existing = None
            if payload.get("message_id"):
                existing = (await db.execute(
                    select(QARecord).where(QARecord.message_id == payload["message_id"])
                )).scalars().first()
            if existing is not None:
                existing.answer = payload.get("answer")
                existing.citations = payload.get("citations")
                existing.chain_trace = payload.get("chain_trace")
                existing.source_chain = payload.get("source_chain")
                await db.commit()
                return
            # 提问人姓名：payload 未携带时按 user_id 回查（一次轻量查询，位于写路径之外）
            if not payload.get("user_name") and payload.get("user_id"):
                try:
                    u = await db.get(User, uuid.UUID(str(payload["user_id"])))
                    payload["user_name"] = (u.display_name or u.username) if u else None
                except Exception:
                    payload["user_name"] = None
            db.add(QARecord(**payload))
            await db.commit()
    except Exception as e:
        logger.warning(f"[qa-record] 写入 QARecord 失败: {e}")


def _check_session_owner(session, current_user):
    """S-5: 会话归属校验，越权返回 404（不泄露存在性）"""
    if current_user.get("role") == "super_admin":
        return
    if session.user_id != uuid.UUID(current_user["user_id"]):
        raise HTTPException(status_code=404, detail="会话不存在")


async def _chat_tenant_scope(db: AsyncSession, current_user: dict):
    """当前生效的会话租户作用域 UUID。

    显式切换租户后返回选中租户；否则实时查 DB 用户归属租户（避免 JWT 中 tenant_id 快照过期
    导致错用到其他租户）。无租户返回 None。
    """
    switched = current_user.get("switched_tenant_id")
    if switched:
        return uuid.UUID(switched)
    try:
        u = await db.get(User, uuid.UUID(current_user["user_id"]))
        if u and u.tenant_id:
            return u.tenant_id
    except Exception:  # noqa: BLE001
        pass
    return None


async def _knowledge_fingerprint(db: AsyncSession, tenant_id: uuid.UUID | None) -> str:
    """计算租户知识库版本指纹：MAX(updated_at) + 总 chunk 数 + RAG 缓存版本

    知识库变更时指纹变化，自动失效缓存。
    RAG_CACHE_VERSION 变更时也自动失效所有旧缓存，避免检索逻辑优化后仍命中旧缓存答案。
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

    from sqlalchemy import func, select

    from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
    item_q = select(func.max(KnowledgeItem.updated_at), func.count()).select_from(KnowledgeItem)
    chunk_q = select(func.count()).select_from(DocumentChunk)
    if tenant_id is not None:
        # KnowledgeItem.tenant_id 在 KnowledgeBase 上，需 JOIN
        item_q = item_q.join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
        chunk_q = chunk_q.join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id).join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
    item_row = (await db.execute(item_q)).one()
    chunk_count = (await db.execute(chunk_q)).scalar() or 0
    max_updated = item_row[0].isoformat() if item_row[0] else "none"
    # [P2] 加入 RAG_CACHE_VERSION：检索逻辑变更时递增版本号，自动失效所有旧缓存
    cache_version = settings.RAG_CACHE_VERSION
    fp = f"{max_updated}_{chunk_count}_v{cache_version}"

    # A1: 写回 Redis 缓存（30s TTL，知识库变更后最长 30s 失效）
    try:
        redis = await get_redis()
        await redis.set(cache_key, fp, ex=30)
    except Exception as e:
        logger.warning(f"写入 fingerprint 缓存失败: {e}")
    return fp


def _cache_key(tenant_id: uuid.UUID | None, query: str, fingerprint: str, permission_key: str = "") -> str:
    """构造 Redis 缓存 key: chat:answer:{tenant_id}:{sha256(query+fingerprint+permission_key)}

    A5: permission_key 加入权限维度，避免不同权限用户命中同一缓存导致越权。
    super_admin/admin 权限范围相同，permission_key 一致，仍可共享缓存。
    """
    tid = str(tenant_id) if tenant_id else "global"
    digest = hashlib.sha256(f"{query}|{fingerprint}|{permission_key}".encode()).hexdigest()[:32]
    return f"chat:answer:{tid}:{digest}"


async def _get_cached_answer(tenant_id: uuid.UUID | None, query: str, fingerprint: str, permission_key: str = "") -> dict | None:
    """从 Redis 读取缓存的答案；未命中返回 None

    Redis 故障时不吞错、向上抛，由调用方在 cache_exact 链路节点标记 failed（业务降级由调用方处理）。
    """
    redis = await get_redis()
    key = _cache_key(tenant_id, query, fingerprint, permission_key)
    raw = await redis.get(key)
    if raw:
        import json as _json
        return _json.loads(raw)
    return None


async def _set_cached_answer(tenant_id: uuid.UUID | None, query: str, fingerprint: str, data: dict, ttl: int, permission_key: str = "") -> None:
    """写入答案缓存到 Redis"""
    try:
        redis = await get_redis()
        key = _cache_key(tenant_id, query, fingerprint, permission_key)
        import json as _json
        await redis.set(key, _json.dumps(data, ensure_ascii=False), ex=ttl)
    except Exception as e:
        logger.warning(f"写入答案缓存失败: {e}")


def _negative_cache_key(tenant_id: uuid.UUID | None, query: str, fingerprint: str, permission_key: str = "") -> str:
    """A1: 构造负缓存 key: chat:neg:{tenant_id}:{sha256(query+fingerprint+permission_key)}

    与精确缓存 key 区分（chat:answer:* vs chat:neg:*），避免命名空间冲突。
    A5: permission_key 加入权限维度——某用户因无权限被过滤不应影响有权限用户的负缓存判断。
    """
    tid = str(tenant_id) if tenant_id else "global"
    digest = hashlib.sha256(f"{query}|{fingerprint}|{permission_key}".encode()).hexdigest()[:32]
    return f"chat:neg:{tid}:{digest}"


async def _get_negative_cache(tenant_id: uuid.UUID | None, query: str, fingerprint: str, permission_key: str = "") -> bool:
    """A1: 查询负缓存标记。命中返回 True（表示近期该 query 已被标记为 miss），未命中返回 False"""
    try:
        redis = await get_redis()
        key = _negative_cache_key(tenant_id, query, fingerprint, permission_key)
        return bool(await redis.exists(key))
    except Exception as e:
        logger.warning(f"读取负缓存失败: {e}")
        return False


async def _set_negative_cache(tenant_id: uuid.UUID | None, query: str, fingerprint: str, ttl: int, permission_key: str = "") -> None:
    """A1: 写入负缓存标记。RAG 召回为空或 LLM 异常时调用，TTL 内相同 query 直接返回降级响应"""
    try:
        redis = await get_redis()
        key = _negative_cache_key(tenant_id, query, fingerprint, permission_key)
        await redis.set(key, "1", ex=ttl)
    except Exception as e:
        logger.warning(f"写入负缓存失败: {e}")


def _build_permission_key(user_context: dict[str, Any] | None) -> str:
    """A5: 根据用户权限上下文构造权限指纹

    - super_admin/admin：返回 "role:admin"（同类角色共享缓存）
    - 普通用户：返回 "role:user|kb:{sorted_kb_ids_hash}"（KB 成员资格相同的用户共享缓存）
    - user_context 为 None（如 chitchat 路径）：返回空串（不影响原逻辑）
    """
    if not user_context:
        return ""
    role = user_context.get("role", "user")
    if role in ("super_admin", "admin"):
        return "role:admin"
    kb_memberships = user_context.get("kb_memberships")
    # 兼容 set（旧结构）与 dict {kb_id: role}（阶段 A 新结构）
    if isinstance(kb_memberships, dict):
        # 成员库 + 角色参与指纹，避免不同角色共享检索缓存
        kb_fp = "|".join(f"{k}:{v}" for k, v in sorted(kb_memberships.items()))
    elif isinstance(kb_memberships, set):
        kb_fp = "|".join(sorted(kb_memberships))
    else:
        kb_fp = ""
    if kb_fp:
        kb_hash = hashlib.sha256(kb_fp.encode("utf-8")).hexdigest()[:8]
        return f"role:user|kb:{kb_hash}"
    return "role:user|kb:none"


async def _build_user_context(db: AsyncSession, current_user: dict, tenant_id: uuid.UUID | None) -> dict[str, Any]:
    """A5: 构造 RAG 检索权限上下文（密级隔离阶段 A）

    返回 {user_id, tenant_id, role, kb_memberships, kb_policies}：
    - super_admin：kb_memberships 为 "*"（通配符，Retriever 跳过过滤）
    - 普通用户：kb_memberships = {kb_id: 成员角色}（kb_admin/kb_editor/kb_viewer），
      kb_policies = {kb_id: {allow_confidential_preview, allow_secret_preview}}（KB 密级直访策略）。
      检索层据此按「成员角色 + KB 策略」判定 confidential/secret 可见性（阶段 A）。
    用 Redis 缓存（5 分钟 TTL），KB 成员/策略变更时由 knowledge API 主动失效。
    """
    user_id = current_user.get("user_id")
    role = current_user.get("role", "user")
    switched_tenant_id = current_user.get("switched_tenant_id")

    # super_admin 无过滤
    if role == "super_admin":
        return {"user_id": user_id, "tenant_id": tenant_id, "role": role, "kb_memberships": "*", "switched_tenant_id": switched_tenant_id}

    # 普通用户：先查 Redis 缓存（缓存结构 v2：{kb_id: role} + policies）
    cache_key = f"user:kb_access:{user_id}"
    try:
        redis = await get_redis()
        cached = await redis.get(cache_key)
        if cached:
            import json as _json
            cached_data = _json.loads(cached)
            return {
                "user_id": user_id, "tenant_id": tenant_id, "role": role,
                "kb_memberships": cached_data.get("members", {}),
                "kb_policies": cached_data.get("policies", {}),
                "switched_tenant_id": switched_tenant_id,
            }
    except Exception as e:
        logger.warning(f"读取用户 KB 访问上下文缓存失败: {e}")

    # 查 DB：成员角色 + KB 密级策略
    members: dict[str, str] = {}
    policies: dict[str, dict] = {}
    try:
        from app.models.knowledge import KnowledgeBase, KnowledgeBaseMember
        result = await db.execute(
            select(KnowledgeBaseMember.kb_id, KnowledgeBaseMember.role).where(
                KnowledgeBaseMember.user_id == uuid.UUID(user_id)
            )
        )
        rows = result.all()
        members = {str(r[0]): r[1] for r in rows}
        if members:
            kb_rows = (await db.execute(
                select(
                    KnowledgeBase.id,
                    KnowledgeBase.allow_confidential_preview,
                    KnowledgeBase.allow_secret_preview,
                ).where(KnowledgeBase.id.in_([uuid.UUID(k) for k in members.keys()]))
            )).all()
            policies = {
                str(r[0]): {
                    "allow_confidential_preview": bool(r[1]),
                    "allow_secret_preview": bool(r[2]),
                }
                for r in kb_rows
            }
    except Exception as e:
        logger.warning(f"查询用户 KB 访问上下文失败: {e}")
        members = {}
        policies = {}

    # 写回 Redis 缓存（新 key，与旧 set 结构缓存隔离）
    try:
        redis = await get_redis()
        import json as _json
        await redis.set(cache_key, _json.dumps({"members": members, "policies": policies}), ex=300)
    except Exception as e:
        logger.warning(f"写入用户 KB 访问上下文缓存失败: {e}")

    return {
        "user_id": user_id, "tenant_id": tenant_id, "role": role,
        "kb_memberships": members, "kb_policies": policies,
        "switched_tenant_id": switched_tenant_id,
    }


# M6: 会话历史 sources 权限过滤（规则与 retriever._post_filter_by_permission 对齐）
_SOURCE_HIDDEN_PLACEHOLDER = "该内容在当前权限下不可见"


def _source_visible_to_user(source: dict, user_context: dict[str, Any]) -> bool:
    """单个引用来源是否对当前用户可见

    - super_admin/admin：全部可见
    - public/internal：可见
    - confidential/secret：需为该 KB 成员且满足密级直访条件
      （kb_admin 全可见；kb_editor/kb_viewer 需 KB allow_*_preview 开启，否则走审批提权）
    - 无 kb_id（legacy 数据）的敏感来源一律不可见（兜底）
    """
    role = user_context.get("role")
    if role in ("super_admin", "admin"):
        return True
    classification = source.get("classification") or "internal"
    if classification in ("public", "internal"):
        return True
    kb_id = source.get("kb_id")
    if not kb_id:
        return False
    kb_id = str(kb_id)
    members: dict = user_context.get("kb_memberships") or {}
    if kb_id not in members:
        return False
    policies: dict = user_context.get("kb_policies") or {}
    pol = policies.get(kb_id) or {}
    if members.get(kb_id) == "kb_admin":
        return True
    if classification == "confidential":
        return bool(pol.get("allow_confidential_preview"))
    if classification == "secret":
        return bool(pol.get("allow_secret_preview"))
    return False


def _filter_message_sources_by_permission(
    message_dicts: list[dict], user_context: dict[str, Any]
) -> list[dict]:
    """M6: 会话历史消息 sources 权限过滤（纯函数，保留数据不删除）

    无权限的 confidential/secret 引用来源：隐藏 title/content 等明细，
    置为“该内容在当前权限下不可见”占位并标记 permission_hidden=True；
    消息与来源条目本身保留（仅明细脱敏，审计可追溯 chunk_id 等非敏感字段）。
    """
    for m in message_dicts:
        sources = m.get("sources")
        if not isinstance(sources, list):
            continue
        for s in sources:
            if not isinstance(s, dict):
                continue
            if _source_visible_to_user(s, user_context):
                continue
            s["permission_hidden"] = True
            s["title"] = _SOURCE_HIDDEN_PLACEHOLDER
            s["content"] = _SOURCE_HIDDEN_PLACEHOLDER
            s["kb_name"] = None
    return message_dicts


async def _get_tenant_cache_threshold(db: AsyncSession, tenant_id: uuid.UUID | None) -> float:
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
    db: AsyncSession, tenant_id: uuid.UUID | None, query_embedding: list[float],
    fingerprint: str, threshold: float, ttl: int
) -> dict | None:
    """语义缓存查询：在 query_cache 表中按 tenant+fingerprint 过滤后 KNN 检索 top-1

    余弦相似度 = 1 - pgvector <=> 距离，>= threshold 返回结果，否则 None

    租户隔离策略（A3 加固）：
    - super_admin (tenant_id is None) 仅查询 tenant_id IS NULL 的全局缓存
    - 普通租户仅查询 tenant_id = :tid 的本租户缓存
    避免普通租户读到 super_admin 的全局缓存造成跨租户数据泄漏。

    事务隔离（重要）：全程使用独立 session 执行，绝不使用主事务 db。
    主事务持有 user 消息/会话标题等 pending 修改；SET LOCAL 或 KNN 查询一旦失败
    （如 pgvector 版本不支持 hnsw.ef_search），PostgreSQL 事务会进入 aborted 状态，
    若在此用 db.rollback() 会把主事务的 pending 修改一并丢弃，导致用户消息与会话
    标题丢失（"新对话"不更名 bug）。独立 session 出错只影响本次缓存查询，主事务无损。
    """
    from app.core.database import async_session_factory
    try:
        async with async_session_factory() as cache_db:
            from sqlalchemy import text

            from app.core.config import settings as _settings
            # 语义缓存走 HNSW 索引（migration 0010 已从 ivfflat 升级为 HNSW）。
            # SET LOCAL 在独立事务内对 KNN 查询设置 ef_search（召回/速度平衡），
            # 事务结束后自动失效。
            # 注意：SET 语句不支持绑定参数（asyncpg 会拼成 $1 触发语法错误并使事务 aborted，
            # 进而让后续 KNN 查询失败、语义缓存永久 miss）。ef_search 来自配置整数，直接内插安全。
            try:
                await cache_db.execute(
                    text(f"SET LOCAL hnsw.ef_search = {int(_settings.SEMANTIC_CACHE_EF_SEARCH)}")
                )
            except Exception:
                # 旧版 pgvector（<0.5.0）不支持 hnsw.ef_search；SET 失败会使事务进入 aborted，
                # 回滚后后续 KNN 查询自动开启新事务、退回默认 ef_search，缓存链路仍可用
                await cache_db.rollback()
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
            result = await cache_db.execute(sql, params)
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
        # 上抛（而非返回 None）：供 cache_semantic 链路节点标记 failed。
        # 正常未命中仍走函数末尾 return None，调用方据此记 skipped
        logger.warning(f"语义缓存查询失败: {e}")
        raise


async def _semantic_cache_store(
    db: AsyncSession, tenant_id: uuid.UUID | None, query: str,
    query_embedding: list[float], answer: str, sources, fingerprint: str,
    ttft_ms: int | None, rag_ms: int | None, ttl: int,
    max_entries: int = 10000,
) -> None:
    """写入语义缓存到 query_cache 表

    写入前强制 LRU 限制：若当前 tenant+fingerprint 下记录数 >= max_entries，
    按 created_at ASC 删除最老的 (count - max_entries + 1) 条，腾出配额。

    事务隔离（重要）：使用独立 session 执行，写入失败不影响主事务
    （主事务持有用户消息/会话标题等 pending 修改，被回滚会导致消息丢失）。
    """
    from app.core.database import async_session_factory
    try:
        async with async_session_factory() as cache_db:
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
                count_result = await cache_db.execute(count_sql, lru_params)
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
                    await cache_db.execute(delete_sql, delete_params)
                    logger.info(f"语义缓存 LRU 淘汰 {evict_n} 条 (tenant={tenant_id}, fp={fingerprint[:16]})")

            # A6: 全局配额保护（跨 fingerprint），防止知识库频繁更新导致旧 fingerprint 记录累积
            global_max = settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES
            if global_max > 0:
                global_count_sql = text(f"SELECT COUNT(*) FROM query_cache WHERE {tenant_filter}")
                global_count_result = await cache_db.execute(global_count_sql, lru_params)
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
                    await cache_db.execute(global_delete_sql, global_delete_params)
                    logger.info(f"语义缓存全局配额淘汰 {evict_n} 条 (tenant={tenant_id})")

            cache_entry = QueryCache(
                tenant_id=tenant_id,
                query_text=query,
                query_embedding=query_embedding,
                answer=answer,
                sources=sources if isinstance(sources, dict | list) else None,
                fingerprint=fingerprint,
                ttft_ms=ttft_ms,
                rag_ms=rag_ms,
                expires_at=datetime.utcnow() + timedelta(seconds=ttl),
            )
            cache_db.add(cache_entry)
            await cache_db.commit()
    except Exception as e:
        logger.warning(f"写入语义缓存失败: {e}")


async def _refresh_cache_ttl(
    tenant_id: uuid.UUID | None, query: str, fingerprint: str, ttl: int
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
    """获取会话列表（本轮会话始终限本人；显式切换租户后按选中租户过滤）"""
    user_id = uuid.UUID(current_user["user_id"])
    # 会话列表作用域：显式切租户→选中租户；全局角色未切换→本人全部会话（不限租户，避免历史被过滤空）；
    # 其他角色→归属租户
    _sw2 = current_user.get("switched_tenant_id")
    if _sw2:
        scope_tid = uuid.UUID(_sw2)
    elif current_user.get("role") in ("super_admin", "admin"):
        scope_tid = None
    else:
        scope_tid = await _chat_tenant_scope(db, current_user)
    query = select(ChatSession).where(ChatSession.user_id == user_id)
    count_query = select(func.count()).select_from(ChatSession).where(ChatSession.user_id == user_id)
    if scope_tid is not None:
        query = query.where(ChatSession.tenant_id == scope_tid)
        count_query = count_query.where(ChatSession.tenant_id == scope_tid)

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

    message_dicts = [ChatMessageResponse.model_validate(m).model_dump(mode="json") for m in messages]

    # M6: 会话历史 sources 权限过滤——无权限的 confidential/secret 引用明细隐藏（保留数据不删除）
    try:
        _tenant_id = await _chat_tenant_scope(db, current_user)
        _user_context = await _build_user_context(db, current_user, _tenant_id)
        message_dicts = _filter_message_sources_by_permission(message_dicts, _user_context)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[get_session] 历史消息权限过滤失败（降级为原样返回）: {e}")

    # P0-03 回填：历史消息的 chain_trace 未持久化在 chat_messages（仅存于 QARecord 审计），
    # 按 message_id 从 QARecord 批量反查补全，保证历史会话也能查看证据链（复用 QA 审计追溯数据）
    try:
        from app.models.analytics import QARecord

        msg_ids = [m.get("id") for m in message_dicts if m.get("role") == "assistant" and not m.get("chain_trace")]
        if msg_ids:
            qa_rows = (
                await db.execute(
                    select(QARecord.message_id, QARecord.chain_trace).where(
                        QARecord.message_id.in_(msg_ids), QARecord.chain_trace.isnot(None)
                    )
                )
            ).all()
            ct_by_msg = {str(r[0]): r[1] for r in qa_rows}
            if ct_by_msg:
                for m in message_dicts:
                    if m.get("role") == "assistant" and not m.get("chain_trace"):
                        m["chain_trace"] = ct_by_msg.get(str(m.get("id")))
    except Exception as e:
        logger.warning(f"[get_session] QARecord 证据链回填失败: {e}")

    return ApiResponse(data={
        "session": ChatSessionResponse.model_validate(session).model_dump(mode="json"),
        "messages": message_dicts,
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
    # M5: 会话删除时清理组合攻击计数器（Redis best-effort，失败不影响删除）
    try:
        from app.services.output_protection import attack_alerted_key, secret_hits_key
        redis = await get_redis()
        await redis.delete(secret_hits_key(str(session_id)), attack_alerted_key(str(session_id)))
    except Exception as e:
        logger.debug(f"[M5] 清理会话组合攻击计数器失败（静默）: {e}")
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


# ==================== 附件上传 ====================

# 对话附件允许的文件类型
_CHAT_ATTACHMENT_EXTS = {"txt", "csv", "json", "md", "pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt"}
# 单附件解析文本上限（字符）
_CHAT_ATTACHMENT_MAX_TEXT = 50000


@router.post("/sessions/{session_id}/attachments", response_model=ApiResponse)
async def upload_chat_attachment(
    session_id: uuid.UUID,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传对话附件（服务端解析，持久化到 chat_attachments 表）

    - 支持格式：txt/csv/json/md/pdf/docx/doc/xlsx/xls
    - 文件落盘到 data/uploads/chat/{attachment_id}.{ext}
    - 服务端调用 parse_document_content 解析为纯文本（截断 50000 字符）
    - 返回 attachment_id 供后续发送消息时引用
    """
    # 校验会话存在 + 归属
    result = await db.execute(select(ChatSession).where(ChatSession.id == session_id))
    session = result.scalar_one_or_none()
    if not session:
        raise HTTPException(status_code=404, detail="会话不存在")
    _check_session_owner(session, current_user)

    # 校验扩展名
    ext = file.filename.rsplit(".", 1)[-1].lower() if "." in file.filename else ""
    if ext not in _CHAT_ATTACHMENT_EXTS:
        raise HTTPException(status_code=400, detail=f"不支持的附件类型: {ext}，支持: {', '.join(sorted(_CHAT_ATTACHMENT_EXTS))}")

    # 读取文件内容 + 大小校验（10MB）
    content_bytes = await file.read()
    max_size = 10 * 1024 * 1024
    if len(content_bytes) > max_size:
        raise HTTPException(status_code=400, detail="附件大小超过限制(10MB)")

    # 服务端解析文件内容
    from app.api.v1.knowledge import parse_document_content
    parsed_text = await parse_document_content(content_bytes, ext, file.filename)
    parsed_text = parsed_text[:_CHAT_ATTACHMENT_MAX_TEXT]

    # 落盘
    attachment_id = uuid.uuid4()
    upload_dir = "data/uploads/chat"
    os.makedirs(upload_dir, exist_ok=True)
    file_path = f"{upload_dir}/{attachment_id}.{ext}"
    import aiofiles
    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content_bytes)

    # 写入数据库
    attachment = ChatAttachment(
        id=attachment_id,
        session_id=session_id,
        message_id=None,  # 发送消息时回填
        user_id=uuid.UUID(current_user["user_id"]),
        file_name=file.filename,
        file_type=ext,
        file_size=len(content_bytes),
        file_path=file_path,
        parsed_text=parsed_text,
    )
    db.add(attachment)
    await db.commit()

    logger.info(f"对话附件上传成功: attachment_id={attachment_id}, file={file.filename}, size={len(content_bytes)}")

    return ApiResponse(message="附件上传成功", data={
        "attachment_id": str(attachment_id),
        "file_name": file.filename,
        "file_type": ext,
        "file_size": len(content_bytes),
        "parsed_preview": parsed_text[:200],
    })


# ==================== 技能命令处理 ====================

def _try_parse_skill_command(query: str):
    """检测 /skill_name input 格式，返回 (skill_name, input_text) 或 None"""
    match = _SKILL_COMMAND_PATTERN.match(query.strip())
    if match:
        return match.group(1), match.group(2).strip()
    return None


async def _find_skill_by_name(db: AsyncSession, skill_name: str, current_user: dict) -> Skill | None:
    """按 skill_name 查询技能（同租户 + 权限校验）

    可见性规则：
    - super_admin: 查全局
    - 普通 user: 查同租户，且 visibility IN (private[owner], shared, marketplace)
    """
    user_id = uuid.UUID(current_user["user_id"])
    tenant_id = current_user.get("tenant_id")
    role = current_user.get("role")

    query = select(Skill).where(
        Skill.skill_name == skill_name,
        Skill.status == "published",
    )
    if role not in ("super_admin", "admin"):
        if tenant_id is not None:
            query = query.where(Skill.tenant_id == tenant_id)
        else:
            query = query.where(Skill.tenant_id.is_(None))
        # 仅可见：自己的 private + 他人 shared/marketplace
        query = query.where(
            or_(
                Skill.owner_id == user_id,
                Skill.visibility.in_(["shared", "marketplace"]),
            )
        )

    result = await db.execute(query)
    return result.scalar_one_or_none()


def _skill_visible_to_user(skill: Skill, current_user: dict) -> bool:
    """检查技能对当前用户是否可见（与 _find_skill_by_name 的过滤规则一致）

    规则：
    - super_admin / admin：全局可见（仅要求 status=published）
    - 其他用户：同租户 + (owner 或 visibility in shared/marketplace)
    """
    if skill.status != "published":
        return False
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return True
    user_id = uuid.UUID(current_user["user_id"])
    tenant_id = current_user.get("tenant_id")
    # 租户匹配（None 与 None 也算匹配，兼容无租户场景）
    if skill.tenant_id is not None:
        if tenant_id is None or str(skill.tenant_id) != str(tenant_id):
            return False
    else:
        if tenant_id is not None:
            return False
    # owner 或 shared/marketplace
    if skill.owner_id == user_id:
        return True
    if skill.visibility in ("shared", "marketplace"):
        return True
    return False


async def _knowledge_item_visible_to_user(item, current_user: dict, db: AsyncSession) -> bool:
    """检查知识条目对当前用户是否可见（初版仅做租户隔离）

    通过 JOIN KnowledgeBase 校验 tenant_id：
    - super_admin：全局可见
    - 其他用户：仅可见本租户条目

    注：KB 成员资格 / 密级校验由 RAG 检索器内部的 permission_filtered_count 兜底，
    此处前置过滤仅防止跨租户越权引用。
    """
    if current_user.get("role") == "super_admin":
        return True
    from app.models.knowledge import KnowledgeBase
    user_tenant = current_user.get("tenant_id")
    if user_tenant is None:
        # 无租户用户：仅可见无租户 KB 下的条目
        result = await db.execute(
            select(KnowledgeBase.tenant_id).where(KnowledgeBase.id == item.kb_id)
        )
        row = result.first()
        return row is not None and row[0] is None
    result = await db.execute(
        select(KnowledgeBase.tenant_id).where(
            KnowledgeBase.id == item.kb_id,
            KnowledgeBase.tenant_id == uuid.UUID(user_tenant),
        )
    )
    return result.first() is not None


# ==================== Agent 配置修改指令（对话中修改定时调度等配置） ====================

def _detect_agent_config_modify(query: str) -> bool:
    """规则检测：是否包含"修改 Agent 配置/定时调度"意图"""
    if not query:
        return False
    q = query.strip()
    agent_hint = "agent" in q.lower() or "智能体" in q or "调度" in q or "定时" in q
    action_hint = any(kw in q for kw in ("改成", "改为", "调整为", "设置成", "设置为", "修改", "调整", "设置", "变更"))
    schedule_hint = any(kw in q for kw in ("调度", "定时", "周期", "每天", "每周", "每月"))
    return agent_hint and action_hint and schedule_hint


async def _handle_agent_config_modify(
    query: str,
    session_id: uuid.UUID,
    current_user: dict,
    trace,
    user_msg,
    db: AsyncSession,
):
    """解析"修改 Agent 配置"指令 → 定位 Agent → 校验 modify 权限 → 更新 schedule → 回复确认"""
    import json as _json

    from app.rag.llm_output import parse_json_llm_output
    from app.rag.llm_router import TASK_AGENT_PLAN, get_task_llm_config

    parsed = None
    try:
        cfg = get_task_llm_config(TASK_AGENT_PLAN)
        import httpx as _httpx
        prompt = (
            "你是 Agent 配置解析助手。用户想修改某个 Agent 的定时调度配置。\n"
            f"用户输入：{query}\n"
            "请提取：agent 名称（display_name 或 name，不含'Agent'后缀）、"
            "调度类型（daily/weekly/monthly/none，none 表示关闭定时）、"
            "时间（HH:MM 格式）、星期（0=周一,1=周二,...,6=周日，仅 weekly 需要）、"
            "几号（1-31，仅 monthly 需要）。\n"
            "只输出 JSON，不要其他文字，格式："
            '{"agent_name":"...","schedule":{"type":"weekly","time":"00:00","weekday":0,"day_of_month":1,"enabled":true}}'
        )
        async with _httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                f"{cfg['base_url']}/chat/completions",
                json={
                    "model": cfg["model"],
                    "messages": [
                        {"role": "system", "content": "你是配置解析助手，只输出 JSON。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": 200,
                    "stream": False,
                },
                headers={"Authorization": f"Bearer {cfg['api_key']}"},
            )
            resp.raise_for_status()
            parsed = parse_json_llm_output(resp.json()["choices"][0]["message"]["content"])
    except Exception as e:
        logger.warning(f"Agent 配置修改解析失败: {e}")

    async def _reply(msg: str, intent: str = "config_modify"):
        async def _stream():
            yield f"event: thinking\ndata: {_json.dumps({'status': 'analyzing', 'intent': intent})}\n\n"
            yield f"event: token\ndata: {_json.dumps({'content': msg, 'index': 0})}\n\n"
            try:
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id, role="assistant", content=msg,
                        sources=[], intent=intent, tokens_used=len(msg),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success", metadata={"reason": "config_modify"})
                await trace.flush(message_id=assistant_msg.id)
            except Exception as e:
                await trace.record("persist", "failed", error_message=str(e))
                await trace.flush()
            yield f"event: done\ndata: {_json.dumps({'sources': [], 'intent': intent})}\n\n"
        return StreamingResponse(_stream(), media_type="text/event-stream")

    trace.user_query = query
    trace.intent = "config_modify"
    await trace.record("intent_recognition", "skipped", metadata={"reason": "config_modify"})
    await trace.record("cache_exact", "skipped", metadata={"reason": "config_modify"})
    await trace.record("cache_semantic", "skipped", metadata={"reason": "config_modify"})
    await trace.record("query_rewrite", "skipped", metadata={"reason": "config_modify"})
    await trace.record("embedding", "skipped", metadata={"reason": "config_modify"})
    await trace.record("vector_search", "skipped", metadata={"reason": "config_modify"})
    await trace.record("keyword_search", "skipped", metadata={"reason": "config_modify"})
    await trace.record("graph_search", "skipped", metadata={"reason": "config_modify"})
    await trace.record("rerank", "skipped", metadata={"reason": "config_modify"})
    await trace.record("rag_retrieval", "skipped", metadata={"reason": "config_modify"})
    await trace.record("llm_generate", "skipped", metadata={"reason": "config_modify"})
    await trace.record("agent_planning", "skipped", metadata={"reason": "config_modify"})

    if not parsed or not isinstance(parsed, dict) or not parsed.get("agent_name"):
        return await _reply(
            "抱歉，我未能识别出您想修改哪个 Agent 的调度配置。请按以下格式说明：\n"
            "「把[Agent名称]的定时调度改为[每天/每周X/每月X日] [时间]」",
            "config_modify_parse_failed",
        )

    agent_name = str(parsed["agent_name"]).strip()
    schedule = parsed.get("schedule") or {}
    sched_type = str(schedule.get("type") or "none")
    if sched_type not in ("daily", "weekly", "monthly", "none"):
        return await _reply("抱歉，定时调度类型仅支持：每天/每周/每月/关闭。", "config_modify_parse_failed")

    # 定位 Agent（display_name/name 精确 → 模糊）
    tq = select(AgentTemplate).where(
        AgentTemplate.status == "published",
        or_(AgentTemplate.display_name == agent_name, AgentTemplate.name == agent_name),
    )
    result = await db.execute(tq)
    template = result.scalars().first()
    if not template:
        result = await db.execute(
            select(AgentTemplate).where(
                AgentTemplate.status == "published",
                AgentTemplate.display_name.ilike(f"%{agent_name}%"),
            )
        )
        template = result.scalars().first()
    if not template:
        return await _reply(f"未找到名为「{agent_name}」的 Agent，请检查名称是否正确。", "config_modify_not_found")

    # 校验修改权限：owner/admin 或 AgentMember.role=modify
    from app.models.agent import AgentMember as AgentMemberModel
    _u_role = current_user.get("role")
    _u_id = uuid.UUID(current_user["user_id"])
    _can_modify = _u_role in ("super_admin", "admin") or template.owner_id == _u_id
    if not _can_modify:
        _am_res = await db.execute(
            select(AgentMemberModel).where(
                AgentMemberModel.agent_template_id == template.id,
                AgentMemberModel.user_id == _u_id,
            )
        )
        _am = _am_res.scalar_one_or_none()
        _can_modify = bool(_am and _am.role == "modify")
    if not _can_modify:
        return await _reply(
            f"您没有修改 Agent「{template.display_name}」配置的权限。请联系创建者或管理员为您授权。",
            "config_modify_denied",
        )

    # 更新 schedule（保留未覆盖字段）
    normalized = {
        "type": sched_type,
        "time": str(schedule.get("time") or "00:00"),
        "weekday": int(schedule.get("weekday") or 0),
        "day_of_month": int(schedule.get("day_of_month") or 1),
        "enabled": bool(schedule.get("enabled", True)) if sched_type != "none" else False,
    }
    if sched_type == "none":
        normalized["enabled"] = False
    current = template.schedule or {}
    current.update(normalized)
    template.schedule = current
    await db.commit()

    if sched_type == "none":
        confirm = f"已关闭 Agent「{template.display_name}」的定时调度。"
    else:
        desc = {
            "daily": "每天",
            "weekly": f"每周{['一','二','三','四','五','六','日'][normalized['weekday'] % 7]}",
            "monthly": f"每月{normalized['day_of_month']}日",
        }[sched_type]
        confirm = f"已将 Agent「{template.display_name}」的定时调度设置为：{desc} {normalized['time']}。"
    return await _reply(confirm)


async def _execute_agent_in_chat(
    agent_template_id: str,
    input_text: str,
    session_id: uuid.UUID,
    session: ChatSession,
    current_user: dict,
    trace: _TraceCollector,
    user_msg: ChatMessage,
    data: ChatMessageRequest,
    db: AsyncSession,
):
    """在对话中执行 Agent（SSE 流式）

    当用户消息携带 agent_template_id 时，走 Agent 编排路径：
    1. 加载 Agent 模板
    2. 收集附件/知识条目文本
    3. 调用 AgentOrchestrator 流式执行
    4. SSE 推送进度 + token + 完成
    5. 持久化 assistant 消息
    """
    from app.models.agent import AgentTemplate
    from app.rag.agent_engine import AgentProgressEvent, agent_orchestrator

    # 加载 Agent 模板
    try:
        template_uuid = uuid.UUID(agent_template_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="agent_template_id 格式无效")

    template = await db.get(AgentTemplate, template_uuid)
    if not template or template.status != "published":
        raise HTTPException(status_code=404, detail="Agent 模板不存在或未发布")

    # 成员级执行权限校验：owner/admin 或 AgentMember.role in (execute, modify)
    # 无权限直接返回兜底话术，不执行 Agent 编排
    from app.models.agent import AgentMember as AgentMemberModel
    _u_role = current_user.get("role")
    _u_id = uuid.UUID(current_user["user_id"])
    _agent_ok = (
        _u_role in ("super_admin", "admin")
        or template.owner_id == _u_id
    )
    if not _agent_ok:
        _am_res = await db.execute(
            select(AgentMemberModel).where(
                AgentMemberModel.agent_template_id == template.id,
                AgentMemberModel.user_id == _u_id,
            )
        )
        _am = _am_res.scalar_one_or_none()
        _agent_ok = bool(_am and _am.role in ("execute", "modify"))
    if not _agent_ok:
        async def _agent_denied_stream():
            yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'agent_permission_denied'})}\n\n"
            denied_msg = (
                f"您没有权限使用 Agent「{template.display_name}」。"
                f"如需使用，请联系 Agent 创建者或管理员为您授权。"
            )
            yield f"event: token\ndata: {json.dumps({'content': denied_msg, 'index': 0})}\n\n"
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': 'agent_permission_denied'})}\n\n"

        await trace.record("agent_planning", "skipped", metadata={"reason": "agent_permission_denied"})
        await trace.record("agent_tool_call", "skipped", metadata={"reason": "agent_permission_denied"})
        return StreamingResponse(_agent_denied_stream(), media_type="text/event-stream")

    trace.user_query = input_text
    trace.intent = "agent"

    # 收集附件文本
    attachment_texts: list[str] = []
    attachment_meta: list = []
    if data.attachment_ids:
        att_result = await db.execute(
            select(ChatAttachment).where(
                ChatAttachment.id.in_([uuid.UUID(aid) for aid in data.attachment_ids]),
                ChatAttachment.session_id == session_id,
            )
        )
        atts = att_result.scalars().all()
        for att in atts:
            att.message_id = user_msg.id
            attachment_texts.append(att.parsed_text)
            attachment_meta.append({
                "attachment_id": str(att.id),
                "file_name": att.file_name,
                "file_type": att.file_type,
            })
        await db.flush()
    if attachment_meta:
        user_msg.attachments = attachment_meta

    # 收集知识条目文本
    knowledge_texts: list[str] = []
    if data.knowledge_item_ids:
        from app.models.knowledge import KnowledgeItem
        try:
            ki_result = await db.execute(
                select(KnowledgeItem).where(
                    KnowledgeItem.id.in_([uuid.UUID(kid) for kid in data.knowledge_item_ids]),
                )
            )
            items = ki_result.scalars().all()
            for item in items:
                if await _knowledge_item_visible_to_user(item, current_user, db):
                    knowledge_texts.append(item.content or '')
        except (ValueError, Exception) as e:
            logger.warning(f"Agent 路径 knowledge_item_ids 解析失败: {e}")

    # 标记跳过的常规节点
    await trace.record("intent_recognition", "skipped", metadata={"reason": "agent_path"})
    await trace.record("cache_exact", "skipped", metadata={"reason": "agent_path"})
    await trace.record("cache_semantic", "skipped", metadata={"reason": "agent_path"})
    await trace.record("query_rewrite", "skipped", metadata={"reason": "agent_path"})
    await trace.record("embedding", "skipped", metadata={"reason": "agent_path"})
    await trace.record("vector_search", "skipped", metadata={"reason": "agent_path"})
    await trace.record("keyword_search", "skipped", metadata={"reason": "agent_path"})
    await trace.record("graph_search", "skipped", metadata={"reason": "agent_path"})
    await trace.record("rerank", "skipped", metadata={"reason": "agent_path"})
    await trace.record("rag_retrieval", "skipped", metadata={"reason": "agent_path"})
    await trace.record("llm_generate", "skipped", metadata={"reason": "agent_path"})

    # Agent 规划节点
    plan_start = time.time()
    await trace.record("agent_planning", "running")
    try:
        # 验证模板可用
        await trace.record("agent_planning", "success",
                           duration_ms=int((time.time() - plan_start) * 1000),
                           metadata={"template": template.name, "task_type": template.task_type})
    except Exception as e:
        await trace.record("agent_planning", "failed", error_message=str(e))

    # Agent 记忆读取节点
    mem_start = time.time()
    await trace.record("agent_memory_read", "running")
    if template.enable_memory:
        try:
            from app.rag.agent_engine import MemoryManager
            # 读取短期记忆（不阻塞主流程）
            await MemoryManager.read_short_term(str(session_id))
            await trace.record("agent_memory_read", "success",
                               duration_ms=int((time.time() - mem_start) * 1000))
        except Exception as e:
            await trace.record("agent_memory_read", "failed", error_message=str(e))
    else:
        await trace.record("agent_memory_read", "skipped", metadata={"reason": "memory_disabled"})

    async def _stream():
        final_output = ""
        tool_start = time.time()
        await trace.record("agent_tool_call", "running")
        try:
            async for chunk in agent_orchestrator.execute(
                template=template,
                user_input=input_text,
                chat_session_id=str(session_id),
                user_context=current_user,
                knowledge_texts=knowledge_texts or None,
                attachment_texts=attachment_texts or None,
            ):
                if isinstance(chunk, AgentProgressEvent):
                    yield f"event: progress\ndata: {json.dumps({'step_index': chunk.step_index, 'step_name': chunk.step_name, 'status': chunk.status, 'total_steps': chunk.total_steps, 'message': chunk.message}, ensure_ascii=False)}\n\n"
                elif isinstance(chunk, str):
                    final_output += chunk
                    yield f"event: token\ndata: {json.dumps({'content': chunk, 'index': 0})}\n\n"
            await trace.record("agent_tool_call", "success",
                               duration_ms=int((time.time() - tool_start) * 1000))
        except Exception as e:
            await trace.record("agent_tool_call", "failed", error_message=str(e))
            logger.error(f"Agent 执行失败: {e}")
            error_msg = f"Agent 执行失败: {e}"
            yield f"event: token\ndata: {json.dumps({'content': error_msg, 'index': 0})}\n\n"
            final_output = error_msg

        # Agent 记忆写入节点
        if template.enable_memory and final_output:
            try:
                from app.rag.agent_engine import MemoryManager
                await MemoryManager.write_short_term(
                    str(session_id), "last_output", final_output[:2000]
                )
                await trace.record("agent_memory_write", "success")
            except Exception as e:
                await trace.record("agent_memory_write", "failed", error_message=str(e))
        else:
            await trace.record("agent_memory_write", "skipped", metadata={"reason": "memory_disabled"})

        # 持久化 assistant 消息
        try:
            async with async_session_factory() as save_session:
                assistant_msg = ChatMessage(
                    session_id=session_id, role="assistant",
                    content=final_output, sources=[], intent="agent",
                    tokens_used=len(final_output),
                )
                save_session.add(assistant_msg)
                sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                sess_obj = sess_result.scalar_one_or_none()
                if sess_obj:
                    sess_obj.message_count = (sess_obj.message_count or 0) + 1
                await save_session.commit()
            await trace.record("persist", "success",
                               metadata={"message_id": str(assistant_msg.id), "reason": "agent"})
            await trace.flush(message_id=assistant_msg.id)
        except Exception as e:
            await trace.record("persist", "failed", error_message=str(e))
            await trace.flush()

        chat_messages_total.labels(
            tenant_id=str(session.tenant_id) if session.tenant_id else "global", role="assistant"
        ).inc()
        yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': 'agent', 'agent_template': template.name})}\n\n"

    return StreamingResponse(_stream(), media_type="text/event-stream")


async def _execute_skill_stream(
    skill: Skill,
    skill_input: str,
    session_id: uuid.UUID,
    session: ChatSession,
    current_user: dict,
    trace: "_TraceCollector",
    user_msg: ChatMessage,
    attachment_texts: list[str] | None = None,
    knowledge_texts: list[str] | None = None,
    attachment_names: list[str] | None = None,
    knowledge_names: list[str] | None = None,
):
    """执行技能并返回 StreamingResponse 生成器

    流程：
    1. 标记 trace 节点（intent/cache/rag 跳过，llm_generate 执行）
    2. 调用 skill_engine.execute_stream() 流式生成（携带附件/知识条目上下文）
    3. 持久化 assistant 消息（独立 session）
    4. 返回 SSE 事件流
    """
    # 构造 user_context（供 skill_engine RAG 检索用）
    user_context = {
        "user_id": current_user["user_id"],
        "tenant_id": current_user.get("tenant_id"),
        "role": current_user.get("role"),
        "kb_memberships": {},  # 技能执行简化处理，不查 KB 成员资格
    }

    # 标记跳过的节点
    await trace.record("intent_recognition", "skipped", metadata={"reason": "skill_command", "skill_name": skill.skill_name})
    await trace.record("cache_exact", "skipped", metadata={"reason": "skill_command"})
    await trace.record("cache_semantic", "skipped", metadata={"reason": "skill_command"})
    await trace.record("query_rewrite", "skipped", metadata={"reason": "skill_command"})
    if not skill.enable_rag:
        await trace.record("embedding", "skipped", metadata={"reason": "skill_no_rag"})
        await trace.record("vector_search", "skipped", metadata={"reason": "skill_no_rag"})
        await trace.record("keyword_search", "skipped", metadata={"reason": "skill_no_rag"})
        await trace.record("graph_search", "skipped", metadata={"reason": "skill_no_rag"})
        await trace.record("rerank", "skipped", metadata={"reason": "skill_no_rag"})
        await trace.record("rag_retrieval", "skipped", metadata={"reason": "skill_no_rag"})
    else:
        # 技能启用 RAG：检索步骤由 skill_engine 内部统一执行，链路追踪不细化到子步骤
        await trace.record("embedding", "success", metadata={"reason": "skill_rag_internal"})
        await trace.record("vector_search", "success", metadata={"reason": "skill_rag_internal"})
        await trace.record("keyword_search", "success", metadata={"reason": "skill_rag_internal"})
        await trace.record("graph_search", "success", metadata={"reason": "skill_rag_internal"})
        await trace.record("rerank", "success", metadata={"reason": "skill_rag_internal"})

    async def _stream():
        # 推送 thinking 事件
        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'skill', 'skill_name': skill.skill_name, 'skill_display_name': skill.display_name})}\n\n"

        # 推送检索阶段提示（若启用 RAG）
        if skill.enable_rag:
            yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'skill_name': skill.skill_name})}\n\n"

        # LLM 流式生成
        llm_start = time.time()
        full_response = ""
        first_token_time = None
        try:
            async for chunk in skill_engine.execute_stream(
                skill=skill,
                input_text=skill_input,
                input_params={},
                user_context=user_context,
                session_id=session_id,
                message_id=None,  # assistant 消息尚未创建，后续回填
                attachment_texts=attachment_texts,
                knowledge_texts=knowledge_texts,
                attachment_names=attachment_names,
                knowledge_names=knowledge_names,
            ):
                if isinstance(chunk, SkillProgressEvent):
                    # 进度事件 → SSE progress
                    progress_data = json.dumps({
                        "completed": chunk.completed,
                        "total": chunk.total,
                        "doc_name": chunk.doc_name,
                        "status": chunk.status,
                    })
                    yield f"event: progress\ndata: {progress_data}\n\n"
                else:
                    # 文本 token → SSE token
                    if first_token_time is None:
                        first_token_time = time.time()
                        ttft = int((first_token_time - llm_start) * 1000)
                        rag_ttft_seconds.labels(tenant_id=str(session.tenant_id) if session.tenant_id else "global").observe(ttft / 1000)
                    full_response += chunk
                    yield f"event: token\ndata: {json.dumps({'content': chunk, 'index': 0})}\n\n"

            # 记录 LLM 节点
            await trace.record("llm_generate", "success",
                               duration_ms=int((time.time() - llm_start) * 1000),
                               metadata={"skill_name": skill.skill_name,
                                         "ttft_ms": int((first_token_time - llm_start) * 1000) if first_token_time else 0,
                                         "tokens_used": len(full_response)})

            # 标记 RAG 节点（若启用）
            if skill.enable_rag:
                await trace.record("rag_retrieval", "success",
                                   metadata={"reason": "skill_rag", "skill_name": skill.skill_name})

        except Exception as e:
            logger.warning(f"技能 LLM 流式生成异常: {skill.skill_name}, error: {e}")
            if not full_response:
                full_response = f"技能执行失败: {e}"
                yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            await trace.record("llm_generate", "failed",
                               duration_ms=int((time.time() - llm_start) * 1000),
                               error_message=str(e),
                               metadata={"skill_name": skill.skill_name})

        # ===== 持久化 assistant 消息 =====
        ps_start = time.time()
        try:
            async with async_session_factory() as save_session:
                assistant_msg = ChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=full_response,
                    sources=[],
                    intent="skill",
                    tokens_used=len(full_response),
                )
                save_session.add(assistant_msg)
                sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                sess_obj = sess_result.scalar_one_or_none()
                if sess_obj:
                    sess_obj.message_count = (sess_obj.message_count or 0) + 1
                await save_session.commit()
            await trace.record("persist", "success",
                               duration_ms=int((time.time() - ps_start) * 1000),
                               metadata={"message_id": str(assistant_msg.id), "skill_name": skill.skill_name})
            await trace.flush(message_id=assistant_msg.id)
        except Exception as e:
            await trace.record("persist", "failed",
                               duration_ms=int((time.time() - ps_start) * 1000) if 'ps_start' in locals() else 0,
                               error_message=str(e))
            await trace.flush()

        chat_messages_total.labels(tenant_id=str(session.tenant_id) if session.tenant_id else "global", role="assistant").inc()
        yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': 'skill', 'skill_name': skill.skill_name})}\n\n"

    return StreamingResponse(_stream(), media_type="text/event-stream")


# ==================== P1-08: 活数据检索（Text-to-SQL 数据查询分支） ====================

# 数据源选择关键词（用于 query ↔ 数据源匹配打分）
_DATA_SOURCE_MATCH_KEYWORDS = ("工单", "订单", "台账", "资产", "库存", "设备", "客户", "报表", "账本", "采购", "销售")


async def _list_visible_data_sources(db: AsyncSession, current_user: dict, tenant_id: uuid.UUID | None) -> list:
    """当前用户可用的只读数据源（沿用租户隔离 + 成员白名单，与 Agent 执行策略一致）

    - 系统级（tenant_id=None）数据源对全部启用租户可见
    - 全局管理员（super_admin/admin）或数据源 owner 始终可见
    - 配置了成员白名单的数据源仅白名单成员可见；未配置成员者视为租户内开放
    """
    from app.models.agent import AgentDataSource, AgentDataSourceMember
    query = select(AgentDataSource).where(AgentDataSource.status == "active")
    if tenant_id is not None:
        query = query.where(or_(AgentDataSource.tenant_id == tenant_id, AgentDataSource.tenant_id.is_(None)))
    query = query.order_by(AgentDataSource.created_at.asc())
    result = await db.execute(query)
    sources = result.scalars().all()

    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return sources
    user_id = uuid.UUID(current_user["user_id"])
    visible: list = []
    for ds in sources:
        if ds.owner_id == user_id:
            visible.append(ds)
            continue
        member_res = await db.execute(
            select(AgentDataSourceMember).where(
                AgentDataSourceMember.data_source_id == ds.id,
                AgentDataSourceMember.user_id == user_id,
            )
        )
        if member_res.scalar_one_or_none():
            visible.append(ds)
            continue
        has_members = (await db.execute(
            select(func.count()).select_from(AgentDataSourceMember)
            .where(AgentDataSourceMember.data_source_id == ds.id)
        )).scalar_one() > 0
        if not has_members:
            visible.append(ds)
    return visible


def _pick_data_source(ds_list: list, query: str) -> Any:
    """按 query 与数据源名称/描述/表名包含的业务实体词匹配度选源，无匹配取第一个"""
    best, best_score = ds_list[0], 0
    for ds in ds_list:
        schema_hint = (ds.config or {}).get("schema_hint") or []
        table_names = " ".join(str(t.get("name", "")) for t in schema_hint)
        haystack = f"{ds.name} {ds.display_name or ''} {ds.description or ''} {table_names}"
        score = sum(1 for kw in _DATA_SOURCE_MATCH_KEYWORDS if kw in haystack or kw in query)
        if score > best_score:
            best, best_score = ds, score
    return best


def _data_table_to_text(exec_result: dict, max_chars: int = 8000) -> str:
    """将数据源执行结果格式化为 LLM 摘要可读文本"""
    columns = exec_result.get("columns") or []
    rows = exec_result.get("rows") or []
    header = ", ".join(str(c) for c in columns)
    lines = [f"字段：{header}", f"共 {exec_result.get('row_count', len(rows))} 行"]
    for row in rows[:20]:
        lines.append(" | ".join(f"{k}={v}" for k, v in row.items()))
    return "\n".join(lines)[:max_chars]


def _extract_sql_table(sql: str) -> str:
    """从只读 SQL 提取主数据表名（溯源展示用），形如 schema.table 或 table"""
    if not sql:
        return ""
    import re

    m = re.search(r"\bFROM\s+([`\"\[]?[\w.]+[`\"\]]?)", sql, re.IGNORECASE)
    if not m:
        m = re.search(r"\bJOIN\s+([`\"\[]?[\w.]+[`\"\]]?)", sql, re.IGNORECASE)
    if not m:
        return ""
    return m.group(1).strip('`"[]')


async def _build_data_summary(
    query: str,
    exec_result: dict,
    ds: Any,
    retrieved_docs: list | None = None,
) -> str:
    """LLM 生成数据查询结果摘要（混合类附带知识库文档融合）；失败降级为模板摘要"""
    context = [{"content": f"数据查询结果（{ds.display_name or ds.name}）：\n{_data_table_to_text(exec_result)}"}]
    if retrieved_docs:
        docs_text = "\n".join((d.get("content") or "")[:500] for d in retrieved_docs[:5])
        if docs_text:
            context.append({"content": f"知识库相关文档（供融合参考）：\n{docs_text}"})
    try:
        summary = await generator.generate(query, context, intent="data_query")
        if summary and summary.strip():
            return summary.strip()[:600]
    except Exception as e:
        logger.warning(f"[data_query] 摘要生成失败，使用模板降级: {e}")
    # 降级模板（不依赖 LLM）
    columns = exec_result.get("columns") or []
    rows = exec_result.get("rows") or []
    n = exec_result.get("row_count", len(rows))
    if not rows:
        return "查询完成，未返回数据。"
    return f"查询完成：共 {n} 行，字段为 {', '.join(str(c) for c in columns)}。"


async def _execute_data_query_branch(
    *,
    query: str,
    session_id: uuid.UUID,
    session,
    current_user: dict,
    trace: _TraceCollector,
    db: AsyncSession,
    route: str,
    intent_label: str,
) -> StreamingResponse:
    """data_query 意图执行分支：数据源选择 → Text-to-SQL → 只读执行 → 结构化结果 SSE 透出

    - route == 'mixed'：先 RAG 检索，结果与数据查询融合后由 LLM 生成
    - route == 'data' ：纯数据查询
    未配置数据源 / 生成失败 / 校验失败 / 执行失败 → 降级为引导话术（不暴露 SQL 细节）。
    """
    async def data_query_stream():
        # 租户作用域（与主流程一致：切换租户 > 非全局角色自身租户 > 会话租户）
        _sw = current_user.get("switched_tenant_id")
        if _sw:
            tenant_id = uuid.UUID(_sw)
        elif current_user.get("role") not in ("super_admin", "admin"):
            tenant_id = (await _chat_tenant_scope(db, current_user)) or session.tenant_id
        else:
            tenant_id = session.tenant_id
        user_context = await _build_user_context(db, current_user, tenant_id)

        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': intent_label, 'route': route})}\n\n"

        # ---- 数据源选择（沿用租户隔离）----
        try:
            ds_list = await _list_visible_data_sources(db, current_user, tenant_id)
        except Exception as e:
            logger.warning(f"[data_query] 数据源列表查询失败: {e}")
            ds_list = []

        if not ds_list:
            # 未配置数据源：降级引导话术
            full_response = (
                "您的问题需要查询业务数据（台账/工单/订单等），但当前租户尚未配置可用的数据源。\n\n"
                "请联系管理员在「Agent → 数据源管理」中配置数据源（支持 PostgreSQL 只读查询），"
                "配置完成后即可为您进行活数据检索。"
            )
            yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            await trace.record("vector_search", "skipped", metadata={"reason": "data_query_no_source"})
            await trace.record("keyword_search", "skipped", metadata={"reason": "data_query_no_source"})
            await trace.record("graph_search", "skipped", metadata={"reason": "data_query_no_source"})
            await trace.record("rerank", "skipped", metadata={"reason": "data_query_no_source"})
            await trace.record("rag_retrieval", "skipped", metadata={"reason": "data_query_no_source"})
            await trace.record("llm_generate", "skipped", metadata={"reason": "data_query_no_source"})
            # 持久化 + 审计
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id, role="assistant",
                        content=full_response, sources=[], intent=intent_label,
                        tokens_used=len(full_response),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id), "reason": "data_query_no_source"})
            except Exception as e:
                await trace.record("persist", "failed", error_message=str(e))
            data_chain = _minimal_chain_trace(query, "data_query_no_source")
            data_chain["generation"] = {"model": settings.LLM_MODEL, "duration_ms": 0, "status": "skipped", "reason": "data_query_no_source"}
            trace.chain_trace = data_chain
            await trace.flush(message_id=assistant_msg.id)
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id, message_id=assistant_msg.id, tenant_id=tenant_id,
                user_id=current_user.get("user_id"), question=query,
                intent_route=intent_label, answer=full_response, sources=[],
                chain_trace=data_chain,
            )))
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label, 'chain_trace': data_chain, 'data_result': None})}\n\n"
            return

        ds = _pick_data_source(ds_list, query)

        # ---- 混合类：先 RAG 检索 ----
        retrieved_docs: list = []
        chain_trace = _minimal_chain_trace(query, "data_query")
        if route == "mixed":
            yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'sources_count': 0, 'route': 'mixed'})}\n\n"
            rag_start = time.time()
            try:
                retriever_inst = HybridRetriever()
                retrieved_docs = await retriever_inst.retrieve(
                    query, top_k=10, user_context=user_context
                )
                chain_trace = getattr(retriever_inst, "chain_trace", None) or chain_trace
                rag_ms = int((time.time() - rag_start) * 1000)
                await trace.record("rag_retrieval", "success",
                                   duration_ms=rag_ms,
                                   metadata={"retrieved_count": len(retrieved_docs), "route": "mixed"})
                # M7: data_query 混合检索埋点（retrieve，采样 + 静默失败）
                try:
                    from app.services.audit_classification import (
                        ACTION_RETRIEVE,
                        SENSITIVE_CLASSIFICATIONS,
                        audit_classification_event,
                        should_sample_retrieve,
                    )
                    if should_sample_retrieve():
                        _cls_set = {
                            (d.get("classification") or "internal")
                            for d in retrieved_docs
                            if d.get("classification")
                        }
                        await audit_classification_event(
                            action=ACTION_RETRIEVE,
                            user_id=current_user.get("user_id"),
                            tenant_id=tenant_id,
                            resource_type="rag_retrieval",
                            resource_id=None,
                            detail={
                                "classification": sorted(_cls_set),
                                "sensitive_classifications": sorted(
                                    _cls_set & set(SENSITIVE_CLASSIFICATIONS)
                                ),
                                "filtered_count": getattr(retriever_inst, "permission_filtered_count", 0),
                                "tenant": str(tenant_id) if tenant_id else None,
                                "permission_key": _build_permission_key(user_context),
                            },
                        )
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[M7] retrieve 审计埋点失败（静默）: {e}")
                for node_name in ("vector_search", "keyword_search"):
                    sub = (getattr(retriever_inst, "last_trace", {}) or {}).get(node_name, {})
                    await trace.record(node_name, sub.get("status", "skipped"),
                                       duration_ms=sub.get("duration_ms"),
                                       metadata={"count": sub.get("count", 0)})
            except Exception as e:
                logger.warning(f"[data_query] 混合检索失败，仅用数据查询: {e}")
                await trace.record("rag_retrieval", "failed", error_message=str(e))
        else:
            await trace.record("vector_search", "skipped", metadata={"reason": "data_query_pure"})
            await trace.record("keyword_search", "skipped", metadata={"reason": "data_query_pure"})
            await trace.record("graph_search", "skipped", metadata={"reason": "data_query_pure"})
            await trace.record("rerank", "skipped", metadata={"reason": "data_query_pure"})
            await trace.record("rag_retrieval", "skipped", metadata={"reason": "data_query_pure"})

        # ---- Text-to-SQL 生成 + 校验 ----
        llm_start = time.time()
        gen = await text_to_sql.text_to_sql_query(query, ds)
        if not gen["ok"]:
            full_response = (
                f"抱歉，暂时无法完成这项数据查询：{gen['error']}。\n\n"
                "您可以尝试更具体的表述，例如「统计本月工单数量」「按状态汇总工单」等。"
            )
            yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            await trace.record("llm_generate", "failed",
                               duration_ms=int((time.time() - llm_start) * 1000),
                               error_message=gen["error"])
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id, role="assistant",
                        content=full_response, sources=[], intent=intent_label,
                        tokens_used=len(full_response),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id), "reason": "text2sql_failed"})
            except Exception as e:
                await trace.record("persist", "failed", error_message=str(e))
            chain_trace["generation"] = {"model": settings.LLM_MODEL, "duration_ms": int((time.time() - llm_start) * 1000), "status": "failed", "reason": "text2sql_failed"}
            # 证据链泛化：生成失败时记录数据库证据失败项（无 SQL 可复跑）
            chain_trace.setdefault("recall", []).append({
                "source": "database",
                "count": 0,
                "row_count": 0,
                "rows_sample": [],
                "data_source": ds.display_name or ds.name,
                "status": "failed",
                "reason": "text2sql_failed",
                "route": route,
                "duration_ms": int((time.time() - llm_start) * 1000),
            })
            trace.chain_trace = chain_trace
            await trace.flush(message_id=assistant_msg.id)
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id, message_id=assistant_msg.id, tenant_id=tenant_id,
                user_id=current_user.get("user_id"), question=query,
                intent_route=intent_label, answer=full_response, sources=[],
                chain_trace=chain_trace,
            )))
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label, 'chain_trace': chain_trace, 'data_result': None})}\n\n"
            return

        # ---- 只读执行（data_source_engine 复用全部安全约束）----
        import copy as _copy
        ds_exec = _copy.copy(ds)
        ds_exec.config = dict(ds.config or {})
        ds_exec.config["sql"] = gen["sql"]
        runtime_ctx = {"user": user_context or {}, "session": {}}
        exec_result = await data_source_engine.execute(ds_exec, runtime_ctx)

        if "error" in exec_result:
            full_response = (
                "抱歉，数据查询执行失败，请稍后重试或换个方式提问。"
                "（查询已通过只读白名单校验，具体执行错误请查看系统日志）"
            )
            yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            await trace.record("llm_generate", "failed",
                               duration_ms=int((time.time() - llm_start) * 1000),
                               error_message=exec_result["error"])
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id, role="assistant",
                        content=full_response, sources=[], intent=intent_label,
                        tokens_used=len(full_response),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id), "reason": "ds_exec_failed"})
            except Exception as e:
                await trace.record("persist", "failed", error_message=str(e))
            chain_trace["generation"] = {"model": settings.LLM_MODEL, "duration_ms": int((time.time() - llm_start) * 1000), "status": "failed", "reason": "ds_exec_failed"}
            # 证据链泛化：执行失败时记录数据库证据失败项（保留已生成的可复跑 SQL 供复核）
            _fail_sql = gen.get("sql") or ""
            chain_trace.setdefault("recall", []).append({
                "source": "database",
                "count": 0,
                "row_count": 0,
                "rows_sample": [],
                "data_source": ds.display_name or ds.name,
                "schema_table": _extract_sql_table(_fail_sql),
                **({"sql": _fail_sql} if _fail_sql else {}),
                "status": "failed",
                "reason": "ds_exec_failed",
                "route": route,
                "duration_ms": int((time.time() - llm_start) * 1000),
            })
            trace.chain_trace = chain_trace
            await trace.flush(message_id=assistant_msg.id)
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id, message_id=assistant_msg.id, tenant_id=tenant_id,
                user_id=current_user.get("user_id"), question=query,
                intent_route=intent_label, answer=full_response, sources=[],
                chain_trace=chain_trace,
            )))
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label, 'chain_trace': chain_trace, 'data_result': None})}\n\n"
            return

        # 组装结构化结果
        table = {"columns": exec_result.get("columns") or [], "rows": exec_result.get("rows") or []}
        chart = text_to_sql.suggest_chart(table["columns"], table["rows"], query)
        summary = await _build_data_summary(query, exec_result, ds, retrieved_docs if route == "mixed" else None)
        sql_text = gen.get("sql") or ""
        # 证据链泛化：数据库查询结果作为最小可复核证据（采样 + 敏感列掩码，安全内建）
        db_evidence = build_database_evidence(
            ds=ds, sql=sql_text, exec_result=exec_result, route=route, status="success",
        )
        data_result = {
            "table": table,
            "chart": chart,
            "summary": summary,
            "sql": sql_text,
            "table_name": _extract_sql_table(sql_text),  # P1-08 溯源：数据来源表名（供前端展示口径）
            "data_source": ds.display_name or ds.name,
            "row_count": exec_result.get("row_count", len(table["rows"])),
            "elapsed_ms": exec_result.get("elapsed_ms"),
            "route": route,
            "evidence": db_evidence,  # 证据链泛化：数据库证据随 data_result 透出（前端/审计可复核）
        }

        # 证据链泛化：数据查询召回项并入 chain_trace.recall（route=data 不再空白；mixed 与文档证据并存）
        chain_trace.setdefault("recall", []).append({
            "source": "database",
            "count": db_evidence["row_count"],
            "data_source": db_evidence["data_source_name"],
            "schema_table": db_evidence["schema_table"],
            "sql": db_evidence.get("sql"),
            "row_count": db_evidence["row_count"],
            "rows_sample": db_evidence["rows_sample"],
            "status": "success",
            "duration_ms": exec_result.get("elapsed_ms"),
            "route": route,
        })

        # 流式输出摘要文本（结构化结果随 done 事件透出）
        full_response = summary
        for i in range(0, len(summary), 8):
            yield f"event: token\ndata: {json.dumps({'content': summary[i:i + 8], 'index': 0})}\n\n"

        # 混合类：文档来源随 sources 透出（纯数据类 sources 为空）
        sources_for_client: list = []
        if route == "mixed" and retrieved_docs:
            for d in retrieved_docs[:settings.RAG_FINAL_TOP_K]:
                sources_for_client.append({
                    "title": d.get("title") or "未知文档",
                    # 同主链路：行级表格子切片的合成 chunk_id 归一化为父切片 UUID，避免非 UUID 流向 analytics
                    "chunk_id": d.get("parent_chunk_id") or d.get("chunk_id"),
                    "content": (d.get("content") or "")[:500],
                    "chunk_index": d.get("chunk_index"),
                    "relevance_score": d.get("relevance_score", d.get("score", 0.0)),
                    "start_line": d.get("start_line"),
                    "end_line": d.get("end_line"),
                    "source": d.get("source", "document"),
                })

        llm_duration = int((time.time() - llm_start) * 1000)
        await trace.record("llm_generate", "success",
                           duration_ms=llm_duration,
                           metadata={"tokens_used": len(full_response), "route": route,
                                     "data_source": ds.name, "row_count": data_result["row_count"]})

        # 持久化（data_result 落库，历史会话可复现）
        ps_start = time.time()
        try:
            from app.core.database import async_session_factory
            async with async_session_factory() as save_session:
                assistant_msg = ChatMessage(
                    session_id=session_id, role="assistant",
                    content=full_response, sources=sources_for_client,
                    intent=intent_label, tokens_used=len(full_response),
                    data_result=data_result,
                )
                save_session.add(assistant_msg)
                sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                sess_obj = sess_result.scalar_one_or_none()
                if sess_obj:
                    sess_obj.message_count = (sess_obj.message_count or 0) + 1
                await save_session.commit()
            await trace.record("persist", "success",
                               duration_ms=int((time.time() - ps_start) * 1000),
                               metadata={"message_id": str(assistant_msg.id), "data_result": True})
        except Exception as e:
            logger.warning(f"保存数据查询助手消息失败: {e}")
            await trace.record("persist", "failed",
                               duration_ms=int((time.time() - ps_start) * 1000),
                               error_message=str(e))

        chain_trace["generation"] = {
            "model": settings.LLM_MODEL, "duration_ms": llm_duration, "status": "success",
        }
        trace.chain_trace = chain_trace
        await trace.flush(message_id=assistant_msg.id)

        # P0-04: 问答级审计落库（data_result 摘要纳入 answer）
        asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
            session_id=session_id,
            message_id=assistant_msg.id,
            tenant_id=tenant_id,
            user_id=current_user.get("user_id"),
            question=query,
            intent_route=intent_label,
            answer=summary,
            sources=sources_for_client,
            chain_trace=chain_trace,
            database_evidence=db_evidence,
        )))

        yield f"event: done\ndata: {json.dumps({'message_id': str(assistant_msg.id), 'sources': sources_for_client, 'intent': intent_label, 'chain_trace': chain_trace, 'data_result': data_result})}\n\n"

    return StreamingResponse(data_query_stream(), media_type="text/event-stream")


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
    # 首条消息自动命名会话：标题仍为默认/"新对话" 或计数为首条都更新为问题文本，杜绝"新对话"滞留
    if session.title is None or session.title == "新对话" or session.message_count == 1:
        session.title = data.content[:50]
    await db.flush()
    chat_messages_total.labels(tenant_id=str(session.tenant_id) if session.tenant_id else "global", role="user").inc()

    # 处理附件：从 chat_attachments 表读取解析文本，回填 message_id
    # 意图识别和 RAG 检索使用原始 data.content（不含附件文本，避免污染）
    # 附件文本作为独立上下文段送入 generator（与 RAG 参考文档分开）
    query = data.content  # 意图识别 / RAG 检索 / LLM 用户问题段均使用原始问题

    # ===== Agent 执行路径（优先级最高）=====
    # 当请求携带 agent_template_id 时，走 Agent 编排路径，跳过技能/RAG
    if data.agent_template_id:
        user_msg.intent = "agent"
        await db.flush()
        return await _execute_agent_in_chat(
            agent_template_id=data.agent_template_id,
            input_text=query,
            session_id=session_id,
            session=session,
            current_user=current_user,
            trace=trace,
            user_msg=user_msg,
            data=data,
            db=db,
        )

    # ===== Agent 配置修改指令检测（config_modify）=====
    # 场景：对话中用户说"把多文档摘要Agent的定时调度改为每周一00:00"，
    # 无 agent_template_id，命中后解析目标 Agent 与字段，校验修改权限后更新配置
    if _detect_agent_config_modify(query):
        user_msg.intent = "config_modify"
        await db.flush()
        return await _handle_agent_config_modify(
            query=query,
            session_id=session_id,
            current_user=current_user,
            trace=trace,
            user_msg=user_msg,
            db=db,
        )

    # ===== 技能调用检测（双路径）=====
    # 路径 A：UI 选择器传入 skill_id（优先）；路径 B：回退到 /skill_name 文本解析
    skill_to_execute: Skill | None = None
    skill_input_text: str = query  # 默认整个 content 作为技能输入
    skill_not_found_name: str | None = None  # 文本命令未命中时记录技能名

    if data.skill_id:
        try:
            skill_uuid = uuid.UUID(data.skill_id)
            skill_candidate = await db.get(Skill, skill_uuid)
            if skill_candidate and _skill_visible_to_user(skill_candidate, current_user):
                skill_to_execute = skill_candidate
                logger.info(f"UI 技能选择器命中: skill_id={skill_candidate.id}, name={skill_candidate.skill_name}")
                # 体验优化：用户通过 UI 选中技能 + 引用知识条目/附件但未输入需求时，
                # 前端会填充"请基于以下知识条目内容执行「技能名」技能"作为会话展示文本。
                # 这段文本不应作为 skill_input 传给技能（会污染 prompt 且无字数约束），
                # 改用简洁默认任务描述，让技能基于 prompt_config.task 执行。
                # 判断条件：content 等于前端兜底文本模式，或 content 为空。
                _ui_placeholder_patterns = (
                    f"请基于以下知识条目内容执行「{skill_candidate.display_name}」技能",
                    f"请基于以下附件内容执行「{skill_candidate.display_name}」技能",
                )
                if not query or query.strip() in _ui_placeholder_patterns:
                    # 默认任务描述：简洁明确，不含字数限制（字数约束来自 skill.constraints）
                    skill_input_text = f"请对以下知识条目执行「{skill_candidate.display_name}」技能"
                    logger.info(f"空输入+技能+上下文，使用默认任务描述: {skill_input_text}")
        except (ValueError, Exception) as e:
            logger.warning(f"skill_id 解析失败: {data.skill_id}, error: {e}")

    if not skill_to_execute:
        skill_command = _try_parse_skill_command(query)
        if skill_command:
            skill_name, skill_input = skill_command
            trace.user_query = data.content
            trace.intent = "skill"
            skill_to_execute = await _find_skill_by_name(db, skill_name, current_user)
            if skill_to_execute:
                skill_input_text = skill_input
                logger.info(f"技能命令命中: /{skill_name}, skill_id={skill_to_execute.id}, input={skill_input[:50]}")
            else:
                skill_not_found_name = skill_name

    if skill_to_execute:
        user_msg.intent = "skill"
        await db.flush()
        # 技能成员权限校验：owner/admin 或成员 execute/modify 可执行；
        # marketplace/shared 保持原可见性规则；无权限返回兜底话术，不执行检索
        from app.models.skill import SkillMember as SkillMemberModel
        _u_role = current_user.get("role")
        _u_id = uuid.UUID(current_user["user_id"])
        if (
            skill_to_execute.owner_id != _u_id
            and _u_role not in ("super_admin", "admin")
            and skill_to_execute.visibility not in ("marketplace", "shared")
        ):
            _sm_res = await db.execute(
                select(SkillMemberModel).where(
                    SkillMemberModel.skill_id == skill_to_execute.id,
                    SkillMemberModel.user_id == _u_id,
                )
            )
            _sm = _sm_res.scalar_one_or_none()
            if not _sm or _sm.role not in ("execute", "modify"):
                trace.user_query = data.content
                trace.intent = "skill_permission_denied"
                user_msg.intent = "skill_permission_denied"
                await db.flush()
                async def _skill_denied_stream():
                    yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'skill_permission_denied'})}\n\n"
                    denied_msg = (
                        f"您没有权限使用技能「{skill_to_execute.display_name}」。"
                        f"如需使用，请联系技能创建者或管理员为您授权。"
                    )
                    yield f"event: token\ndata: {json.dumps({'content': denied_msg, 'index': 0})}\n\n"
                    try:
                        async with async_session_factory() as save_session:
                            assistant_msg = ChatMessage(
                                session_id=session_id, role="assistant",
                                content=denied_msg, sources=[], intent="skill_permission_denied",
                                tokens_used=len(denied_msg),
                            )
                            save_session.add(assistant_msg)
                            sess_result = await save_session.execute(
                                select(ChatSession).where(ChatSession.id == session_id)
                            )
                            sess_obj = sess_result.scalar_one_or_none()
                            if sess_obj:
                                sess_obj.message_count = (sess_obj.message_count or 0) + 1
                            await save_session.commit()
                        await trace.record("persist", "success",
                                           metadata={"reason": "skill_permission_denied"})
                        await trace.flush(message_id=assistant_msg.id)
                    except Exception as e:
                        await trace.record("persist", "failed", error_message=str(e))
                        await trace.flush()
                    yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': 'skill_permission_denied'})}\n\n"

                await trace.record("intent_recognition", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("cache_exact", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("cache_semantic", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("query_rewrite", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("embedding", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("vector_search", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("keyword_search", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("graph_search", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("rerank", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("rag_retrieval", "skipped", metadata={"reason": "skill_permission_denied"})
                await trace.record("llm_generate", "skipped", metadata={"reason": "skill_permission_denied"})

                return StreamingResponse(_skill_denied_stream(), media_type="text/event-stream")

        trace.user_query = data.content
        trace.intent = "skill"
        # 收集附件文本（技能路径下附件作为上下文段送入 skill_engine）
        attachment_texts_for_skill: list[str] = []
        attachment_names_for_skill: list[str] = []  # 与 attachment_texts 平行的文件名列表
        attachment_meta: list = []
        if data.attachment_ids:
            att_result = await db.execute(
                select(ChatAttachment).where(
                    ChatAttachment.id.in_([uuid.UUID(aid) for aid in data.attachment_ids]),
                    ChatAttachment.session_id == session_id,
                )
            )
            atts = att_result.scalars().all()
            for att in atts:
                att.message_id = user_msg.id
                attachment_texts_for_skill.append(att.parsed_text)
                attachment_names_for_skill.append(att.file_name or "附件")
                attachment_meta.append({
                    "attachment_id": str(att.id),
                    "file_name": att.file_name,
                    "file_type": att.file_type,
                })
            await db.flush()
        # 回填 user_msg 的附件元信息（供前端展示）
        if attachment_meta:
            user_msg.attachments = attachment_meta

        # 收集知识条目文本（# 引用的条目）
        knowledge_texts_for_skill: list[str] = []
        knowledge_names_for_skill: list[str] = []  # 与 knowledge_texts 平行的标题列表
        if data.knowledge_item_ids:
            from app.models.knowledge import KnowledgeItem
            try:
                ki_result = await db.execute(
                    select(KnowledgeItem).where(
                        KnowledgeItem.id.in_([uuid.UUID(kid) for kid in data.knowledge_item_ids]),
                    )
                )
                items = ki_result.scalars().all()
                for item in items:
                    if await _knowledge_item_visible_to_user(item, current_user, db):
                        knowledge_texts_for_skill.append(item.content or '')
                        knowledge_names_for_skill.append(item.title or "知识条目")
            except (ValueError, Exception) as e:
                logger.warning(f"knowledge_item_ids 解析失败: {e}")

        return await _execute_skill_stream(
            skill=skill_to_execute,
            skill_input=skill_input_text,
            session_id=session_id,
            session=session,
            current_user=current_user,
            trace=trace,
            user_msg=user_msg,
            attachment_texts=attachment_texts_for_skill,
            knowledge_texts=knowledge_texts_for_skill,
            attachment_names=attachment_names_for_skill,
            knowledge_names=knowledge_names_for_skill,
        )

    # 文本命令未命中技能：返回友好提示（不进入 RAG 流程）
    if skill_not_found_name is not None:
        skill_name = skill_not_found_name
        trace.intent = "skill_not_found"
        user_msg.intent = "skill_not_found"
        await db.flush()
        async def _skill_not_found_stream():
            yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': 'skill_not_found'})}\n\n"
            not_found_msg = (
                f"未找到技能「/{skill_name}」。请检查技能名称是否正确，"
                f"或前往技能市场查看可用技能。输入 / 可触发技能快捷选择。"
            )
            yield f"event: token\ndata: {json.dumps({'content': not_found_msg, 'index': 0})}\n\n"
            # 持久化
            try:
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id, role="assistant",
                        content=not_found_msg, sources=[], intent="skill_not_found",
                        tokens_used=len(not_found_msg),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   metadata={"message_id": str(assistant_msg.id), "reason": "skill_not_found"})
                await trace.flush(message_id=assistant_msg.id)
            except Exception as e:
                await trace.record("persist", "failed", error_message=str(e))
                await trace.flush()
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': 'skill_not_found', 'skill_name': skill_name})}\n\n"

        # 标记跳过的节点
        await trace.record("intent_recognition", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("cache_exact", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("cache_semantic", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("query_rewrite", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("embedding", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("vector_search", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("keyword_search", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("graph_search", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("rerank", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("rag_retrieval", "skipped", metadata={"reason": "skill_not_found"})
        await trace.record("llm_generate", "skipped", metadata={"reason": "skill_not_found"})

        return StreamingResponse(_skill_not_found_stream(), media_type="text/event-stream")

    # 未命中技能命令，继续原有附件处理 + 意图识别流程
    attachment_texts: list[str] = []
    attachment_meta: list = []  # [{attachment_id, file_name, file_type}]
    attachment_ids = data.attachment_ids or []
    legacy_attachments = data.attachments or []  # 兼容旧前端纯文本

    if attachment_ids:
        # 从数据库读取已上传的附件
        att_result = await db.execute(
            select(ChatAttachment).where(
                ChatAttachment.id.in_([uuid.UUID(aid) for aid in attachment_ids]),
                ChatAttachment.session_id == session_id,
            )
        )
        atts = att_result.scalars().all()
        for att in atts:
            # 回填 message_id
            att.message_id = user_msg.id
            attachment_texts.append(att.parsed_text)
            attachment_meta.append({
                "attachment_id": str(att.id),
                "file_name": att.file_name,
                "file_type": att.file_type,
            })
        await db.flush()
    elif legacy_attachments:
        # 兼容旧前端：直接使用纯文本作为附件上下文
        attachment_texts = legacy_attachments

    # 用户通过 # 引用的知识条目：无技能路径下作为附加上下文段送入 LLM（与附件同等处理）
    if data.knowledge_item_ids:
        from app.models.knowledge import KnowledgeItem
        try:
            ki_result = await db.execute(
                select(KnowledgeItem).where(
                    KnowledgeItem.id.in_([uuid.UUID(kid) for kid in data.knowledge_item_ids]),
                )
            )
            ki_items = ki_result.scalars().all()
            for item in ki_items:
                if await _knowledge_item_visible_to_user(item, current_user, db):
                    # 标注来源，便于 LLM 区分
                    attachment_texts.append(f"[知识条目：{item.title}]\n{item.content or ''}")
        except (ValueError, Exception) as e:
            logger.warning(f"knowledge_item_ids 解析失败（无技能路径）: {e}")

    # 引用历史消息继续提问：把被引用消息关联的附件解析文本作为上下文段送入 LLM
    quoted_message_id = data.quoted_message_id
    quoted_meta: dict | None = None  # {message_id, role, content_preview, attachments:[...]}
    quoted_msg = None           # 被引用的消息对象（供后续 history 过滤使用）
    source_msg_for_atts = None  # 附件来源消息（引用 assistant 时为其前一条 user 消息）
    if quoted_message_id:
        try:
            qm_uuid = uuid.UUID(quoted_message_id)
        except (ValueError, AttributeError):
            qm_uuid = None
        if qm_uuid is not None:
            qm_result = await db.execute(
                select(ChatMessage).where(
                    ChatMessage.id == qm_uuid,
                    ChatMessage.session_id == session_id,  # 同会话校验，防越权引用
                )
            )
            quoted_msg = qm_result.scalar_one_or_none()
            if quoted_msg is not None:
                # 确定附件来源消息：
                # - 引用 user 消息：直接取其 attachments
                # - 引用 assistant 消息：取其前一条 user 消息的 attachments
                #   （附件元信息只存在 user 消息上，assistant 消息没有 attachments 字段）
                source_msg_for_atts = quoted_msg
                # 回溯查找最近的带附件 user 消息（含被引用消息自身）：
                # 附件可能在更早的消息上（"先传附件提问 → 回答 → 引用回答追问"），
                # 若只看紧邻前一条 user 消息会导致附件继承失败，追问走 RAG 检索为空，
                # 错误返回"无法回答您的问题"。向前回溯最多 20 条 user 消息取最近带附件者。
                prev_users_result = await db.execute(
                    select(ChatMessage).where(
                        ChatMessage.session_id == session_id,
                        ChatMessage.role == "user",
                        ChatMessage.created_at <= quoted_msg.created_at,
                    ).order_by(ChatMessage.created_at.desc()).limit(20)
                )
                prev_users = prev_users_result.scalars().all()
                source_msg_for_atts = next(
                    (u for u in prev_users if u.attachments),
                    prev_users[0] if prev_users else None,
                )

                src_atts = source_msg_for_atts.attachments or [] if source_msg_for_atts else []
                quoted_att_ids = [a.get("attachment_id") for a in src_atts if a.get("attachment_id")]
                if quoted_att_ids:
                    qa_result = await db.execute(
                        select(ChatAttachment).where(
                            ChatAttachment.id.in_([uuid.UUID(aid) for aid in quoted_att_ids]),
                            ChatAttachment.session_id == session_id,
                        )
                    )
                    quoted_atts = qa_result.scalars().all()
                    for qatt in quoted_atts:
                        attachment_texts.append(qatt.parsed_text)
                        attachment_meta.append({
                            "attachment_id": str(qatt.id),
                            "file_name": qatt.file_name,
                            "file_type": qatt.file_type,
                            "inherited": True,  # 标记为引用继承
                        })
                # 不注入被引用消息原文：history_dicts 已包含完整对话上下文，
                # 注入答案原文会导致小模型复述历史答案而非根据新问题从附件中回答
                quoted_meta = {
                    "message_id": str(quoted_msg.id),
                    "role": quoted_msg.role,
                    "content_preview": (quoted_msg.content or "")[:80],
                    "attachments": [a.get("file_name") for a in src_atts],
                }

    # 将附件元信息写入用户消息（持久化，供历史会话复现）
    if attachment_meta:
        user_msg.attachments = attachment_meta

    # ===== 链路追踪：节点 2 intent_recognition =====
    # 提前查 history（供意图识别 + 查询改写 + LLM 生成复用）
    history_result = await db.execute(
        select(ChatMessage).where(ChatMessage.session_id == session_id).order_by(ChatMessage.created_at.desc()).limit(10)
    )
    history = history_result.scalars().all()
    history.reverse()

    # 引用对话场景下排除被引用消息（及其对应的 Q&A 对）：
    # 小模型（Qwen2.5-1.5B）在历史上下文中看到被引用答案时，倾向于复述历史答案，
    # 而非根据新问题从附件中重新提取信息。排除后强制 LLM 基于附件回答新问题。
    excluded_msg_ids = {user_msg.id}
    if quoted_msg is not None:
        excluded_msg_ids.add(quoted_msg.id)
        # 若引用 assistant 消息，同时排除其前一条 user 消息（source_msg_for_atts），
        # 避免遗留旧问题干扰新问题作答
        if quoted_msg.role == "assistant" and source_msg_for_atts is not None \
                and source_msg_for_atts.id != quoted_msg.id:
            excluded_msg_ids.add(source_msg_for_atts.id)
    history_dicts = [{"role": m.role, "content": m.content} for m in history if m.id not in excluded_msg_ids]

    intent_result = None
    # 提前 import，确保 except 分支也能使用
    from app.rag.intent import (
        INTENT_CHITCHAT,
        INTENT_DATA_QUERY,
        INTENT_KNOWLEDGE_QA,
        INTENT_OTHER,
        detect_data_route,
        intent_classifier,
    )
    try:
        ir_start = time.time()
        intent_result = await intent_classifier.classify(query, history_dicts)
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

    # 意图落库到 user 消息：供数据看板"热门检索关键词/意图"按 intent 聚合统计
    user_msg.intent = intent_label
    await db.flush()

    # ===== chitchat/other 链路：跳过 RAG，直接返回固定兜底话术 =====
    # INTENT_OTHER 也走兜底：other 是模糊意图，走 RAG 风险大（可能返回不相关文档），
    # 走兜底话术更安全，引导用户明确提问
    # 注意：带附件或引用历史消息时不能走兜底——附件文本已继承到 attachment_texts，
    # 用户引用附件后追问（如"继续""再详细点"）可能被小模型误判为 chitchat/other，
    # 此时必须走附件问答链路，否则附件上下文被丢弃、错误返回"无法回答您的问题"
    if (
        intent_result.intent in (INTENT_CHITCHAT, INTENT_OTHER)
        and not attachment_texts
        and not data.attachment_ids
        and not quoted_message_id
    ):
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
            - 引导用户提出企业知识库相关问题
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
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id,
                        role="assistant",
                        content=full_response,
                        sources=[],
                        intent=intent_label,
                        tokens_used=len(full_response),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id)})
                # P0-03/P0-04: 闲聊链路构造最小检索链并落库 ChatTrace + QARecord
                chit_chain = _minimal_chain_trace(data.content, intent_label or "chitchat")
                chit_chain["generation"] = {"model": settings.LLM_MODEL, "duration_ms": ttft_ms, "status": "skipped", "reason": "chitchat_fallback"}
                trace.chain_trace = chit_chain
                await trace.flush(message_id=assistant_msg.id)
                asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                    session_id=session_id,
                    message_id=assistant_msg.id,
                    tenant_id=session.tenant_id,
                    user_id=current_user.get("user_id"),
                    question=data.content,
                    intent_route=intent_label,
                    answer=full_response,
                    sources=[],
                    chain_trace=chit_chain,
                )))
            except Exception as e:
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000) if 'ps_start' in locals() else 0,
                                   error_message=str(e))
                await trace.flush()

            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label, 'chain_trace': chit_chain if 'chit_chain' in locals() else None})}\n\n"

        return StreamingResponse(chitchat_stream(), media_type="text/event-stream")

    # ===== P1-08: data_query 意图 → 活数据检索分支（Text-to-SQL）=====
    # 规则：data_query 且非文档语境（route != doc）时走数据查询分支；
    # route == 'doc'（如"工单处理流程"）属 data_query 误命中，降级走下方知识检索。
    # 带附件/引用历史消息时不走数据分支（附件语境优先走 RAG 附件链路）。
    if intent_label == INTENT_DATA_QUERY and not attachment_texts and not data.attachment_ids and not quoted_message_id:
        data_route = detect_data_route(query)
        if data_route in ("data", "mixed"):
            logger.info(f"[data_query] 意图路由={data_route}，进入活数据检索分支: {query[:60]}")
            return await _execute_data_query_branch(
                query=query,
                session_id=session_id,
                session=session,
                current_user=current_user,
                trace=trace,
                db=db,
                route=data_route,
                intent_label=intent_label,
            )
        logger.info(f"[data_query] 意图 data_query 但命中文档语境（route={data_route}），降级走知识检索: {query[:60]}")

    # 答案缓存：查询前先尝试命中
    # 检索/缓存作用域租户：切租户后按选中租户检索；非全局角色按自身租户；全局角色未切换保持会话租户
    # （retriever 对 super_admin/admin 未切换时维持全库语义）
    _sw = current_user.get("switched_tenant_id")
    if _sw:
        tenant_id = uuid.UUID(_sw)
    elif current_user.get("role") not in ("super_admin", "admin"):
        tenant_id = (await _chat_tenant_scope(db, current_user)) or session.tenant_id
    else:
        tenant_id = session.tenant_id
    fingerprint = None
    cached = None
    query_embedding = None
    tenant_label = str(tenant_id) if tenant_id else "global"
    # A5: 提前构建用户权限上下文，用于缓存键隔离 + RAG 检索过滤
    user_context = await _build_user_context(db, current_user, tenant_id)
    permission_key = _build_permission_key(user_context)
    # 附件查询不走缓存：答案与附件内容强绑定，相同 query 配不同附件应产生不同答案
    if settings.CHAT_ANSWER_CACHE_ENABLED and not attachment_ids and not quoted_message_id:
        fingerprint = await _knowledge_fingerprint(db, tenant_id)
        # A5: 将 permission_key 追加到 fingerprint，使精确缓存与语义缓存同时按权限隔离
        # super_admin/admin 权限指纹相同可共享；普通用户按 KB 成员资格分组隔离
        fingerprint = f"{fingerprint}|{permission_key}"
        # ===== 链路追踪：节点 2 cache_exact =====
        ce_start = time.time()
        try:
            cached = await _get_cached_answer(tenant_id, data.content, fingerprint)
            ce_status = "success" if cached else "skipped"
            await trace.record("cache_exact", ce_status,
                               duration_ms=int((time.time() - ce_start) * 1000),
                               metadata={"cache_hit": bool(cached), "hit_type": "exact" if cached else None})
        except Exception as e:
            # Redis 故障：链路标记 failed，业务按未命中降级继续走 RAG
            logger.warning(f"[链路] cache_exact 读取失败，标记 failed 并降级: {e}")
            cached = None
            await trace.record("cache_exact", "failed",
                               duration_ms=int((time.time() - ce_start) * 1000),
                               error_message=str(e),
                               metadata={"cache_hit": False, "degraded": True})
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
            if not query_embedding:
                # embedding 已失败则无法语义检索，标记 skipped（非故障）
                cached = None
                await trace.record("cache_semantic", "skipped",
                                   duration_ms=int((time.time() - cs_start) * 1000),
                                   metadata={"reason": "no_embedding", "cache_hit": False})
            else:
                try:
                    cached = await _semantic_cache_lookup(
                        db, tenant_id, query_embedding, fingerprint,
                        cache_threshold, settings.CHAT_ANSWER_CACHE_TTL,
                    )
                    cs_status = "success" if cached else "skipped"
                    await trace.record("cache_semantic", cs_status,
                                       duration_ms=int((time.time() - cs_start) * 1000),
                                       metadata={"cache_hit": bool(cached), "hit_type": "semantic" if cached else None,
                                                 "similarity": cached.get("similarity") if cached else None})
                except Exception as e:
                    # PostgreSQL/pgvector 故障：链路标记 failed，业务按未命中降级继续走 RAG
                    logger.warning(f"[链路] cache_semantic 查询失败，标记 failed 并降级: {e}")
                    cached = None
                    await trace.record("cache_semantic", "failed",
                                       duration_ms=int((time.time() - cs_start) * 1000),
                                       error_message=str(e),
                                       metadata={"cache_hit": False, "degraded": True})
            if cached:
                cached["_semantic_hit"] = True
                cached["_effective_threshold"] = cache_threshold  # 供 refresh_cache_ttl 阈值判断
        else:
            # 语义缓存未启用或精确命中 → 标记 cache_semantic 为 skipped
            await trace.record("cache_semantic", "skipped",
                               metadata={"reason": "exact_hit" if cached else "semantic_cache_disabled"})
    else:
        # 缓存未启用 或 用户上传了附件（附件答案不可复用，跳过缓存）或引用了历史消息
        if attachment_ids or quoted_message_id:
            skip_reason = "has_attachments"
        elif attachment_texts:
            skip_reason = "has_attachments"
        else:
            skip_reason = "cache_disabled"
        await trace.record("cache_exact", "skipped", metadata={"reason": skip_reason})
        await trace.record("cache_semantic", "skipped", metadata={"reason": skip_reason})

    # A1: 负缓存检查 - 精确+语义未命中时，若近期该 query 已被标记为 miss，直接返回降级响应
    # 避免 RAG 召回为空或 LLM 异常时热点 query 反复触发全链路
    negative_hit = False
    if cached is None and settings.CHAT_NEGATIVE_CACHE_ENABLED and fingerprint is not None and not attachment_ids and not quoted_message_id:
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
            # P0-03/P0-04: 缓存命中无检索，构造最小检索链并落库 ChatTrace + QARecord
            cached_chain = _minimal_chain_trace(data.content, "cache")
            cached_chain["generation"] = {"model": settings.LLM_MODEL, "duration_ms": 0, "status": "skipped", "reason": "cache_hit"}
            trace.chain_trace = cached_chain
            await trace.flush(message_id=uuid.UUID(assistant_msg_id_cached))
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id,
                message_id=assistant_msg_id_cached,
                tenant_id=tenant_id,
                user_id=current_user.get("user_id"),
                question=data.content,
                intent_route=intent_label,
                answer=cached_answer,
                sources=cached_sources,
                chain_trace=cached_chain,
            )))
            done_payload = {
                "message_id": assistant_msg_id_cached,
                "sources": cached_sources,
                "tokens_used": len(cached_answer),
                "latency_ms": 0,
                "ttft_ms": 0,
                "rag_ms": 0,
                "cache_hit": cache_hit_value,
                "chain_trace": cached_chain,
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
            # P0-03/P0-04: 负缓存无检索，构造最小检索链并落库 ChatTrace + QARecord
            neg_chain = _minimal_chain_trace(data.content, "negative_cache")
            neg_chain["generation"] = {"model": settings.LLM_MODEL, "duration_ms": 0, "status": "skipped", "reason": "negative_cache_hit"}
            trace.chain_trace = neg_chain
            await trace.flush(message_id=uuid.UUID(assistant_msg_id_neg))
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id,
                message_id=assistant_msg_id_neg,
                tenant_id=tenant_id,
                user_id=current_user.get("user_id"),
                question=data.content,
                intent_route=intent_label,
                answer=negative_answer,
                sources=[],
                chain_trace=neg_chain,
            )))
            yield f"event: done\ndata: {json.dumps({'message_id': assistant_msg_id_neg, 'sources': [], 'tokens_used': len(negative_answer), 'latency_ms': 0, 'ttft_ms': 0, 'rag_ms': 0, 'cache_hit': False, 'negative_cache_hit': True, 'chain_trace': neg_chain})}\n\n"

        return StreamingResponse(replay_negative_stream(), media_type="text/event-stream")

    # ===== 链路追踪：节点 5 query_rewrite（仅多轮 + knowledge_qa 触发）=====
    # history_dicts 已在 intent_recognition 节点提前查询（行 617-622），此处直接复用
    # TTFT 优化：若 embedding 未在 cache_semantic 路径计算（query_embedding is None），
    # 则与 query_rewrite 并行执行（节省 ~80ms embedding 耗时）
    search_query = query  # 默认用原 query（含附件上下文）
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

    # ===== SubTask 12.1: 查询属性归一（设备规格 / 工艺参数）=====
    # 只在"关键词检索 + 图谱实体抽取"所用的检索查询文本上追加属性同义扩展词，
    # 严格遵守既有设计：embedding 仍由原 query 计算，归一结果不参与 embedding。
    # 不改动 search_query 本身（下游 check_answer_grounding 仍按改写后的问题抽取实体）。
    attr_info = normalize_attribute(search_query)
    retrieval_query = search_query
    if attr_info["attribute"]:
        logger.info(
            f"[12.1] 属性归一: attribute={attr_info['attribute']}, matched={attr_info['matched_terms']}"
        )
        expansion = " ".join(t for t in attr_info["expansion_terms"] if t not in search_query)
        if expansion:
            if query_embedding is None:
                # retrieve() 在未传 embedding 时会用传入的 query 兜底计算 embedding；
                # 若直接增强 query 会导致 embedding 基于增强文本计算，故先按原问题补算 embedding
                # （与 retriever 内部兜底同量级的一次 embedding，不额外增加总耗时）
                try:
                    query_embedding = await embedding_manager.embed_query(data.content)
                except Exception as e:
                    logger.warning(f"[12.1] 属性归一增强跳过（embedding 计算失败）: {e}")
            if query_embedding is not None:
                retrieval_query = f"{search_query} {expansion}"
                logger.info(f"[12.1] 检索查询追加属性扩展词: {expansion}")

    # RAG 检索：向量 + 关键词混合检索（RRF 融合）
    # 注：embedding 用原 query 计算（保持语义缓存一致性），改写仅影响关键词检索与图谱实体抽取
    # 有附件时（直接上传或引用继承）跳过 RAG 检索：
    # 用户主动上传附件意图明确，应只用附件作为参考来源，避免知识库内容污染附件回答
    rag_start = time.time()
    retriever_inst = HybridRetriever()
    # M5: 输出侧防护——本次检索的 secret 片段统计（附件/失败场景保持 0）
    secret_hits = 0
    secret_contents: list[str] = []
    # A5: user_context 已在缓存阶段提前构建，此处直接复用
    if attachment_texts:
        # 附件场景：跳过 RAG 检索，只用附件作为参考来源
        retrieved_docs = []
        rag_status = "success"
        rag_ms = 0
        # 记录链路追踪：RAG 检索相关节点 skipped（query_rewrite 已在前方记录，不重复）
        await trace.record("embedding", "skipped", metadata={"reason": "attachment_scenario_skip_rag"})
        await trace.record("vector_search", "skipped", metadata={"reason": "attachment_scenario_skip_rag", "count": 0})
        await trace.record("keyword_search", "skipped", metadata={"reason": "attachment_scenario_skip_rag", "count": 0})
        await trace.record("graph_search", "skipped", metadata={"reason": "attachment_scenario_skip_rag", "count": 0})
        await trace.record("rerank", "skipped", metadata={"reason": "attachment_scenario_skip_rag"})
        await trace.record("rag_retrieval", "skipped",
                           metadata={"reason": "attachment_scenario", "retrieved_count": 0})
    else:
        try:
            # SubTask 12.2: 仅"含设备型号的短查询"在 RAG_ENABLE_MULTI_QUERY=true 时走 multi-query，
            # 其余查询保持原检索路径不变（开关默认 false，默认行为与改动前完全一致）
            if should_use_multi_query(retrieval_query):
                # retrieve_multi_query 返回结构与 retrieve 一致（list[dict]），但无 top_k 形参
                logger.info(
                    f"[12.2] 命中 multi-query 门槛，设备型号={detect_device_models(retrieval_query)}"
                )
                retrieved_docs = await retriever_inst.retrieve_multi_query(
                    retrieval_query, query_embedding=query_embedding, user_context=user_context,
                )
            else:
                retrieved_docs = await retriever_inst.retrieve(
                    retrieval_query, top_k=10, query_embedding=query_embedding, user_context=user_context,
                )
            rag_status = "success" if retrieved_docs else "success"  # 召回为空不算失败
            # M7: RAG 检索埋点（retrieve，按 AUDIT_RETRIEVE_SAMPLE_RATE 采样；失败静默）
            try:
                from app.services.audit_classification import (
                    ACTION_RETRIEVE,
                    SENSITIVE_CLASSIFICATIONS,
                    audit_classification_event,
                    should_sample_retrieve,
                )
                if should_sample_retrieve():
                    _cls_set = {
                        (d.get("classification") or "internal")
                        for d in retrieved_docs
                        if d.get("classification")
                    }
                    await audit_classification_event(
                        action=ACTION_RETRIEVE,
                        user_id=current_user.get("user_id"),
                        tenant_id=tenant_id,
                        resource_type="rag_retrieval",
                        resource_id=None,
                        detail={
                            "classification": sorted(_cls_set),
                            "sensitive_classifications": sorted(
                                _cls_set & set(SENSITIVE_CLASSIFICATIONS)
                            ),
                            "filtered_count": getattr(retriever_inst, "permission_filtered_count", 0),
                            "tenant": str(tenant_id) if tenant_id else None,
                            "permission_key": permission_key,
                        },
                    )
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[M7] retrieve 审计埋点失败（静默）: {e}")

            # M5: 输出侧防护——组合攻击计数 + secret 片段降级
            # 每次检索命中 secret 片段数累计到 Redis（TTL 30min），
            # 超过 COMBINATION_ATTACK_LIMIT 后该会话 secret 正文降级为审批提示（仍保留 public/internal）。
            try:
                from app.services.output_protection import (
                    SECRET_HITS_TTL,
                    attack_alerted_key,
                    bump_secret_hits,
                    count_secret_hits,
                    is_combination_attack_exceeded,
                )
                secret_hits = count_secret_hits(retrieved_docs)
                secret_contents = [
                    (d.get("content") or "")
                    for d in retrieved_docs
                    if (d.get("classification") or "") == "secret"
                ]
                if secret_hits > 0:
                    redis = await get_redis()
                    total_hits = await bump_secret_hits(redis, str(session_id), secret_hits)
                    if is_combination_attack_exceeded(total_hits):
                        # 降级：secret 正文片段替换为审批提示，不返回 secret 原文
                        for d in retrieved_docs:
                            if (d.get("classification") or "") == "secret":
                                d["content"] = "（知识库中存在相关密级内容，需审批后查看）"
                                d["_degraded"] = True
                        logger.warning(
                            f"[M5] 会话 {session_id} secret 命中累计 {total_hits} "
                            f"超过阈值 {settings.COMBINATION_ATTACK_LIMIT}，secret 正文已降级"
                        )
                        # 审计告警（同一 30min 窗口只告警一次，避免审计风暴）
                        if not await redis.get(attack_alerted_key(str(session_id))):
                            from app.services.audit_classification import (
                                ACTION_COMBINATION_ATTACK,
                                audit_classification_event,
                            )
                            await audit_classification_event(
                                action=ACTION_COMBINATION_ATTACK,
                                user_id=current_user.get("user_id"),
                                tenant_id=tenant_id,
                                resource_type="chat_session",
                                resource_id=session_id,
                                detail={
                                    "session_id": str(session_id),
                                    "secret_hits": secret_hits,
                                    "total_hits": total_hits,
                                    "limit": settings.COMBINATION_ATTACK_LIMIT,
                                    "degraded": True,
                                    "classification": ["secret"],
                                },
                            )
                            await redis.set(
                                attack_alerted_key(str(session_id)), "1",
                                ex=SECRET_HITS_TTL,
                            )
            except Exception as e:  # noqa: BLE001
                # M5 防护失败静默降级：不阻断主流程（检索结果原样返回）
                logger.warning(f"[M5] 组合攻击防护处理失败（静默）: {e}")
        except Exception as e:
            logger.warning(f"RAG 检索失败: {e}")
            retrieved_docs = []
            rag_status = "failed"
            await trace.record("rag_retrieval", "failed",
                               duration_ms=int((time.time() - rag_start) * 1000),
                               error_message=str(e))
        rag_ms = int((time.time() - rag_start) * 1000)

    # P0-03: 检索链（问题→路由→召回路径→融合→重排）；生成阶段由 LLM 输出后补 generation
    if attachment_texts:
        chain_trace = _minimal_chain_trace(data.content, "attachment")
    else:
        chain_trace = getattr(retriever_inst, "chain_trace", None) or _minimal_chain_trace(
            data.content, "hybrid"
        )

    # ===== 链路追踪：节点 4-8 从 retriever.last_trace 读取子步骤 =====
    # 附件场景下已在上方记录所有 RAG 节点为 skipped，此处跳过避免重复
    if not attachment_texts:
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
    # 附件场景下 RAG 召回为空属正常（走附件 LLM 生成），不应写入负缓存
    # A5: 若召回结果全部因权限被过滤，不写负缓存——换一个有权限的用户应能正常命中
    permission_filtered_total = getattr(retriever_inst, "permission_filtered_count", 0)
    if (not retrieved_docs
        and settings.CHAT_NEGATIVE_CACHE_ENABLED
        and fingerprint is not None
        and not attachment_ids
        and not quoted_message_id
        and permission_filtered_total == 0):
        await _set_negative_cache(tenant_id, data.content, fingerprint, settings.CHAT_NEGATIVE_CACHE_TTL)

    # 构建引用来源（供 SSE 推送与助手消息保存）
    # 使用 retriever 归一化后的 relevance_score，并透传 start_line/end_line
    # 去重：同一文档被多次上传或重新解析会产生 chunk_id 不同但内容相同的 chunk，
    # RRF 仅按 chunk_id 去重无法消除此类重复，需在构建 sources 时按内容哈希二次去重
    import hashlib as _hashlib
    seen_content_keys = set()      # 内容前 150 字符哈希，防止内容完全相同的 chunk
    seen_title_chunk_keys = set()  # (title, chunk_index) 组合键，防止标题+片段序号相同的 chunk
    sources = []
    dedup_removed = 0
    for d in retrieved_docs:
        title = d.get("title")
        if not title:
            # 标记异常：retriever 应已通过 _enrich_content 补齐 title
            logger.warning(f"检索结果缺少 title，chunk_id={d.get('chunk_id')}")
            title = "未知文档"
        content_str = d.get("content", "") or ""
        chunk_idx = d.get("chunk_index")
        # 内容哈希去重（前 150 字符，与 generator._dedup_context 一致）
        content_key = _hashlib.md5(content_str[:150].encode()).hexdigest()
        # 标题+片段序号去重（同标题同片段视为重复，即使内容略有差异）
        title_chunk_key = f"{title}|{chunk_idx}"
        if content_key in seen_content_keys or title_chunk_key in seen_title_chunk_keys:
            dedup_removed += 1
            logger.info(f"去重过滤重复来源: title={title}, chunk_index={chunk_idx}, chunk_id={d.get('chunk_id')}")
            continue
        seen_content_keys.add(content_key)
        seen_title_chunk_keys.add(title_chunk_key)
        # 归一化对外暴露的 chunk_id：行级表格子切片的 chunk_id 是合成 ID（{父UUID}#r{n}），
        # 并非真实 UUID 主键，直接透出会让下游 analytics 的 uuid.UUID(chunk_id) 转换抛异常、
        # 使"热门知识排行"退化为按 chunk 统计。对外统一暴露父切片 UUID（content 仍是该行文本），
        # 并透传 source_type / parent_chunk_id 供前端与审计识别"行级来源"及排查。
        # 注意：仅归一化此处对外字段，retriever 内部结果字典仍保留合成 ID 用于去重/幂等。
        raw_chunk_id = d.get("chunk_id") or d.get("id")
        parent_chunk_id = d.get("parent_chunk_id")
        sources.append(
            {
                "title": title,
                "chunk_id": parent_chunk_id or raw_chunk_id,
                "content": content_str,
                "chunk_index": chunk_idx,
                "relevance_score": d.get("relevance_score", d.get("score", 0.0)),
                "start_line": d.get("start_line"),
                "end_line": d.get("end_line"),
                "source": d.get("source", "document"),
                # 携带知识库归属，供数据看板"知识库质量排名"直接使用；
                # 历史数据缺失时看板侧会通过 chunk_id 反查补齐
                "kb_id": d.get("knowledge_base_id") or d.get("kb_id"),
                "kb_name": d.get("kb_name"),
                # P0-03: 原文快照/段落高亮/版本追溯（新增字段，保持既有 SourceDrawer 兼容）
                "item_id": d.get("item_id"),
                "version": d.get("version"),
                "classification": d.get("classification"),
                # 来源元信息：注入 LLM prompt 时标注"来源文档/章节/切片类型"，
                # 优先取检索结果顶层字段，缺失时回落 chunk_meta（retriever 已回查补齐）
                "section_path": d.get("section_path") or (d.get("chunk_meta") or {}).get("section_path"),
                "source_type": d.get("source_type") or (d.get("chunk_meta") or {}).get("source_type"),
                # 行级命中时回指父切片 UUID（非行级命中为 None），便于排查与审计识别
                "parent_chunk_id": parent_chunk_id,
            }
        )
    if dedup_removed > 0:
        logger.info(f"引用来源去重：移除 {dedup_removed} 条重复来源，剩余 {len(sources)} 条")

    # 流式生成回复
    async def generate_stream():
        # 思考阶段（立即推送，无人工延迟）
        yield f"event: thinking\ndata: {json.dumps({'status': 'analyzing', 'intent': intent_label})}\n\n"

        # 检索阶段
        yield f"event: retrieving\ndata: {json.dumps({'status': 'retrieving', 'sources_count': len(sources)})}\n\n"

        # ===== 兜底 1：RAG 检索为空时，直接返回统一兜底话术，不让 LLM 基于空 context 幻觉 =====
        # 例外：若用户上传了附件，仍走 LLM 生成（基于附件内容回答）
        # A5: 若结果全部因密级权限被过滤，返回"无权限访问"专用兜底话术（区别于"无内容"）
        if not sources and not attachment_texts:
            llm_start = time.time()
            permission_filtered = getattr(retriever_inst, "permission_filtered_count", 0)
            if permission_filtered > 0:
                # A5: 无权限兜底话术——召回内容存在但用户无权访问
                full_response = (
                    "抱歉，您的问题在知识库中匹配到了相关内容，"
                    "但这些内容涉及机密/绝密文档，您当前没有访问权限。\n\n"
                    "如需访问，请联系知识库管理员申请相应权限，"
                    "或通过审批工作台提交文档访问申请。"
                )
                fallback_reason = "permission_denied_fallback"
            else:
                # 统一兜底话术（与 chitchat 链路一致）
                full_response = (
                    "您好！我无法回答您的问题。我可以提供制造业相关的知识问答、"
                    "设备维护规程查询和工艺流程咨询等服务。\n\n"
                    "请问您有什么关于制造业的知识库相关问题吗？"
                )
                fallback_reason = "empty_sources_fallback"
            yield f"event: token\ndata: {json.dumps({'content': full_response, 'index': 0})}\n\n"
            ttft_ms = int((time.time() - llm_start) * 1000)
            await trace.record("llm_generate", "skipped",
                               duration_ms=ttft_ms,
                               metadata={"reason": fallback_reason,
                                         "permission_filtered": permission_filtered,
                                         "ttft_ms": ttft_ms, "tokens_used": len(full_response)})
            # 持久化
            ps_start = time.time()
            try:
                from app.core.database import async_session_factory
                async with async_session_factory() as save_session:
                    assistant_msg = ChatMessage(
                        session_id=session_id,
                        role="assistant",
                        content=full_response,
                        sources=[],
                        intent=intent_label,
                        tokens_used=len(full_response),
                    )
                    save_session.add(assistant_msg)
                    sess_result = await save_session.execute(select(ChatSession).where(ChatSession.id == session_id))
                    sess_obj = sess_result.scalar_one_or_none()
                    if sess_obj:
                        sess_obj.message_count = (sess_obj.message_count or 0) + 1
                    await save_session.commit()
                await trace.record("persist", "success",
                                   duration_ms=int((time.time() - ps_start) * 1000),
                                   metadata={"message_id": str(assistant_msg.id)})
                # P0-03: 检索链落库（rag_retrieval 节点）+ 补 generation 状态
                chain_trace["generation"] = {
                    "model": settings.LLM_MODEL,
                    "duration_ms": ttft_ms,
                    "status": "skipped",
                    "reason": fallback_reason,
                }
                trace.chain_trace = chain_trace
                await trace.flush(message_id=assistant_msg.id)
            except Exception as e:
                await trace.record("persist", "failed",
                                   duration_ms=int((time.time() - ps_start) * 1000) if 'ps_start' in locals() else 0,
                                   error_message=str(e))
                trace.chain_trace = chain_trace
                await trace.flush()
            # P0-04: 问答级审计落库（fire-and-forget，完整链路：提问人→问题→路由→段落→答案→证据链）
            asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
                session_id=session_id,
                message_id=assistant_msg.id,
                tenant_id=tenant_id,
                user_id=current_user.get("user_id"),
                question=data.content,
                intent_route=intent_label,
                answer=full_response,
                sources=[],
                chain_trace=chain_trace,
            )))
            yield f"event: done\ndata: {json.dumps({'sources': [], 'intent': intent_label, 'chain_trace': chain_trace})}\n\n"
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
        # [Task 7] 本请求独立的 context 统计（局部 dict，由 generator 回填，
        # 避免写到全局单例 generator 的实例属性上造成并发竞态）
        ctx_stats: dict = {}

        try:
            async for token_chunk in generator.generate_stream(
                query, sources, history_dicts, attachments=attachment_texts,
                intent=intent_label, stats=ctx_stats,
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

        # C4: 链路追踪增强诊断字段——记录 prompt 长度、chunk 截断情况
        # 便于排查"chunk 召回但 LLM 未利用"问题
        context_chunks_used = min(len(sources), settings.RAG_FINAL_TOP_K)
        context_chars_total = sum(
            len(d.get('content', '')[:settings.RAG_CONTEXT_CHAR_LIMIT])
            for d in sources[:settings.RAG_FINAL_TOP_K]
        )
        context_truncated = any(
            len(d.get('content', '')) > settings.RAG_CONTEXT_CHAR_LIMIT
            for d in sources[:settings.RAG_FINAL_TOP_K]
        )
        await trace.record("llm_generate",
                           "failed" if llm_failed else "success",
                           duration_ms=llm_duration,
                           error_message=llm_error,
                           metadata={"tokens_used": len(full_response),
                                     "ttft_ms": ttft_ms, "latency_ms": latency_ms,
                                     "context_chunks_used": context_chunks_used,
                                     "context_chars_total": context_chars_total,
                                     "context_truncated": context_truncated,
                                     "context_char_limit": settings.RAG_CONTEXT_CHAR_LIMIT})

        # M5: 输出侧敏感重叠复核（流式结束后在最终汇总文本上检测，避免逐 token 误判）
        # 输出与本次召回 secret 片段的重叠率 >= OUTPUT_LEAK_SIMILARITY → 拦截：
        # 返回错误提示给用户、覆盖持久化文本、落审计 action=output_leak_blocked
        if secret_contents and full_response and not llm_failed:
            from app.services.output_protection import leak_overlap_ratio
            overlap_ratio = leak_overlap_ratio(full_response, secret_contents)
            if overlap_ratio >= settings.OUTPUT_LEAK_SIMILARITY:
                logger.warning(
                    f"[M5] 输出侧敏感重叠拦截：overlap={overlap_ratio} "
                    f">= 阈值 {settings.OUTPUT_LEAK_SIMILARITY}（session={session_id}）"
                )
                full_response = "回答包含受保护内容，已拦截"
                try:
                    from app.services.audit_classification import (
                        ACTION_OUTPUT_LEAK_BLOCKED,
                        audit_classification_event,
                    )
                    await audit_classification_event(
                        action=ACTION_OUTPUT_LEAK_BLOCKED,
                        user_id=current_user.get("user_id"),
                        tenant_id=tenant_id,
                        resource_type="chat_session",
                        resource_id=session_id,
                        detail={
                            "session_id": str(session_id),
                            "overlap_ratio": overlap_ratio,
                            "threshold": settings.OUTPUT_LEAK_SIMILARITY,
                            "blocked": True,
                            "classification": ["secret"],
                        },
                    )
                except Exception as e:  # noqa: BLE001
                    logger.warning(f"[M5] output_leak_blocked 审计失败（静默）: {e}")
                # 已流式输出的 token 无法撤回，追加 error 事件告知前端拦截结果
                yield f"event: error\ndata: {json.dumps({'message': '回答包含受保护内容，已拦截', 'blocked': True, 'overlap_ratio': overlap_ratio})}\n\n"

        # 限制返回给前端的来源数为 RAG_FINAL_TOP_K（默认 3）
        sources_for_client = sources[:settings.RAG_FINAL_TOP_K]

        # 附件作为参考来源：当用户上传了附件或引用了含附件的对话时，
        # 把附件加入 sources，让前端"参考来源"展示用户上传的附件
        if attachment_meta:
            for att in attachment_meta:
                sources_for_client.append({
                    "title": att.get("file_name", "用户上传附件"),
                    "chunk_id": None,
                    "content": f"(用户上传附件: {att.get('file_name', '')})",
                    "chunk_index": -1,
                    "relevance_score": 1.0,
                    "start_line": None,
                    "end_line": None,
                    "source": "attachment",
                    "file_type": att.get("file_type"),
                })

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

        # 回写答案缓存（附件场景跳过：答案与附件强绑定，不可复用）
        if settings.CHAT_ANSWER_CACHE_ENABLED and fingerprint is not None and full_response and not attachment_ids and not quoted_message_id:
            await _set_cached_answer(tenant_id, data.content, fingerprint, {
                "answer": full_response,
                "sources": sources_for_client,
            }, settings.CHAT_ANSWER_CACHE_TTL)

        # 语义缓存回写（A1：使用独立 session，避免使用已随端点返回关闭的注入 db）
        if settings.CHAT_ANSWER_CACHE_ENABLED and settings.SEMANTIC_CACHE_ENABLED and fingerprint is not None and full_response and not attachment_ids and not quoted_message_id:
            # M5: 检索结果含 secret 片段 → 跳过语义缓存写入（命中读取不受影响），
            # 避免绝密内容经缓存扩散到其他会话/权限指纹
            if secret_hits > 0:
                logger.info(
                    f"[M5] 跳过语义缓存写回：本次问答含 {secret_hits} 条 secret 片段（session={session_id}）"
                )
            else:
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

        # P0-03: 检索链补生成阶段（model / duration_ms / status）后落库 ChatTrace（rag_retrieval 节点）
        chain_trace["generation"] = {
            "model": settings.LLM_MODEL,
            "duration_ms": llm_duration,
            "status": "failed" if llm_failed else "success",
            "error": llm_error,
        }
        trace.chain_trace = chain_trace

        # flush 所有 trace 记录到 chat_traces 表
        await trace.flush(message_id=uuid.UUID(assistant_msg_id))

        # P0-04: 问答级审计落库（fire-and-forget，完整链路：提问人→问题→路由→命中文档(版本)→段落→答案→证据链→chain_trace）
        asyncio.create_task(_write_qa_record_async(_build_qa_record_payload(
            session_id=session_id,
            message_id=assistant_msg_id,
            tenant_id=tenant_id,
            user_id=current_user.get("user_id"),
            question=data.content,
            intent_route=intent_label,
            answer=full_response,
            sources=sources_for_client,
            chain_trace=chain_trace,
        )))

        # TTFT 埋点 + assistant 消息计数
        try:
            tenant_label = str(tenant_id) if tenant_id else "global"
            if ttft_ms is not None and ttft_ms > 0:
                rag_ttft_seconds.labels(tenant_id=tenant_label).observe(ttft_ms / 1000.0)
            chat_messages_total.labels(tenant_id=tenant_label, role="assistant").inc()
        except Exception as e:
            logger.warning(f"埋点上报失败: {e}")

        # [运行时] 答案来源一致性校验：数值是否可追溯到"与问题实体一致的切片"
        # 仅透出到 SSE done 事件，不回溯已流式输出的正文，也不落库；
        # 以检索用的 search_query 抽取问题实体，与 sources（实际送入生成的 context）比对。
        grounding = None
        grounding_warning = False
        try:
            grounding = generator.check_answer_grounding(full_response, search_query, sources)
            grounding_warning = grounding.get("grounded") is False
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[grounding] 答案来源一致性校验失败（忽略，不影响正常回答）: {e}")
            grounding = None
            grounding_warning = False

        done_payload = {
            "message_id": assistant_msg_id,
            "sources": sources_for_client,
            "tokens_used": len(full_response),
            "latency_ms": latency_ms,
            "ttft_ms": ttft_ms,
            "rag_ms": rag_ms,
            # P0-03: 检索/推理链（前端"原文快照+推理链可视化"直接使用）
            "chain_trace": chain_trace,
            # [运行时] 答案来源一致性校验结果（仅透出，不落库）
            "grounding": grounding,
            "grounding_warning": grounding_warning,
            # [Task 7] context 注入统计（注入数/裁剪数/估算 token），空 dict 透出 None
            "context_stats": ctx_stats or None,
        }
        yield f"event: done\ndata: {json.dumps(done_payload)}\n\n"

    return StreamingResponse(generate_stream(), media_type="text/event-stream")


# ==================== 附件转知识库入库 ====================

from pydantic import BaseModel as PydBaseModel


class PromoteAttachmentRequest(PydBaseModel):
    """附件转知识库入库请求"""
    kb_id: str
    classification: str = "internal"
    title: str | None = None


@router.post("/attachments/{attachment_id}/promote", response_model=ApiResponse)
async def promote_attachment_to_knowledge(
    attachment_id: uuid.UUID,
    data: PromoteAttachmentRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """将对话附件上传到知识库并提交审批

    流程：
    1. 校验附件归属（session 属于当前用户）
    2. 校验目标知识库存在 + 租户归属 + KB 成员权限
    3. 从附件落盘文件复制到知识库上传目录
    4. 创建 KnowledgeItem(status=draft) + 触发 Celery 解析向量化
    5. 提交审批（复用 approval 的核心逻辑）
    6. 返回 knowledge_id + approval_request_id + ticket_id
    """
    import shutil

    from app.api.v1.approval import (
        _find_first_manual_step,
        _generate_ticket_id,
        _resolve_next_assignees,
        auto_check_item,
    )
    from app.api.v1.knowledge import _check_kb_member, _check_tenant_access
    from app.models.approval import ApprovalAssignee, ApprovalRequest, ApprovalWorkflow
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.workers.document_parser import parse_document_task

    # 1. 校验附件归属
    att_result = await db.execute(select(ChatAttachment).where(ChatAttachment.id == attachment_id))
    attachment = att_result.scalar_one_or_none()
    if not attachment:
        raise HTTPException(status_code=404, detail="附件不存在")
    # 通过 session 校验归属
    sess_result = await db.execute(select(ChatSession).where(ChatSession.id == attachment.session_id))
    sess = sess_result.scalar_one_or_none()
    if not sess:
        raise HTTPException(status_code=404, detail="附件不存在")
    _check_session_owner(sess, current_user)

    # 2. 校验目标知识库
    kb_id = uuid.UUID(data.kb_id)
    kb_result = await db.execute(select(KnowledgeBase).where(KnowledgeBase.id == kb_id))
    kb = kb_result.scalar_one_or_none()
    if not kb:
        raise HTTPException(status_code=404, detail="知识库不存在")
    _check_tenant_access(kb.tenant_id, current_user)
    member = await _check_kb_member(db, kb_id, current_user)
    if member is None:
        raise HTTPException(status_code=403, detail="您不是该知识库的成员，无法上传文档")
    if member.role not in ("kb_admin", "kb_editor"):
        raise HTTPException(status_code=403, detail="需要知识库编辑者或管理员权限才能上传文档")

    # 校验密级
    _classification = data.classification or kb.default_classification or "internal"
    if _classification not in ("public", "internal", "confidential", "secret"):
        raise HTTPException(status_code=400, detail="无效的密级取值")

    # 3. 从附件落盘文件复制到知识库上传目录
    new_item_id = uuid.uuid4()
    ext = attachment.file_type or ""
    src_path = attachment.file_path
    upload_dir = "data/uploads"
    os.makedirs(upload_dir, exist_ok=True)
    dst_path = f"{upload_dir}/{new_item_id}.{ext}" if ext else f"{upload_dir}/{new_item_id}"
    if os.path.exists(src_path):
        shutil.copy2(src_path, dst_path)
    else:
        # 落盘文件丢失，用 parsed_text 重建 txt
        import aiofiles
        dst_path = f"{upload_dir}/{new_item_id}.txt"
        async with aiofiles.open(dst_path, "w", encoding="utf-8") as f:
            await f.write(attachment.parsed_text)
        ext = "txt"

    # 4. 创建 KnowledgeItem(status=draft)
    title = data.title or attachment.file_name
    new_item = KnowledgeItem(
        id=new_item_id,
        kb_id=kb_id,
        title=title,
        content=attachment.parsed_text,  # 已有解析文本，异步任务会覆盖为切片
        file_type=ext,
        file_path=dst_path,
        file_size=attachment.file_size,
        version=1,
        status="draft",
        classification=_classification,
        created_by=uuid.UUID(current_user["user_id"]),
        updated_by=uuid.UUID(current_user["user_id"]),
    )
    db.add(new_item)
    await db.flush()

    # 5. 触发 Celery 解析+向量化任务（异步，不阻塞响应）
    try:
        parse_document_task.delay(str(new_item_id))
        logger.info(f"已触发知识库文档解析: item_id={new_item_id}")
    except Exception as e:
        logger.warning(f"触发文档解析失败（不阻塞审批提交）: {e}")

    # 6. 提交审批（复用 approval 核心逻辑）
    # 获取默认审批流
    wf_result = await db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.status == "active").limit(1))
    workflow = wf_result.scalar_one_or_none()
    if not workflow:
        # 无审批流时直接保持 draft 状态，不提交审批
        await db.commit()
        return ApiResponse(message="已上传到知识库（无可用审批流，未提交审批）", data={
            "knowledge_id": str(new_item_id),
            "approval_request_id": None,
            "ticket_id": None,
        })

    auto_check = await auto_check_item(new_item)
    steps: list = list(workflow.steps) if (workflow and workflow.steps) else []
    initial_step = 0
    if steps:
        first_manual = _find_first_manual_step(steps)
        if first_manual >= 0:
            initial_step = first_manual

    approval_req = ApprovalRequest(
        workflow_id=workflow.id,
        knowledge_id=new_item_id,
        submitter_id=uuid.UUID(current_user["user_id"]),
        status="pending",
        current_step=initial_step,
        auto_check_result=auto_check,
    )
    db.add(approval_req)
    try:
        new_item.status = transition_status(new_item.status, "pending_review")
    except InvalidTransitionError as e:
        raise HTTPException(status_code=409, detail=f"知识条目状态不允许提交审批: {e}")
    await db.flush()

    # 初始化当前步骤的 assignees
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

    await db.commit()

    ticket_id = _generate_ticket_id(str(approval_req.id), approval_req.created_at)
    logger.info(f"附件转知识库成功: attachment_id={attachment_id}, knowledge_id={new_item_id}, approval_id={approval_req.id}, ticket={ticket_id}")

    return ApiResponse(message="已上传到知识库并提交审批", data={
        "knowledge_id": str(new_item_id),
        "approval_request_id": str(approval_req.id),
        "ticket_id": ticket_id,
    })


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
    start_date: str | None = Query(None, description="按该日期起统计热门话题（YYYY-MM-DD）"),
    end_date: str | None = Query(None, description="按该日期止统计热门话题（YYYY-MM-DD），含当日"),
    limit: int = Query(10, ge=1, le=50),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """获取热门问题（按角色权限过滤 + Redis 缓存 + 策略分流）

    策略：
    - manual（默认）：管理员手动维护的 6 条
    - auto：基于近 7 天 chat_messages 统计 Top 6（由 Celery 任务定期刷新）
    - 传入 start_date/end_date：忽略缓存与策略，直接按指定日期范围从 chat_messages 实时统计
      （供数据看板"热门话题 TOP10"随所选时间范围展示，避免显示历史/全量数据）

    缓存：Redis key=chat:hot_questions:{tenant_id}，TTL=600s
    失效：管理员修改配置 / Celery 任务刷新后主动 DEL
    """
    tenant_id = None
    if current_user.get("role") != "super_admin":
        tid = current_user.get("tenant_id")
        if tid:
            tenant_id = uuid.UUID(tid)

    # 指定日期范围：从 chat_messages 实时统计，随看板时间范围联动
    if start_date:
        from datetime import datetime, timedelta
        try:
            since = datetime.strptime(start_date, "%Y-%m-%d")
        except Exception:
            since = None
        if since is not None:
            until = None
            if end_date:
                try:
                    until = datetime.strptime(end_date, "%Y-%m-%d")
                    # 含当日，补到次日 0 点
                    until = until + timedelta(days=1)
                except Exception:
                    until = None
            range_where = [ChatMessage.role == "user", ChatMessage.created_at >= since]
            if until is not None:
                range_where.append(ChatMessage.created_at < until)
            q = (
                select(ChatMessage.content, func.count().label("cnt"))
                .join(ChatSession, ChatMessage.session_id == ChatSession.id)
                .where(*range_where)
                .group_by(ChatMessage.content)
                .order_by(func.count().desc())
                .limit(limit)
            )
            if tenant_id is not None:
                q = q.where(ChatSession.tenant_id == tenant_id)
            rows = (await db.execute(q)).all()
            # 按归一化文本合并：去除空白、多余标点，避免同一问题因标点/空格差异被拆成多行
            def _norm(q: str) -> str:
                s = (q or "").strip().replace("\n", " ")
                s = re.sub(r"\s+", "", s)
                return s.strip("？?。.！!；;、，,：: ")
            merged: dict = {}
            for qtext, cnt in rows:
                question = (qtext or "").strip().replace("\n", " ")
                key = _norm(question)
                if not question or not key:
                    continue
                if key in merged:
                    merged[key]["ask_count"] += int(cnt)
                else:
                    merged[key] = {"question": question[:200], "ask_count": int(cnt)}
            ranked = sorted(merged.values(), key=lambda x: x["ask_count"], reverse=True)[:limit]
            items = []
            for i, it in enumerate(ranked):
                items.append({
                    "id": f"range-{i}",
                    "question": it["question"],
                    "category": "统计问题",
                    "ask_count": it["ask_count"],
                })
            return ApiResponse(data={"items": items})

    from app.services.hot_questions import load_hot_questions

    user_role = current_user.get("role", "viewer")
    items = await load_hot_questions(db, tenant_id, user_role)

    # 缓存或 DB 都无数据时，返回硬编码默认 6 条（与历史行为保持一致）
    if not items:
        defaults = [
            "CNC数控机床日常维护要点有哪些？",
            "SMT贴片机常见故障如何排查？",
            "注塑成型工艺参数如何设置？",
            "设备故障诊断的标准流程是什么？",
            "制造业安全生产规范有哪些要求？",
            "如何提高生产线效率？",
        ]
        items = [
            {"id": f"default-{i}", "question": q, "category": "制造业通用", "sort_order": i}
            for i, q in enumerate(defaults)
        ]

    return ApiResponse(data={"items": items[:6]})
