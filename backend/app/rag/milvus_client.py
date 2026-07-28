"""
Milvus 向量数据库客户端

存储文档切片的 embedding 向量，支持向量近邻检索（IVF_FLAT + L2）。
检索只返回 chunk_id + score，content 由 retriever 回查 PostgreSQL 补充。

设计说明：
    DocumentChunk.id 在 PostgreSQL 中是 UUID，因此 Milvus 的 chunk_id 字段
    使用 VARCHAR(64) 存储 UUID 字符串（而非规格中建议的 INT64），以便检索后
    能直接用 chunk_id 回查 document_chunks 表获取 content。
"""
from typing import List, Dict, Any, Optional

from app.core.config import settings
from app.core.logging import logger

COLLECTION_NAME = "document_chunks"
EMBEDDING_DIM = 1024


class MilvusClientManager:
    """Milvus 客户端管理（单例：模块级 milvus_client）"""

    def __init__(self):
        self._connected = False
        self._collection = None
        self._loaded = False  # 标记 collection 是否已 load 到内存
        self._connect()

    def _connect(self):
        """连接 Milvus 并确保 collection 存在"""
        try:
            from pymilvus import connections

            connections.connect(
                alias="default",
                host=settings.MILVUS_HOST,
                port=str(settings.MILVUS_PORT),
            )
            self._connected = True
            logger.info(f"Milvus 已连接: {settings.MILVUS_HOST}:{settings.MILVUS_PORT}")
            self.ensure_collection()
        except Exception as e:
            self._connected = False
            logger.warning(f"Milvus 连接失败: {e}，向量检索将降级")

    def ensure_collection(self):
        """幂等创建 document_chunks collection（已存在则跳过）"""
        if not self._connected:
            return
        try:
            from pymilvus import (
                utility, Collection, FieldSchema, CollectionSchema, DataType,
            )

            if utility.has_collection(COLLECTION_NAME):
                self._collection = Collection(COLLECTION_NAME)
                logger.info(f"Milvus collection 已存在: {COLLECTION_NAME}")
                return

            fields = [
                FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
                FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=64),
                FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=EMBEDDING_DIM),
            ]
            schema = CollectionSchema(fields, description="文档切片向量索引")
            self._collection = Collection(COLLECTION_NAME, schema)

            # IVF_FLAT 索引，L2 距离
            self._collection.create_index(
                field_name="embedding",
                index_params={
                    "index_type": "IVF_FLAT",
                    "metric_type": "L2",
                    "params": {"nlist": 128},
                },
            )
            logger.info(f"Milvus collection 创建成功: {COLLECTION_NAME}")
        except Exception as e:
            logger.warning(f"Milvus collection 创建失败: {e}")
            self._collection = None

    def get_collection(self):
        """获取 collection 句柄"""
        if self._collection is None and self._connected:
            try:
                from pymilvus import Collection

                self._collection = Collection(COLLECTION_NAME)
            except Exception as e:
                logger.warning(f"获取 Milvus collection 失败: {e}")
                self._collection = None
        return self._collection

    def search(
        self, query_vector: List[float], top_k: int = 10
    ) -> List[Dict[str, Any]]:
        """向量近邻检索，返回 [{chunk_id, score, source}]"""
        collection = self.get_collection()
        if collection is None:
            return []
        try:
            # 仅首次搜索时 load，避免重复加载卡住
            if not self._loaded:
                collection.load()
                self._loaded = True
            results = collection.search(
                data=[query_vector],
                anns_field="embedding",
                param={"metric_type": "L2", "params": {"nprobe": 16}},
                limit=top_k,
                output_fields=["chunk_id"],
            )
            hits: List[Dict[str, Any]] = []
            for hit in results[0]:
                chunk_id = None
                try:
                    chunk_id = hit.entity.get("chunk_id")
                except Exception:
                    chunk_id = None
                hits.append({
                    "chunk_id": chunk_id,
                    "score": float(hit.score),
                    "source": "vector",
                })
            return hits
        except Exception as e:
            logger.warning(f"Milvus 检索失败: {e}")
            return []


# 模块级单例
milvus_client = MilvusClientManager()


def upsert_chunks_to_milvus(chunks: List[Dict]) -> int:
    """批量写入 chunks 到 Milvus

    chunks: [{chunk_id: str, embedding: List[float]}]
    返回写入数量
    """
    if not chunks:
        return 0
    collection = milvus_client.get_collection()
    if collection is None:
        logger.warning("Milvus collection 不可用，跳过写入")
        return 0
    try:
        rows = [
            {"chunk_id": str(c["chunk_id"]), "embedding": c["embedding"]}
            for c in chunks
        ]
        collection.insert(rows)
        collection.flush()
        logger.info(f"Milvus 写入 {len(rows)} 条向量")
        return len(rows)
    except Exception as e:
        logger.warning(f"Milvus 写入失败: {e}")
        return 0


def delete_chunks_from_milvus(chunk_ids: List[str]) -> int:
    """按 chunk_id 删除 Milvus 中的向量

    用于 QA 对/文档删除时清理索引，避免被检索器召回。
    """
    if not chunk_ids:
        return 0
    collection = milvus_client.get_collection()
    if collection is None:
        logger.warning("Milvus collection 不可用，跳过删除")
        return 0
    try:
        from pymilvus import Expr
        # Milvus 表达式：chunk_id in ["id1", "id2", ...]
        ids_str = [str(c) for c in chunk_ids]
        expr = f"chunk_id in {ids_str}"
        collection.delete(expr)
        collection.flush()
        logger.info(f"Milvus 删除 {len(ids_str)} 条向量")
        return len(ids_str)
    except Exception as e:
        logger.warning(f"Milvus 删除失败: {e}")
        return 0
