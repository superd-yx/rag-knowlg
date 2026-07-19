"""
检索器模块：混合检索策略

设计要点（Phase A 优化）：
1. 并行检索：asyncio.gather 并行执行向量+关键词检索，节省 ~200ms
2. Reranker 接入：RRF 融合后调用 BGE-Reranker Cross-Encoder 重排
3. 分数归一化：min-max 归一化到 [0,1]，写入 relevance_score 字段
4. 文档位置行数：基于 chunk_index 估算 start_line/end_line
"""
import asyncio
from typing import List, Dict, Any, Optional

from app.core.config import settings
from app.core.logging import logger
from app.rag.reranker import reranker

# 每个 chunk 估算行数（用于计算文档位置行号）
_ESTIMATED_LINES_PER_CHUNK = 25


class HybridRetriever:
    """混合检索器：向量检索 + 关键词检索 + Reranker 重排"""

    def __init__(self):
        self._milvus_client = None
        self._es_client = None

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        use_vector: bool = True,
        use_keyword: bool = True,
        query_embedding: Optional[List[float]] = None,
    ) -> List[Dict[str, Any]]:
        """
        混合检索流程：
        1. 并行执行向量检索 + 关键词检索
        2. RRF 融合
        3. Reranker 重排（若启用）
        4. 分数归一化
        5. 补齐文档位置行数
        """
        # 并行检索
        tasks = []
        if use_keyword:
            tasks.append(self.keyword_search(query, settings.RAG_RETRIEVAL_TOP_K))
        if use_vector:
            tasks.append(self.vector_search(query, settings.RAG_RETRIEVAL_TOP_K, query_embedding))

        results: List[Dict[str, Any]] = []
        if tasks:
            gathered = await asyncio.gather(*tasks, return_exceptions=True)
            for r in gathered:
                if isinstance(r, list):
                    results.extend(r)
                elif isinstance(r, Exception):
                    logger.warning(f"检索子任务失败: {r}")

        if not results:
            return []

        # 向量检索结果无 content，统一回查 PostgreSQL 补充 content
        results = await self._enrich_content(results)

        # RRF 融合排序
        merged = self._rrf_fusion(results)

        # Reranker 重排
        if settings.RAG_ENABLE_RERANKER and len(merged) > 0:
            try:
                merged = await reranker.rerank(query, merged, top_k=settings.RAG_RERANK_TOP_K)
            except Exception as e:
                logger.warning(f"Reranker 失败，使用 RRF 结果: {e}")

        # 分数归一化
        merged = self._normalize_scores(merged)

        # 补齐文档位置行数
        merged = self._attach_line_numbers(merged)

        return merged[:settings.RAG_RERANK_TOP_K]

    async def vector_search(self, query: str, top_k: int = 10, query_embedding: Optional[List[float]] = None) -> List[Dict[str, Any]]:
        """向量检索：返回 chunk_id + score（无 content，由 retrieve 统一回查 DB）"""
        from app.rag.embedding import embedding_manager
        try:
            # 懒加载 embedding 模型（避免 API 进程未预热时返回零向量）
            if embedding_manager._model is None:
                await embedding_manager.load_model()
            if query_embedding is None:
                query_embedding = await embedding_manager.embed_query(query)
            # embedding 模型未加载时返回零向量，跳过向量检索避免无意义召回
            if not any(query_embedding):
                return []
            from app.rag.milvus_client import milvus_client
            return milvus_client.search(query_embedding, top_k=top_k)
        except Exception as e:
            logger.warning(f"向量检索失败: {e}")
            return []

    async def keyword_search(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        """关键词检索"""
        try:
            from app.rag.es_client import es_client
            return es_client.search(query, top_k=top_k)
        except Exception as e:
            logger.warning(f"关键词检索失败: {e}")
            return []

    async def _enrich_content(self, results: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """对缺少 content 的检索结果回查 PostgreSQL 补充 content/title/chunk_index

        同时为所有结果补齐 id 字段（保持与既有调用方约定的返回结构一致）。
        """
        # 统一补齐 id 字段
        for r in results:
            if not r.get("id") and r.get("chunk_id") is not None:
                r["id"] = str(r["chunk_id"])

        # 需要回查的 chunk：content 缺失 或 title 缺失（ES 关键词结果有 content 但无 title）
        missing_ids = [
            r.get("chunk_id")
            for r in results
            if (r.get("content") is None or r.get("title") is None)
            and r.get("chunk_id") is not None
        ]
        if not missing_ids:
            return results

        try:
            import uuid
            from sqlalchemy import select
            from app.core.database import async_session_factory
            from app.models.knowledge import DocumentChunk, KnowledgeItem

            uuid_ids: List[uuid.UUID] = []
            for cid in missing_ids:
                try:
                    uuid_ids.append(uuid.UUID(str(cid)))
                except Exception:
                    pass
            if not uuid_ids:
                return results

            async with async_session_factory() as session:
                rows = await session.execute(
                    select(DocumentChunk, KnowledgeItem)
                    .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                    .where(DocumentChunk.id.in_(uuid_ids))
                )
                content_map: Dict[str, Dict[str, Any]] = {}
                for chunk, item in rows.all():
                    content_map[str(chunk.id)] = {
                        "content": chunk.content,
                        "title": item.title,
                        "chunk_index": chunk.chunk_index,
                        "token_count": chunk.token_count,
                    }

            for r in results:
                cid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                if cid and cid in content_map:
                    info = content_map[cid]
                    # 强制覆盖：确保 DB 中的 title/content 始终生效（ES 结果有 content 但无 title）
                    if r.get("content") is None:
                        r["content"] = info["content"]
                    # title 始终用 DB 真实文档名（覆盖空值/缺失）
                    if not r.get("title"):
                        r["title"] = info.get("title")
                    if r.get("chunk_index") is None:
                        r["chunk_index"] = info.get("chunk_index")
                    if r.get("token_count") is None:
                        r["token_count"] = info.get("token_count")
        except Exception as e:
            logger.warning(f"回查 content/title 失败: {e}, chunk_ids={missing_ids}")

        return results

    def _rrf_fusion(self, results: List[Dict], k: int = 60) -> List[Dict]:
        """RRF (Reciprocal Rank Fusion) 融合排序

        Phase A 改动：不再原地改写 item["score"]，改为新增 rrf_score 字段，
        保留上游原始分数（向量 L2 距离、ES BM25 _score）。
        """
        if not results:
            return []

        scored = {}
        for rank, item in enumerate(results):
            doc_id = item.get("chunk_id") or item.get("id") or str(rank)
            key = str(doc_id)
            if key not in scored:
                # 浅拷贝避免污染上游
                scored[key] = {"item": dict(item), "score": 0.0}
            scored[key]["score"] += 1.0 / (k + rank + 1)
            scored[key]["item"]["rrf_score"] = scored[key]["score"]

        return sorted(
            [v["item"] for v in scored.values()],
            key=lambda x: x.get("rrf_score", 0),
            reverse=True,
        )

    def _normalize_scores(self, results: List[Dict]) -> List[Dict]:
        """分数归一化到 [0, 1]，写入 relevance_score 字段

        优先使用 rerank_score（Cross-Encoder 输出），其次使用 rrf_score。
        保留原 score 字段不动。
        """
        if not results:
            return results

        # 选择归一化源字段
        scores = []
        for r in results:
            s = r.get("rerank_score")
            if s is None:
                s = r.get("rrf_score")
            if s is None:
                s = r.get("score", 0.0)
            try:
                scores.append(float(s))
            except (TypeError, ValueError):
                scores.append(0.0)

        if not scores:
            return results

        min_s = min(scores)
        max_s = max(scores)
        range_s = max_s - min_s

        for r, s in zip(results, scores):
            if range_s > 0:
                normalized = (s - min_s) / range_s
            else:
                normalized = 1.0 if s > 0 else 0.0
            r["relevance_score"] = round(normalized, 4)

        return results

    def _attach_line_numbers(self, results: List[Dict]) -> List[Dict]:
        """为每个检索结果补齐 start_line / end_line（基于 chunk_index 估算）

        估算公式：每个 chunk 约 25 行
        - start_line = chunk_index * 25 + 1
        - end_line = (chunk_index + 1) * 25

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
            r["start_line"] = idx * _ESTIMATED_LINES_PER_CHUNK + 1
            r["end_line"] = (idx + 1) * _ESTIMATED_LINES_PER_CHUNK
        return results


retriever = HybridRetriever()
