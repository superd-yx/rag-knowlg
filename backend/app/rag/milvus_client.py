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
        # M3: secret collection 独立句柄/加载标记（物理隔离时使用，schema 与公开一致）
        self._collection_secret = None
        self._loaded_secret = False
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
            # M3: 物理隔离开启时预建 secret collection（schema 与公开一致）
            if settings.SECRET_PHYSICAL_ISOLATION:
                self.ensure_collection(settings.MILVUS_COLLECTION_SECRET)
        except Exception as e:
            self._connected = False
            logger.warning(f"Milvus 连接失败: {e}，向量检索将降级")

    def _build_collection_schema(self):
        """构建 collection schema（公开/secret 复用同一结构）

        A1: 含 classification + tenant_id 字段用于密级权限过滤。
        P0-01: 含 kb_id 字段用于密级 + KB 成员源头过滤。
        """
        from pymilvus import CollectionSchema, DataType, FieldSchema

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
        return CollectionSchema(fields, description="文档切片向量索引（含密级权限字段）")

    def _set_collection(self, name: str, collection):
        """缓存 collection 句柄（公开/secret 分流，公开沿用旧属性保持向后兼容）"""
        if name == COLLECTION_NAME:
            self._collection = collection
        else:
            self._collection_secret = collection

    def _get_collection_handle(self, name: str):
        if name == COLLECTION_NAME:
            return self._collection
        return self._collection_secret

    def _set_loaded(self, name: str, loaded: bool):
        if name == COLLECTION_NAME:
            self._loaded = loaded
        else:
            self._loaded_secret = loaded

    def _is_loaded(self, name: str) -> bool:
        if name == COLLECTION_NAME:
            return self._loaded
        return self._loaded_secret

    def _resolve_collection(self, collection: str | None) -> str:
        """M3: 解析目标 collection；总开关关闭时一律走公开 collection"""
        if not settings.SECRET_PHYSICAL_ISOLATION:
            return COLLECTION_NAME
        return collection or COLLECTION_NAME

    def ensure_collection(self, collection_name: str | None = None):
        """幂等创建 collection（公开 + M3 secret）

        A1: 新增 classification + tenant_id 字段用于密级权限过滤。
        P0-01: 新增 kb_id 字段用于密级 + KB 成员源头过滤。
        检测旧 schema（缺 classification / kb_id 字段）时自动 drop + 重建，
        重建后需调用 rebuild_all_embeddings_task 重新写入向量数据。
        M3: collection_name 传 secret collection 名时创建独立 collection（schema 与公开一致）；
        总开关关闭时忽略（所有操作走公开 collection）。
        """
        if not self._connected:
            return
        name = collection_name or COLLECTION_NAME
        # M3: 总开关关闭时，secret collection 相关操作一律走公开 collection
        if name != COLLECTION_NAME and not settings.SECRET_PHYSICAL_ISOLATION:
            return
        try:
            from pymilvus import Collection, utility

            if utility.has_collection(name):
                collection = Collection(name)
                # A1/P0-01: 检测旧 schema（无 classification/kb_id 字段）→ drop + 重建
                try:
                    existing_fields = {f.name for f in collection.schema.fields}
                    missing = [f for f in ("classification", "kb_id") if f not in existing_fields]
                    if missing:
                        logger.warning(
                            f"检测到旧 schema（缺 {', '.join(missing)} 字段），"
                            f"drop collection {name} 并重建"
                            f"（需手动触发 rebuild_all_embeddings_task 全量重向量）"
                        )
                        utility.drop_collection(name)
                        self._set_collection(name, None)
                        self._set_loaded(name, False)
                        collection = None
                        # 继续执行下方的创建逻辑
                    else:
                        self._set_collection(name, collection)
                        logger.info(f"Milvus collection 已存在: {name} (含权限字段)")
                        return
                except Exception as e_check:
                    logger.warning(f"检测 collection schema 失败，按现有逻辑继续: {e_check}")
                    return

            # A1/P0-01: 新 schema 含 classification + tenant_id + kb_id 字段
            new_collection = Collection(name, self._build_collection_schema())

            # IVF_FLAT 索引，L2 距离
            new_collection.create_index(
                field_name="embedding",
                index_params={
                    "index_type": "IVF_FLAT",
                    "metric_type": "L2",
                    "params": {"nlist": 128},
                },
            )
            self._set_collection(name, new_collection)
            logger.info(f"Milvus collection 创建成功: {name} (含 classification/tenant_id)")
        except Exception as e:
            logger.warning(f"Milvus collection 创建失败: {e}")
            self._set_collection(name, None)

    def get_collection(self, collection_name: str | None = None):
        """获取 collection 句柄（M3: 可指定 secret collection，默认公开）"""
        name = collection_name or COLLECTION_NAME
        handle = self._get_collection_handle(name)
        if handle is None and self._connected:
            try:
                from pymilvus import Collection

                handle = Collection(name)
                self._set_collection(name, handle)
            except Exception as e:
                logger.warning(f"获取 Milvus collection 失败: {e}")
                self._set_collection(name, None)
                handle = None
        return handle

    def search(
        self, query_vector: list[float], top_k: int = 10,
        filter_expr: str | None = None,
        collection: str | None = None,
    ) -> list[dict[str, Any]]:
        """向量近邻检索，返回 [{chunk_id, score, source, classification?, tenant_id?, kb_id?}]

        A1: 支持 filter_expr 参数进行密级权限过滤。
        P0-01: 返回结果带 kb_id，供密级 + KB 成员源头过滤/后置兜底使用。
        M3: collection 参数指定检索的 collection（默认公开；总开关关闭时忽略）。
        filter_expr 是 Milvus 布尔表达式，如：
          'classification in ["public", "internal"]'
          'tenant_id == "xxx"'
          'classification in ["public", "internal"] and tenant_id == "xxx"'
        """
        name = self._resolve_collection(collection)
        collection_handle = self.get_collection(name)
        if collection_handle is None:
            # 未连接/collection 不可用属于降级失败，抛出让上层把 vector_search 标记 failed
            # （业务降级由 retriever 的 _vector_with_trace 的 return [] 完成）
            raise ConnectionError("Milvus 未连接或 collection 不可用（向量检索降级）")
        try:
            # 仅首次搜索时 load，避免重复加载卡住
            if not self._is_loaded(name):
                collection_handle.load()
                self._set_loaded(name, True)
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
            results = collection_handle.search(**search_kwargs)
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

    def count(self, expr: str | None = None, collection: str | None = None) -> int:
        """按布尔表达式统计命中数量（P0-01: 权限源头拦截计数用）

        M3: collection 参数指定统计的 collection（默认公开；总开关关闭时忽略）。
        失败时静默降级返回 0，不抛异常（不得影响检索主流程）。
        """
        name = self._resolve_collection(collection)
        collection_handle = self.get_collection(name)
        if collection_handle is None:
            return 0
        try:
            if not self._is_loaded(name):
                collection_handle.load()
                self._set_loaded(name, True)
            res = collection_handle.query(expr=expr or "", output_fields=["count(*)"])
            if not res:
                return 0
            return int(res[0].get("count(*)", 0))
        except Exception as e:
            logger.debug(f"Milvus count 失败（静默降级为 0）: {e}")
            return 0


# 模块级单例
milvus_client = MilvusClientManager()


def upsert_chunks_to_milvus(chunks: list[dict], collection: str | None = None) -> int:
    """批量写入 chunks 到 Milvus

    A1: chunks 现含 classification/tenant_id 元数据字段，写入 collection 用于权限过滤。
    P0-01: chunks 含 kb_id 字段，写入 collection 用于密级 + KB 成员源头过滤。
    M3: collection 参数指定写入的 collection（默认公开；总开关关闭时忽略），
    secret 条目在物理隔离开启时由调用方传入 secret collection 名。
    chunks: [{chunk_id: str, embedding: List[float], classification: str, tenant_id: str, kb_id: str}]
    向后兼容：classification/tenant_id/kb_id 缺失时用默认值。
    返回写入数量
    """
    if not chunks:
        return 0
    name = milvus_client._resolve_collection(collection)
    collection_handle = milvus_client.get_collection(name)
    if collection_handle is None:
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
        collection_handle.insert(rows)
        collection_handle.flush()
        logger.info(f"Milvus 写入 {len(rows)} 条向量")
        return len(rows)
    except Exception as e:
        logger.warning(f"Milvus 写入失败: {e}")
        return 0


def delete_chunks_from_milvus(chunk_ids: list[str], collection: str | None = None) -> int:
    """按 chunk_id 删除 Milvus 中的向量

    用于 QA 对/文档删除时清理索引，避免被检索器召回。
    M3: collection 参数指定删除的 collection（默认公开；总开关关闭时忽略）。
    """
    if not chunk_ids:
        return 0
    name = milvus_client._resolve_collection(collection)
    collection_handle = milvus_client.get_collection(name)
    if collection_handle is None:
        logger.warning("Milvus collection 不可用，跳过删除")
        return 0
    try:
        # Milvus 表达式：chunk_id in ["id1", "id2", ...]
        # 注意：pymilvus 的 collection.delete() 直接接受字符串表达式，无需 Expr 类
        ids_str = [str(c) for c in chunk_ids]
        expr = f'chunk_id in {ids_str}'
        collection_handle.delete(expr)
        collection_handle.flush()
        logger.info(f"Milvus 删除 {len(ids_str)} 条向量")
        return len(ids_str)
    except Exception as e:
        logger.warning(f"Milvus 删除失败: {e}")
        return 0
