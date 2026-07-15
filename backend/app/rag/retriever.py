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

        # RRF 融合排序
        merged = self._rrf_fusion(results)
        return merged[:top_k]

    async def vector_search(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        """向量检索"""
        from app.rag.embedding import embedding_manager
        try:
            query_embedding = await embedding_manager.embed_query(query)
            # TODO: 实际调用 Milvus 检索
            return []
        except Exception as e:
            logger.warning(f"向量检索失败: {e}")
            return []

    async def keyword_search(self, query: str, top_k: int = 10) -> List[Dict[str, Any]]:
        """关键词检索"""
        # TODO: 实际调用 Elasticsearch
        return []

    def _rrf_fusion(self, results: List[Dict], k: int = 60) -> List[Dict]:
        """RRF (Reciprocal Rank Fusion) 融合排序"""
        if not results:
            return []

        scored = {}
        for rank, item in enumerate(results):
            doc_id = item.get("id", str(rank))
            if doc_id not in scored:
                scored[doc_id] = {"item": item, "score": 0}
            scored[doc_id]["score"] += 1.0 / (k + rank + 1)
            scored[doc_id]["item"]["score"] = scored[doc_id]["score"]

        return sorted(
            [v["item"] for v in scored.values()],
            key=lambda x: x.get("score", 0),
            reverse=True,
        )


retriever = HybridRetriever()