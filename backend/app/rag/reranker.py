"""
重排序器：基于 BGE-Reranker Cross-Encoder

模型: BAAI/bge-reranker-base (CPU)
延迟加载（首次 rerank 时加载，避免启动慢）。
加载或推理失败时降级为关键词匹配（_simple_score_fallback）。
"""
import asyncio
from typing import Any

from app.core.logging import logger


class Reranker:
    """检索结果重排序（BGE Cross-Encoder，降级为关键词匹配）"""

    # BGE-Reranker Cross-Encoder
    MODEL_NAME = "BAAI/bge-reranker-base"
    DEVICE = "cpu"

    def __init__(self):
        self._model = None
        self._load_attempted = False

    async def load_model(self):
        """延迟加载 BGE-Reranker Cross-Encoder（只尝试一次）"""
        if self._load_attempted:
            return
        self._load_attempted = True
        try:
            from sentence_transformers import CrossEncoder

            logger.info(f"加载 Reranker 模型: {self.MODEL_NAME} (device={self.DEVICE})")
            # 模型加载是同步阻塞操作，放到线程池避免阻塞事件循环
            self._model = await asyncio.to_thread(
                CrossEncoder, self.MODEL_NAME, device=self.DEVICE
            )
            logger.info("Reranker 模型加载成功")
        except Exception as e:
            logger.warning(f"Reranker 模型加载失败: {e}，降级为关键词匹配")
            self._model = None

    async def rerank(
        self,
        query: str,
        documents: list[dict[str, Any]],
        top_k: int = 10,
    ) -> list[dict[str, Any]]:
        """
        对检索结果进行重排序
        - 使用 Cross-Encoder 模型计算 (query, content) 相关性
        - 加载或推理失败时降级为关键词匹配
        """
        if not documents:
            return []

        if self._model is None:
            await self.load_model()

        if self._model is not None:
            try:
                pairs = [(query, doc.get("content", "")) for doc in documents]
                # 同步推理放到线程池，避免阻塞 asyncio 事件循环
                scores = await asyncio.to_thread(self._model.predict, pairs)
                scored: list[dict[str, Any]] = []
                for doc, score in zip(documents, scores, strict=False):
                    doc_copy = dict(doc)
                    doc_copy["rerank_score"] = float(score)
                    scored.append(doc_copy)
                scored.sort(key=lambda x: x["rerank_score"], reverse=True)
                return scored[:top_k]
            except Exception as e:
                logger.warning(f"Cross-Encoder 重排失败: {e}，降级为关键词匹配")

        return self._simple_score_fallback(query, documents, top_k)

    def _simple_score_fallback(
        self,
        query: str,
        documents: list[dict[str, Any]],
        top_k: int,
    ) -> list[dict[str, Any]]:
        """降级评分：基于关键词匹配度排序"""
        query_terms = set(query.lower().split()) if query else set()

        scored: list[dict[str, Any]] = []
        for doc in documents:
            content = (doc.get("content", "") or "").lower()
            if query_terms:
                match_count = sum(1 for term in query_terms if term in content)
                score = match_count / len(query_terms)
            else:
                score = 0.0
            doc_copy = dict(doc)
            doc_copy["rerank_score"] = score
            scored.append(doc_copy)

        scored.sort(key=lambda x: x["rerank_score"], reverse=True)
        return scored[:top_k]


reranker = Reranker()
