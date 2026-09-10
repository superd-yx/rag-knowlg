"""
Milvus 向量数据库客户端

存储文档切片的 embedding 向量，支持向量近邻检索（IVF_FLAT + L2）。
检索只返回 chunk_id + score，content 由 retriever 回查 PostgreSQL 补充。

设计说明：
    DocumentChunk.id 在 PostgreSQL 中是 UUID，因此 Milvus 的 chunk_id 字段
    使用 VARCHAR(64) 存储 UUID 字符串（而非规格中建议的 INT64），以便检索后
    能直接用 chunk_id 回查 document_chunks 表获取 content。
"""
from typing import Any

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
        """幂等创建 document_chunks collection

        A1: 新增 classification + tenant_id 字段用于密级权限过滤。
        P0-01: 新增 kb_id 字段用于密级 + KB 成员源头过滤。
        检测旧 schema（缺 classification / kb_id 字段）时自动 drop + 重建，
        重建后需调用 rebuild_all_embeddings_task 重新写入向量数据。
        """
        if not self._connected:
            return
        try:
            from pymilvus import (
                Collection,
                CollectionSchema,
                DataType,
                FieldSchema,
                utility,
            )

            if utility.has_collection(COLLECTION_NAME):
                self._collection = Collection(COLLECTION_NAME)
                # A1/P0-01: 检测旧 schema（无 classification/kb_id 字段）→ drop + 重建
                try:
                    existing_fields = {f.name for f in self._collection.schema.fields}
                    missing = [f for f in ("classification", "kb_id") if f not in existing_fields]
                    if missing:
                        logger.warning(
                            f"检测到旧 schema（缺 {', '.join(missing)} 字段），"
                            f"drop collection {COLLECTION_NAME} 并重建"
                            f"（需手动触发 rebuild_all_embeddings_task 全量重向量）"
                        )
                        utility.drop_collection(COLLECTION_NAME)
                        self._collection = None
                        self._loaded = False
                        # 继续执行下方的创建逻辑
                    else:
                        logger.info(f"Milvus collection 已存在: {COLLECTION_NAME} (含权限字段)")
                        return
                except Exception as e_check:
                    logger.warning(f"检测 collection schema 失败，按现有逻辑继续: {e_check}")
                    return

            # A1/P0-01: 新 schema 含 classification + tenant_id + kb_id 字段
            fields = [
                FieldSchema(name="id", dtype=DataType.INT64, is_primary=True, auto_id=True),
                FieldSchema(name="chunk_id", dtype=DataType.VARCHAR, max_length=64),
                FieldSchema(name="embedding", dtype=DataType.FLOAT_VECTOR, dim=EMBEDDING_DIM),
                # A1: 密级权限过滤字段
                FieldSchema(name="classification", dtype=DataType.VARCHAR, max_length=20),
                FieldSchema(name="tenant_id", dtype=DataType.VARCHAR, max_length=64),
                # P0-01: KB 成员源头过滤字段
                FieldSchema(name="kb_id", dtype=DataType.VARCHAR, max_length=64),
            ]
            schema = CollectionSchema(fields, description="文档切片向量索引（含密级权限字段）")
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
            logger.info(f"Milvus collection 创建成功: {COLLECTION_NAME} (含 classification/tenant_id)")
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
        self, query_vector: list[float], top_k: int = 10,
        filter_expr: str | None = None,
    ) -> list[dict[str, Any]]:
        """向量近邻检索，返回 [{chunk_id, score, source, classification?, tenant_id?, kb_id?}]

        A1: 支持 filter_expr 参数进行密级权限过滤。
        P0-01: 返回结果带 kb_id，供密级 + KB 成员源头过滤/后置兜底使用。
        filter_expr 是 Milvus 布尔表达式，如：
          'classification in ["public", "internal"]'
          'tenant_id == "xxx"'
          'classification in ["public", "internal"] and tenant_id == "xxx"'
        """
        collection = self.get_collection()
        if collection is None:
            # 未连接/collection 不可用属于降级失败，抛出让上层把 vector_search 标记 failed
            # （业务降级由 retriever 的 _vector_with_trace 的 return [] 完成）
            raise ConnectionError("Milvus 未连接或 collection 不可用（向量检索降级）")
        try:
            # 仅首次搜索时 load，避免重复加载卡住
            if not self._loaded:
                collection.load()
                self._loaded = True
            search_kwargs = {
                "data": [query_vector],
                "anns_field": "embedding",
                "param": {"metric_type": "L2", "params": {"nprobe": 16}},
                "limit": top_k,
                "output_fields": ["chunk_id", "classification", "tenant_id", "kb_id"],
            }
            # A1: 传入过滤表达式
            if filter_expr:
                search_kwargs["expr"] = filter_expr
            results = collection.search(**search_kwargs)
            hits: list[dict[str, Any]] = []
            for hit in results[0]:
                chunk_id = None
                classification = None
                tenant_id = None
                kb_id = None
                try:
                    chunk_id = hit.entity.get("chunk_id")
                    classification = hit.entity.get("classification")
                    tenant_id = hit.entity.get("tenant_id")
                    kb_id = hit.entity.get("kb_id")
                except Exception:
                    pass
                hits.append({
                    "chunk_id": chunk_id,
                    "score": float(hit.score),
                    "classification": classification,
                    "tenant_id": tenant_id,
                    "kb_id": kb_id,
                    "source": "vector",
                })
            return hits
        except Exception as e:
            logger.warning(f"Milvus 检索失败: {e}")
            raise

    def count(self, expr: str | None = None) -> int:
        """按布尔表达式统计命中数量（P0-01: 权限源头拦截计数用）

        失败时静默降级返回 0，不抛异常（不得影响检索主流程）。
        """
        collection = self.get_collection()
        if collection is None:
            return 0
        try:
            if not self._loaded:
                collection.load()
                self._loaded = True
            res = collection.query(expr=expr or "", output_fields=["count(*)"])
            if not res:
                return 0
            return int(res[0].get("count(*)", 0))
        except Exception as e:
            logger.debug(f"Milvus count 失败（静默降级为 0）: {e}")
            return 0


# 模块级单例
milvus_client = MilvusClientManager()


def upsert_chunks_to_milvus(chunks: list[dict]) -> int:
    """批量写入 chunks 到 Milvus

    A1: chunks 现含 classification/tenant_id 元数据字段，写入 collection 用于权限过滤。
    P0-01: chunks 含 kb_id 字段，写入 collection 用于密级 + KB 成员源头过滤。
    chunks: [{chunk_id: str, embedding: List[float], classification: str, tenant_id: str, kb_id: str}]
    向后兼容：classification/tenant_id/kb_id 缺失时用默认值。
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
            {
                "chunk_id": str(c["chunk_id"]),
                "embedding": c["embedding"],
                # A1: 写入权限过滤元数据，缺失时用默认值（向后兼容）
                "classification": c.get("classification", "internal"),
                "tenant_id": c.get("tenant_id", ""),
                # P0-01: 写入 KB 归属（缺失时用空串，legacy 数据由后置过滤兜底）
                "kb_id": c.get("kb_id", ""),
            }
            for c in chunks
        ]
        collection.insert(rows)
        collection.flush()
        logger.info(f"Milvus 写入 {len(rows)} 条向量")
        return len(rows)
    except Exception as e:
        logger.warning(f"Milvus 写入失败: {e}")
        return 0


def delete_chunks_from_milvus(chunk_ids: list[str]) -> int:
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
        # Milvus 表达式：chunk_id in ["id1", "id2", ...]
        # 注意：pymilvus 的 collection.delete() 直接接受字符串表达式，无需 Expr 类
        ids_str = [str(c) for c in chunk_ids]
        expr = f'chunk_id in {ids_str}'
        collection.delete(expr)
        collection.flush()
        logger.info(f"Milvus 删除 {len(ids_str)} 条向量")
        return len(ids_str)
    except Exception as e:
        logger.warning(f"Milvus 删除失败: {e}")
        return 0
