"""数据分析异步任务"""
import json
import os
from datetime import datetime, timedelta, date
from pathlib import Path

from sqlalchemy import func, delete

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger
from app.models.knowledge import KnowledgeItem, QAPair
from app.models.chat import ChatSession, ChatMessage, ChatFeedback
from app.models.skill import SkillExecution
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


# QLoRA 微调数据导出配置
_LORA_OUTPUT_DIR = Path(__file__).resolve().parents[3] / "data" / "lora_training"
_MAX_INSTRUCTION_LEN = 2000  # 指令（用户输入）最大字符数
_MAX_OUTPUT_LEN = 4000       # 输出（模型回答）最大字符数


@celery_app.task(name="export_lora_training_data")
def export_lora_training_data_task(days: int = 30):
    """导出 QLoRA 微调训练数据：点赞问答 + 优质 QA 对 + 成功技能执行

    数据来源（均为"高质量"标注）：
    1. chat_messages：用户点赞（is_helpful=true 或 rating>=4）的 assistant 回答及其 user 问题
    2. qa_pairs：quality_score >= 0.8 的优质 QA 对
    3. skill_executions：status=success 且字数合规的输入/输出

    输出：data/lora_training/{YYYYMMDD}.jsonl
    每条格式：{"instruction": 指令, "input": "", "output": 期望输出}（对齐 QLoRA 微调数据规范）
    由 celery-beat 每日触发，或 POST /ops/lora/export 手动触发。
    """
    logger.info(f"开始导出 QLoRA 训练数据（近 {days} 天）")
    try:
        since = datetime.now() - timedelta(days=days)
        records: list = []
        seen: set = set()
        stat = {"liked_chat": 0, "qa_pairs": 0, "skill_executions": 0}

        def _add(instruction: str, output: str, source: str) -> None:
            instruction = (instruction or "").strip()
            output = (output or "").strip()
            if not instruction or not output:
                return
            if len(instruction) < 5 or len(output) < 5:
                return
            if len(instruction) > _MAX_INSTRUCTION_LEN or len(output) > _MAX_OUTPUT_LEN:
                return
            key = (instruction[:200], output[:200])
            if key in seen:
                return
            seen.add(key)
            records.append({
                "instruction": instruction,
                "input": "",
                "output": output,
            })
            stat[source] = stat.get(source, 0) + 1

        with sync_session_scope() as db:
            # 1. 点赞的 assistant 回答 → 回溯同 session 前一条 user 消息
            liked_messages = (
                db.query(ChatMessage, ChatFeedback)
                .join(ChatFeedback, ChatFeedback.message_id == ChatMessage.id)
                .filter(ChatMessage.role == "assistant")
                .filter(
                    (ChatFeedback.is_helpful.is_(True)) | (ChatFeedback.rating >= 4)
                )
                .filter(ChatFeedback.created_at >= since)
                .all()
            )
            for msg, _fb in liked_messages:
                prev_user = (
                    db.query(ChatMessage)
                    .filter(
                        ChatMessage.session_id == msg.session_id,
                        ChatMessage.role == "user",
                        ChatMessage.created_at < msg.created_at,
                    )
                    .order_by(ChatMessage.created_at.desc())
                    .first()
                )
                if prev_user:
                    _add(prev_user.content, msg.content, "liked_chat")

            # 2. 优质 QA 对
            qa_pairs = (
                db.query(QAPair)
                .filter(QAPair.quality_score >= 0.8, QAPair.created_at >= since)
                .all()
            )
            for qa in qa_pairs:
                _add(qa.question, qa.answer, "qa_pairs")

            # 3. 成功技能执行
            executions = (
                db.query(SkillExecution)
                .filter(
                    SkillExecution.status == "success",
                    SkillExecution.created_at >= since,
                )
                .all()
            )
            for ex in executions:
                _add(ex.input_text, ex.output_text, "skill_executions")

        if not records:
            logger.info(f"QLoRA 导出完成: 近 {days} 天无符合条件的数据")
            return {"status": "success", "exported": 0, "output_file": None}

        # 写 jsonl
        _LORA_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        output_file = _LORA_OUTPUT_DIR / f"{date.today().strftime('%Y%m%d')}.jsonl"
        with open(output_file, "w", encoding="utf-8") as f:
            for rec in records:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")

        logger.info(f"QLoRA 导出完成: {len(records)} 条 -> {output_file}")
        return {
            "status": "success",
            "exported": len(records),
            "output_file": str(output_file),
            "sources": stat,
        }
    except Exception as e:
        logger.error(f"QLoRA 导出失败: {e}")
        return {"status": "error", "error": str(e)}
