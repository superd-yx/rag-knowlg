"""知识条目生命周期检查任务（P0-02）

每小时由 celery-beat 触发（task=expire_knowledge_items）：

1. 过期清理：扫描 expire_at < now 且状态在 indexed/approved 的 KnowledgeItem，
   - 复用 delete_chunks_from_milvus / delete_chunks_from_es 删除其全部 chunk 向量
   - 写审计日志（action=expire，含 before/after 快照）
   - 在 extra_meta 标记 lifecycle_expired + 清空 vector_hash（便于恢复后重新向量化），
     避免每小时重复清理/重复审计

2. 生效补索引：扫描状态在 indexed/approved、vector_hash 为空且带有生命周期
   跳过/过期标记的条目（此前因未生效被跳过、或过期后恢复），当 now 已进入
   生效期时重新触发 embed_chunks_task，使"手动设效期后索引生效"最迟每小时完成。

恢复路径：用户通过 PUT/上传把 effective_at/expire_at 改回有效期内后，
本任务在下一次触发时重新向量化并清除标记。
"""
from datetime import datetime

from app.core.logging import logger
from app.models.analytics import AuditLog
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
from app.rag.es_client import delete_chunks_from_es
from app.rag.milvus_client import delete_chunks_from_milvus
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


def _item_snapshot(item: KnowledgeItem) -> dict:
    """审计快照：条目关键字段（不含 content，避免膨胀）"""
    return {
        "title": item.title,
        "status": item.status,
        "version": item.version,
        "classification": item.classification,
        "effective_at": item.effective_at.isoformat() if item.effective_at else None,
        "expire_at": item.expire_at.isoformat() if item.expire_at else None,
    }


@celery_app.task(name="expire_knowledge_items")
def expire_knowledge_items():
    """知识生命周期检查：过期清理 + 生效补索引"""
    logger.info("[P0-02] 开始知识条目生命周期检查")
    now = datetime.utcnow()
    expired_count = 0
    reembed_count = 0

    with sync_session_scope() as db:
        # ===== 1) 过期清理 =====
        expired_items = db.query(KnowledgeItem).filter(
            KnowledgeItem.expire_at.isnot(None),
            KnowledgeItem.expire_at < now,
            KnowledgeItem.status.in_(["indexed", "approved"]),
        ).all()
        for item in expired_items:
            try:
                meta = dict(item.extra_meta or {})
                if meta.get("lifecycle_expired"):
                    continue  # 已处理过，避免重复清理与重复审计
                kb = db.get(KnowledgeBase, item.kb_id)
                chunk_ids = [
                    str(row[0])
                    for row in db.query(DocumentChunk.id).filter(
                        DocumentChunk.knowledge_id == item.id
                    ).all()
                ]
                if chunk_ids:
                    delete_chunks_from_milvus(chunk_ids)
                    delete_chunks_from_es(chunk_ids)
                # 审计：action=expire，含 before/after 快照
                db.add(AuditLog(
                    user_id=None,
                    tenant_id=kb.tenant_id if kb else None,
                    action="expire",
                    resource_type="knowledge_item",
                    resource_id=item.id,
                    detail={
                        "reason": "expire_at_passed",
                        "expired_at": now.isoformat(),
                        "chunk_count": len(chunk_ids),
                    },
                    before_value=_item_snapshot(item),
                    after_value={**_item_snapshot(item), "expired": True, "expired_at": now.isoformat()},
                ))
                # 标记已过期 + 清空 vector_hash（恢复有效期后重新向量化）
                meta["lifecycle_expired"] = True
                meta["lifecycle_expired_at"] = now.isoformat()
                meta["lifecycle_skip_reason"] = "expired"
                item.extra_meta = meta
                item.vector_hash = None
                expired_count += 1
                logger.info(f"[P0-02] 已过期条目清理: item={item.id}, chunks={len(chunk_ids)}")
            except Exception as e:
                logger.error(f"[P0-02] 过期清理失败 item={item.id}: {e}")

        # ===== 2) 生效补索引 =====
        # 候选：已索引/已审批但 vector_hash 为空（未成功向量化）的条目，
        # 且带有生命周期跳过/过期标记（避免误伤历史无哈希数据，也避免重复触发）
        candidates = db.query(KnowledgeItem).filter(
            KnowledgeItem.status.in_(["indexed", "approved"]),
            KnowledgeItem.vector_hash.is_(None),
        ).all()
        for item in candidates:
            try:
                if item.expire_at is not None and item.expire_at <= now:
                    continue  # 已过期（含边界），不补索引
                if item.effective_at is not None and item.effective_at > now:
                    continue  # 尚未生效
                if not item.content_hash:
                    continue  # 尚无内容哈希（未解析），等待解析链路
                meta = dict(item.extra_meta or {})
                if not (
                    meta.get("lifecycle_expired")
                    or meta.get("lifecycle_skip_reason") == "not_effective"
                ):
                    continue
                from app.workers.embedding_task import embed_chunks_task
                embed_chunks_task.delay(str(item.id), force=True)
                meta.pop("lifecycle_skip_reason", None)
                meta.pop("lifecycle_expired", None)
                meta.pop("lifecycle_expired_at", None)
                item.extra_meta = meta
                reembed_count += 1
                logger.info(f"[P0-02] 生效补索引已派发: item={item.id}")
            except Exception as e:
                logger.error(f"[P0-02] 生效补索引失败 item={item.id}: {e}")

    logger.info(
        f"[P0-02] 生命周期检查完成: 过期清理 {expired_count} 条, 生效补索引 {reembed_count} 条"
    )
    return {"expired_count": expired_count, "reembedded_count": reembed_count}
