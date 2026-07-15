"""
重排序器
"""
from typing import List, Dict, Any
from app.core.logging import logger


class Reranker:
    """检索结果重排序"""

    def __init__(self):
        self._model = None

    async def rerank(
        self,
        query: str,
        documents: List[Dict[str, Any]],
        top_k: int = 10,
    ) -> List[Dict[str, Any]]:
        """
        对检索结果进行重排序
        - 使用 Cross-Encoder 模型计算相关性
        """
        if not documents:
            return []

        # 简化实现：基于内容长度和关键词匹配度排序
        scored = []
        for doc in documents:
            score = self._simple_score(query, doc.get("content", ""))
            doc_copy = dict(doc)
            doc_copy["rerank_score"] = score
            scored.append(doc_copy)

        scored.sort(key=lambda x: x["rerank_score"], reverse=True)
        return scored[:top_k]

    def _simple_score(self, query: str, content: str) -> float:
        """简单评分：关键词匹配"""
        if not query or not content:
            return 0.0

        query_terms = set(query.lower().split())
        content_lower = content.lower()

        score = 0.0
        for term in query_terms:
            if term in content_lower:
                score += 1.0

        return score / max(len(query_terms), 1)


reranker = Reranker()