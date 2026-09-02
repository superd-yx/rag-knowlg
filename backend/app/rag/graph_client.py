"""
Neo4j 知识图谱客户端

设计要点：
1. 异步驱动（neo4j.AsyncGraphDatabase）
2. 懒加载：首次使用时建立连接，避免启动失败阻塞
3. 健康检查 + 降级：连接失败返回空结果，不阻塞 RAG 主链路
4. 实体-知识项关联模型：(Entity)-[:MENTIONS]->(KnowledgeItem)

符合 memory 硬约束：知识图谱检索为 RAG 第三路（向量+关键词+知识图谱）。
"""
from typing import Any

from app.core.config import settings
from app.core.logging import logger


class GraphUnavailableError(RuntimeError):
    """Neo4j 不可用（连接/查询失败）时抛出，供上层链路追踪识别为降级失败而非空结果"""


class GraphClient:
    """Neo4j 客户端（懒加载 + 降级）"""

    def __init__(self):
        self._driver = None
        self._init_attempted = False
        self._available = False

    def _ensure_driver(self):
        """懒加载驱动（仅尝试一次）"""
        if self._init_attempted:
            return self._available
        self._init_attempted = True

        if not settings.RAG_ENABLE_GRAPH:
            logger.info("[graph] 知识图谱检索已禁用 (RAG_ENABLE_GRAPH=false)")
            return False

        try:
            from neo4j import AsyncGraphDatabase
            # connection_timeout 短超时：Neo4j 不可达时连接快速失败，
            # 避免阻塞 60s 拖垮整个 RAG 检索（retrieve 外层 15s gather 超时会连坐 cancel 其他路）
            self._driver = AsyncGraphDatabase.driver(
                settings.NEO4J_URI,
                auth=(settings.NEO4J_USER, settings.NEO4J_PASSWORD),
                connection_timeout=3.0,
            )
            self._available = True
            logger.info(f"[graph] Neo4j 驱动初始化: {settings.NEO4J_URI}")
            return True
        except Exception as e:
            logger.warning(f"[graph] Neo4j 驱动初始化失败，降级禁用知识图谱: {e}")
            self._available = False
            return False

    async def health(self) -> bool:
        """健康检查"""
        if not self._ensure_driver():
            return False
        try:
            await self._driver.verify_connectivity()
            return True
        except Exception as e:
            logger.warning(f"[graph] Neo4j 健康检查失败: {e}")
            return False

    async def search_by_entities(
        self, entities: list[str], top_k: int = 5, tenant_id: str | None = None
    ) -> list[dict[str, Any]]:
        """根据实体列表检索关联的知识项

        Cypher: MATCH (e:Entity)-[:MENTIONS]->(k:KnowledgeItem)
                WHERE e.name IN $entities RETURN k.id, k.title, count(e) as entity_hits

        Returns:
            [{"id": str, "title": str, "score": float, "content": "", "source": "graph"}, ...]
        """
        if not entities:
            return []
        if not self._ensure_driver():
            return []

        try:
            cypher = """
            MATCH (e:Entity)-[:MENTIONS]->(k:KnowledgeItem)
            WHERE e.name IN $entities
            RETURN k.id AS kid, k.title AS ktitle, count(e) AS entity_hits
            ORDER BY entity_hits DESC
            LIMIT $top_k
            """
            params = {"entities": entities, "top_k": top_k}

            records = []
            async with self._driver.session() as session:
                result = await session.run(cypher, params)
                async for record in result:
                    records.append(record)

            # 转换为统一格式（与 vector_search/keyword_search 一致）
            max_hits = max((r["entity_hits"] for r in records), default=1)
            return [
                {
                    "id": str(r["kid"]),
                    "title": r["ktitle"] or "",
                    "content": "",  # 图谱检索不返回 content，由 retriever 回查 PG 补全
                    "score": float(r["entity_hits"]) / max_hits,  # 归一化到 [0,1]
                    "source": "graph",
                    "entity_hits": int(r["entity_hits"]),
                }
                for r in records
            ]
        except Exception as e:
            # 注意：Neo4j 不可达是"降级失败"，必须向上抛 GraphUnavailableError，
            # 否则 retriever/链路追踪看到的只是空列表，无法区分"无结果"与"图谱挂了"
            logger.warning(f"[graph] 实体检索失败: {e}")
            raise GraphUnavailableError(f"Neo4j 不可用: {e}") from e

    async def upsert_knowledge_item(
        self, kid: str, title: str, entities: list[dict[str, str]]
    ) -> bool:
        """写入/更新知识项及其关联实体

        Args:
            kid: 知识项 ID（字符串）
            title: 知识项标题
            entities: [{"name": "实体名", "type": "设备/工艺/故障/参数/标准"}, ...]

        MERGE 幂等：相同 kid 先删除旧关系再重建
        """
        if not self._ensure_driver():
            return False
        try:
            cypher = """
            // 1. MERGE 知识项节点
            MERGE (k:KnowledgeItem {id: $kid})
            ON CREATE SET k.title = $title
            ON MATCH SET k.title = $title
            // 2. 删除旧的实体关联（增量更新）
            WITH k
            OPTIONAL MATCH (k)<-[r:MENTIONS]-(old:Entity)
            DELETE r
            // 3. MERGE 实体节点并建立关联
            WITH k
            UNWIND $entities AS ent
            MERGE (e:Entity {name: ent.name})
            ON CREATE SET e.type = ent.type
            MERGE (e)-[:MENTIONS]->(k)
            """
            params = {"kid": kid, "title": title, "entities": entities}
            async with self._driver.session() as session:
                await session.run(cypher, params)
            return True
        except Exception as e:
            logger.warning(f"[graph] 写入知识项实体失败 kid={kid}: {e}")
            return False

    async def delete_knowledge_item(self, kid: str) -> bool:
        """删除知识项及其所有实体关联"""
        if not self._ensure_driver():
            return False
        try:
            cypher = """
            MATCH (k:KnowledgeItem {id: $kid})
            OPTIONAL MATCH (k)<-[r:MENTIONS]-(e:Entity)
            DELETE r, k
            """
            async with self._driver.session() as session:
                await session.run(cypher, {"kid": kid})
            return True
        except Exception as e:
            logger.warning(f"[graph] 删除知识项失败 kid={kid}: {e}")
            return False

    async def create_indexes(self) -> bool:
        """创建索引（幂等）"""
        if not self._ensure_driver():
            return False
        try:
            async with self._driver.session() as session:
                await session.run("CREATE CONSTRAINT IF NOT EXISTS FOR (k:KnowledgeItem) REQUIRE k.id IS UNIQUE")
                await session.run("CREATE CONSTRAINT IF NOT EXISTS FOR (e:Entity) REQUIRE e.name IS UNIQUE")
                await session.run("CREATE INDEX IF NOT EXISTS FOR (e:Entity) ON (e.type)")
            logger.info("[graph] Neo4j 索引创建完成")
            return True
        except Exception as e:
            logger.warning(f"[graph] 创建索引失败: {e}")
            return False


# 模块级单例
graph_client = GraphClient()
