"""Task7：软删除数据物理清除任务（30 天后悔期已过，定时物理清除）

每日由 celery-beat 触发（task=cleanup_soft_deleted）：

对 deleted_at < now - SOFT_DELETE_RETENTION_DAYS(30) 的 KnowledgeItem / QAPair 物理删除：

1. KnowledgeItem：删除其全部切片向量（含文档切片与 QA 切片，Milvus/ES 按密级路由），
   解除相关 ApprovalRequest.knowledge_id 外键（该条目行即将消失，避免外键冲突），
   删除条目本身（ORM 级联删除 chunks / qa_pairs / versions），写审计 action=soft_delete_purge。

2. QAPair：删除其对应 QA 向量切片（chunk_meta.source_type='qa' 且 qa_id 匹配），
   删除 QA 行，写审计。

参考 expiry_task.py 的向量删除（_secret_index_route + delete_chunks_from_*) 与审计写法。
"""
from datetime import datetime, timedelta

from app.core.logging import logger
from app.models.analytics import AuditLog
from app.models.approval import ApprovalRequest
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeItem,
    QAPair,
)
from app.rag.es_client import delete_chunks_from_es
from app.rag.milvus_client import delete_chunks_from_milvus
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


# 与审批恢复接口共用同一后悔期阈值
SOFT_DELETE_RETENTION_DAYS = 30


def _secret_index_route(classification: str):
    """M3: 按条目密级计算删除目标索引（与 embedding_task / expiry_task 一致）"""
    from app.core.config import settings

    if settings.SECRET_PHYSICAL_ISOLATION and classification == "secret":
        return settings.MILVUS_COLLECTION_SECRET, settings.ES_INDEX_SECRET
    return None, None


def _purge_item(db, item: KnowledgeItem, now: datetime) -> bool:
    """物理删除一个已过后悔期的知识条目（含向量切片/QA切片/关联 QA）"""
    kb = db.get(KnowledgeBase, item.kb_id)
    try:
        # 收集该条目全部切片（文档切片 + QA 切片），删除向量
        all_chunk_rows = db.query(DocumentChunk).filter(
            DocumentChunk.knowledge_id == item.id
        ).all()
        chunk_ids = [str(c.id) for c in all_chunk_rows]
        secret_collection, secret_index = _secret_index_route(
            item.classification or "internal"
        )
        if chunk_ids:
            delete_chunks_from_milvus(chunk_ids, collection=secret_collection)
            delete_chunks_from_es(chunk_ids, index=secret_index)
        # 解除全部审批请求对该条目的外键引用（条目即将被物理删除）
        db.execute(
            ApprovalRequest.__table__.update()
            .where(ApprovalRequest.knowledge_id == item.id)
            .values(knowledge_id=None)
        )
        if kb is not None:
            now_s = now.isoformat()
            db.add(AuditLog(
                user_id=None,
                tenant_id=kb.tenant_id,
                action="soft_delete_purge",
                resource_type="knowledge_item",
                resource_id=item.id,
                detail={
                    "reason": "soft_delete_retention_expired",
                    "deleted_at": item.deleted_at.isoformat() if item.deleted_at else None,
                    "purged_at": now_s,
                    "chunk_count": len(chunk_ids),
                },
            ))
        db.delete(item)
        logger.info(f"[Task7] 物理清除过期软删条目: item={item.id}, chunks={len(chunk_ids)}")
        return True
    except Exception as e:  # noqa: BLE001
        logger.error(f"[Task7] 清除条目失败 item={item.id}: {e}")
        return False


def _purge_qa(db, qa: QAPair, now: datetime) -> bool:
    """物理删除一个已过后悔期的 QA 对（含其 QA 向量切片）"""
    item = db.query(KnowledgeItem).filter(KnowledgeItem.id == qa.knowledge_id).first()
    kb = db.get(KnowledgeBase, item.kb_id) if item else None
    try:
        classification = (item.classification if item else None) or "internal"
        # 删除该 QA 对对应切片（向量 + 行）
        chunk_rows = db.query(DocumentChunk).filter(
            DocumentChunk.knowledge_id == qa.knowledge_id,
            DocumentChunk.chunk_meta.op("->>")("source_type") == "qa",
        ).all()
        qa_id_str = str(qa.id)
        targets = [c for c in chunk_rows if (c.chunk_meta or {}).get("qa_id") == qa_id_str]
        chunk_ids = [str(c.id) for c in targets]
        if chunk_ids:
            secret_collection, secret_index = _secret_index_route(classification)
            delete_chunks_from_milvus(chunk_ids, collection=secret_collection)
            delete_chunks_from_es(chunk_ids, index=secret_index)
            for c in targets:
                db.delete(c)
        if kb is not None:
            db.add(AuditLog(
                user_id=None,
                tenant_id=kb.tenant_id,
                action="soft_delete_purge",
                resource_type="qa_pair",
                resource_id=qa.id,
                detail={
                    "reason": "soft_delete_retention_expired",
                    "deleted_at": qa.deleted_at.isoformat() if qa.deleted_at else None,
                    "purged_at": now.isoformat(),
                    "knowledge_id": str(qa.knowledge_id),
                    "chunk_count": len(chunk_ids),
                },
            ))
        db.delete(qa)
        logger.info(f"[Task7] 物理清除过期软删问答对: qa={qa.id}, chunks={len(chunk_ids)}")
        return True
    except Exception as e:  # noqa: BLE001
        logger.error(f"[Task7] 清除问答对失败 qa={qa.id}: {e}")
        return False


@celery_app.task(name="cleanup_soft_deleted")
def cleanup_soft_deleted():
    """物理清除已超过后悔期（30 天）的软删数据（每日触发）"""
    logger.info("[Task7] 开始软删数据物理清除")
    now = datetime.utcnow()
    cutoff = now - timedelta(days=SOFT_DELETE_RETENTION_DAYS)
    item_count = 0
    qa_count = 0

    with sync_session_scope() as db:
        expired_items = db.query(KnowledgeItem).filter(
            KnowledgeItem.deleted_at.isnot(None),
            KnowledgeItem.deleted_at < cutoff,
        ).all()
        for item in expired_items:
            if _purge_item(db, item, now):
                item_count += 1

        expired_qas = db.query(QAPair).filter(
            QAPair.deleted_at.isnot(None),
            QAPair.deleted_at < cutoff,
        ).all()
        # 若条目本身已被上面清除（级联删除 QA），此处按 id 会查不到，直接跳过
        for qa in expired_qas:
            if qa.knowledge_id and not db.query(
                KnowledgeItem.id
            ).filter(KnowledgeItem.id == qa.knowledge_id).first():
                continue  # 所属条目已清除（级联），QA 已被连带删除
            if _purge_qa(db, qa, now):
                qa_count += 1

    logger.info(
        f"[Task7] 软删数据物理清除完成: 条目 {item_count} 条, 问答对 {qa_count} 条"
    )
    return {"purged_items": item_count, "purged_qa_pairs": qa_count}