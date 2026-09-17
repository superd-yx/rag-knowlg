"""feedback_task 负面反馈联动复核单元测试（Task 9 自动发布防污染）

覆盖：
- 负面反馈（is_helpful=False）→ 关联 KnowledgeItem 置 extra_meta.needs_review=true 且 review_status=pending
- 非负面反馈 → 不改动关联资产
- 无关联资产（QARecord 未命中）→ 跳过、无改动
"""
import uuid

import pytest
from sqlalchemy import select

from app.models.analytics import QARecord
from app.models.chat import ChatFeedback
from app.models.knowledge import KnowledgeItem
from app.workers.feedback_task import _is_negative, mark_related_assets_needs_review

from tests.unit.test_governance_helpers import seed_knowledge_item, seed_tenant_kb, TENANT_ID


async def _make_feedback(test_db, *, is_helpful: bool, message_id, item_id) -> ChatFeedback:
    qa = QARecord(
        message_id=message_id,
        question="测试问题",
        hit_documents=[{"item_id": str(item_id), "title": "t", "version": 1}],
    )
    fb = ChatFeedback(message_id=message_id, user_id=TENANT_ID, is_helpful=is_helpful)
    test_db.add_all([qa, fb])
    await test_db.flush()
    return fb


async def test_negative_feedback_marks_related_asset(test_db):
    """负面反馈（点踩）→ 关联知识条目 needs_review 置位"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    message_id = uuid.uuid4()

    fb = await _make_feedback(test_db, is_helpful=False, message_id=message_id, item_id=item_id)
    assert _is_negative(fb) is True

    marked = await mark_related_assets_needs_review(test_db, fb)
    assert str(item_id) in marked

    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    assert item.extra_meta.get("needs_review") is True
    assert item.review_status == "pending"


async def test_rating_low_treated_as_negative(test_db):
    """评分低（rating<=1）也判为负面"""
    fb = ChatFeedback(message_id=uuid.uuid4(), user_id=TENANT_ID, rating=1)
    assert _is_negative(fb) is True


async def test_non_negative_feedback_no_change(test_db):
    """非负面反馈 → 不加 needs_review、不置 review_status"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    message_id = uuid.uuid4()

    fb = await _make_feedback(test_db, is_helpful=True, message_id=message_id, item_id=item_id)
    assert _is_negative(fb) is False

    # 复现 classify 循环的守卫：仅负面反馈才触发联动
    if _is_negative(fb):
        await mark_related_assets_needs_review(test_db, fb)

    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    assert item.extra_meta.get("needs_review") is not True
    assert item.review_status in ("none", "admission")


async def test_no_related_asset_skips(test_db):
    """无关联资产（QARecord 未命中文档）→ 标记函数跳过，返回空列表"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    message_id = uuid.uuid4()

    # QARecord 命中空文档列表 → knowledge_ids 为空
    qa = QARecord(message_id=message_id, question="q", hit_documents=[], hit_chunks=[])
    fb = ChatFeedback(message_id=message_id, user_id=TENANT_ID, is_helpful=False)
    test_db.add_all([qa, fb])
    await test_db.flush()

    marked = await mark_related_assets_needs_review(test_db, fb)
    assert marked == []

    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    assert item.extra_meta.get("needs_review") is not True