"""
Elasticsearch 客户端

存储文档切片内容，支持中文关键词检索（BM25，ik_max_word 分词器）。
检索返回 chunk_id + score + content（ES 已存 content，无需回查 DB）。

注意：ik_max_word / ik_smart 分词器需要 ES 安装 analysis-ik 插件。
若插件缺失，ensure_index 会失败并降级（search 返回 []），不影响服务启动。
"""
from typing import List, Dict, Any, Optional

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
            else:
                logger.warning("Elasticsearch ping 失败，关键词检索将降级")
                self._client = None
        except Exception as e:
            self._client = None
            logger.warning(f"Elasticsearch 连接失败: {e}，关键词检索将降级")

    def ensure_index(self):
        """幂等创建 knowledge_chunks index（已存在则跳过）"""
        if self._client is None:
            return
        try:
            if self._client.indices.exists(index=INDEX_NAME):
                logger.info(f"ES index 已存在: {INDEX_NAME}")
                return

            mappings = {
                "properties": {
                    "chunk_id": {"type": "keyword"},
                    "content": {
                        "type": "text",
                        "analyzer": "ik_max_word",
                        "search_analyzer": "ik_smart",
                    },
                    "item_id": {"type": "keyword"},
                    "knowledge_base_id": {"type": "keyword"},
                }
            }
            try:
                self._client.indices.create(index=INDEX_NAME, mappings=mappings)
                logger.info(f"ES index 创建成功: {INDEX_NAME} (ik 分词器)")
            except Exception as e_ik:
                # IK 分词器插件缺失时降级用标准分词器（中文按字切分，仍可用）
                logger.warning(f"IK 分词器不可用，降级标准分词器: {e_ik}")
                mappings_fallback = {
                    "properties": {
                        "chunk_id": {"type": "keyword"},
                        "content": {"type": "text", "analyzer": "standard"},
                        "item_id": {"type": "keyword"},
                        "knowledge_base_id": {"type": "keyword"},
                    }
                }
                self._client.indices.create(index=INDEX_NAME, mappings=mappings_fallback)
                logger.info(f"ES index 创建成功: {INDEX_NAME} (standard 分词器降级)")
        except Exception as e:
            logger.warning(f"ES index 创建失败: {e}")

    def get_client(self):
        """获取 ES 客户端句柄"""
        return self._client

    def search(
        self, query: str, top_k: int = 10
    ) -> List[Dict[str, Any]]:
        """关键词检索（match on content），返回 [{chunk_id, content, score, ...}]"""
        if self._client is None:
            return []
        try:
            resp = self._client.search(
                index=INDEX_NAME,
                query={"match": {"content": query}},
                size=top_k,
            )
            hits: List[Dict[str, Any]] = []
            for hit in resp["hits"]["hits"]:
                source = hit.get("_source", {})
                hits.append({
                    "chunk_id": source.get("chunk_id"),
                    "content": source.get("content", ""),
                    "score": float(hit.get("_score", 0.0)),
                    "item_id": source.get("item_id"),
                    "knowledge_base_id": source.get("knowledge_base_id"),
                    "source": "keyword",
                })
            return hits
        except Exception as e:
            logger.warning(f"ES 检索失败: {e}")
            return []


# 模块级单例
es_client = ESClientManager()


def index_chunks_to_es(chunks: List[Dict]) -> int:
    """批量索引 chunks 到 ES

    chunks: [{chunk_id, content, item_id, knowledge_base_id}]
    返回索引数量
    """
    if not chunks:
        return 0
    if es_client.get_client() is None:
        logger.warning("ES 客户端不可用，跳过索引")
        return 0
    try:
        from elasticsearch.helpers import bulk

        actions = []
        for c in chunks:
            chunk_id = str(c["chunk_id"])
            actions.append({
                "_index": INDEX_NAME,
                "_id": chunk_id,
                "_source": {
                    "chunk_id": chunk_id,
                    "content": c.get("content", ""),
                    "item_id": str(c.get("item_id", "")),
                    "knowledge_base_id": str(c.get("knowledge_base_id", "")),
                },
            })
        success, _ = bulk(es_client.get_client(), actions)
        logger.info(f"ES 索引 {success} 条文档")
        return success
    except Exception as e:
        logger.warning(f"ES 索引失败: {e}")
        return 0


def delete_chunks_from_es(chunk_ids: List[str]) -> int:
    """按 chunk_id 批量删除 ES 中的文档

    用于 QA 对/文档删除时清理索引。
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
        resp = client.delete_by_query(index=INDEX_NAME, body=body, refresh=True)
        deleted = resp.get("deleted", 0)
        logger.info(f"ES 删除 {deleted} 条文档")
        return deleted
    except Exception as e:
        logger.warning(f"ES 删除失败: {e}")
        return 0
