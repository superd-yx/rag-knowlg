"""
检索器模块：混合检索策略

设计要点（Phase A 优化）：
1. 并行检索：asyncio.gather 并行执行向量+关键词检索，节省 ~200ms
2. Reranker 接入：RRF 融合后调用 BGE-Reranker Cross-Encoder 重排
3. 分数归一化：Reranker 分支用 sigmoid（绝对相关度），RRF 降级分支用 min-max（相对归一化）
4. 文档位置行数：基于 chunk_index 估算 start_line/end_line
5. 链路追踪：last_trace 记录 embedding/vector_search/keyword_search/rerank 4 子步骤耗时与状态
6. [P2] 实体感知过滤：检索后检查 query 关键实体是否在 chunk 中出现，不相干内容降权
"""
import asyncio
import math
import time
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.rag.reranker import reranker

# 每个 chunk 估算每行字符数（用于动态计算文档位置行号）
# 语义边界对齐后 chunk 长度不均，改为按 token_count / 32 动态估算
_CHARS_PER_LINE = 32


class HybridRetriever:
    """混合检索器：向量检索 + 关键词检索 + Reranker 重排"""

    def __init__(self):
        self._milvus_client = None
        self._es_client = None
        # 链路追踪：最近一次 retrieve 的 4 个子步骤耗时与状态
        # 由 chat.py _TraceCollector 读取后写入 ChatTrace 表
        self.last_trace: dict[str, dict[str, Any]] = {}

    def _reset_trace(self):
        """重置 last_trace，开始一次新的检索追踪"""
        self.last_trace = {
            "embedding": {"status": "skipped", "duration_ms": None, "error": None},
            "vector_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "keyword_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "graph_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "rerank": {"status": "skipped", "duration_ms": None, "error": None},
        }
        # A5: 记录权限过滤掉的 chunk 数（chat.py 用于区分"无内容"vs"无权限"兜底话术）
        self.permission_filtered_count = 0

    # ==================== A4: 密级权限过滤辅助方法 ====================

    def _build_milvus_filter(self, user_context: dict[str, Any] | None) -> str | None:
        """构造 Milvus filter_expr：默认按 tenant_id 隔离；显式切换租户时即使 super_admin 也按其过滤。

        源头过滤策略：仅按 tenant_id 隔离租户（cross-tenant 不可见）。
        confidential/secret 的 KB 成员资格检查在 _post_filter_by_permission 中完成
       （因 Milvus 无 kb_id 字段，无法在源头按 KB 成员过滤）。
        """
        if not user_context:
            return None
        # 平台级切租户：super_admin/admin 切租户后也按其过滤，避免跨租户检索泄漏
        switched = user_context.get("switched_tenant_id")
        if switched:
            return f'tenant_id == "{switched}"'
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        # 租户隔离：仅平台级 super_admin（无归属租户）全局可见；admin 若归属某租户也按租户过滤，
        # 防止租户级 admin 检索到其他租户（含默认租户）的向量内容
        if role == "super_admin" and not tenant_id:
            return None
        if not tenant_id:
            # 无租户的普通用户不返回任何向量结果（安全默认）
            return 'tenant_id == "__none__"'
        return f'tenant_id == "{tenant_id}"'

    def _build_es_filter(self, user_context: dict[str, Any] | None) -> dict | None:
        """构造 ES filters：默认按 tenant_id 隔离；显式切租户时 super_admin 同样按其过滤"""
        if not user_context:
            return None
        switched = user_context.get("switched_tenant_id")
        if switched:
            return {"tenant_id": switched}
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        # 与 Milvus 同口径：平台级 super_admin 全局可见；归属租户的 admin/user 均按租户隔离
        if role == "super_admin" and not tenant_id:
            return None
        if not tenant_id:
            return {"tenant_id": "__none__"}
        return {"tenant_id": tenant_id}

    def _post_filter_by_permission(
        self, results: list[dict[str, Any]], user_context: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """enrichment 后按 KB 成员资格过滤 confidential/secret 结果

        权限规则（与 knowledge.py _check_document_access_permission 对齐）：
        - public/internal：同租户可见（源头已过滤 tenant_id，此处直接放行）
        - confidential/secret：仅当用户是该 KB 成员时可见
        - super_admin/admin：全部可见（源头未过滤，此处也放行）
        """
        role = user_context.get("role")
        if role in ("super_admin", "admin"):
            return results

        kb_memberships: dict[str, str] = user_context.get("kb_memberships") or {}
        filtered: list[dict[str, Any]] = []
        for r in results:
            classification = r.get("classification") or "internal"
            if classification in ("public", "internal"):
                filtered.append(r)
                continue
            # confidential/secret：检查 KB 成员资格
            kb_id = r.get("knowledge_base_id") or r.get("kb_id")
            if kb_id and str(kb_id) in kb_memberships:
                filtered.append(r)
            # else: 无权限，丢弃（不报错，静默过滤）
        filtered_count = len(results) - len(filtered)
        if filtered_count > 0:
            self.permission_filtered_count = filtered_count
            logger.info(
                f"A4 权限过滤：{filtered_count} 条 confidential/secret 结果"
                f"因用户无 KB 成员资格被丢弃"
            )
        return filtered

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        use_vector: bool = True,
        use_keyword: bool = True,
        query_embedding: list[float] | None = None,
        user_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        混合检索流程：
        1. 并行执行向量检索 + 关键词检索
        2. RRF 融合
        3. Reranker 重排（若启用）
        4. 分数归一化
        5. 补齐文档位置行数

        A4: user_context 含 user_id/tenant_id/role/kb_memberships，用于密级权限过滤。
        - super_admin：无过滤
        - 普通 user：源头按 tenant_id 过滤，enrichment 后按 KB 成员资格过滤 confidential/secret
        """
        from app.metrics import inc_service
        inc_service("检索引擎")
        self._reset_trace()

        # A4: 构造权限过滤条件
        milvus_filter_expr = self._build_milvus_filter(user_context)
        es_filters = self._build_es_filter(user_context)

        # ===== 子步骤 1: embedding（仅在需要向量检索且无传入 embedding 时测量）=====
        emb_start = time.time()
        local_embedding = query_embedding
        if use_vector and local_embedding is None:
            try:
                from app.rag.embedding import embedding_manager
                if embedding_manager._model is None:
                    await embedding_manager.load_model()
                local_embedding = await embedding_manager.embed_query(query)
                self.last_trace["embedding"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - emb_start) * 1000),
                    "error": None,
                }
            except Exception as e:
                self.last_trace["embedding"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - emb_start) * 1000),
                    "error": str(e),
                }
                local_embedding = None
        elif use_vector and local_embedding is not None:
            # embedding 已由上游计算，标记为 skipped（耗时不计入本检索器）
            self.last_trace["embedding"] = {
                "status": "skipped",
                "duration_ms": None,
                "error": None,
            }

        # ===== 子步骤 2 & 3: 向量检索 + 关键词检索（并行）=====
        async def _vector_with_trace():
            vs_start = time.time()
            try:
                result = await self.vector_search(query, settings.RAG_RETRIEVAL_TOP_K, local_embedding, filter_expr=milvus_filter_expr)
                self.last_trace["vector_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - vs_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                self.last_trace["vector_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - vs_start) * 1000),
                    "error": str(e),
                    "count": 0,
                }
                return []

        async def _keyword_with_trace():
            ks_start = time.time()
            try:
                result = await self.keyword_search(query, settings.RAG_RETRIEVAL_TOP_K, filters=es_filters)
                self.last_trace["keyword_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - ks_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                self.last_trace["keyword_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - ks_start) * 1000),
                    "error": str(e),
                    "count": 0,
                }
                return []

        async def _graph_with_trace():
            gs_start = time.time()
            try:
                # 独立短超时：图谱检索故障/慢时必须快速失败并标记降级，
                # 不能阻塞 15s 外层 gather 超时把已完成的向量/关键词结果也连坐 cancel 掉
                result = await asyncio.wait_for(
                    self.graph_search(query, settings.RAG_GRAPH_TOP_K), timeout=5.0
                )
                self.last_trace["graph_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - gs_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                # TimeoutError 的 str() 为空，补充可读的降级说明，便于链路追踪展示
                err = str(e).strip()
                if not err:
                    err = "知识图谱检索超时或 Neo4j 不可用，已降级跳过"
                self.last_trace["graph_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - gs_start) * 1000),
                    "error": err,
                    "count": 0,
                }
                logger.warning(f"知识图谱链路节点降级失败: {err}")
                return []

        tasks = []
        if use_keyword:
            tasks.append(_keyword_with_trace())
        if use_vector:
            tasks.append(_vector_with_trace())
        # 知识图谱检索（默认启用，可通过 RAG_ENABLE_GRAPH=false 关闭）
        if settings.RAG_ENABLE_GRAPH:
            tasks.append(_graph_with_trace())

        results: list[dict[str, Any]] = []
        if tasks:
            # 为检索子任务添加 15 秒超时，避免单个检索器卡住导致整个请求挂起
            try:
                gathered = await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=15.0,
                )
                for r in gathered:
                    if isinstance(r, list):
                        results.extend(r)
                    elif isinstance(r, Exception):
                        logger.warning(f"检索子任务失败: {r}")
            except TimeoutError:
                logger.warning("检索子任务超时（15s），降级返回部分结果")
                # 收集已完成的子任务 trace（gather 被 cancel 但 trace 可能已写入）
                for key in ("vector_search", "keyword_search", "graph_search"):
                    ts = self.last_trace.get(key, {})
                    if ts.get("status") == "failed":
                        logger.warning(f"  {key}: {ts.get('error', 'unknown')}")

        if not results:
            return []

        # 向量检索结果无 content，统一回查 PostgreSQL 补充 content
        results = await self._enrich_content(results)

        # [P2] 实体感知标题回查：当 query 含关键实体时，额外通过 item title 搜索补充结果
        # 解决 chunk content 中不含设备名（如 "SMT" 仅在标题中）导致检索遗漏的问题
        title_hits = await self._title_entity_search(query)
        if title_hits:
            results.extend(title_hits)

        # A4: enrichment 后按 KB 成员资格过滤 confidential/secret（源头已按 tenant_id 过滤）
        if user_context:
            results = self._post_filter_by_permission(results, user_context)

        # RRF 融合排序
        merged = self._rrf_fusion(results)

        # [P2] 记录实体匹配的 chunk_id（Reranker 前），用于后续补回
        query_entities = self._extract_query_entities(query)
        entity_matched_ids: set[str] = set()
        if query_entities:
            for r in merged:
                content = (r.get("content") or "").lower()
                title = (r.get("title") or r.get("item_title") or "").lower()
                if any(e in content or e in title for e in query_entities):
                    entity_matched_ids.add(str(r.get("chunk_id") or r.get("id") or ""))

        # ===== 子步骤 4: Reranker 重排 =====
        if settings.RAG_ENABLE_RERANKER and len(merged) > 0:
            rr_start = time.time()
            try:
                reranked = await reranker.rerank(query, merged, top_k=settings.RAG_RERANK_TOP_K)
                # [P2] 补回被 Reranker top_k 截断的实体匹配 chunk
                if entity_matched_ids:
                    reranked_ids = {str(r.get("chunk_id") or r.get("id") or "") for r in reranked}
                    dropped_entity_hits = [
                        r for r in merged
                        if str(r.get("chunk_id") or r.get("id") or "") in entity_matched_ids
                        and str(r.get("chunk_id") or r.get("id") or "") not in reranked_ids
                    ]
                    if dropped_entity_hits:
                        reranked.extend(dropped_entity_hits)
                        logger.info(
                            f"[P2] Reranker 后补回 {len(dropped_entity_hits)} 条实体匹配 chunk"
                        )
                merged = reranked
                self.last_trace["rerank"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - rr_start) * 1000),
                    "error": None,
                }
            except Exception as e:
                self.last_trace["rerank"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - rr_start) * 1000),
                    "error": str(e),
                }
                logger.warning(f"Reranker 失败，使用 RRF 结果: {e}")
        else:
            self.last_trace["rerank"] = {
                "status": "skipped",
                "duration_ms": None,
                "error": None,
            }

        # 分数归一化
        merged = self._normalize_scores(merged)

        # ===== [P2] 实体感知过滤（Reranker 后）：对不含 query 实体的 chunk 降权 =====
        # 放在 Reranker 之后，避免 Reranker 交叉编码器因语义相似（如"CNC维护"和"SMT维护"）
        # 给不相关文档高分，覆盖实体惩罚效果
        merged = self._entity_relevance_penalty(query, merged)

        # 补齐文档位置行数
        merged = self._attach_line_numbers(merged)

        # 相关度阈值过滤：低于阈值的检索结果丢弃，避免 LLM 基于低相关度 context 幻觉
        min_score = settings.RAG_MIN_RELEVANCE_SCORE
        before_count = len(merged)
        merged = [r for r in merged if r.get("relevance_score", 0.0) >= min_score]
        filtered_count = before_count - len(merged)
        if filtered_count > 0:
            logger.info(f"相关度阈值过滤：丢弃 {filtered_count} 条低于 {min_score} 的结果")

        return merged[:settings.RAG_RERANK_TOP_K]

    # ==================== P2: 实体感知过滤 ====================

    @staticmethod
    def _extract_query_entities(query: str) -> set[str]:
        """从 query 中提取关键实体及其同义词，用于检索后实体相关性检查

        仅提取有区分度的实体（设备名、工艺名、标准名等），
        过滤掉通用词（维护、步骤、流程等）。
        """
        from app.rag.entity_extractor import ENTITY_SYNONYMS, entity_extractor

        entities = entity_extractor.extract(query, max_entities=8)
        if not entities:
            return set()

        # 收集实体名 + 所有同义词
        entity_set: set[str] = set()
        for e in entities:
            entity_set.add(e.name.lower())
            for syn in (e.synonyms or []):
                entity_set.add(syn.lower())

        # 也添加 ENTITY_SYNONYMS 中的映射（处理未通过 jieba 分出的缩写）
        query_lower = query.lower()
        for abbr, full in ENTITY_SYNONYMS.items():
            if abbr.lower() in query_lower:
                entity_set.add(abbr.lower())
                entity_set.add(full.lower())
            if full.lower() in query_lower:
                entity_set.add(full.lower())
                entity_set.add(abbr.lower())

        # 过滤掉过于通用的词（这些词在大多数 chunk 中都会出现，没有区分度）
        _GENERIC_TERMS = {"维护", "保养", "检查", "操作", "流程", "步骤", "方法", "要求", "规范", "标准"}
        entity_set = {e for e in entity_set if e not in _GENERIC_TERMS and len(e) >= 2}

        return entity_set

    def _entity_aware_boost(
        self, query: str, results: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """[P2] 实体感知加权：对含 query 关键实体的 chunk 给予相关性加分

        RRF 融合后，包含 query 关键实体的 chunk 获得 1.15x 相关性加权，
        确保同设备/同工艺的文档优先排在前面。
        """
        if not results:
            return results

        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return results

        boosted = 0
        for r in results:
            content = (r.get("content") or "").lower()
            title = (r.get("title") or r.get("item_title") or "").lower()

            # 计算 entity 命中率
            matched = sum(1 for e in query_entities if e in content or e in title)
            if matched > 0:
                old_score = r.get("relevance_score", 0.5)
                # 命中越多实体，boost 越大
                match_ratio = matched / len(query_entities)
                boost = 1.0 + 0.15 * match_ratio  # 最多 1.15x
                r["relevance_score"] = min(old_score * boost, 1.0)
                boosted += 1

        if boosted > 0:
            logger.debug(
                f"[P2] 实体加权: {boosted}/{len(results)} 条结果获得实体加分"
            )

        return results

    def _entity_relevance_penalty(
        self, query: str, results: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """[P2] 实体感知相关性惩罚：查询中的关键实体未出现在 chunk 中时降权

        核心逻辑：
        - 提取 query 中的关键实体（设备名/工艺名/标准名等）
        - 对每个 chunk 检查是否包含至少一个 query 实体（或其同义词）
        - 不包含任何 query 实体的 chunk → 相关性分数乘以 0.4（大幅降权）
        - 例如："SMT贴片机维护" 的实体为 {smt, 贴片机, 表面贴装技术}
          CNC 维护文档不包含这些实体 → 被降权 → 不会排在前面

        安全机制：如果 ALL 结果都不匹配实体（说明检索本身可能偏差或实体提取不足），
        则不执行惩罚，保留原始检索结果供 LLM 参考，避免返回空结果。

        仅当 query 有至少 1 个可区分实体时才执行过滤。
        """
        if not results:
            return results

        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return results  # 无区分实体，不过滤

        # 先统计有多少结果包含至少一个 query 实体
        matched_indices = set()
        for i, r in enumerate(results):
            content = (r.get("content") or "").lower()
            title = (r.get("title") or r.get("item_title") or "").lower()
            has_entity = any(
                entity in content or entity in title
                for entity in query_entities
            )
            if has_entity:
                matched_indices.add(i)

        # 安全机制：如果没有任何结果匹配实体，不执行惩罚
        # 避免检索偏差或实体提取不全导致所有结果被过滤为空
        if not matched_indices:
            logger.info(
                f"[P2] 实体感知过滤: query 实体={query_entities}, "
                f"0/{len(results)} 条匹配，跳过惩罚（避免空结果）"
            )
            return results

        # 对匹配实体的结果加分（最低0.75确保通过阈值），对不匹配的结果降权（0.4倍）
        penalty_applied = 0
        boost_applied = 0
        for i, r in enumerate(results):
            if i in matched_indices:
                # 实体匹配加分：最高1.15倍，且最低0.75（确保通过0.65阈值）
                old_score = r.get("relevance_score", 0.5)
                r["relevance_score"] = max(min(old_score * 1.15, 1.0), 0.75)
                r["_entity_matched"] = True
                boost_applied += 1
            else:
                old_score = r.get("relevance_score", 0.5)
                r["relevance_score"] = old_score * 0.4
                r["_entity_mismatch"] = True
                penalty_applied += 1

        if penalty_applied > 0 or boost_applied > 0:
            logger.info(
                f"[P2] 实体感知过滤: query 实体={query_entities}, "
                f"加分 {boost_applied} 条匹配结果, "
                f"惩罚 {penalty_applied}/{len(results)} 条不匹配结果, "
                f"保留 {len(matched_indices)} 条匹配结果"
            )

        return results

    async def _title_entity_search(self, query: str) -> list[dict[str, Any]]:
        """[P2] 实体感知标题回查：通过 item title 匹配 query 实体，补充检索结果

        解决 chunk content 中不含设备名（如 "SMT" 仅出现在文档标题 "SMT贴片机操作规范" 中）
        导致向量/关键词检索遗漏的问题。

        从 query 中提取关键实体后，在 PostgreSQL 中搜索 title 包含这些实体的 KnowledgeItem，
        取其首个 chunk 作为补充结果。
        """
        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return []

        try:
            from sqlalchemy import or_, select

            from app.core.database import async_session_factory
            from app.models.knowledge import DocumentChunk, KnowledgeItem

            # 构建 OR 条件：title ILIKE '%entity%' for each entity
            conditions = []
            for entity in query_entities:
                conditions.append(KnowledgeItem.title.ilike(f"%{entity}%"))

            if not conditions:
                return []

            async with async_session_factory() as session:
                # 找到 title 包含 query 实体的 KnowledgeItem，取其第一个 chunk
                rows = await session.execute(
                    select(DocumentChunk, KnowledgeItem)
                    .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                    .where(or_(*conditions))
                    .order_by(DocumentChunk.chunk_index.asc())
                    .limit(5)
                )
                hits: list[dict[str, Any]] = []
                seen_item_ids = set()
                for chunk, item in rows.all():
                    # 每个 KnowledgeItem 只取第一个 chunk，避免重复
                    if str(item.id) in seen_item_ids:
                        continue
                    seen_item_ids.add(str(item.id))
                    hits.append({
                        "chunk_id": str(chunk.id),
                        "id": str(chunk.id),
                        "content": chunk.content,
                        "title": item.title,
                        "chunk_index": chunk.chunk_index,
                        "token_count": chunk.token_count,
                        "chunk_meta": chunk.chunk_meta,
                        "classification": item.classification,
                        "knowledge_base_id": str(item.kb_id),
                        "relevance_score": 0.75,  # 标题精确匹配实体，给予较高初始分数（高于0.65阈值）
                        "source": "title_match",
                    })
                if hits:
                    logger.info(
                        f"[P2] 标题回查: query 实体={query_entities}, "
                        f"补充 {len(hits)} 条标题匹配结果"
                    )
                return hits
        except Exception as e:
            logger.warning(f"[P2] 标题回查失败: {e}")
            return []

    # ==================== P2: Multi-query 查询扩展 ====================

    async def _expand_query(self, query: str) -> list[str]:
        """[P2] 查询扩展：LLM 生成 2 个改写变体（同义词替换/上位词替换）

        仅当查询较长（>10 字）时触发，避免短查询过度扩展。
        """
        if len(query) <= 10:
            return []

        try:
            from langchain_core.messages import HumanMessage

            from app.rag.llm_output import parse_json_llm_output
            from app.rag.llm_router import TASK_MAIN, get_llm_for

            llm = get_llm_for(TASK_MAIN)
            if llm is None:
                return []

            prompt = f"""将以下制造业领域的问题改写为 2 个语义等价但表述不同的变体：
- 变体 1：用同义词或行业术语替换
- 变体 2：用更概括的上位词/概念替换

原始问题：{query}

请直接输出 JSON 数组，不要包含其他文字：
```json
["变体1", "变体2"]
```"""
            response = await llm.ainvoke([HumanMessage(content=prompt)])
            variants = parse_json_llm_output(response.content)
            if isinstance(variants, list):
                return [v for v in variants if isinstance(v, str) and len(v) > 5][:2]
            return []
        except Exception as e:
            logger.warning(f"查询扩展失败: {e}")
            return []

    async def retrieve_multi_query(
        self,
        query: str,
        use_vector: bool = True,
        use_keyword: bool = True,
        query_embedding: list[float] | None = None,
        user_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """[P2] Multi-query 检索：查询扩展 + 多路检索 + RRF 融合

        对原始 query 和扩展变体各自检索，RRF 统一融合去重。
        预期召回率提升 15-25%。
        """
        # 生成查询变体
        variants = await self._expand_query(query)
        all_queries = [query] + variants
        logger.info(f"Multi-query 检索: 原始 + {len(variants)} 变体 = {len(all_queries)} 路")

        # 多路并行检索
        all_results = []
        for q in all_queries:
            results = await self.retrieve(
                q, use_vector=use_vector, use_keyword=use_keyword,
                query_embedding=None,  # 变体需要单独 embedding
                user_context=user_context,
            )
            all_results.extend(results)

        if not all_results:
            return []

        # RRF 融合去重
        return self._rrf_fusion(all_results)

    async def vector_search(
        self, query: str, top_k: int = 10,
        query_embedding: list[float] | None = None,
        filter_expr: str | None = None,
    ) -> list[dict[str, Any]]:
        """向量检索：返回 chunk_id + score（无 content，由 retrieve 统一回查 DB）

        A4: 支持 filter_expr 参数进行密级权限过滤（传入 Milvus expr）。
        注：embedding 已由 retrieve() 上层测量，本方法不再重复测量。
        """
        from app.metrics import inc_service
        inc_service("向量库")
        try:
            # embedding 模型未加载时返回零向量，跳过向量检索避免无意义召回
            if query_embedding is None:
                # 兜底：若上层未传 embedding 也不在上层测量，则此处懒加载
                from app.rag.embedding import embedding_manager
                if embedding_manager._model is None:
                    await embedding_manager.load_model()
                query_embedding = await embedding_manager.embed_query(query)
            if not any(query_embedding):
                return []
            from app.rag.milvus_client import milvus_client
            # 同步网络 I/O 放到线程池 + 10s 超时保护，避免 Milvus load 卡住
            return await asyncio.wait_for(
                asyncio.to_thread(milvus_client.search, query_embedding, top_k=top_k, filter_expr=filter_expr),
                timeout=10.0,
            )
        except TimeoutError:
            # 上抛供 _vector_with_trace 捕获并标记链路 failed（业务降级由 wrapper 的 return [] 完成）
            logger.warning("向量检索超时（10s），Milvus 可能不可用")
            raise TimeoutError("向量检索超时(10s)，Milvus 可能不可用") from None
        except Exception as e:
            logger.warning(f"向量检索失败: {e}")
            raise

    async def keyword_search(
        self, query: str, top_k: int = 10,
        filters: dict | None = None,
    ) -> list[dict[str, Any]]:
        """关键词检索

        A4: 支持 filters 参数进行密级权限过滤（传入 ES bool.filter）。
        """
        try:
            from app.rag.es_client import es_client
            # 同步网络 I/O 放到线程池 + 10s 超时保护
            return await asyncio.wait_for(
                asyncio.to_thread(es_client.search, query, top_k=top_k, filters=filters),
                timeout=10.0,
            )
        except TimeoutError:
            # 上抛供 _keyword_with_trace 捕获并标记链路 failed（业务降级由 wrapper 的 return [] 完成）
            logger.warning("关键词检索超时（10s），ES 可能不可用")
            raise TimeoutError("关键词检索超时(10s)，ES 可能不可用") from None
        except Exception as e:
            logger.warning(f"关键词检索失败: {e}")
            raise

    async def graph_search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """知识图谱检索：从 query 抽取实体后查询 Neo4j 关联的知识项

        返回格式与 vector_search/keyword_search 一致（含 id/title/score/source）。
        content 为空，由 _enrich_content 回查 PG 补全。
        """
        try:
            from app.rag.entity_extractor import entity_extractor
            from app.rag.graph_client import graph_client

            # 1. 抽取实体
            entities = entity_extractor.extract(query)
            if not entities:
                return []

            entity_names = [e.name for e in entities]

            # 2. 查询 Neo4j
            results = await graph_client.search_by_entities(entity_names, top_k=top_k)
            if not results:
                return []

            # 3. 转换为统一格式
            # graph_search 返回的是知识项 ID（不是 chunk_id），
            # 这里需要回查 PG 取该知识项的第一个 chunk 作为代表
            return [
                {
                    "id": r["id"],
                    "chunk_id": r["id"],  # 复用 id 字段，_enrich_content 会回查
                    "title": r["title"],
                    "content": None,  # 由 _enrich_content 回查
                    "score": r["score"],
                    "source": "graph",
                    "entity_hits": r.get("entity_hits", 0),
                }
                for r in results
            ]
        except Exception as e:
            # 需要向上抛（而不是吞掉），否则 _graph_with_trace 只能看到空列表，
            # 把"图谱不可用降级"误记成 success/0 结果，链路追踪无法告警
            logger.warning(f"知识图谱检索失败: {e}")
            raise

    async def _enrich_content(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """对缺少 content 的检索结果回查 PostgreSQL 补充 content/title/chunk_index

        同时为所有结果补齐 id 字段（保持与既有调用方约定的返回结构一致）。
        支持两种来源：
        - chunk_id（向量/关键词检索）：回查 DocumentChunk.id
        - knowledge_id（图谱检索 source=graph）：回查 KnowledgeItem.id，取其首个 chunk
        """
        # 统一补齐 id 字段
        for r in results:
            if not r.get("id") and r.get("chunk_id") is not None:
                r["id"] = str(r["chunk_id"])

        # 分离两类：chunk_id（向量/关键词）和 knowledge_id（图谱）
        chunk_ids_missing = []
        knowledge_ids_missing = []
        for r in results:
            if r.get("content") is None or r.get("title") is None:
                if r.get("source") == "graph" and r.get("chunk_id") is not None:
                    knowledge_ids_missing.append(r["chunk_id"])
                elif r.get("chunk_id") is not None:
                    chunk_ids_missing.append(r["chunk_id"])

        if not chunk_ids_missing and not knowledge_ids_missing:
            return results

        try:
            import uuid

            from sqlalchemy import select

            from app.core.database import async_session_factory
            from app.models.knowledge import DocumentChunk, KnowledgeItem

            # 1. 回查 chunk_id（向量/关键词检索）
            if chunk_ids_missing:
                uuid_ids: list[uuid.UUID] = []
                for cid in chunk_ids_missing:
                    try:
                        uuid_ids.append(uuid.UUID(str(cid)))
                    except Exception:
                        pass
                if uuid_ids:
                    async with async_session_factory() as session:
                        rows = await session.execute(
                            select(DocumentChunk, KnowledgeItem)
                            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                            .where(DocumentChunk.id.in_(uuid_ids))
                        )
                        content_map: dict[str, dict[str, Any]] = {}
                        for chunk, item in rows.all():
                            content_map[str(chunk.id)] = {
                                "content": chunk.content,
                                "title": item.title,
                                "chunk_index": chunk.chunk_index,
                                "token_count": chunk.token_count,
                                "chunk_meta": chunk.chunk_meta,
                                # A4: 补充密级权限过滤所需字段
                                "classification": item.classification,
                                "knowledge_base_id": str(item.kb_id),
                            }
                    for r in results:
                        if r.get("source") == "graph":
                            continue
                        cid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                        if cid and cid in content_map:
                            info = content_map[cid]
                            if r.get("content") is None:
                                r["content"] = info["content"]
                            if not r.get("title"):
                                r["title"] = info.get("title")
                            if r.get("chunk_index") is None:
                                r["chunk_index"] = info.get("chunk_index")
                            if r.get("token_count") is None:
                                r["token_count"] = info.get("token_count")
                            if r.get("chunk_meta") is None:
                                r["chunk_meta"] = info.get("chunk_meta")
                            # A4: 补充密级权限过滤字段（若搜索后端未返回则从 DB 补齐）
                            if not r.get("classification"):
                                r["classification"] = info.get("classification")
                            if not r.get("knowledge_base_id"):
                                r["knowledge_base_id"] = info.get("knowledge_base_id")

            # 2. 回查 knowledge_id（图谱检索），取每个知识项的第一个 chunk
            if knowledge_ids_missing:
                uuid_kids: list[uuid.UUID] = []
                for kid in knowledge_ids_missing:
                    try:
                        uuid_kids.append(uuid.UUID(str(kid)))
                    except Exception:
                        pass
                if uuid_kids:
                    async with async_session_factory() as session:
                        # 取每个知识项 chunk_index 最小的 chunk（首个 chunk 作为代表）
                        rows = await session.execute(
                            select(DocumentChunk, KnowledgeItem)
                            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                            .where(DocumentChunk.knowledge_id.in_(uuid_kids))
                            .order_by(DocumentChunk.knowledge_id, DocumentChunk.chunk_index)
                        )
                        # 每个 knowledge_id 取第一条
                        knowledge_map: dict[str, dict[str, Any]] = {}
                        for chunk, item in rows.all():
                            kid_str = str(chunk.knowledge_id)
                            if kid_str not in knowledge_map:
                                knowledge_map[kid_str] = {
                                    "content": chunk.content,
                                    "title": item.title,
                                    "chunk_index": chunk.chunk_index,
                                    "token_count": chunk.token_count,
                                    "chunk_meta": chunk.chunk_meta,
                                    "chunk_id": str(chunk.id),
                                    # A4: 补充密级权限过滤字段
                                    "classification": item.classification,
                                    "knowledge_base_id": str(item.kb_id),
                                }
                    for r in results:
                        if r.get("source") != "graph":
                            continue
                        kid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                        if kid and kid in knowledge_map:
                            info = knowledge_map[kid]
                            if r.get("content") is None:
                                r["content"] = info["content"]
                            if not r.get("title"):
                                r["title"] = info.get("title")
                            if r.get("chunk_index") is None:
                                r["chunk_index"] = info.get("chunk_index")
                            if r.get("token_count") is None:
                                r["token_count"] = info.get("token_count")
                            if r.get("chunk_meta") is None:
                                r["chunk_meta"] = info.get("chunk_meta")
                            # 更新 chunk_id 为真实 DocumentChunk.id（便于后续引用追溯）
                            r["chunk_id"] = info["chunk_id"]
                            # A4: 补充密级权限过滤字段
                            if not r.get("classification"):
                                r["classification"] = info.get("classification")
                            if not r.get("knowledge_base_id"):
                                r["knowledge_base_id"] = info.get("knowledge_base_id")
                            r["id"] = info["chunk_id"]
        except Exception as e:
            logger.warning(f"回查 content/title 失败: {e}")

        return results

    def _rrf_fusion(self, results: list[dict], k: int = 60) -> list[dict]:
        """RRF (Reciprocal Rank Fusion) 融合排序

        Phase A 改动：不再原地改写 item["score"]，改为新增 rrf_score 字段，
        保留上游原始分数（向量 L2 距离、ES BM25 _score）。

        Phase B 改动：QA chunk（chunk_meta.source_type='qa'）在 RRF 融合中获得 boost 加权，
        因 QA 切片精度更高（精炼问答对），boost 系数由 RAG_QA_BOOST 配置（默认 1.3，1.0=关闭）。
        """
        if not results:
            return []

        qa_boost = settings.RAG_QA_BOOST
        scored = {}
        for rank, item in enumerate(results):
            doc_id = item.get("chunk_id") or item.get("id") or str(rank)
            key = str(doc_id)
            if key not in scored:
                # 浅拷贝避免污染上游
                scored[key] = {"item": dict(item), "score": 0.0}
            # QA chunk 加权：source_type='qa' 的 chunk 乘 boost 系数
            chunk_meta = item.get("chunk_meta") or {}
            is_qa = chunk_meta.get("source_type") == "qa"
            boost = qa_boost if is_qa else 1.0
            scored[key]["score"] += boost / (k + rank + 1)
            scored[key]["item"]["rrf_score"] = scored[key]["score"]

        return sorted(
            [v["item"] for v in scored.values()],
            key=lambda x: x.get("rrf_score", 0),
            reverse=True,
        )

    def _normalize_scores(self, results: list[dict]) -> list[dict]:
        """分数归一化到 [0, 1]，写入 relevance_score 字段

        归一化策略（C2 优化）：
        - Reranker 分支：sigmoid 归一化（绝对相关度）
          rerank_score 是 Cross-Encoder logits，用 sigmoid 映射到 [0,1]，
          避免min-max 最低分恒为 0 被 0.65 阈值误杀
        - RRF 降级分支：min-max 归一化（相对归一化）
          RRF 分数本身已是相对排名分，min-max 适用

        保留原 score/rerank_score/rrf_score 字段不动。
        """
        if not results:
            return results

        # 选择归一化源字段
        scores = []
        has_rerank = False
        for r in results:
            s = r.get("rerank_score")
            if s is not None:
                has_rerank = True
            else:
                s = r.get("rrf_score")
            if s is None:
                s = r.get("score", 0.0)
            try:
                scores.append(float(s))
            except (TypeError, ValueError):
                scores.append(0.0)

        if not scores:
            return results

        if has_rerank:
            # Reranker 分支：sigmoid 归一化（绝对相关度）
            # rerank_score 是 Cross-Encoder logits，sigmoid 映射为绝对相关度概率
            for r, s in zip(results, scores, strict=False):
                try:
                    normalized = 1.0 / (1.0 + math.exp(-float(s)))
                except (OverflowError, ValueError):
                    normalized = 0.0
                r["relevance_score"] = round(normalized, 4)
        else:
            # RRF 降级分支：min-max 归一化（相对归一化）
            min_s = min(scores)
            max_s = max(scores)
            range_s = max_s - min_s

            for r, s in zip(results, scores, strict=False):
                if range_s > 0:
                    normalized = (s - min_s) / range_s
                else:
                    normalized = 1.0 if s > 0 else 0.0
                r["relevance_score"] = round(normalized, 4)

        return results

    def _attach_line_numbers(self, results: list[dict]) -> list[dict]:
        """为每个检索结果补齐 start_line / end_line（基于 chunk_index 动态估算）

        语义边界对齐后 chunk 长度不均，用 token_count 动态估算每个 chunk 的行数：
        - chunk_lines = max(1, token_count / _CHARS_PER_LINE)
        - start_line = chunk_index * chunk_lines + 1
        - end_line = (chunk_index + 1) * chunk_lines

        QA 对 chunk_index = -1（标记为非文档切片），不计算行号，置为 None。
        """
        for r in results:
            chunk_index = r.get("chunk_index")
            if chunk_index is None:
                r.setdefault("start_line", None)
                r.setdefault("end_line", None)
                continue
            try:
                idx = int(chunk_index)
            except (TypeError, ValueError):
                r.setdefault("start_line", None)
                r.setdefault("end_line", None)
                continue
            # QA 对 chunk_index = -1，不算行号
            if idx < 0:
                r["start_line"] = None
                r["end_line"] = None
                continue
            # 动态估算：用当前 chunk 的 token_count 推算行数，退化为固定值
            token_count = r.get("token_count") or 0
            try:
                token_count = int(token_count)
            except (TypeError, ValueError):
                token_count = 800  # 退化为默认 chunk_size
            chunk_lines = max(1, token_count // _CHARS_PER_LINE)
            r["start_line"] = idx * chunk_lines + 1
            r["end_line"] = (idx + 1) * chunk_lines
        return results


retriever = HybridRetriever()
