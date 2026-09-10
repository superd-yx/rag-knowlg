"""
Elasticsearch 客户端

存储文档切片内容，支持中文关键词检索（BM25，ik_max_word 分词器）。
检索返回 chunk_id + score + content（ES 已存 content，无需回查 DB）。

注意：ik_max_word / ik_smart 分词器需要 ES 安装 analysis-ik 插件。
若插件缺失，ensure_index 会失败并降级（search 返回 []），不影响服务启动。
"""
from typing import Any

from app.core.config import settings
from app.core.logging import logger

INDEX_NAME = "knowledge_chunks"


class ESClientManager:
    """Elasticsearch 客户端管理（单例：模块级 es_client）"""

    def __init__(self):
        self._client = None
        self._connect()

    def _connect(self):
        """连接 ES 并确保 index 存在"""
        try:
            from elasticsearch import Elasticsearch

            basic_auth = None
            if settings.ES_USER and settings.ELASTIC_PASSWORD:
                basic_auth = (settings.ES_USER, settings.ELASTIC_PASSWORD)

            self._client = Elasticsearch(
                settings.ELASTICSEARCH_URL,
                basic_auth=basic_auth,
                request_timeout=10,
            )
            if self._client.ping():
                logger.info(f"Elasticsearch 已连接: {settings.ELASTICSEARCH_URL}")
                self.ensure_index()
                # M3: 物理隔离开启时预建 secret index（mapping 与公开一致）
                if settings.SECRET_PHYSICAL_ISOLATION:
                    self.ensure_index(settings.ES_INDEX_SECRET)
            else:
                logger.warning("Elasticsearch ping 失败，关键词检索将降级")
                self._client = None
        except Exception as e:
            self._client = None
            logger.warning(f"Elasticsearch 连接失败: {e}，关键词检索将降级")

    def _resolve_index(self, index: str | None) -> str:
        """M3: 解析目标 index；总开关关闭时一律走公开 index"""
        if not settings.SECRET_PHYSICAL_ISOLATION:
            return INDEX_NAME
        return index or INDEX_NAME

    def _build_index_mappings(self, standard: bool = False) -> dict:
        """构建 index mappings（公开/secret 复用同一结构；standard=True 时降级标准分词器）"""
        analyzer = "standard" if standard else "ik_max_word"
        search_analyzer = "standard" if standard else "ik_smart"
        return {
            "properties": {
                "chunk_id": {"type": "keyword"},
                "content": {
                    "type": "text",
                    "analyzer": analyzer,
                    "search_analyzer": search_analyzer,
                },
                "item_id": {"type": "keyword"},
                "knowledge_base_id": {"type": "keyword"},
                # A2: 密级权限过滤字段
                "classification": {"type": "keyword"},
                "tenant_id": {"type": "keyword"},
            }
        }

    def ensure_index(self, index_name: str | None = None):
        """幂等创建 index（公开 + M3 secret，已存在则增量补字段）

        M3: index_name 传 secret index 名时创建独立 index（mapping 与公开一致）；
        总开关关闭时忽略（所有操作走公开 index）。
        """
        if self._client is None:
            return
        name = index_name or INDEX_NAME
        # M3: 总开关关闭时，secret index 相关操作一律走公开 index
        if name != INDEX_NAME and not settings.SECRET_PHYSICAL_ISOLATION:
            return
        try:
            if self._client.indices.exists(index=name):
                logger.info(f"ES index 已存在: {name}")
                # A2: 已存在的 index 增量添加 classification/tenant_id 字段（幂等）
                self._ensure_mapping_fields(name)
                return

            mappings = self._build_index_mappings()
            try:
                self._client.indices.create(index=name, mappings=mappings)
                logger.info(f"ES index 创建成功: {name} (ik 分词器)")
            except Exception as e_ik:
                # IK 分词器插件缺失时降级用标准分词器（中文按字切分，仍可用）
                logger.warning(f"IK 分词器不可用，降级标准分词器: {e_ik}")
                mappings_fallback = self._build_index_mappings(standard=True)
                self._client.indices.create(index=name, mappings=mappings_fallback)
                logger.info(f"ES index 创建成功: {name} (standard 分词器降级)")
        except Exception as e:
            logger.warning(f"ES index 创建失败: {e}")

    def _ensure_mapping_fields(self, index_name: str | None = None):
        """A2: 对已存在的 index 增量添加 classification/tenant_id 字段（幂等）"""
        if self._client is None:
            return
        name = index_name or INDEX_NAME
        try:
            new_fields = {
                "properties": {
                    "classification": {"type": "keyword"},
                    "tenant_id": {"type": "keyword"},
                }
            }
            self._client.indices.put_mapping(index=name, body=new_fields)
            logger.info(f"ES index {name} 增量字段已添加: classification, tenant_id")
        except Exception as e:
            # 字段已存在时 ES 会报错，忽略即可
            logger.debug(f"ES 增量字段添加跳过（可能已存在）: {e}")

    def get_client(self):
        """获取 ES 客户端句柄"""
        return self._client

    def _build_filter_clauses(self, filters: dict | None) -> list[dict[str, Any]]:
        """将 filters 字典转换为 ES bool.filter clauses

        支持的键（P0-01 扩展）：
        - classification: str|list -> term/terms
        - tenant_id: str -> term
        - knowledge_base_id: str|list -> term/terms（KB 成员过滤，复用现有字段）
        - knowledge_base_id_not: list -> bool.must_not terms（源头拦截计数用）
        - kb_access: {"classification": [...], "kb_ids": [...]} -> OR 分支：
            classification in [public, internal]
            OR (classification in restricted AND knowledge_base_id in kb_ids)
        """
        filter_clauses: list[dict[str, Any]] = []
        if not filters:
            return filter_clauses
        if "classification" in filters:
            classification = filters["classification"]
            if isinstance(classification, list):
                filter_clauses.append({"terms": {"classification": classification}})
            else:
                filter_clauses.append({"term": {"classification": classification}})
        if "tenant_id" in filters and filters["tenant_id"] is not None:
            filter_clauses.append({"term": {"tenant_id": str(filters["tenant_id"])}})
        if "knowledge_base_id" in filters:
            kb_ids = filters["knowledge_base_id"]
            if isinstance(kb_ids, list):
                filter_clauses.append({"terms": {"knowledge_base_id": kb_ids}})
            else:
                filter_clauses.append({"term": {"knowledge_base_id": kb_ids}})
        if "knowledge_base_id_not" in filters and filters["knowledge_base_id_not"]:
            filter_clauses.append({
                "bool": {
                    "must_not": [{"terms": {"knowledge_base_id": filters["knowledge_base_id_not"]}}]
                }
            })
        if "kb_access" in filters:
            access = filters["kb_access"]
            # 兼容：单条目 dict 或阶段 A 的列表 [{classification, kb_ids}, ...]
            access_list = access if isinstance(access, list) else [access]
            should: list[dict[str, Any]] = [
                {"terms": {"classification": ["public", "internal"]}}
            ]
            for entry in access_list:
                restricted_class = entry.get("classification", ["confidential", "secret"])
                # terms 查询值必须是数组（字符串会触发 [terms] query does not support ... 400）
                if isinstance(restricted_class, str):
                    restricted_class = [restricted_class]
                kb_ids = entry.get("kb_ids") or []
                if not kb_ids:
                    continue
                should.append({
                    "bool": {
                        "must": [
                            {"terms": {"classification": restricted_class}},
                            {"terms": {"knowledge_base_id": kb_ids}},
                        ]
                    }
                })
            filter_clauses.append({"bool": {"should": should, "minimum_should_match": 1}})
        return filter_clauses

    def search(
        self, query: str, top_k: int = 10, filters: dict | None = None,
        index: str | None = None,
    ) -> list[dict[str, Any]]:
        """关键词检索（match on content），返回 [{chunk_id, content, score, ...}]

        A2: 支持 filters 参数进行密级权限过滤。
        P0-01: filters 支持 kb_access（密级 + KB 成员源头预过滤，基于 knowledge_base_id）。
        M3: index 参数指定检索的 index（默认公开；总开关关闭时忽略）。
        filters 格式：{"classification": ["public", "internal"], "tenant_id": "xxx",
                      "kb_access": {"classification": [...], "kb_ids": [...]}}
        转换为 ES bool.must + bool.filter 的 term/terms/bool.should 过滤。
        """
        if self._client is None:
            # 未连接属于降级失败，抛出让上层把 keyword_search 标记 failed
            # （业务降级由 retriever 的 _keyword_with_trace 的 return [] 完成）
            raise ConnectionError("Elasticsearch 未连接（关键词检索降级）")
        try:
            # A2/P0-01: 构建带过滤条件的查询
            must_clause = [{"match": {"content": query}}]
            filter_clauses = self._build_filter_clauses(filters)

            es_query = {
                "bool": {
                    "must": must_clause,
                    **({"filter": filter_clauses} if filter_clauses else {}),
                }
            }

            name = self._resolve_index(index)
            resp = self._client.search(
                index=name,
                query=es_query,
                size=top_k,
            )
            hits: list[dict[str, Any]] = []
            for hit in resp["hits"]["hits"]:
                source = hit.get("_source", {})
                hits.append({
                    "chunk_id": source.get("chunk_id"),
                    "content": source.get("content", ""),
                    "score": float(hit.get("_score", 0.0)),
                    "item_id": source.get("item_id"),
                    "knowledge_base_id": source.get("knowledge_base_id"),
                    "classification": source.get("classification"),
                    "tenant_id": source.get("tenant_id"),
                    "source": "keyword",
                })
            return hits
        except Exception as e:
            logger.warning(f"ES 检索失败: {e}")
            raise

    def count(self, filters: dict | None = None, index: str | None = None) -> int:
        """按 filters 统计命中数量（P0-01: 权限源头拦截计数用）

        M3: index 参数指定统计的 index（默认公开；总开关关闭时忽略）。
        失败时静默降级返回 0，不抛异常（不得影响检索主流程）。
        """
        if self._client is None:
            return 0
        try:
            filter_clauses = self._build_filter_clauses(filters)
            query: dict[str, Any] = {"match_all": {}}
            if filter_clauses:
                query = {"bool": {"filter": filter_clauses}}
            name = self._resolve_index(index)
            resp = self._client.count(index=name, query=query)
            return int(resp.get("count", 0))
        except Exception as e:
            logger.debug(f"ES count 失败（静默降级为 0）: {e}")
            return 0


# 模块级单例
es_client = ESClientManager()


def index_chunks_to_es(chunks: list[dict], index: str | None = None) -> int:
    """批量索引 chunks 到 ES

    chunks: [{chunk_id, content, item_id, knowledge_base_id, classification?, tenant_id?}]
    A2: classification/tenant_id 可选，存在时写入 ES 用于密级权限过滤。
    M3: index 参数指定写入的 index（默认公开；总开关关闭时忽略），
    secret 条目在物理隔离开启时由调用方传入 secret index 名。
    返回索引数量
    """
    if not chunks:
        return 0
    if es_client.get_client() is None:
        logger.warning("ES 客户端不可用，跳过索引")
        return 0
    try:
        from elasticsearch.helpers import bulk

        name = es_client._resolve_index(index)
        actions = []
        for c in chunks:
            chunk_id = str(c["chunk_id"])
            source = {
                "chunk_id": chunk_id,
                "content": c.get("content", ""),
                "item_id": str(c.get("item_id", "")),
                "knowledge_base_id": str(c.get("knowledge_base_id", "")),
            }
            # A2: 写入密级权限过滤元数据（存在时才写，向后兼容旧数据）
            if "classification" in c and c["classification"]:
                source["classification"] = c["classification"]
            if "tenant_id" in c and c["tenant_id"] is not None:
                source["tenant_id"] = str(c["tenant_id"])
            actions.append({
                "_index": name,
                "_id": chunk_id,
                "_source": source,
            })
        success, _ = bulk(es_client.get_client(), actions)
        logger.info(f"ES 索引 {success} 条文档")
        return success
    except Exception as e:
        logger.warning(f"ES 索引失败: {e}")
        return 0


def delete_chunks_from_es(chunk_ids: list[str], index: str | None = None) -> int:
    """按 chunk_id 批量删除 ES 中的文档

    用于 QA 对/文档删除时清理索引。
    M3: index 参数指定删除的 index（默认公开；总开关关闭时忽略）。
    """
    if not chunk_ids:
        return 0
    client = es_client.get_client()
    if client is None:
        logger.warning("ES 客户端不可用，跳过删除")
        return 0
    try:
        ids_str = [str(c) for c in chunk_ids]
        body = {"query": {"terms": {"chunk_id": ids_str}}}
        name = es_client._resolve_index(index)
        resp = client.delete_by_query(index=name, body=body, refresh=True)
        deleted = resp.get("deleted", 0)
        logger.info(f"ES 删除 {deleted} 条文档")
        return deleted
    except Exception as e:
        logger.warning(f"ES 删除失败: {e}")
        return 0
