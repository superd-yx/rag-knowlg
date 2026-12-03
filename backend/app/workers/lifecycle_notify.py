"""治理整改 Task 5：到期/过期通知推送（只提示，不执行清理）

每日由 celery-beat 触发（task=lifecycle_notify.sweep）：
扫描"快到期"（expire_at / next_review_at 进入 review_remind_days 提醒窗口）与
"已过期"（expire_at <= now）的知识条目与 QA 对，向以下对象推送统一通知
（ApprovalNotification，与现有过期清理任务 expire_knowledge_items / expire_qa_pairs 分离，
本任务只提示到期/过期事实并引导续期，本身不做清理）：

- 上传者：KnowledgeItem.created_by（条目直接取值；QA 对 join 到所属条目取 created_by）
- 维护人员：条目 owner_group_id → KnowledgeGroup → KnowledgeGroupMember.user_id
- kb_admin：所属 kb_id → KnowledgeBaseMember where role == 'kb_admin'

通知类型：条目快到期 doc_due、条目已过期 doc_expired；QA 快到期 qa_due、QA 已过期 qa_expired。
阈值 review_remind_days 从治理阈值服务 get_thresholds_sync 读取（按 KB→租户 resolve，失败回退默认 7）。

幂等/去重：同一 user + 同一对象（条目/QA）+ 同一类型，在 review_remind_days 天窗口内
最多推送一次（查询最近同类型通知，content 内含机器可读对象标记），避免每日扫描重复刷屏。
"""
import asyncio
from datetime import datetime, timedelta

from sqlalchemy import or_, select

from app.core.logging import logger
from app.models.approval import ApprovalNotification
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroupMember,
    KnowledgeItem,
    QAPair,
)
from app.services.thresholds import get_thresholds_sync
from app.workers.celery_app import celery_app


def _resolve_remind_days(tenant_by_kb: dict, kb_id) -> int:
    """按条目所属 KB → 租户解析 review_remind_days（失败回退默认 7）"""
    return int(
        get_thresholds_sync(tenant_id=tenant_by_kb.get(kb_id), use_cache=False)
        .get("review_remind_days", 7)
    )


async def _already_notified(db, user_id, notification_type, marker, window_hours) -> bool:
    """去重：同 user + 同类型 + 同对象，最近 window_hours 内已推送过则返回 True"""
    th = datetime.utcnow() - timedelta(hours=window_hours)
    res = await db.execute(
        select(ApprovalNotification.id).where(
            ApprovalNotification.user_id == user_id,
            ApprovalNotification.notification_type == notification_type,
            ApprovalNotification.created_at >= th,
            ApprovalNotification.content.contains(marker),
        )
    )
    return res.first() is not None


async def _collect_recipients(db, created_by, owner_group_id, kb_id) -> set:
    """聚合推送对象并去重：上传者 + owner_group 成员 + kb_admin"""
    targets = set()
    if created_by is not None:
        targets.add(created_by)
    if owner_group_id:
        mres = await db.execute(
            select(KnowledgeGroupMember.user_id).where(
                KnowledgeGroupMember.group_id == owner_group_id
            )
        )
        targets.update(r[0] for r in mres.all())
    admin_res = await db.execute(
        select(KnowledgeBaseMember.user_id).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.role == "kb_admin",
        )
    )
    targets.update(r[0] for r in admin_res.all())
    return targets


async def _push_notifications(
    db, targets, remind_days, notif_type, marker, title, due_at
) -> int:
    """向每个目标推送一条通知（按 remind_days 天数窗口去重），返回实际推送数"""
    from app.api.v1.approval import _create_notification

    window_hours = max(remind_days * 24, 24)
    sent = 0
    for uid in targets:
        if await _already_notified(db, uid, notif_type, marker, window_hours):
            continue
        content = (
            f"{title}\n"
            f"到期/复核时间：{due_at}\n"
            f"详情与续期操作请前往对应条目的详情页进行（{marker}）"
        )
        await _create_notification(
            db,
            user_id=uid,
            title=title,
            content=content,
            notification_type=notif_type,
        )
        sent += 1
    return sent


@celery_app.task(name="lifecycle_notify.sweep")
def lifecycle_notify_sweep():
    """到期/过期通知推送（每日扫描，只提示不清理）"""
    async def _run():
        from app.core.database import async_session_factory

        async with async_session_factory() as db:
            now = datetime.utcnow()

            # ===== 1) 扫描知识条目（先宽口径捞回，天数在 Python 侧按阈值精确判断）=====
            items = (
                await db.execute(
                    select(KnowledgeItem).where(
                        KnowledgeItem.deleted_at.is_(None),
                        or_(
                            KnowledgeItem.expire_at.isnot(None),
                            KnowledgeItem.next_review_at.isnot(None),
                        ),
                    )
                )
            ).scalars().all()
            interested_items = [
                i for i in items
                if (i.expire_at is not None or i.next_review_at is not None)
            ]
            kb_ids = {i.kb_id for i in interested_items}
            rows = await db.execute(
                select(KnowledgeBase.id, KnowledgeBase.tenant_id).where(
                    KnowledgeBase.id.in_(kb_ids)
                )
            ) if kb_ids else None
            tenant_by_kb = {r[0]: r[1] for r in rows.all()} if rows else {}

            item_sent = 0
            for i in interested_items:
                remind_days = _resolve_remind_days(tenant_by_kb, i.kb_id)
                window_end = now + timedelta(days=remind_days)
                is_due = (
                    (i.expire_at is not None and now < i.expire_at <= window_end)
                    or (i.next_review_at is not None and now < i.next_review_at <= window_end)
                )
                is_expired = i.expire_at is not None and i.expire_at <= now
                if not (is_due or is_expired):
                    continue
                marker = f"[item:{i.id}]"
                notif_type = "doc_due" if is_due else "doc_expired"
                title = (
                    f"知识条目即将到期：{i.title}"
                    if is_due
                    else f"知识条目已过期：{i.title}"
                )
                due_at = (
                    i.expire_at or i.next_review_at or now
                ).isoformat()
                targets = await _collect_recipients(
                    db, getattr(i, "created_by", None), i.owner_group_id, i.kb_id
                )
                item_sent += await _push_notifications(
                    db, targets, remind_days, notif_type, marker, title, due_at
                )

            # ===== 2) 扫描 QA 对（created_by 取所属条目）=====
            qas = (
                await db.execute(
                    select(QAPair).where(
                        QAPair.deleted_at.is_(None),
                        or_(
                            QAPair.expire_at.isnot(None),
                            QAPair.next_review_at.isnot(None),
                        ),
                    )
                )
            ).scalars().all()
            interested_qas = [
                q for q in qas
                if (q.expire_at is not None or q.next_review_at is not None)
            ]

            qa_tenant_map = {}
            item_dict = {}
            if interested_qas:
                qa_item_ids = {q.knowledge_id for q in interested_qas}
                item_rows = await db.execute(
                    select(
                        KnowledgeItem,
                    ).where(KnowledgeItem.id.in_(qa_item_ids))
                )
                for it in item_rows.scalars().all():
                    item_dict[it.id] = it
                qa_kb_ids = {it.kb_id for it in item_dict.values()}
                if qa_kb_ids:
                    krows = await db.execute(
                        select(KnowledgeBase.id, KnowledgeBase.tenant_id).where(
                            KnowledgeBase.id.in_(qa_kb_ids)
                        )
                    )
                    qa_tenant_map = {r[0]: r[1] for r in krows.all()}

            qa_sent = 0
            for q in interested_qas:
                item = item_dict.get(q.knowledge_id)
                if item is None or item.deleted_at is not None:
                    continue
                remind_days = _resolve_remind_days(qa_tenant_map, item.kb_id)
                window_end = now + timedelta(days=remind_days)
                is_due = (
                    (q.expire_at is not None and now < q.expire_at <= window_end)
                    or (q.next_review_at is not None and now < q.next_review_at <= window_end)
                )
                is_expired = q.expire_at is not None and q.expire_at <= now
                if not (is_due or is_expired):
                    continue
                marker = f"[qa:{q.id}]"
                notif_type = "qa_due" if is_due else "qa_expired"
                q_text = q.question[:60]
                title = (
                    f"QA 对即将到期：{q_text}"
                    if is_due
                    else f"QA 对已过期：{q_text}"
                )
                due_at = (
                    q.expire_at or q.next_review_at or now
                ).isoformat()
                targets = await _collect_recipients(
                    db, getattr(item, "created_by", None), item.owner_group_id, item.kb_id
                )
                qa_sent += await _push_notifications(
                    db, targets, remind_days, notif_type, marker, title, due_at
                )

            await db.commit()
            return {"item_notifications": item_sent, "qa_notifications": qa_sent}

    try:
        result = asyncio.run(_run())
        logger.info(f"[Task5] 到期/过期通知推送完成: {result}")
        return result
    except Exception as e:  # noqa: BLE001
        logger.error(f"[Task5] 到期/过期通知推送任务失败: {e}")
        return {"error": str(e)}