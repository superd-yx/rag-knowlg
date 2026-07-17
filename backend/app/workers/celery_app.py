"""
Celery 异步任务配置
"""
from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "rag_knowlg",
    broker=settings.REDIS_URL,
    backend=settings.REDIS_URL,
    include=[
        "app.workers.document_parser",
        "app.workers.embedding_task",
        "app.workers.analytics_task",
    ],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    task_queues={
        "document": {"exchange": "document", "routing_key": "document"},
        "embedding": {"exchange": "embedding", "routing_key": "embedding"},
        "analytics": {"exchange": "analytics", "routing_key": "analytics"},
    },
    task_routes={
        "app.workers.document_parser.*": {"queue": "document"},
        "app.workers.embedding_task.*": {"queue": "embedding"},
        "app.workers.analytics_task.*": {"queue": "analytics"},
    },
    # celery-beat 定时任务（Asia/Shanghai 时区）
    beat_schedule={
        "daily-report": {
            "task": "daily_report",
            "schedule": crontab(hour=2, minute=0),  # 每日 02:00
        },
        "cleanup-events": {
            "task": "cleanup_old_events",
            "schedule": crontab(hour=3, minute=0, day_of_week=0),  # 每周日 03:00
        },
    },
)