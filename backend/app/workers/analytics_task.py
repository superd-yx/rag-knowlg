"""数据分析异步任务"""
from datetime import datetime, timedelta, date

from sqlalchemy import func, delete

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger
from app.models.knowledge import KnowledgeItem
from app.models.chat import ChatSession, ChatFeedback
from app.models.analytics import TrackingEvent


@celery_app.task(name="daily_report")
def daily_report_task():
    """每日数据报告：统计昨日新增知识/对话/反馈/活跃用户，写入 tracking_events"""
    logger.info("开始生成每日数据报告")
    try:
        # 昨日 00:00 ~ 今日 00:00
        today = date.today()
        yesterday_start = datetime.combine(today - timedelta(days=1), datetime.min.time())
        yesterday_end = datetime.combine(today, datetime.min.time())
        report_date = (today - timedelta(days=1)).isoformat()

        with sync_session_scope() as db:
            new_knowledge = (
                db.query(func.count(KnowledgeItem.id))
                .filter(KnowledgeItem.created_at >= yesterday_start)
                .filter(KnowledgeItem.created_at < yesterday_end)
                .scalar()
            ) or 0

            new_sessions = (
                db.query(func.count(ChatSession.id))
                .filter(ChatSession.created_at >= yesterday_start)
                .filter(ChatSession.created_at < yesterday_end)
                .scalar()
            ) or 0

            new_feedbacks = (
                db.query(func.count(ChatFeedback.id))
                .filter(ChatFeedback.created_at >= yesterday_start)
                .filter(ChatFeedback.created_at < yesterday_end)
                .scalar()
            ) or 0

            active_users = (
                db.query(func.count(func.distinct(ChatSession.user_id)))
                .filter(ChatSession.created_at >= yesterday_start)
                .filter(ChatSession.created_at < yesterday_end)
                .scalar()
            ) or 0

            report_data = {
                "date": report_date,
                "new_knowledge": new_knowledge,
                "new_sessions": new_sessions,
                "new_feedbacks": new_feedbacks,
                "active_users": active_users,
                "generated_at": datetime.now().isoformat(),
            }

            db.add(TrackingEvent(
                event_type="daily_report",
                event_data=report_data,
            ))

        logger.info(f"每日报告已生成: {report_data}")
        return {"status": "success", "report": report_data}
    except Exception as e:
        logger.error(f"每日报告生成失败: {e}")
        return {"status": "error", "error": str(e)}


@celery_app.task(name="cleanup_old_events")
def cleanup_old_events_task(days: int = 90):
    """清理过期埋点数据：删除 tracking_events 中 created_at < now - days 的记录"""
    logger.info(f"开始清理 {days} 天前的埋点数据")
    try:
        threshold = datetime.now() - timedelta(days=days)
        with sync_session_scope() as db:
            result = db.execute(
                delete(TrackingEvent).where(TrackingEvent.created_at < threshold)
            )
            deleted = result.rowcount or 0

        logger.info(f"清理完成: 删除 {deleted} 条埋点数据 (阈值: {threshold.isoformat()})")
        return {"status": "success", "days": days, "deleted": deleted}
    except Exception as e:
        logger.error(f"清理失败: {e}")
        return {"status": "error", "error": str(e)}
