"""负反馈归因服务（spec Task 3）：忠实度 + 来源类型 + 次数 三元归因

对一条负面 ChatFeedback 做归因：
1. 来源定位：ChatFeedback.message_id → QARecord（同 message_id）。
2. 命中 QA 对：优先从 QARecord.source_chain 解析 qa_id；否则按 question 在
   QAPair 中匹配（knowledge_id 范围内优先）。命中 QA → 落到该 QA 对的 extra_meta；
   未命中 QA → 由 hit_documents/hit_chunks 定位 KnowledgeItem 归到文档。
3. 忠实度：命中 QA 时用 QAPair.answer 与 source_chunk(content) 复用
   qa_generator._faithfulness_score 计算；低分 → 归因 qa_error（QA 生成错），
   高分但用户仍点踩 → 归因 doc_issue（文档本身错），并把该 doc_issue 也标记到
   所属 KnowledgeItem。
4. 来源类型佐证：qa_type ∈ {auto, graph_confirm} 倾向 QA（qa_error）；
   manual 倾向文档（doc_issue）——用于微调忠实度阈值作为第二判据。
5. 次数阈值：按同一 question 聚合负面反馈次数 negative_count；≥2 才把
   review_tag 置为 needs_review（<2 时写 suggestions 但 review_tag 用具体归因标签）。
6. 审计留痕：写 ReviewActionRecord（item_type qa / document_issue，action attributed），
   复用 record_review_action_async。

仅写 extra_meta JSON 键，不改模型结构。
"""
import uuid

from sqlalchemy import select

from app.core.logging import logger


# 判定阈值/倾向与次数阈值
REVIEW_THRESHOLD = 2          # 同一 question 负面达到该次数才标记 needs_review
QA_ERROR_THRESHOLD = 0.5      # faithfulness 低于该值 → qa_error
MANUAL_QA_TYPES = {"manual"}                       # 来源类型：人工 QA 倾向文档问题
AUTO_QA_TYPES = {"auto", "graph_confirm"}          # 来源类型：自动/图谱确认倾向 QA 问题


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _is_negative(feedback) -> bool:
    """负面判定：显式点踩(is_helpful=False) 或低分(rating<=1)"""
    if feedback.is_helpful is False:
        return True
    if feedback.rating is not None and feedback.rating <= 1:
        return True
    return False


def _resolve_related_item_ids(qa) -> set:
    """从 QARecord(hit_documents/hit_chunks)解析关联 KnowledgeItem.id 集合"""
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


def _qa_id_from_source_chain(source_chain) -> uuid.UUID | None:
    """尝试从 source_chain 解析 qa 引用（不同数据形态兜底）"""
    if not isinstance(source_chain, dict):
        return None
    for key in ("qa_id", "qa_pair_id"):
        v = source_chain.get(key)
        if v:
            return _to_uuid(v if not isinstance(v, dict) else v.get("id"))
    for key in ("qa", "qa_pair"):
        v = source_chain.get(key)
        if isinstance(v, dict):
            qid = v.get("id") or v.get("qa_id")
            if qid:
                return _to_uuid(qid)
    for hit in source_chain.get("hits") or []:
        if isinstance(hit, dict):
            qid = hit.get("qa_id") or hit.get("qa_pair_id")
            if qid:
                return _to_uuid(qid)
    return None


# ==================== 数据定位 ====================

async def _resolve_related_qa(db, qa_record, knowledge_ids) -> "QAPair | None":
    """定位命中 QA 对：
    1) 先看 source_chain 是否有 qa_id 引用 → 直接 db.get(QAPair)；
    2) 否则按 question 在 QAPair 中匹配（deleted_at 过滤，知识条目范围内优先）。
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.knowledge import QAPair

    if qa_record is None:
        return None
    is_async = isinstance(db, AsyncSession)

    # 1) source_chain 引用
    qid = _qa_id_from_source_chain(qa_record.source_chain)
    if qid:
        try:
            res = db.get(QAPair, qid)
            if is_async:
                res = await res
            if res is not None and res.deleted_at is None:
                return res
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[attr] source_chain 解析 QA 失败 qid={qid}: {e}")

    # 2) question 匹配
    question = (qa_record.question or "").strip()
    if not question:
        return None
    kid_set = {_to_uuid(k) for k in knowledge_ids if _to_uuid(k)}
    try:
        # 精确匹配优先
        res = db.execute(
            select(QAPair).where(QAPair.deleted_at.is_(None), QAPair.question == question)
        )
        if is_async:
            res = await res
        exact = list(res.scalars().all())
        competencies = exact
        if not exact:
            # 模糊：包含匹配（库内 QA 对规模可控，全量扫描兜底）
            res = db.execute(select(QAPair).where(QAPair.deleted_at.is_(None)))
            if is_async:
                res = await res
            competencies = [
                qp for qp in res.scalars().all()
                if qp.question and (question in qp.question or qp.question in question)
            ]
        if not competencies:
            return None
        # 知识条目范围内优先，其次取题目最接近(最长)者
        competencies.sort(
            key=lambda qp: (qp.knowledge_id in kid_set, len(qp.question)),
            reverse=True,
        )
        return competencies[0]
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 按 question 定位 QA 失败: {e}")
        return None


async def _get_item(db, kid) -> "KnowledgeItem | None":
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.knowledge import KnowledgeItem

    is_async = isinstance(db, AsyncSession)
    try:
        res = db.get(KnowledgeItem, kid)
        if is_async:
            res = await res
        return res
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 读取 KnowledgeItem 失败 kid={kid}: {e}")
        return None


async def _get_chunk_content(db, source_chunk_id) -> str | None:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.knowledge import DocumentChunk

    if not source_chunk_id:
        return None
    is_async = isinstance(db, AsyncSession)
    try:
        res = db.get(DocumentChunk, source_chunk_id)
        if is_async:
            res = await res
        return res.content if res is not None else None
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 读取 chunk 失败 chunk_id={source_chunk_id}: {e}")
        return None


# ==================== 忠实度 ====================

def _compute_faithfulness(answer: str | None, chunk_content: str | None) -> float | None:
    """复用 qa_generator._faithfulness_score 计算答案对片段的忠实度。

    _faithfulness_score 仅依赖 self._char_bigrams（同样是纯实例方法但不访问实例状态），
    因此通过共享 QAGenerator 单例调用，避免重复初始化 jieba。
    """
    from app.rag.qa_generator import QAGenerator

    if not answer or not chunk_content:
        return None
    try:
        # 模块级单例：只初始化一次 jieba 词典
        global _QA_GENERATOR
        if _QA_GENERATOR is None:
            _QA_GENERATOR = QAGenerator()
        return _QA_GENERATOR._faithfulness_score(answer, chunk_content)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] faithfulness 计算失败: {e}")
        return None


_QA_GENERATOR = None


def _decide_attribution(faith: float | None, qa_type: str | None) -> str:
    """忠实度 + 来源类型第二判据 → 归因标签(qa_error / doc_issue)"""
    ftype = (qa_type or "").lower()
    thr = QA_ERROR_THRESHOLD
    if ftype in AUTO_QA_TYPES:
        thr -= 0.05
    elif ftype in MANUAL_QA_TYPES:
        thr += 0.05
    if faith is None:
        # 无法评分时退化为来源类型倾向
        return "qa_error" if ftype in AUTO_QA_TYPES or not ftype else "doc_issue"
    return "qa_error" if faith < thr else "doc_issue"


# ==================== 次数聚合 ====================

async def _aggregate_negative_count(db, question: str, knowledge_id=None, qa_id=None) -> int:
    """按同一 question 聚合负面反馈次数。

    knowledge_id/qa_id 保留为签名可选过滤，当前实现按 question 聚合（spec 首选）。
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.analytics import QARecord
    from app.models.chat import ChatFeedback

    question = (question or "").strip()
    if not question:
        return 1
    is_async = isinstance(db, AsyncSession)
    try:
        res = db.execute(
            select(QARecord.message_id).where(QARecord.question == question)
        )
        if is_async:
            res = await res
        msg_ids = [row[0] for row in res.all() if row[0]]
        if not msg_ids:
            return 1
        res = db.execute(select(ChatFeedback).where(ChatFeedback.message_id.in_(msg_ids)))
        if is_async:
            res = await res
        neg = [f for f in res.scalars().all() if _is_negative(f)]
        return len(neg)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 负面次数聚合失败: {e}")
        return 1


# ==================== 写 extra_meta ====================

async def _build_suggestion(db, feedback, qa_record) -> dict:
    """构造反馈者信息 suggestion（feedback_id/comment/user_id/user_name/employee_no/created_at）"""
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.user import User

    user_name = None
    employee_no = None
    if feedback.user_id:
        is_async = isinstance(db, AsyncSession)
        try:
            res = db.get(User, feedback.user_id)
            if is_async:
                res = await res
            if res is not None:
                user_name = res.display_name or res.username or None
                employee_no = res.employee_no or None
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[attr] 读取反馈者信息失败 uid={feedback.user_id}: {e}")
    if not user_name and qa_record is not None:
        user_name = qa_record.user_name
    return {
        "feedback_id": str(feedback.id),
        "comment": feedback.comment,
        "user_id": str(feedback.user_id) if feedback.user_id else None,
        "user_name": user_name,
        "employee_no": employee_no,
        "created_at": feedback.created_at.isoformat() if feedback.created_at else None,
    }


def _apply_meta(item, suggestion: dict, review_tag: str, initial: str, negative_count: int,
                mark_needs_review: bool) -> None:
    """把归因结果写入目标(item)的 extra_meta JSON（不改变模型结构）"""
    meta = dict(item.extra_meta or {})
    # suggestions（按 feedback_id 去重追加）
    suggestions = list(meta.get("negative_feedback_suggestions") or [])
    if suggestion and not any(
        isinstance(s, dict) and s.get("feedback_id") == suggestion.get("feedback_id")
        for s in suggestions
    ):
        suggestions.append(suggestion)
    meta["negative_feedback_suggestions"] = suggestions
    meta["negative_count"] = negative_count
    meta["initial_attribution"] = initial
    meta["review_tag"] = review_tag
    # 现有对条目的 needs_review 标记继续保持（Task9 行为不回退）
    if mark_needs_review:
        meta["needs_review"] = True
        # 治理工作台可见：复核状态置 pending
        cur_status = getattr(item, "review_status", None)
        if cur_status is not None:
            item.review_status = "pending"
    else:
        meta.setdefault("needs_review", bool(meta.get("needs_review")))
    item.extra_meta = meta


async def _record_attribution(db, item_type: str, item_id, attribution: str, feedback,
                              qa_type: str | None = None) -> None:
    """审计留痕：写 ReviewActionRecord（复用 record_review_action_async，失败仅告警）"""
    from app.services.review_actions import record_review_action_async

    note = f"负反馈三元归因: {attribution}"
    if qa_type:
        note += f" | source_type={qa_type}"
    try:
        await record_review_action_async(
            db,
            item_type=item_type,
            item_id=item_id,
            action="attributed",
            actor_id=feedback.user_id,
            note=note,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 归因留痕失败 item_type={item_type} item_id={item_id}: {e}")


# ==================== 主入口 ====================

async def attribute_negative_feedback(db, feedback: "ChatFeedback") -> dict:
    """负反馈三元归因主入口（async）。

    输入：一条负面 ChatFeedback。
    输出：归因结果 dict，含
      {feedback_id, message_id, qa_id, knowledge_ids, review_tag,
       initial_attribution, negative_count, attribution, review_records}。

    db 支持同步/异步 session（通过 isinstance(AsyncSession) 探测，同 feedback_task 模式）。
    命中结果写入 QAPair.extra_meta 与 KnowledgeItem.extra_meta，并写留痕；全程不回抛。
    """
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.analytics import QARecord
    from app.models.knowledge import QAPair

    result = {
        "feedback_id": str(feedback.id),
        "message_id": str(feedback.message_id) if feedback.message_id else None,
        "qa_id": None,
        "knowledge_ids": [],
        "review_tag": None,
        "initial_attribution": "doc_issue",
        "negative_count": 1,
        "attribution": "doc_issue",
        "review_records": [],
    }
    is_async = isinstance(db, AsyncSession)

    # 1) 来源定位：feedback.message_id → QARecord
    try:
        res = db.execute(select(QARecord).where(QARecord.message_id == feedback.message_id))
        if is_async:
            res = await res
        qa_record = res.scalar_one_or_none()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[attr] 负面反馈关联 QARecord 查询失败 id={feedback.id}: {e}")
        return result

    suggestion = await _build_suggestion(db, feedback, qa_record)
    knowledge_ids = _resolve_related_item_ids(qa_record)

    # 2) 命中 QA 对 + 归因
    qa = await _resolve_related_qa(db, qa_record, knowledge_ids)
    if qa is not None:
        result["qa_id"] = str(qa.id)
        qa_type = qa.qa_type
        chunk_content = await _get_chunk_content(db, qa.source_chunk_id)
        faith = _compute_faithfulness(qa.answer, chunk_content)
        attribution = _decide_attribution(faith, qa_type)
        result["initial_attribution"] = attribution
        result["attribution"] = attribution
        negative_count = await _aggregate_negative_count(db, qa.question, qa.knowledge_id, qa.id)
        result["negative_count"] = negative_count

        review_tag = "needs_review" if negative_count >= REVIEW_THRESHOLD else attribution
        result["review_tag"] = review_tag
        _apply_meta(qa, suggestion, review_tag, attribution, negative_count,
                    mark_needs_review=(negative_count >= REVIEW_THRESHOLD))
        db.add(qa)
        await _record_attribution(db, "qa", qa.id, attribution, feedback, qa_type)
        result["review_records"].append({"item_type": "qa", "item_id": str(qa.id), "action": "attributed"})
    else:
        # 未命中 QA → 归到文档（doc_issue）
        attribution = "doc_issue"
        result["initial_attribution"] = "doc_issue"
        result["attribution"] = "doc_issue"
        question = (qa_record.question if qa_record is not None else "") or feedback.comment or ""
        negative_count = await _aggregate_negative_count(db, question, None, None)
        result["negative_count"] = negative_count
        result["review_tag"] = "needs_review" if negative_count >= REVIEW_THRESHOLD else "doc_issue"

    # 3) 落 KnowledgeItem（doc_issue 场景 + 现有 needs_review 联动保留）
    for kid_raw in knowledge_ids:
        kid = _to_uuid(kid_raw)
        if not kid:
            continue
        item = await _get_item(db, kid)
        if item is None:
            continue
        _apply_meta(item, suggestion, result["review_tag"], result["initial_attribution"],
                    result["negative_count"], mark_needs_review=(result["negative_count"] >= REVIEW_THRESHOLD))
        db.add(item)
        await _record_attribution(db, "document_issue", kid, result["initial_attribution"], feedback)
        result["knowledge_ids"].append(str(kid))
        result["review_records"].append({
            "item_type": "document_issue",
            "item_id": str(kid),
            "action": "attributed",
        })

    logger.info(
        f"[attr] 负反馈归因完成 id={feedback.id} "
        f"initial={result['initial_attribution']} count={negative_count} "
        f"tag={result['review_tag']} qa={result['qa_id']} items={result['knowledge_ids']}"
    )
    return result