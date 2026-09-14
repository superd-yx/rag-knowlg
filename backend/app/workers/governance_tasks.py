"""
数据治理中台 Celery 任务（P1-13）

- pipeline.publish：上传/建库全链路 run_pipeline → publish
- connector.sync：连接器手动/定时同步（离线入库快照）
- connector.schedule_check：Celery beat 每分钟扫描 connector.schedule 触发到期同步
"""
from datetime import datetime, timezone

from app.core.logging import logger
from app.workers.celery_app import celery_app


def _parse_dt(v):
    """ISO 字符串 → UTC naive datetime（dispatch 层统一传 ISO 字符串）"""
    if v is None or isinstance(v, str) and not v.strip():
        return None
    if isinstance(v, str):
        s = v.strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        try:
            v = datetime.fromisoformat(s)
        except ValueError:
            logger.warning(f"[governance] 无效时间格式: {v}")
            return None
    if getattr(v, "tzinfo", None) is not None:
        v = v.astimezone(timezone.utc).replace(tzinfo=None)
    return v


@celery_app.task(name="pipeline.publish")
def pipeline_publish_task(source_id: str, source_type: str = "document", config: dict | None = None,
                          run_id: str | None = None, classification: str | None = None,
                          effective_at=None, expire_at=None, actor_id=None):
    """数据治理中台全链路：run_pipeline → publish（4.13.6）

    Args:
        source_id: KnowledgeItem.id
        run_id: API 层预建的 PipelineRun.run_id（为空时内部新建）
        classification / effective_at / expire_at: publish 时写入的密级/效期
    """
    from app.services.governance import publish, run_pipeline

    config = config or {}
    logger.info(f"[governance] pipeline.publish 开始 source_id={source_id} run_id={run_id}")
    result = run_pipeline(source_id, source_type, config, run_id)
    if result.get("status") == "success":
        try:
            pub = publish(
                source_id,
                run_id=result.get("run_id"),
                classification=classification,
                effective_at=_parse_dt(effective_at),
                expire_at=_parse_dt(expire_at),
                quality=result.get("quality_score"),
                actor_id=actor_id,
                source_id=source_id,
                source_type=source_type,
            )
            result["publish"] = pub
            # 发布动作完成 → 批次 publishing → success（可恢复化的收尾）
            if pub.get("status") == "success":
                from app.workers.pipeline_tasks import mark_run_published
                mark_run_published(result.get("run_id"))
        except Exception as e:
            logger.error("[governance] publish 失败 source_id={} : {}", source_id, e)
            result["publish"] = {"status": "error", "error": str(e)}
    return result


@celery_app.task(name="connector.sync")
def connector_sync_task(sync_id: str, dispatch: bool = True):
    """连接器同步（离线入库快照）"""
    from app.governance.connectors import run_connector_sync
    return run_connector_sync(sync_id, dispatch=dispatch)


@celery_app.task(name="connector.schedule_check")
def connector_schedule_check():
    """每分钟扫描启用的连接器，按 schedule（cron/轮询）触发到期同步"""
    from app.governance.connectors import due_connector_ids
    due = due_connector_ids()
    if not due:
        return {"status": "success", "triggered": 0, "due": []}
    from app.models.governance import ConnectorSync
    from app.workers.db import sync_session_scope

    triggered = 0
    for connector_id in due:
        try:
            with sync_session_scope() as db:
                rec = ConnectorSync(connector_id=connector_id, status="running")
                db.add(rec)
                db.flush()
                sync_id = str(rec.id)
            connector_sync_task.delay(sync_id)
            triggered += 1
        except Exception as e:
            logger.warning("[governance] 派发连接器同步失败 connector={} : {}", connector_id, e)
    logger.info(f"[governance] connector.schedule_check: 到期 {len(due)} 个，已触发 {triggered} 个")
    return {"status": "success", "triggered": triggered, "due": due}


# ==================== 流水线续跑（re-export，供 API 层统一入口） ====================
# 实现位于 app.workers.pipeline_tasks，此处转发以便 API 从治理任务模块导入：
#   from app.workers.governance_tasks import resume_pipeline_run, resume_pipeline_task
from app.workers.pipeline_tasks import (  # noqa: E402,F401
    resume_pipeline_run,
    resume_pipeline_task,
)

