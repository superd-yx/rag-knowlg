"""
Neo4j 索引初始化（幂等）

启动时调用 graph_client.create_indexes() 创建约束与索引。
"""
from app.core.logging import logger
from app.rag.graph_client import graph_client


async def init_graph_indexes():
    """初始化 Neo4j 索引（幂等，启动时调用）"""
    try:
        ok = await graph_client.create_indexes()
        if ok:
            logger.info("[graph_init] Neo4j 索引初始化完成")
        else:
            logger.warning("[graph_init] Neo4j 索引初始化失败或图谱未启用")
    except Exception as e:
        logger.warning(f"[graph_init] Neo4j 索引初始化异常: {e}")
