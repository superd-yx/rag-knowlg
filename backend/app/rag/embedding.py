"""
嵌入模型管理
"""
import asyncio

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
                # 模型加载是同步阻塞操作，放到线程池避免阻塞事件循环
                self._model = await asyncio.to_thread(
                    SentenceTransformer, self.model_name, device=self.device
                )
                # BGE-M3 fp32 权重约 2.2GB，CPU worker 内存受限（mem_limit 2-3g），
                # 转 fp16 后常驻内存减半，避免向量化时 OOM 被 SIGKILL。
                self._model.half()
                logger.info("嵌入模型已转换为 fp16 精度")
            except Exception as e:
                logger.warning(f"嵌入模型加载失败: {e}，将使用模拟模式")
                self._model = None

    async def embed_texts(self, texts: list[str], batch_size: int = 16) -> list[list[float]]:
        """批量文本向量化

        B5: 显式分批处理，避免大文档（100+ chunk）一次性传入 model.encode 导致 OOM。
        batch_size=16 在 BGE-M3 fp16 CPU 模式下内存占用约 250MB，兼顾吞吐与稳定性。
        """
        # 懒加载：API 进程未在启动时预热也能在首次调用时加载模型
        if self._model is None:
            await self.load_model()
        if self._model:
            if len(texts) <= batch_size:
                # 小批量直接编码，减少分批开销
                embeddings = await asyncio.to_thread(
                    self._model.encode, texts, normalize_embeddings=True
                )
                return embeddings.tolist()
            # B5: 大批量分批处理，每批独立 to_thread 调用释放 GIL 窗口
            all_embeddings: list[list[float]] = []
            for i in range(0, len(texts), batch_size):
                batch = texts[i:i + batch_size]
                embeddings = await asyncio.to_thread(
                    self._model.encode, batch, normalize_embeddings=True
                )
                all_embeddings.extend(embeddings.tolist())
            return all_embeddings
        else:
            # 模拟模式：返回零向量
            return [[0.0] * 1024 for _ in texts]

    async def embed_query(self, query: str) -> list[float]:
        """单条查询向量化"""
        results = await self.embed_texts([query])
        return results[0]


embedding_manager = EmbeddingManager()
