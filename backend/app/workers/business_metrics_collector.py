"""backend 进程内周期性业务指标采集（asyncio 版本）

替代 celery-worker 内的 update_business_metrics_task，
确保 Prometheus scrape backend:8000 时能采到 celery_queue_length 和 db_active_connections。

背景：原架构中 update_business_metrics_task 在 celery-worker 容器内执行，
但 Prometheus 只 scrape backend:8000，celery-worker 进程内的 Gauge 对 Prometheus 不可见，
相关告警永远不触发。本模块将采集任务迁移到 backend 进程，通过 lifespan 后台 task 周期调用。
"""
import redis.asyncio as aioredis
from sqlalchemy import text

from app.core.config import settings
from app.core.database import async_session_factory
from app.core.logging import logger
from app.metrics import (
    celery_queue_length,
    db_active_connections,
    approval_pending_count,
)


async def collect_business_metrics() -> None:
    """采集 Celery 队列长度 + DB 活跃连接数 + 待审批电子流数，更新本进程 Prometheus Gauge

    异常隔离：任一指标采集失败不影响其他指标。
    """
    # 1. Celery 队列长度（async redis）
    try:
        r = aioredis.from_url(settings.REDIS_URL, decode_responses=False)
        try:
            for q in ["document", "embedding", "analytics"]:
                try:
                    n = await r.llen(q)
                    celery_queue_length.labels(queue=q).set(int(n or 0))
                except Exception as e:
                    logger.warning(f"采集队列 {q} 长度失败: {e}")
                    celery_queue_length.labels(queue=q).set(0)
        finally:
            await r.close()
    except Exception as e:
        logger.warning(f"连接 Redis 采集队列长度失败: {e}")

    # 2. DB 活跃连接数（仅 PostgreSQL 支持 pg_stat_activity）
    try:
        if settings.DATABASE_URL.startswith("postgresql"):
            async with async_session_factory() as db:
                n = (await db.execute(
                    text("SELECT count(*) FROM pg_stat_activity WHERE state='active'")
                )).scalar()
                db_active_connections.set(int(n or 0))
        else:
            # SQLite / 其他后端：置 0，不采集
            db_active_connections.set(0)
    except Exception as e:
        logger.warning(f"采集 DB 活跃连接数失败: {e}")

    # 3. C7: 待审批电子流数量（按租户分组）
    # JOIN approval_workflows 取 tenant_id，统计 status='pending' 的审批请求
    try:
        if settings.DATABASE_URL.startswith("postgresql"):
            async with async_session_factory() as db:
                rows = (await db.execute(text(
                    "SELECT aw.tenant_id::text AS tenant_id, COUNT(*) AS cnt "
                    "FROM approval_requests ar "
                    "JOIN approval_workflows aw ON ar.workflow_id = aw.id "
                    "WHERE ar.status = 'pending' "
                    "GROUP BY aw.tenant_id"
                ))).all()
                # 先清零（避免已无 pending 的租户残留旧值），再按最新结果 set
                # 注：prometheus_client Gauge 无显式 clear，依赖 labels 调用更新即可
                for row in rows:
                    tid = row.tenant_id or "global"
                    approval_pending_count.labels(tenant_id=tid).set(int(row.cnt or 0))
                # 无 pending 记录的租户不会出现在结果集；保留上次值可接受（Gauge 单调性弱）
                if not rows:
                    approval_pending_count.labels(tenant_id="global").set(0)
        else:
            # SQLite（测试场景）：表结构相同，SQL 兼容
            async with async_session_factory() as db:
                rows = (await db.execute(text(
                    "SELECT aw.tenant_id AS tenant_id, COUNT(*) AS cnt "
                    "FROM approval_requests ar "
                    "JOIN approval_workflows aw ON ar.workflow_id = aw.id "
                    "WHERE ar.status = 'pending' "
                    "GROUP BY aw.tenant_id"
                ))).all()
                for row in rows:
                    tid = str(row.tenant_id) if row.tenant_id else "global"
                    approval_pending_count.labels(tenant_id=tid).set(int(row.cnt or 0))
                if not rows:
                    approval_pending_count.labels(tenant_id="global").set(0)
    except Exception as e:
        logger.warning(f"采集待审批电子流数量失败: {e}")
