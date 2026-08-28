"""Agent 定时调度执行：celery-beat 每分钟扫描 schedule.enabled 的 AgentTemplate

调度配置格式（AgentTemplate.schedule JSON）：
{
  "type": "daily" | "weekly" | "monthly" | "none",
  "time": "00:00",
  "weekday": 0(周一)..6(周日),      # 仅 weekly
  "day_of_month": 1..31,            # 仅 monthly
  "enabled": true
}

触发逻辑：命中时间点 → 创建 AgentSession（status=running）并执行 AgentOrchestrator，
执行人默认为模板 owner；执行结果回写 AgentSession。
"""
import asyncio
import uuid
from datetime import datetime, timedelta

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger


def _schedule_matches(schedule: dict, now: datetime) -> bool:
    """判断当前时间是否命中调度配置（分钟级精度）"""
    if not schedule or not schedule.get("enabled"):
        return False
    sched_type = schedule.get("type")
    if sched_type not in ("daily", "weekly", "monthly"):
        return False
    time_str = str(schedule.get("time") or "00:00")
    try:
        hh, mm = time_str.split(":")
        if now.hour != int(hh) or now.minute != int(mm):
            return False
    except (ValueError, TypeError):
        return False
    if sched_type == "daily":
        return True
    if sched_type == "weekly":
        # weekday: 0=周一..6=周日（与 Python datetime.weekday() 一致）
        return now.weekday() == int(schedule.get("weekday") or 0)
    if sched_type == "monthly":
        return now.day == int(schedule.get("day_of_month") or 1)
    return False


async def _execute_scheduled_agent(template_id: uuid.UUID) -> str:
    """异步执行单个 Agent（独立 async session，避免跨同步/异步 session 混用）"""
    from app.core.database import async_session_factory
    from sqlalchemy import select as a_select
    from app.models.agent import AgentTemplate, AgentSession
    from app.models.user import User

    async with async_session_factory() as db:
        template = await db.get(AgentTemplate, template_id)
        if not template:
            return "template_not_found"

        # 暂停中的 Agent 跳过定时执行
        if template.is_paused:
            return "paused"

        # 执行人：模板 owner（读不到则跳过）
        user_context = None
        if template.owner_id:
            owner = await db.get(User, template.owner_id)
            if owner:
                user_context = {
                    "user_id": str(owner.id),
                    "username": owner.username or "",
                    "role": owner.role or "user",
                    "tenant_id": str(owner.tenant_id) if owner.tenant_id else None,
                }
        if not user_context:
            return "no_executor"

        input_text = f"请按定时任务执行：{template.description or template.display_name}"

        agent_session = AgentSession(
            chat_session_id=None,
            user_id=template.owner_id,
            tenant_id=template.tenant_id,
            agent_template_id=template.id,
            name=template.display_name,
            description="定时调度触发",
            status="running",
            trigger="定时",
            task_type=template.task_type,
            input_text=input_text,
            plan={},
            current_step=0,
            total_tokens=0,
            tool_call_count=0,
        )
        db.add(agent_session)
        await db.flush()
        session_id = agent_session.id

        final_output = ""
        error_message = None
        try:
            from app.rag.agent_engine import agent_orchestrator, AgentProgressEvent
            async for chunk in agent_orchestrator.execute(
                template=template,
                user_input=input_text,
                chat_session_id=None,
                user_context=user_context,
                knowledge_texts=None,
                attachment_texts=None,
            ):
                if isinstance(chunk, AgentProgressEvent):
                    continue
                final_output += str(chunk)
        except Exception as e:
            error_message = str(e)
            logger.error(f"定时调度 Agent 执行失败: template={template_id}, err={e}")

        agent_session = await db.get(AgentSession, session_id)
        if agent_session:
            agent_session.status = "failed" if error_message else "completed"
            agent_session.final_output = (final_output or error_message or "")[:4000]
            agent_session.error_message = error_message
            agent_session.completed_at = datetime.now()
            if error_message:
                agent_session.total_duration_ms = 0
        await db.commit()
        return "ok" if not error_message else "error"


@celery_app.task(name="agent_schedule_check")
def agent_schedule_check_task():
    """每分钟扫描启用了定时调度的 Agent 模板，命中则触发执行"""
    now = datetime.now()
    triggered = 0
    try:
        with sync_session_scope() as db:
            from app.models.agent import AgentTemplate, AgentSession
            templates = db.query(AgentTemplate).filter(AgentTemplate.status == "published").all()
            for template in templates:
                schedule = template.schedule or {}
                if not _schedule_matches(schedule, now):
                    continue
                # 防重复：最近 2 分钟内已有 running/pending 的同模板会话则跳过
                existing = db.query(AgentSession).filter(
                    AgentSession.agent_template_id == template.id,
                    AgentSession.status.in_(["running", "pending"]),
                    AgentSession.created_at >= now - timedelta(minutes=2),
                ).first()
                if existing:
                    continue
                try:
                    result = asyncio.run(_execute_scheduled_agent(template.id))
                    if result == "ok":
                        triggered += 1
                except Exception as e:
                    logger.error(f"Agent 定时调度执行失败: template={template.id}, err={e}")
        logger.info(f"Agent 定时调度扫描完成: 命中 {triggered} 个")
        return {"status": "success", "triggered": triggered, "checked_at": now.isoformat()}
    except Exception as e:
        logger.error(f"Agent 定时调度扫描失败: {e}")
        return {"status": "error", "error": str(e)}
