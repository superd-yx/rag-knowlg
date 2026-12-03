"""
Celery 异步任务配置
"""
from celery import Celery
from celery.schedules import crontab

from app.core.config import settings

celery_app = Celery(
    "rag_knowlg",
    broker=settings.REDIS_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        "app.workers.document_parser",
        "app.workers.embedding_task",
        "app.workers.analytics_task",
        "app.workers.ops_task",
        "app.workers.audit_task",
        "app.workers.hot_questions_task",
        "app.workers.graph_builder",
        "app.workers.agent_scheduler",
        "app.workers.approval_timeout",
        "app.workers.backup_task",
        "app.workers.expiry_task",
        "app.workers.soft_delete_cleanup",
        "app.workers.pipeline_tasks",
        "app.workers.governance_tasks",
        "app.workers.doc_governance_tasks",
        "app.workers.lifecycle_notify",
    ],
)

celery_app.conf.update(
    # === 可靠任务发布：broker 连接/发布失败自动重试，避免任务静默丢失 ===
    broker_connection_retry=True,
    broker_connection_retry_on_startup=True,
    task_publish_retry=True,
    task_publish_retry_policy={
        "max_retries": 5,
        "interval_start": 1,
        "interval_step": 2,
        "interval_max": 30,
    },
    task_always_eager=False,  # 保持非 eager，生产走真实 worker
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="Asia/Shanghai",
    enable_utc=True,
    # B4: 可靠性配置——worker 崩溃时任务回到队列不丢失；长任务不预取避免卡死
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_queues={
        "document": {"exchange": "document", "routing_key": "document"},
        "embedding": {"exchange": "embedding", "routing_key": "embedding"},
        "analytics": {"exchange": "analytics", "routing_key": "analytics"},
    },
    task_routes={
        # 注意：task 名称由各 task 装饰器 name= 参数指定（非 import 路径）
        # 文档解析（parse_document / generate_qa_pairs）
        "parse_document": {"queue": "document"},
        "generate_qa_pairs": {"queue": "document"},
        # embedding（embed_chunks / embed_qa_pairs / rebuild_index）
        "embed_chunks": {"queue": "embedding"},
        "embed_qa_pairs": {"queue": "embedding"},
        "rebuild_index": {"queue": "embedding"},
        "rebuild_all_embeddings": {"queue": "embedding"},
        # 知识图谱构建/删除（与文档审批联动，放 document 队列）
        "build_graph_task": {"queue": "document"},
        "delete_graph_task": {"queue": "document"},
        "rebuild_all_graphs": {"queue": "document"},
        "backup.scheduled": {"queue": "analytics"},
        "backup.manual": {"queue": "analytics"},
        "backup.restore": {"queue": "analytics"},
        # 数据分析 + 审计 + 运维 + 通用任务统一进 analytics 队列
        "daily_report": {"queue": "analytics"},
        "cleanup_old_events": {"queue": "analytics"},
        "cleanup_expired_query_cache": {"queue": "analytics"},
        "export_lora_training_data": {"queue": "analytics"},
        "weekly_report_generate": {"queue": "analytics"},
        "audit.anomaly_check": {"queue": "analytics"},
        "audit.retention_cleanup": {"queue": "analytics"},
        "audit.report_daily": {"queue": "analytics"},
        "audit.report_weekly": {"queue": "analytics"},
        "audit.report_monthly": {"queue": "analytics"},
        "ops.deploy": {"queue": "analytics"},
        "ops.run_tests": {"queue": "analytics"},
        "ops.run_scheduled_tests": {"queue": "analytics"},
        # 热门问题自动排名
        "refresh_hot_questions": {"queue": "analytics"},
        # Agent 定时调度扫描（每分钟）
        "agent_schedule_check": {"queue": "analytics"},
        # P0-02: 知识生命周期检查（过期清理 + 生效补索引）
        "expire_knowledge_items": {"queue": "analytics"},
        # M8: 编辑授权到期回收 + 复核到期标记（每日扫描）
        "m8_owner_review_sweep": {"queue": "analytics"},
        # P2-10 (Task 16): 反馈自动归类（缺失/检索失败/生成错误/权限）
        "classify_feedback": {"queue": "analytics"},
        # P1-06: 知识加工流水线（parse→clean→extract→generate_qa→validate→build_graph）
        "pipeline.run": {"queue": "document"},
        # P1-13: 数据治理中台（pipeline.publish / connector.sync 走 document 队列）
        "pipeline.publish": {"queue": "document"},
        "connector.sync": {"queue": "document"},
        "connector.schedule_check": {"queue": "analytics"},
        # P1-13: 文档级质量评估 / 生命周期治理（Task 1.4 / 1.5）
        "doc_quality.evaluate": {"queue": "document"},
        "doc_lifecycle.sweep_review": {"queue": "analytics"},
        "doc_lifecycle.sweep_expired": {"queue": "analytics"},
        # Task5: 到期/过期通知推送（每日扫描，只提示不清理）
        "lifecycle_notify.sweep": {"queue": "analytics"},
        # Task7: 软删数据物理清除（30 天后悔期已过）
        "cleanup_soft_deleted": {"queue": "analytics"},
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
        "cleanup-expired-query-cache": {
            "task": "cleanup_expired_query_cache",
            "schedule": crontab(minute=0),  # 每小时整点
        },
        # 注：update-business-metrics 已迁移到 backend 进程内 asyncio 后台 task
        # （见 app/main.py lifespan + app/workers/business_metrics_collector.py）
        # 原因：celery-worker 进程内的 Gauge 对 Prometheus 不可见（只 scrape backend:8000）
        # === 审计日志增强定时任务（Phase 14-16） ===
        "audit-anomaly-check": {
            "task": "audit.anomaly_check",
            "schedule": crontab(minute="*/5"),  # 每 5 分钟
        },
        "audit-retention-cleanup": {
            "task": "audit.retention_cleanup",
            "schedule": crontab(hour=3, minute=30),  # 每日 03:30
        },
        "audit-report-daily": {
            "task": "audit.report_daily",
            "schedule": crontab(hour=8, minute=0),  # 每日 08:00
        },
        "audit-report-weekly": {
            "task": "audit.report_weekly",
            "schedule": crontab(hour=8, minute=0, day_of_week=1),  # 每周一 08:00
        },
        "audit-report-monthly": {
            "task": "audit.report_monthly",
            "schedule": crontab(hour=8, minute=0, day_of_month=1),  # 每月 1 日 08:00
        },
        "tests-nightly-regression": {
            "task": "ops.run_scheduled_tests",
            "schedule": crontab(hour=2, minute=0),
            "options": {"queue": "analytics"},
        },
        # === 热门问题自动排名（每小时整点刷新） ===
        "refresh-hot-questions": {
            "task": "refresh_hot_questions",
            "schedule": crontab(minute=0),  # 每小时整点
            "options": {"queue": "analytics"},
        },
        # === QLoRA 训练数据导出（每日 04:00，取近 30 天数据） ===
        "export-lora-training-data": {
            "task": "export_lora_training_data",
            "schedule": crontab(hour=4, minute=0),
            "options": {"queue": "analytics"},
        },
        # === Agent 定时调度扫描（每分钟，命中 schedule.enabled 的 Agent 触发执行） ===
        "agent-schedule-check": {
            "task": "agent_schedule_check",
            "schedule": crontab(minute="*"),
            "options": {"queue": "analytics"},
        },
        # === 审批超时检查（每 30 分钟扫描 pending 请求） ===
        "approval-timeout-check": {
            "task": "approval_timeout_check",
            "schedule": crontab(minute="*/30"),
            "options": {"queue": "analytics"},
        },
        # === 数据库备份（每分钟检查，由 backup.scheduled 读取页面配置决定是否执行） ===
        "backup-schedule-check": {
            "task": "backup.scheduled",
            "schedule": crontab(minute="*"),
            "options": {"queue": "analytics"},
        },
        # === P0-02: 知识生命周期检查（每小时整点：过期清理 + 生效补索引） ===
        "expire-knowledge-items": {
            "task": "expire_knowledge_items",
            "schedule": crontab(minute=0),  # 每小时整点
            "options": {"queue": "analytics"},
        },
        # === M8: 编辑授权到期回收 + 复核到期标记（每日 05:00） ===
        "m8-owner-review-sweep": {
            "task": "m8_owner_review_sweep",
            "schedule": crontab(hour=5, minute=0),  # 每日 05:00
            "options": {"queue": "analytics"},
        },
        # === P2-10 (Task 16): 反馈自动归类（每小时整点） ===
        "classify-feedback": {
            "task": "classify_feedback",
            "schedule": crontab(minute=0),  # 每小时整点
            "options": {"queue": "analytics"},
        },
        # === P1-13: 数据治理连接器定时同步扫描（每分钟，命中 connector.schedule 触发） ===
        "connector-schedule-check": {
            "task": "connector.schedule_check",
            "schedule": crontab(minute="*"),
            "options": {"queue": "analytics"},
        },
        # === P1-13: 文档复核到期扫描（每日 06:00，避开 05:00 的 m8 任务） ===
        "doc-lifecycle-sweep-review": {
            "task": "doc_lifecycle.sweep_review",
            "schedule": crontab(hour=6, minute=0),  # 每日 06:00
            "options": {"queue": "analytics"},
        },
        # === P1-13: 文档过期流转扫描（每日 06:30，与复核扫描错峰） ===
        "doc-lifecycle-sweep-expired": {
            "task": "doc_lifecycle.sweep_expired",
            "schedule": crontab(hour=6, minute=30),  # 每日 06:30
            "options": {"queue": "analytics"},
        },
        # === 治理整改：QA 对过期扫描（每日 06:30，与文档过期错峰同刻可接受） ===
        "qa-expire-scan": {
            "task": "expire_qa_pairs",
            "schedule": crontab(hour=6, minute=30),  # 每日 06:30
            "options": {"queue": "analytics"},
        },
        # === Task5: 到期/过期通知推送（每日 07:00，错开过期清理/复核扫描） ===
        "lifecycle-notify-sweep": {
            "task": "lifecycle_notify.sweep",
            "schedule": crontab(hour=7, minute=0),  # 每日 07:00
            "options": {"queue": "analytics"},
        },
        # === P1-13: 停滞流水线巡检（每 5 分钟扫描 pending 超 30min 的批次并重投） ===
        "pipeline-stuck-reaper": {
            "task": "pipeline.stuck_reaper",
            "schedule": crontab(minute="*/5"),
            "options": {"queue": "analytics"},
        },
        # === Task7: 软删数据物理清除（每日 07:30，错开各清理/复核扫描） ===
        "soft-delete-cleanup": {
            "task": "cleanup_soft_deleted",
            "schedule": crontab(hour=7, minute=30),  # 每日 07:30
            "options": {"queue": "analytics"},
        },
    },
)
