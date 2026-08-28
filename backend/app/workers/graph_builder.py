"""
知识图谱构建 Celery 任务

设计要点：
1. 审批通过后异步触发（复用现有 _trigger_qa_vectorization 模式）
2. 从 KnowledgeItem.title + tags 抽取实体写入 Neo4j
3. 增量更新：upsert_knowledge_item 幂等（先删旧关系再建新关系）
4. 失败仅 warning，不阻塞主流程
"""
import uuid
from typing import Optional

from app.core.logging import logger
from app.workers.celery_app import celery_app


@celery_app.task(name="build_graph_task")
def build_graph_task(knowledge_id: str, title: str, tags: Optional[list] = None):
    """异步构建知识项的实体关系到 Neo4j

    Args:
        knowledge_id: 知识项 ID（字符串）
        title: 知识项标题
        tags: 标签列表
    """
    import asyncio
    from app.rag.entity_extractor import entity_extractor
    from app.rag.graph_client import graph_client

    async def _run():
        try:
            # 1. 抽取实体
            entities = entity_extractor.extract_from_item(title, tags)
            if not entities:
                logger.info(f"[graph_builder] 知识项 {knowledge_id} 未抽取到实体，跳过")
                return

            # 2. 转换为 dict 格式
            entity_dicts = [{"name": e.name, "type": e.type} for e in entities]

            # 3. 写入 Neo4j
            ok = await graph_client.upsert_knowledge_item(
                kid=knowledge_id,
                title=title,
                entities=entity_dicts,
            )
            if ok:
                logger.info(f"[graph_builder] 知识项 {knowledge_id} 实体写入成功: {len(entity_dicts)} 个实体")
            else:
                logger.warning(f"[graph_builder] 知识项 {knowledge_id} 实体写入失败")
        except Exception as e:
            logger.warning(f"[graph_builder] 知识项 {knowledge_id} 构建图谱异常: {e}")

    # Celery 任务是同步的，用 asyncio.run 执行异步代码
    try:
        asyncio.run(_run())
    except RuntimeError:
        # 已在事件循环中（如 worker 启动时），用 ensure_future
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_run())
        else:
            loop.run_until_complete(_run())


@celery_app.task(name="delete_graph_task")
def delete_graph_task(knowledge_id: str):
    """异步删除知识项的实体关系（知识项删除时触发）"""
    import asyncio
    from app.rag.graph_client import graph_client

    async def _run():
        try:
            ok = await graph_client.delete_knowledge_item(knowledge_id)
            if ok:
                logger.info(f"[graph_builder] 知识项 {knowledge_id} 图谱节点删除成功")
        except Exception as e:
            logger.warning(f"[graph_builder] 知识项 {knowledge_id} 删除图谱异常: {e}")

    try:
        asyncio.run(_run())
    except RuntimeError:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            loop.create_task(_run())
        else:
            loop.run_until_complete(_run())


@celery_app.task(name="rebuild_all_graphs")
def rebuild_all_graphs_task():
    """全量重建知识图谱：遍历 PG 中已入库的知识条目，批量派发 build_graph_task

    场景：Neo4j 数据丢失/清空后一键重建（与 rebuild_all_embeddings 对齐）。
    异步执行：本任务只负责派发，实际建图由各 build_graph_task 完成。
    """
    from app.workers.db import sync_session_scope
    from app.models.knowledge import KnowledgeItem

    logger.info("[graph_builder] 开始全量重建知识图谱")
    try:
        with sync_session_scope() as db:
            items = db.query(KnowledgeItem).filter(
                KnowledgeItem.status.in_(["indexed", "approved", "parsed"])
            ).all()
            item_list = [(str(i.id), i.title, i.tags or []) for i in items]

        triggered = 0
        failed = 0
        for kid, title, tags in item_list:
            try:
                build_graph_task.delay(kid, title, tags)
                triggered += 1
            except Exception as e:
                logger.warning(f"[graph_builder] 触发重建失败: {kid}, {e}")
                failed += 1

        logger.info(
            f"[graph_builder] 全量重建已提交: 触发 {triggered}/{len(item_list)} 个知识条目"
            f"（失败 {failed}）"
        )
        # 记录图谱重建历史（供 /admin/rebuild-graphs/history 查询）
        try:
            from app.services import rebuild_state
            rebuild_state.add_history({
                "kind": "graphs",
                "total": len(item_list),
                "triggered": triggered,
                "failed": failed,
                "status": "completed",
            })
        except Exception as e:
            logger.warning(f"[graph_builder] 记录重建历史失败: {e}")
        return {
            "status": "success",
            "triggered": triggered,
            "failed": failed,
            "total": len(item_list),
        }
    except Exception as e:
        logger.error(f"[graph_builder] 全量重建异常: {e}", exc_info=True)
        return {"status": "error", "error": str(e)}


def trigger_graph_build(knowledge_id, title: str, tags: Optional[list] = None):
    """触发知识图谱构建（同步调用，异步执行）

    在审批通过后调用（与 _trigger_qa_vectorization 同模式）。
    """
    try:
        kid = str(knowledge_id) if isinstance(knowledge_id, uuid.UUID) else knowledge_id
        build_graph_task.delay(kid, title, tags or [])
    except Exception as e:
        logger.warning(f"触发图谱构建失败 kid={knowledge_id}: {e}")
