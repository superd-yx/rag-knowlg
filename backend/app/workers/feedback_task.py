"""P2-10 (Task 16) 反馈自动归类任务

对 chat_feedbacks 中 category 为空的记录自动归类：
- permission:       答案提示权限不足/无权访问
- retrieval_failed: 答案明确"未检索到"或知识问答但零命中文档
- generation_error: 答案为空/生成异常/服务错误
- missing:          其他（知识缺失兜底）

规则基于 assistant 消息 content + QARecord（hit_documents/intent_route）启发式判定，
归类结果写回 chat_feedbacks.category，供效果量化运营闭环（健康度仪表盘/ROI）使用。

触发：
- celery-beat 每小时整点
- 也可由反馈提交接口同步触发单条归类
"""
from sqlalchemy import select

from app.core.logging import logger
from app.models.analytics import QARecord
from app.models.chat import ChatFeedback, ChatMessage
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope

PERMISSION_KEYWORDS = ["权限不足", "无权访问", "没有权限", "无权查看", "权限不够"]
RETRIEVAL_FAIL_KEYWORDS = [
    "未找到相关", "未检索到", "暂无相关", "没有检索到", "未找到文档",
    "未在知识库中", "没有找到相关资料", "无法从知识库中检索",
]
GENERATION_ERROR_KEYWORDS = ["生成失败", "服务异常", "出错了", "系统繁忙", "generate failed", "generation failed"]


def classify_single(feedback: ChatFeedback, message: ChatMessage, qa: QARecord | None) -> str:
    """对单条反馈做启发式归类"""
    content = (message.content or "").strip().lower()
    if any(k in content for k in PERMISSION_KEYWORDS):
        return "permission"
    if any(k in content for k in GENERATION_ERROR_KEYWORDS) or not content:
        return "generation_error"
    if any(k in content for k in RETRIEVAL_FAIL_KEYWORDS):
        return "retrieval_failed"
    # 知识问答类：无命中文档 → 检索失败
    if qa is not None:
        if qa.intent_route == "knowledge_qa" and not (qa.hit_documents or qa.hit_chunks):
            return "retrieval_failed"
    return "missing"


def _classify_batch(db, batch_size: int = 200) -> int:
    """处理一批未归类反馈，返回处理条数"""
    rows = (
        db.execute(
            select(ChatFeedback)
            .where(ChatFeedback.category.is_(None))
            .order_by(ChatFeedback.created_at.asc())
            .limit(batch_size)
        )
        .scalars()
        .all()
    )
    if not rows:
        return 0
    msg_ids = {r.message_id for r in rows}
    messages = {m.id: m for m in db.execute(select(ChatMessage).where(ChatMessage.id.in_(msg_ids))).scalars()}
    qa_map = {
        q.message_id: q
        for q in db.execute(select(QARecord).where(QARecord.message_id.in_(msg_ids))).scalars()
    }
    count = 0
    for fb in rows:
        msg = messages.get(fb.message_id)
        if msg is None:
            # 消息已不存在，按缺失兜底，避免反复扫描
            fb.category = "missing"
        else:
            fb.category = classify_single(fb, msg, qa_map.get(fb.message_id))
        count += 1
    db.commit()
    return count


@celery_app.task(name="classify_feedback")
def classify_feedback_task(batch_size: int = 200) -> dict:
    """未归类反馈自动归类（每小时整点调度）"""
    total_processed = 0
    with sync_session_scope() as db:
        try:
            while True:
                n = _classify_batch(db, batch_size=batch_size)
                total_processed += n
                if n < batch_size:
                    break
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[feedback] 反馈归类任务失败: {e}")
            db.rollback()
    logger.info(f"[feedback] 反馈归类完成，共处理 {total_processed} 条")
    return {"processed": total_processed}
