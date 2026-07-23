"""
嵌入模型管理
"""
from typing import List
from app.core.config import settings
from app.core.logging import logger


class EmbeddingManager:
    """嵌入向量管理器"""

    def __init__(self):
        self.model_name = settings.EMBEDDING_MODEL
        self.device = settings.EMBEDDING_DEVICE
        self._model = None

    async def load_model(self):
        """加载嵌入模型"""
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
                logger.info(f"加载嵌入模型: {self.model_name}")
                self._model = SentenceTransformer(self.model_name, device=self.device)
            except Exception as e:
                logger.warning(f"嵌入模型加载失败: {e}，将使用模拟模式")
                self._model = None

    async def embed_texts(self, texts: List[str]) -> List[List[float]]:
        """批量文本向量化"""
        # 懒加载：API 进程未在启动时预热也能在首次调用时加载模型
        if self._model is None:
            await self.load_model()
        if self._model:
            embeddings = self._model.encode(texts, normalize_embeddings=True)
            return embeddings.tolist()
        else:
            # 模拟模式：返回零向量
            return [[0.0] * 1024 for _ in texts]

    async def embed_query(self, query: str) -> List[float]:
        """单条查询向量化"""
        results = await self.embed_texts([query])
        return results[0]


embedding_manager = EmbeddingManager()