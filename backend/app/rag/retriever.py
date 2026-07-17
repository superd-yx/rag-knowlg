"""
检索器模块：混合检索策略
"""
from typing import List, Dict, Any
from app.core.logging import logger


class HybridRetriever:
    """混合检索器：向量检索 + 关键词检索"""

    def __init__(self):
        self._milvus_client = None
        self._es_client = None

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        use_vector: bool = True,
        use_keyword: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        混合检索
        - 向量检索（语义相似度）
        - 关键词检索（BM25）
        """
        results = []

        if use_keyword:
            keyword_results = await self.keyword_search(query, top_k)
            results.extend(keyword_results)

        if use_vector:
            vector_results = await self.vector_search(query, top_k)
            results.extend(vector_results)

        # 向量检索结果无 content，统一回查 PostgreSQL 补充 content
        results = await self._enrich_content(results)

        # RRF 融合排序
        merged = self._rrf_fusion(results)
        return merged[:top_k]

    async def vector_search(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        """向量检索：返回 chunk_id + score（无 content，由 retrieve 统一回查 DB）"""
        from app.rag.embedding import embedding_manager
        try:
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

        missing_ids = [
            r.get("chunk_id")
            for r in results
            if r.get("content") is None and r.get("chunk_id") is not None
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
                    }

            for r in results:
                cid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                if cid and cid in content_map and r.get("content") is None:
                    info = content_map[cid]
                    r["content"] = info["content"]
                    r.setdefault("title", info.get("title"))
                    r.setdefault("chunk_index", info.get("chunk_index"))
        except Exception as e:
            logger.warning(f"回查 content 失败: {e}")

        return results

    def _rrf_fusion(self, results: List[Dict], k: int = 60) -> List[Dict]:
        """RRF (Reciprocal Rank Fusion) 融合排序"""
        if not results:
            return []

        scored = {}
        for rank, item in enumerate(results):
            doc_id = item.get("chunk_id") or item.get("id") or str(rank)
            key = str(doc_id)
            if key not in scored:
                scored[key] = {"item": item, "score": 0.0}
            scored[key]["score"] += 1.0 / (k + rank + 1)
            scored[key]["item"]["score"] = scored[key]["score"]

        return sorted(
            [v["item"] for v in scored.values()],
            key=lambda x: x.get("score", 0),
            reverse=True,
        )


retriever = HybridRetriever()
