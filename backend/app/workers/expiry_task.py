"""知识条目生命周期检查任务（P0-02）+ M8 责任岗/编辑授权到期回收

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

===== M8 每日任务（task=m8_owner_review_sweep，celery-beat 每日触发）=====
3. 成员授权到期回收：扫描 knowledge_base_members.expires_at < now 的记录
   → 删除成员关系 + invalidate_user_kb_access + 审计 member_change(expired)
4. 复核到期标记：扫描 next_review_at < now 的密级条目 → extra_meta.needs_review=True
   + 审计 item_review_overdue（通知通道留 TODO）
"""
import asyncio
from datetime import datetime

from app.core.config import settings
from app.core.logging import logger
from app.models.analytics import AuditLog
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroupMember,
    KnowledgeItem,
    QAPair,
)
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


def _secret_index_route(classification: str) -> tuple[str | None, str | None]:
    """M3: 按条目密级计算删除目标索引（与 embedding_task 一致）

    物理隔离开启且 classification == "secret" → (secret collection, secret index)；
    其余 → (None, None) 表示走公开索引（客户端默认）。
    """
    if settings.SECRET_PHYSICAL_ISOLATION and classification == "secret":
        return settings.MILVUS_COLLECTION_SECRET, settings.ES_INDEX_SECRET
    return None, None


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
                    # M3: 按条目密级路由删除（secret + 物理隔离开启 → secret collection/index）
                    secret_collection, secret_index = _secret_index_route(
                        item.classification or "internal"
                    )
                    delete_chunks_from_milvus(chunk_ids, collection=secret_collection)
                    delete_chunks_from_es(chunk_ids, index=secret_index)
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


# ==================== 治理整改 Task 9：QA 过期扫描 ====================

@celery_app.task(name="expire_qa_pairs")
def expire_qa_pairs():
    """QA 对过期清理（治理整改 Task 9）

    扫描 qa_pairs.expire_at < now 且 lifecycle_stage != 'expired' 的记录：
    - 删除该 QA 对对应的向量切片（DocumentChunk，chunk_meta.source_type='qa' 且匹配 qa_id）
      从 Milvus/ES 中删除（按所属知识条目密级路由），并删除该 QA 切片行 → 检索层不再召回；
    - 置 lifecycle_stage='expired'（幂等：已 expired 跳过）；
    - 写审计（action=qa_expired，含 before/after 快照）。
    续期路径（PUT /qa-pairs/{qa_id}/renew）会把 expire_at 改回未来并清「向量已删」标记，
    本任务下一次触发时因 expire_at 未过期不会重复执行；续期后需重新调用 embed_qa_pairs 恢复向量。
    """
    from sqlalchemy import select as sa_select

    logger.info("[Task9] 开始 QA 对过期清理")
    now = datetime.utcnow()
    expired_count = 0

    with sync_session_scope() as db:
        qas = db.query(QAPair).filter(
            QAPair.expire_at.isnot(None),
            QAPair.expire_at < now,
            QAPair.lifecycle_stage != "expired",
        ).all()
        for qa in qas:
            try:
                # 所属知识条目密级 → 向量删除路由
                item = db.query(KnowledgeItem).filter(
                    KnowledgeItem.id == qa.knowledge_id
                ).first()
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
                # 审计：action=qa_expired，含 before/after 快照
                kb = db.get(KnowledgeBase, item.kb_id) if item else None
                before_val = {
                    "status": qa.status,
                    "lifecycle_stage": qa.lifecycle_stage,
                    "expire_at": qa.expire_at.isoformat() if qa.expire_at else None,
                    "chroma_chunks": len(chunk_ids),
                }
                db.add(AuditLog(
                    user_id=None,
                    tenant_id=kb.tenant_id if kb else None,
                    action="qa_expired",
                    resource_type="qa_pair",
                    resource_id=qa.id,
                    detail={
                        "reason": "expire_at_passed",
                        "expired_at": now.isoformat(),
                        "knowledge_id": str(qa.knowledge_id),
                        "chunk_count": len(chunk_ids),
                    },
                    before_value=before_val,
                    after_value={**before_val, "lifecycle_stage": "expired", "expired_at": now.isoformat()},
                ))
                qa.lifecycle_stage = "expired"
                expired_count += 1
                logger.info(f"[Task9] QA 过期清理: qa={qa.id}, chunks={len(chunk_ids)}")
            except Exception as e:
                logger.error(f"[Task9] QA 过期清理失败 qa={qa.id}: {e}")

    logger.info(f"[Task9] QA 过期清理完成: {expired_count} 条")
    return {"expired_qa_count": expired_count}


# ==================== M8：编辑授权到期回收 + 复核到期标记 ====================

async def reap_expired_kb_members(db, now: datetime | None = None) -> int:
    """M8: 回收过期的成员授权（knowledge_base_members.expires_at < now）

    - 删除过期成员关系（edit 授权到期）
    - invalidate_user_kb_access 失效其 KB 访问缓存
    - 审计 member_change(expired)

    Args:
        db: AsyncSession（测试直接传 test_db；celery 任务内部用 async_session_factory 创建）
    """
    from sqlalchemy import select as sa_select

    now = now or datetime.utcnow()
    result = await db.execute(
        sa_select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.expires_at.isnot(None),
            KnowledgeBaseMember.expires_at < now,
        )
    )
    expired_members = result.scalars().all()
    if not expired_members:
        return 0

    from app.services.audit_classification import audit_classification_event
    from app.services.permission_cache import invalidate_user_kb_access

    for m in expired_members:
        try:
            await audit_classification_event(
                action="member_change",
                user_id=m.user_id,
                tenant_id=None,
                resource_type="knowledge_base_member",
                resource_id=m.id,
                detail={
                    "kb_id": str(m.kb_id),
                    "user_id": str(m.user_id),
                    "role": m.role,
                    "expires_at": m.expires_at.isoformat() if m.expires_at else None,
                    "reason": "expired",
                },
            )
            await invalidate_user_kb_access(m.user_id)
            await db.delete(m)
        except Exception as e:  # noqa: BLE001
            logger.error(f"[M8] 成员授权回收失败 member={m.id}: {e}")
    await db.flush()
    logger.info(f"[M8] 已回收 {len(expired_members)} 条过期成员授权")
    return len(expired_members)


async def mark_overdue_item_reviews(db, now: datetime | None = None) -> int:
    """M8: 标记复核到期（next_review_at < now 的密级条目）

    - extra_meta.needs_review=True（前端复核状态列展示；freeze 策略下检索/访问冻结）
    - 审计 item_review_overdue（detail 含 notified_member_count）
    - 通知通道：向该条目 owner_group_id（knowledge_groups → knowledge_group_members）
      的成员推送复核提醒（push_audit_alert），失败静默不阻断主流程
    """
    from sqlalchemy import select as sa_select

    now = now or datetime.utcnow()
    result = await db.execute(
        sa_select(KnowledgeItem).where(
            KnowledgeItem.next_review_at.isnot(None),
            KnowledgeItem.next_review_at < now,
            KnowledgeItem.classification.in_(["confidential", "secret"]),
        )
    )
    overdue_items = result.scalars().all()

    from app.core.notify import push_audit_alert
    from app.services.audit_classification import audit_classification_event

    marked = 0
    for item in overdue_items:
        try:
            meta = dict(item.extra_meta or {})
            if meta.get("needs_review"):
                continue  # 已标记，避免重复审计
            kb = await db.get(KnowledgeBase, item.kb_id)
            meta["needs_review"] = True
            meta["needs_review_at"] = now.isoformat()
            item.extra_meta = meta

            # 通知通道：向 owner_group 成员发送复核提醒（失败静默，不阻断标记/审计）
            notified_member_count = 0
            try:
                if item.owner_group_id:
                    member_rows = await db.execute(
                        sa_select(KnowledgeGroupMember.user_id).where(
                            KnowledgeGroupMember.group_id == item.owner_group_id
                        )
                    )
                    member_ids = [r[0] for r in member_rows.all()]
                    _due_at = (
                        item.next_review_at.isoformat() if item.next_review_at else str(now)
                    )
                    for uid in member_ids:
                        await push_audit_alert(
                            rule_name="item_review_overdue",
                            severity="warning",
                            title=f"知识条目复核到期: {item.title}",
                            description=(
                                f"条目「{item.title}」（密级 {item.classification}）的复核时间"
                                f"（{_due_at}）已到期，请责任岗成员及时复核。"
                                f"条目 ID: {item.id}"
                            ),
                            context={
                                "item_id": str(item.id),
                                "kb_id": str(item.kb_id),
                                "classification": item.classification,
                                "next_review_at": _due_at,
                                "overdue_at": now.isoformat(),
                                "user_id": str(uid),
                            },
                        )
                        notified_member_count += 1
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[M8] 复核到期通知失败（静默）item={item.id}: {e}")

            await audit_classification_event(
                action="item_review_overdue",
                user_id=None,
                tenant_id=kb.tenant_id if kb else None,
                resource_type="knowledge_item",
                resource_id=item.id,
                detail={
                    "kb_id": str(item.kb_id),
                    "item_id": str(item.id),
                    "classification": item.classification,
                    "next_review_at": item.next_review_at.isoformat() if item.next_review_at else None,
                    "overdue_at": now.isoformat(),
                    "owner_group_id": str(item.owner_group_id) if item.owner_group_id else None,
                    "notified_member_count": notified_member_count,
                },
            )
            marked += 1
        except Exception as e:  # noqa: BLE001
            logger.error(f"[M8] 复核到期标记失败 item={item.id}: {e}")
    await db.flush()
    if marked:
        logger.info(f"[M8] 已标记 {marked} 条复核到期条目（needs_review）")
    return marked


@celery_app.task(name="m8_owner_review_sweep")
def m8_owner_review_sweep():
    """M8 每日扫描：编辑授权到期回收 + 复核到期标记（celery-beat 每日触发）"""
    async def _run():
        from app.core.database import async_session_factory
        async with async_session_factory() as db:
            reaped = await reap_expired_kb_members(db)
            overdue = await mark_overdue_item_reviews(db)
            await db.commit()
        return {"reaped_members": reaped, "overdue_reviews": overdue}

    try:
        return asyncio.run(_run())
    except Exception as e:  # noqa: BLE001
        logger.error(f"[M8] m8_owner_review_sweep 任务失败: {e}")
        return {"error": str(e)}
