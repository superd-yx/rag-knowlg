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
import uuid

from sqlalchemy import select

from app.core.logging import logger
from app.models.analytics import QARecord
from app.models.chat import ChatFeedback, ChatMessage
from app.models.knowledge import KnowledgeItem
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


def _is_negative(feedback: ChatFeedback) -> bool:
    """判定反馈是否负面（显式负向标记）

    chat_feedbacks 的 category 值域为 missing|retrieval_failed|generation_error|permission，
    均不直接表达「内容错误/不相关」。故负面判定采用显式负向标记：
    - is_helpful=False（点踩）
    - 或评分 rating 较低（<= 1，5 分制）
    """
    if feedback.is_helpful is False:
        return True
    if feedback.rating is not None and feedback.rating <= 1:
        return True
    return False


def _resolve_related_knowledge_ids(qa: "QARecord | None") -> set:
    """从 QARecord（命中文档/命中切片）解析关联的 KnowledgeItem.id 集合"""
    ids: set = set()
    if qa is None:
        return ids
    for doc in qa.hit_documents or []:
        if doc.get("item_id"):
            ids.add(doc["item_id"])
    for ch in qa.hit_chunks or []:
        k = ch.get("item_id") or ch.get("knowledge_id")
        if k:
            ids.add(k)
    return ids


def _apply_needs_review(item) -> None:
    """给知识条目写待复核标记（extra_meta.needs_review=true + review_status=pending）"""
    meta = dict(item.extra_meta or {})
    meta["needs_review"] = True
    # 治理维度：复核状态置 pending，便于治理工作台可见
    item.review_status = "pending"
    item.extra_meta = meta


def run_mark_related_assets_needs_review(db, feedback: ChatFeedback) -> list[str]:
    """负面反馈联动（同步入口）：后端接入用 asyncio.run 单次驱动即可

    Args:
        db: 同步 session
        feedback: 已归类（或待归类）的 ChatFeedback 记录

    Returns:
        已标记的知识条目 id 列表（便于日志/测试断言）
    """
    import asyncio

    return asyncio.run(mark_related_assets_needs_review(db, feedback))


async def mark_related_assets_needs_review(db, feedback: ChatFeedback) -> list[str]:
    """负面反馈联动：把关联知识资产标记为需复核（extra_meta.needs_review=true）

    Task 9 自动发布防污染治理：常规低风险反馈分类流程中，对负面反馈所命中的
    知识条目写待复核标记，提醒人工复核可回退/下架污染向量。

    关联方式：feedback.message_id → QARecord（同 message_id）→ hit_documents[].item_id
    及 hit_chunks[].item_id/ knowledge_id → KnowledgeItem.id。

    支持同步/异步 session（通过 isinstance 探测 AsyncSession）：
    - 生产 celery 任务走 sync_session_scope；测试/异步上下文访问 AsyncSession 亦可。
    为降低耦合与风险，采用最小实现：仅写 extra_meta.needs_review=true + 日志，
    不依赖 review_queue 等重型治理队列（如需进队列，可在此扩展调用 review_queue）。
    未找到关联资产则跳过；全程 try/except 不回抛，不阻断原分类流程。

    Returns:
        已标记的知识条目 id 列表（便于日志/测试断言）
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    is_async = isinstance(db, AsyncSession)
    try:
        result = db.execute(select(QARecord).where(QARecord.message_id == feedback.message_id))
        if is_async:
            result = await result
        qa = result.scalar_one_or_none()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[feedback] 负面反馈关联查询失败 id={feedback.id}: {e}")
        return []

    knowledge_ids = _resolve_related_knowledge_ids(qa)
    marked: list[str] = []
    for kid_raw in knowledge_ids:
        try:
            # 归一化主键为 UUID（hit_documents[].item_id 可能是 str）
            if isinstance(kid_raw, uuid.UUID):
                kid = kid_raw
            else:
                kid = uuid.UUID(str(kid_raw))
            item = db.get(KnowledgeItem, kid)
            if is_async:
                item = await item
            if item is None:
                continue
            _apply_needs_review(item)
            db.add(item)
            marked.append(str(kid))
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[feedback] 负面反馈标记资产失败 item_id={kid_raw}: {e}")
    if marked:
        logger.info(f"[feedback] 负面反馈 id={feedback.id} 已标记 {len(marked)} 个资产 needs_review")
    return marked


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
        # Task 9: 负面反馈联动复核——对负面反馈标记关联资产 needs_review（不回抛）
        try:
            if _is_negative(fb):
                run_mark_related_assets_needs_review(db, fb)
                # spec Task 3: 负面反馈三元归因（忠实度+来源类型+次数），落到 QA 对 + 知识条目
                from app.services.feedback_attribution import attribute_negative_feedback

                attr_result = asyncio.run(attribute_negative_feedback(db, fb))
                if attr_result:
                    db.flush()
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[feedback] 负面反馈联动处理失败 id={fb.id}: {e}")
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
