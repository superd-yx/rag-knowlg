"""向量化异步任务"""
import asyncio
import uuid

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger
from app.models.knowledge import KnowledgeItem, DocumentChunk
from app.rag.embedding import embedding_manager
from app.rag.milvus_client import (
    milvus_client, upsert_chunks_to_milvus, COLLECTION_NAME as MILVUS_COLLECTION,
)
from app.rag.es_client import (
    es_client, index_chunks_to_es, INDEX_NAME as ES_INDEX,
)


def _to_uuid(value) -> uuid.UUID:
    if isinstance(value, uuid.UUID):
        return value
    return uuid.UUID(str(value))


@celery_app.task(name="embed_chunks")
def embed_chunks_task(knowledge_id: str, chunk_ids: list = None):
    """异步向量化文档切片：embed -> 写入 Milvus + ES -> 更新状态为 indexed

    chunk_ids 为空时，向量化该 KnowledgeItem 的全部切片。
    """
    logger.info(f"开始向量化: {knowledge_id}, 指定切片数: {len(chunk_ids) if chunk_ids else 0}")
    item_id = _to_uuid(knowledge_id)
    try:
        # 1. 拉取切片 + KnowledgeItem（取 kb_id 用于 ES 索引）
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is None:
                raise ValueError(f"KnowledgeItem 不存在: {knowledge_id}")

            query = db.query(DocumentChunk).filter(DocumentChunk.knowledge_id == item_id)
            if chunk_ids:
                try:
                    parsed_ids = [_to_uuid(c) for c in chunk_ids]
                except Exception:
                    parsed_ids = []
                if parsed_ids:
                    query = query.filter(DocumentChunk.id.in_(parsed_ids))
            chunks = query.order_by(DocumentChunk.chunk_index.asc()).all()

            kb_id = item.kb_id
            chunk_payload = [(c.id, c.content) for c in chunks]

        if not chunk_payload:
            logger.warning(f"无切片可向量化: {knowledge_id}")
            return {"status": "success", "chunk_count": 0}

        texts = [c[1] for c in chunk_payload]

        # 2. 调用 EmbeddingManager 向量化（async，先 load_model 再 embed_texts）
        async def _embed():
            await embedding_manager.load_model()
            return await embedding_manager.embed_texts(texts)

        embeddings = asyncio.run(_embed())

        # 3. 写入 Milvus
        milvus_rows = [
            {"chunk_id": str(chunk_payload[i][0]), "embedding": embeddings[i]}
            for i in range(len(chunk_payload))
        ]
        milvus_n = upsert_chunks_to_milvus(milvus_rows)

        # 4. 写入 ES
        es_rows = [
            {
                "chunk_id": str(chunk_payload[i][0]),
                "content": chunk_payload[i][1],
                "item_id": str(item_id),
                "knowledge_base_id": str(kb_id),
            }
            for i in range(len(chunk_payload))
        ]
        es_n = index_chunks_to_es(es_rows)

        # 5. 更新 KnowledgeItem 状态
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is not None:
                item.status = "indexed"

        logger.info(
            f"向量化完成: {knowledge_id}, 切片数: {len(chunk_payload)}, "
            f"Milvus: {milvus_n}, ES: {es_n}"
        )
        return {
            "status": "success",
            "chunk_count": len(chunk_payload),
            "milvus_count": milvus_n,
            "es_count": es_n,
        }
    except Exception as e:
        logger.error(f"向量化失败: {knowledge_id}, 错误: {e}")
        _mark_item_failed(item_id)
        return {"status": "error", "error": str(e)}


@celery_app.task(name="rebuild_index")
def rebuild_index_task(kb_id: str = None):
    """重建索引：删除并重建 Milvus collection + ES index，再对 parsed 文档重新向量化

    kb_id 为空时全量重建。
    """
    logger.info(f"开始重建索引: kb_id={kb_id or 'ALL'}")
    try:
        # 1. 删除 Milvus collection
        try:
            from pymilvus import utility
            if utility.has_collection(MILVUS_COLLECTION):
                utility.drop_collection(MILVUS_COLLECTION)
                logger.info(f"Milvus collection 已删除: {MILVUS_COLLECTION}")
            # 重置缓存的 collection 句柄并重建
            milvus_client._collection = None
            milvus_client.ensure_collection()
        except Exception as e:
            logger.warning(f"Milvus 重建失败: {e}")

        # 2. 删除 ES index 并重建
        try:
            client = es_client.get_client()
            if client is not None:
                if client.indices.exists(index=ES_INDEX):
                    client.indices.delete(index=ES_INDEX, ignore=[400, 404])
                    logger.info(f"ES index 已删除: {ES_INDEX}")
            es_client.ensure_index()
        except Exception as e:
            logger.warning(f"ES 重建失败: {e}")

        # 3. 查询所有 status='parsed' 的 KnowledgeItem，逐个重新向量化
        with sync_session_scope() as db:
            query = db.query(KnowledgeItem).filter(KnowledgeItem.status == "parsed")
            if kb_id:
                try:
                    query = query.filter(KnowledgeItem.kb_id == _to_uuid(kb_id))
                except Exception:
                    pass
            items = query.all()
            item_ids = [str(i.id) for i in items]

        triggered = 0
        for item_id in item_ids:
            try:
                embed_chunks_task.delay(item_id)
                triggered += 1
            except Exception as e:
                logger.warning(f"触发向量化失败: {item_id}, {e}")

        logger.info(f"索引重建完成: 触发 {triggered}/{len(item_ids)} 个文档重新向量化")
        return {
            "status": "success",
            "kb_id": kb_id,
            "triggered": triggered,
            "total_parsed": len(item_ids),
        }
    except Exception as e:
        logger.error(f"重建索引失败: kb_id={kb_id}, 错误: {e}")
        return {"status": "error", "error": str(e)}


def _mark_item_failed(item_id: uuid.UUID):
    """异常时将 KnowledgeItem.status 置为 failed（独立 session）"""
    try:
        with sync_session_scope() as db:
            item = db.get(KnowledgeItem, item_id)
            if item is not None:
                item.status = "failed"
    except Exception as inner:
        logger.error(f"更新失败状态失败: {item_id}, {inner}")
