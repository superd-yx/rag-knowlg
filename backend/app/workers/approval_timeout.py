"""审批超时检查：celery-beat 每 30 分钟扫描 pending 审批请求

对设置了 timeout_hours 的 pending 审批请求：
- 超时且 timeout_action='auto_approve'：自动通过
- 超时且 timeout_action='auto_reject'：自动驳回
- 超时且 timeout_action='notify_only'：仅发送通知
"""
from datetime import datetime, timedelta

from app.core.logging import logger
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope


@celery_app.task(name="approval_timeout_check")
def approval_timeout_check_task():
    """扫描 pending 审批请求，检查是否超时"""
    try:
        with sync_session_scope() as db:
            from app.models.approval import (
                ApprovalNotification,
                ApprovalRequest,
            )
            pending_requests = db.query(ApprovalRequest).filter(
                ApprovalRequest.status == "pending",
                ApprovalRequest.timeout_hours.isnot(None),
            ).all()

            now = datetime.utcnow()
            processed = 0

            for req in pending_requests:
                if not req.timeout_hours or not req.timeout_action:
                    continue

                deadline = req.created_at + timedelta(hours=req.timeout_hours)
                if now < deadline:
                    continue  # 未超时

                # 已超时
                if req.timeout_action == "auto_approve":
                    req.status = "approved"
                    req.current_assignee_id = None
                    # 通知提交人
                    notif = ApprovalNotification(
                        user_id=req.submitter_id,
                        request_id=req.id,
                        title="审批已自动通过（超时）",
                        content=f"您的审批请求因超时（{req.timeout_hours}小时）已自动通过",
                        notification_type="approval_timeout",
                    )
                    db.add(notif)
                    processed += 1

                elif req.timeout_action == "auto_reject":
                    req.status = "rejected"
                    req.current_assignee_id = None
                    # 通知提交人
                    notif = ApprovalNotification(
                        user_id=req.submitter_id,
                        request_id=req.id,
                        title="审批已自动驳回（超时）",
                        content=f"您的审批请求因超时（{req.timeout_hours}小时）已自动驳回",
                        notification_type="approval_timeout",
                    )
                    db.add(notif)
                    processed += 1

                elif req.timeout_action == "notify_only":
                    # 仅发送通知（避免重复通知：检查是否已有同类型通知）
                    existing = db.query(ApprovalNotification).filter(
                        ApprovalNotification.request_id == req.id,
                        ApprovalNotification.notification_type == "approval_timeout_warning",
                    ).first()
                    if not existing:
                        notif = ApprovalNotification(
                            user_id=req.submitter_id,
                            request_id=req.id,
                            title="审批即将超时提醒",
                            content=f"您的审批请求已超过 {req.timeout_hours} 小时未处理，请尽快跟进",
                            notification_type="approval_timeout_warning",
                        )
                        db.add(notif)
                        processed += 1

            if processed > 0:
                db.commit()
                logger.info(f"审批超时检查完成：处理 {processed} 条超时请求")
            else:
                logger.debug("审批超时检查完成：无超时请求")

    except Exception as e:
        logger.error(f"审批超时检查任务失败: {e}")
