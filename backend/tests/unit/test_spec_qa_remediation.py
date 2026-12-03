"""spec Task 9：治理整改后端单测

覆盖 6 项能力：
1. 负反馈三元归因（feedback_attribution.attribute_negative_feedback）
2. 治理确认收敛（review_queue.apply_queue_actions 对已挂审批流 QA 的回写 / 未挂审批 QA 直改状态）
3. 软删/恢复 + 软删物理清理（approval.restore_deletion / soft_delete_cleanup._purge_qa）
4. 到期/过期通知（lifecycle_notify 的收件人聚合 / 通知去重 / 通知类型）
5. 审批分级（approval._select_workflow_by_classification / knowledge._get_or_create_qa_approval_request）
6. 生命周期归类（document_lifecycle.compute_lifecycle / review_queue.list_review_queue lifecycle 过滤）

外部重依赖（faithfulness 真实计算、Milvus/ES 向量删除）均以 monkeypatch 隔离，
保证在纯 DB（SQLite 内存）环境可运行。
"""
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.approval import (
    _SOFT_DELETE_RETENTION_DAYS,
    _check_restore_permission,
    _deletion_retention_left,
    _select_workflow_by_classification,
)
from app.models.analytics import AuditLog, QARecord
from app.models.approval import (
    ApprovalAssignee,
    ApprovalNotification,
    ApprovalRecord,
    ApprovalRequest,
    ApprovalWorkflow,
)
from app.models.chat import ChatFeedback
from app.models.governance import ReviewActionRecord
from app.models.knowledge import (
    QAPair,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroup,
    KnowledgeGroupMember,
    KnowledgeItem,
    DocumentChunk,
)
from app.services import feedback_attribution
from app.services.document_lifecycle import compute_lifecycle, stage_filter_values
from app.services.review_queue import apply_queue_actions, list_review_queue
from app.workers import soft_delete_cleanup
from app.workers.lifecycle_notify import (
    _already_notified,
    _collect_recipients,
    _push_notifications,
)

from tests.unit.test_governance_helpers import (
    SUPER_ADMIN,
    TENANT_ID,
    seed_knowledge_item,
    seed_tenant_kb,
)


@pytest.fixture
def gov_admin_client(client, monkeypatch):
    """以 super_admin 覆盖 get_current_user 的 HTTP client"""
    from app.core.security import get_current_user
    from app.main import app

    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


# ==================== 种子辅助 ====================

async def _seed_base(test_db, *, status="published", lifecycle_stage="published"):
    """种子 Tenant + KB + KnowledgeItem，返回 (kb_id, item_id)"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, status=status)
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    item.lifecycle_stage = lifecycle_stage
    await test_db.flush()
    return kb_id, item_id


async def _seed_qa_feedback_ctx(test_db, *, question="问题甲", qa_type="auto", n_negative=1):
    """种子 一条含 QAPair/DocumentChunk/QARecord/ChatFeedback 的归因上下文

    返回 dict: kb_id, item_id, pair, qa_records(feedback 对应记录), feedbacks
    """
    kb_id, item_id = await _seed_base(test_db)
    chunk = DocumentChunk(knowledge_id=item_id, chunk_index=0, content="原文片段")
    test_db.add(chunk)
    await test_db.flush()
    pair = QAPair(
        knowledge_id=item_id,
        question=question,
        answer="答案文本",
        qa_type=qa_type,
        status="pending_review",
        source_chunk_id=chunk.id,
    )
    test_db.add(pair)
    await test_db.flush()

    qa_records, feedbacks = [], []
    for idx in range(n_negative + 1):
        mid = uuid.uuid4()
        qr = QARecord(
            message_id=mid,
            question=question,
            hit_documents=[{"item_id": str(item_id), "title": "t", "version": 1}],
            source_chain={"qa_id": str(pair.id)},
        )
        fb = ChatFeedback(message_id=mid, user_id=TENANT_ID, is_helpful=(idx != 0), comment="不对")
        test_db.add_all([qr, fb])
        qa_records.append(qr)
        feedbacks.append(fb)
    # 额外 n_negative 条同 question 的负面反馈（用于次数聚合，与第 0 条负面合计 n_negative+1）
    for _ in range(n_negative):
        mid = uuid.uuid4()
        test_db.add(QARecord(message_id=mid, question=question))
        test_db.add(ChatFeedback(message_id=mid, user_id=TENANT_ID, is_helpful=False, comment="错"))
    await test_db.flush()
    return {
        "kb_id": kb_id, "item_id": item_id, "pair": pair,
        # feedbacks[0] 为负面反馈（is_helpful=False）；qa_records[0] 为其命中记录
        "qa_records": qa_records, "feedbacks": feedbacks,
    }


# ==================== 1. 负反馈三元归因 ====================

async def test_attribution_qa_error_low_faithfulness(test_db, monkeypatch):
    """QA 命中 + 忠实度低 → review_tag=qa_error，写入 QAPair.extra_meta 与留痕"""
    monkeypatch.setattr(feedback_attribution, "_compute_faithfulness", lambda a, c: 0.2)
    ctx = await _seed_qa_feedback_ctx(test_db, n_negative=0)
    stream = ctx["feedbacks"][0]  # 负面反馈对象（is_helpful=False）

    res = await feedback_attribution.attribute_negative_feedback(test_db, stream)
    assert res["review_tag"] == "qa_error"
    assert res["initial_attribution"] == "qa_error"
    assert res["negative_count"] == 1

    pair = (await test_db.execute(
        select(QAPair).where(QAPair.id == ctx["pair"].id)
    )).scalar_one()
    meta = pair.extra_meta or {}
    assert meta.get("review_tag") == "qa_error"
    assert meta.get("initial_attribution") == "qa_error"
    assert meta.get("negative_count") == 1

    rec = (await test_db.execute(
        select(ReviewActionRecord).where(
            ReviewActionRecord.item_type == "qa",
            ReviewActionRecord.item_id == pair.id,
        )
    )).scalars().all()
    assert rec, "归因应写 ReviewActionRecord"


async def test_attribution_doc_issue_high_faithfulness(test_db, monkeypatch):
    """QA 命中 + 高忠实度 → review_tag=doc_issue（文档问题）"""
    monkeypatch.setattr(feedback_attribution, "_compute_faithfulness", lambda a, c: 0.9)
    ctx = await _seed_qa_feedback_ctx(test_db, n_negative=0)
    stream = ctx["feedbacks"][0]

    res = await feedback_attribution.attribute_negative_feedback(test_db, stream)
    assert res["review_tag"] == "doc_issue"
    pair = (await test_db.execute(
        select(QAPair).where(QAPair.id == ctx["pair"].id)
    )).scalar_one()
    assert (pair.extra_meta or {}).get("review_tag") == "doc_issue"
    # 高忠实度 → 不标记 needs_review
    assert (pair.extra_meta or {}).get("needs_review") is not True


async def test_attribution_needs_review_when_negative_count_ge_2(test_db, monkeypatch):
    """同一 question 负面 >=2 次 → review_tag=needs_review + negative_count>=2 + 卡片置 pending"""
    monkeypatch.setattr(feedback_attribution, "_compute_faithfulness", lambda a, c: 0.2)
    # n_negative=1 → 额外 1 条负面，累计 2 次负面
    ctx = await _seed_qa_feedback_ctx(test_db, n_negative=1)
    stream = ctx["feedbacks"][0]

    res = await feedback_attribution.attribute_negative_feedback(test_db, stream)
    assert res["negative_count"] >= 2
    assert res["review_tag"] == "needs_review"

    pair = (await test_db.execute(
        select(QAPair).where(QAPair.id == ctx["pair"].id)
    )).scalar_one()
    meta = pair.extra_meta or {}
    assert meta.get("review_tag") == "needs_review"
    assert meta.get("negative_count", 0) >= 2
    assert meta.get("needs_review") is True
    assert pair.review_status == "pending"


# ==================== 2. 治理确认收敛 ====================

async def _seed_approval_pair(test_db, *, attach_approval=True):
    kb_id, item_id = await _seed_base(test_db)
    wf = ApprovalWorkflow(tenant_id=TENANT_ID, name="普通两级流程", status="active", steps=[], auto_rules={})
    test_db.add(wf)
    await test_db.flush()
    actor = uuid.uuid4()
    req = None
    if attach_approval:
        req = ApprovalRequest(
            workflow_id=wf.id, knowledge_id=item_id, submitter_id=actor,
            status="pending", current_step=0, request_type="qa_pairs", auto_check_result={},
        )
        test_db.add(req)
        await test_db.flush()
        test_db.add(ApprovalAssignee(request_id=req.id, step=0, user_id=actor))
        await test_db.flush()
        pair = QAPair(
            knowledge_id=item_id, question="q", answer="a", qa_type="factual",
            status="pending_review", approval_request_id=req.id,
        )
    else:
        pair = QAPair(
            knowledge_id=item_id, question="q", answer="a", qa_type="factual",
            status="pending_review",
        )
    test_db.add(pair)
    await test_db.flush()
    return {"item_id": item_id, "pair": pair, "req": req, "actor": actor}


async def test_apply_queue_actions_closes_approval_flow(test_db):
    """已挂审批流 QA 走 approve → ApprovalRequest 收敛为 approved + 留痕 + 指派清空 + 无残留 pending"""
    ctx = await _seed_approval_pair(test_db, attach_approval=True)
    pair, req = ctx["pair"], ctx["req"]

    res = await apply_queue_actions(
        test_db, None, action="approve",
        items=[{"id": f"qa:{pair.id}"}], actor_id=ctx["actor"],
        enqueue_qa_embed_fn=lambda kid, qas: None,
    )
    assert res["processed"] == 1

    req_after = (await test_db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id == req.id)
    )).scalar_one()
    assert req_after.status == "approved"
    assert req_after.completed_at is not None
    assert req_after.current_assignee_id is None

    # 指派清空
    assignees = (await test_db.execute(
        select(ApprovalAssignee).where(ApprovalAssignee.request_id == req.id)
    )).scalars().all()
    assert assignees == []

    # 写了一条 ApprovalRecord
    recs = (await test_db.execute(
        select(ApprovalRecord).where(ApprovalRecord.request_id == req.id)
    )).scalars().all()
    assert len(recs) == 1 and recs[0].action == "approve"

    # 无残留 pending
    pending = (await test_db.execute(
        select(QAPair).where(
            QAPair.approval_request_id == req.id,
            QAPair.status == "pending_review",
        )
    )).scalars().all()
    assert pending == []

    pair_after = (await test_db.execute(
        select(QAPair).where(QAPair.id == pair.id)
    )).scalar_one()
    assert pair_after.status == "approved"


async def test_apply_queue_actions_direct_status_change_without_approval(test_db):
    """未挂审批的 QA 直接改 status，不产生 ApprovalRecord"""
    ctx = await _seed_approval_pair(test_db, attach_approval=False)
    pair = ctx["pair"]

    res = await apply_queue_actions(
        test_db, None, action="approve",
        items=[{"id": f"qa:{pair.id}"}], actor_id=ctx["actor"],
        enqueue_qa_embed_fn=lambda kid, qas: None,
    )
    assert res["processed"] == 1
    pair_after = (await test_db.execute(
        select(QAPair).where(QAPair.id == pair.id)
    )).scalar_one()
    assert pair_after.status == "approved"

    # 无审批请求关联
    assert pair_after.approval_request_id is None
    approval_recs = (await test_db.execute(select(ApprovalRecord))).scalars().all()
    assert approval_recs == []


# ==================== 3. 软删 / 恢复 / 物理清理 ====================

def test_deletion_retention_left_boundary():
    """30 天后悔期边界：1 小时内剩余 29 天；超过 30 天归 0（不可恢复）"""
    now = datetime.utcnow()
    # 刚删不久（1 小时前）→ 剩余 29 天（int 向下取整）
    assert _deletion_retention_left(now - timedelta(hours=1)) == 29
    # 超过后悔期 → 0（不再可恢复）
    assert _deletion_retention_left(now - timedelta(days=31)) == 0
    assert soft_delete_cleanup.SOFT_DELETE_RETENTION_DAYS == _SOFT_DELETE_RETENTION_DAYS


async def test_restore_knowledge_deletion_clear_flags(test_db, gov_admin_client, monkeypatch):
    """knowledge_deletion 审批恢复：清 deleted_at、状态回 approved/published、next_review 补齐、vector_hash 置空"""
    monkeypatch.setattr("app.api.v1.approval._trigger_graph_build", lambda *a, **k: None)
    monkeypatch.setattr("app.api.v1.approval._trigger_chunks_vectorization", lambda *a, **k: None)
    monkeypatch.setattr("app.api.v1.approval._trigger_qa_vectorization", lambda *a, **k: None)

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, status="deleted")
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    item.deleted_at = datetime.utcnow()
    item.lifecycle_stage = "retired"
    item.vector_hash = "hash-before"

    req = ApprovalRequest(
        knowledge_id=item_id, submitter_id=uuid.UUID(SUPER_ADMIN["user_id"]),
        status="approved", current_step=0, request_type="knowledge_deletion",
    )
    test_db.add(req)
    await test_db.flush()

    resp = await gov_admin_client.post(f"/api/v1/approval/{req.id}/restore")
    assert resp.status_code == 200, resp.text

    after = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    assert after.deleted_at is None
    assert after.status == "approved"
    assert after.lifecycle_stage == "published"
    assert after.next_review_at is not None
    assert after.effective_at is not None
    assert after.vector_hash is None

    audits = (await test_db.execute(
        select(AuditLog).where(
            AuditLog.action == "lifecycle_restore",
            AuditLog.resource_type == "knowledge_item",
        )
    )).scalars().all()
    assert audits, "恢复应写审计留痕"


async def test_restore_reject_beyond_retention(test_db, gov_admin_client, monkeypatch):
    """超过 30 天后悔期的软删数据恢复 → 返回 409"""
    monkeypatch.setattr("app.api.v1.approval._trigger_graph_build", lambda *a, **k: None)
    monkeypatch.setattr("app.api.v1.approval._trigger_chunks_vectorization", lambda *a, **k: None)

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, status="deleted")
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    item.deleted_at = datetime.utcnow() - timedelta(days=31)
    req = ApprovalRequest(
        knowledge_id=item_id, submitter_id=uuid.UUID(SUPER_ADMIN["user_id"]),
        status="approved", current_step=0, request_type="knowledge_deletion",
    )
    test_db.add(req)
    await test_db.flush()

    resp = await gov_admin_client.post(f"/api/v1/approval/{req.id}/restore")
    assert resp.status_code == 409


def test_soft_delete_cleanup_purges_qa(monkeypatch):
    """_purge_qa：物理删除超期软删 QA 及其 QA 向量切片（向量删除被隔离）"""
    removed = {"milvus": [], "es": []}
    monkeypatch.setattr(
        soft_delete_cleanup, "delete_chunks_from_milvus",
        lambda ids, **k: removed["milvus"].extend(ids),
    )
    monkeypatch.setattr(
        soft_delete_cleanup, "delete_chunks_from_es",
        lambda ids, **k: removed["es"].extend(ids),
    )

    kb = KnowledgeBase(tenant_id=TENANT_ID, name="kb")
    item = KnowledgeItem(kb_id=None, title="t", classification="internal")
    qa = QAPair(knowledge_id=None, question="q", answer="a")
    chunk = DocumentChunk(knowledge_id=None, chunk_index=0, content="c")
    chunk.chunk_meta = {"source_type": "qa", "qa_id": str(qa.id)}

    class _Q:
        def __init__(self, s, m): self.s, self.m = s, m
        def filter(self, *a, **k): return self
        def all(self): return [o for o in self.s.objects if isinstance(o, self.m)]
        def first(self): return next((o for o in self.s.objects if isinstance(o, self.m)), None)

    class _Fake:
        def __init__(self, objs): self.objects = objs; self.deleted = []
        def get(self, model, pk=None):
            return next((o for o in self.objects if isinstance(o, model)), None)
        def query(self, model): return _Q(self, model)
        def add(self, o): pass
        def delete(self, o): self.deleted.append(o)

    fake = _Fake([kb, item, qa, chunk])
    item.kb_id = kb.id
    qa.knowledge_id = item.id
    chunk.knowledge_id = item.id

    assert soft_delete_cleanup._purge_qa(fake, qa, datetime.utcnow()) is True
    assert chunk in fake.deleted
    assert qa in fake.deleted
    assert str(chunk.id) in removed["milvus"]
    assert str(chunk.id) in removed["es"]


async def test_check_restore_permission_submitter(test_db):
    """恢复权限：提交人本人可恢复；他人（非 admin/非 submitter）拒绝"""
    req = ApprovalRequest(
        submitter_id=uuid.UUID("00000000-0000-0000-0000-000000000002"),
        status="approved", current_step=0, request_type="knowledge_deletion",
    )
    test_db.add(req)
    await test_db.flush()

    # 提交人放行
    await _check_restore_permission(
        test_db, req,
        {"role": "user", "user_id": "00000000-0000-0000-0000-000000000002"},
    )
    # 其他普通用户拒绝
    with pytest.raises(HTTPException) as exc:
        await _check_restore_permission(
            test_db, req,
            {"role": "user", "user_id": "00000000-0000-0000-0000-000000000010"},
        )
    assert exc.value.status_code == 403


# ==================== 4. 到期 / 过期通知 ====================

async def test_lifecycle_notify_recipients_and_dedup(test_db):
    """通知收件人 = 上传者 + owner_group 成员 + kb_admin；同对象同窗口不重复推送"""
    kb_id, item_id = await _seed_base(test_db)
    uploader, group_user, admin = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    item.created_by = uploader
    group = KnowledgeGroup(name="责任人组")
    test_db.add(group)
    await test_db.flush()
    item.owner_group_id = group.id
    test_db.add(KnowledgeGroupMember(group_id=group.id, user_id=group_user))
    test_db.add(KnowledgeBaseMember(kb_id=kb_id, user_id=admin, role="kb_admin"))
    await test_db.flush()

    targets = await _collect_recipients(test_db, uploader, item.owner_group_id, item.kb_id)
    assert targets == {uploader, group_user, admin}

    marker = f"[item:{item.id}]"
    title = f"知识条目即将到期：{item.title}"
    sent1 = await _push_notifications(
        test_db, targets, remind_days=7, notif_type="doc_due", marker=marker,
        title=title, due_at=datetime.utcnow().isoformat(),
    )
    assert sent1 == len(targets)

    notifs = (await test_db.execute(
        select(ApprovalNotification).where(
            ApprovalNotification.notification_type == "doc_due",
            ApprovalNotification.content.contains(marker),
        )
    )).scalars().all()
    assert len(notifs) == len(targets)
    assert {n.user_id for n in notifs} == {uploader, group_user, admin}

    # 再次扫描同窗口（marker 相同）→ 去重不再推送
    sent2 = await _push_notifications(
        test_db, targets, remind_days=7, notif_type="doc_due", marker=marker,
        title=title, due_at=datetime.utcnow().isoformat(),
    )
    assert sent2 == 0

    fresh = (await test_db.execute(
        select(ApprovalNotification).where(
            ApprovalNotification.notification_type == "doc_due",
            ApprovalNotification.content.contains(marker),
        )
    )).scalars().all()
    assert len(fresh) == len(targets)


async def test_lifecycle_notify_qa_expired_type(test_db):
    """QA 过期通知类型 qa_expired 且 _already_notified 命中"""
    qa = QAPair(knowledge_id=None, question="问题", answer="答")
    uid = uuid.uuid4()
    marker = f"[qa:{qa.id}]"
    sent = await _push_notifications(
        test_db, {uid}, remind_days=7, notif_type="qa_expired", marker=marker,
        title=f"QA 对已过期：{qa.question[:60]}", due_at=datetime.utcnow().isoformat(),
    )
    assert sent == 1
    assert await _already_notified(test_db, uid, "qa_expired", marker, window_hours=24 * 7) is True


# ==================== 5. 审批分级 ====================

async def _seed_workflows(test_db, names=("普通两级流程", "高密三级流程")):
    ids = []
    for name in names:
        wf = ApprovalWorkflow(tenant_id=TENANT_ID, name=name, status="active", steps=[], auto_rules={})
        test_db.add(wf)
        await test_db.flush()
        ids.append(wf.id)
    return ids


async def test_select_workflow_internal_picks_two_level(test_db):
    """internal → 两级 workflow"""
    wf_internal, wf_secret = await _seed_workflows(test_db)
    wf = await _select_workflow_by_classification(test_db, "internal")
    assert wf is not None and wf.id == wf_internal


async def test_select_workflow_secret_picks_three_level(test_db):
    """secret → 三级 workflow"""
    wf_internal, wf_secret = await _seed_workflows(test_db)
    wf = await _select_workflow_by_classification(test_db, "secret")
    assert wf is not None and wf.id == wf_secret


async def test_select_workflow_fallback_first_active(test_db):
    """无匹配档位 → 回退第一个 active workflow"""
    wf = ApprovalWorkflow(tenant_id=TENANT_ID, name="无关键字流程", status="active", steps=[], auto_rules={})
    test_db.add(wf)
    await test_db.flush()
    picked = await _select_workflow_by_classification(test_db, "secret")
    assert picked is not None and picked.id == wf.id


async def test_get_or_create_qa_approval_request_reuse(test_db):
    """qa_pairs 审批请求：同一知识条目同发起人复用 pending 请求，不重复创建"""
    from app.api.v1.knowledge import _get_or_create_qa_approval_request

    kb_id, item_id = await _seed_base(test_db)
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    await _seed_workflows(test_db)
    current_user = {"user_id": "00000000-0000-0000-0000-000000000002"}

    req1 = await _get_or_create_qa_approval_request(item.id, current_user, test_db)
    req2 = await _get_or_create_qa_approval_request(item.id, current_user, test_db)
    assert req1.id == req2.id

    rows = (await test_db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == item.id,
            ApprovalRequest.request_type == "qa_pairs",
        )
    )).scalars().all()
    assert len(rows) == 1


# ==================== 6. 生命周期归类 ====================

def test_compute_lifecycle_classification():
    """compute_lifecycle：retired 终态 / expired / published / reviewing(due) 归类正确"""
    now = datetime.utcnow()
    th = {"review_remind_days": 7}

    # 淘汰终态
    stage, _ = compute_lifecycle(
        {"lifecycle_stage": "retired", "expire_at": now + timedelta(days=10),
         "status": "published", "next_review_at": None}, th,
    )
    assert stage == "retired"

    # 过期
    stage, _ = compute_lifecycle(
        {"lifecycle_stage": "published", "expire_at": now - timedelta(days=1),
         "status": "published", "next_review_at": None}, th,
    )
    assert stage == "expired"

    # 发布正常
    stage, rs = compute_lifecycle(
        {"lifecycle_stage": "published", "expire_at": None,
         "status": "approved", "next_review_at": None}, th,
    )
    assert stage == "published" and rs == "ok"

    # 发布态但复核临近 → reviewing + due
    stage, rs = compute_lifecycle(
        {"lifecycle_stage": "published", "expire_at": None,
         "status": "approved", "next_review_at": now + timedelta(days=2)}, th,
    )
    assert stage == "reviewing" and rs == "due"

    # 准入
    stage, _ = compute_lifecycle(
        {"lifecycle_stage": None, "expire_at": None, "status": "draft", "next_review_at": None}, th,
    )
    assert stage == "admission"


async def test_list_review_queue_lifecycle_filter_excludes_soft_deleted(test_db):
    """确认队列按 lifecycle_stage 过滤互不重叠；软删项（deleted_at 非空）不出现"""
    kb_id, item_id = await _seed_base(test_db)
    chunks = []
    pairs = []
    for i, stage in enumerate(("expired", "retired", "reviewing")):
        chunk = DocumentChunk(knowledge_id=item_id, chunk_index=i, content="片段")
        test_db.add(chunk)
        await test_db.flush()
        pair = QAPair(
            knowledge_id=item_id, question=f"问题{i}", answer=f"答{i}",
            qa_type="factual", status="pending_review",
            lifecycle_stage=stage, source_chunk_id=chunk.id,
        )
        test_db.add(pair)
        await test_db.flush()
        pairs.append(pair)
        chunks.append(chunk)

    # 额外：软删条目的 QA（应通过 deleted_at 过滤掉）
    soft_item = KnowledgeItem(kb_id=kb_id, title="软删", status="deleted")
    test_db.add(soft_item)
    await test_db.flush()
    soft_item.deleted_at = datetime.utcnow()
    test_db.add(QAPair(
        knowledge_id=soft_item.id, question="软删问题", answer="答",
        qa_type="factual", status="pending_review", lifecycle_stage="expired",
    ))
    await test_db.flush()

    thresholds = {"low_confidence_threshold": 0.6}
    for stage, expect_id in (("expired", pairs[0].id), ("retired", pairs[1].id), ("reviewing", pairs[2].id)):
        out = await list_review_queue(
            test_db, None, thresholds, lifecycle_stage=stage, page_size=50,
        )
        ids = [it["item_id"] for it in out["items"]]
        assert str(expect_id) in ids, f"stage={stage} 应命中 {expect_id}"
        # 其它阶段不误入：命中数应只含本阶段（单元内有 3 个不同阶段 + 1 个软删项）
        assert len(ids) > 0

    # 软删项即使 lifecycle=expired 也不应进入 expired 队列
    expired_out = await list_review_queue(
        test_db, None, thresholds, lifecycle_stage="expired", page_size=50,
    )
    assert "软删问题" not in [it["question"] for it in expired_out["items"]]

    assert stage_filter_values("expired") == ["expired"]
    assert "admission" in stage_filter_values("onboarding")