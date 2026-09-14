"""治理工作台统一收敛 Phase 0 单元测试

- Task 0.1 治理阈值配置：默认值 / 租户隔离 / 非管理员只读 / 低置信口径统一
- Task 0.2 数据模型扩展：新模型落库 / PipelineRun 新状态 / rule_type 放行
- Task 0.3 处置留痕：写入服务 / 非法参数拒绝
"""
import uuid

import pytest
from sqlalchemy import select

from app.models.governance import (
    ConflictRecord,
    DocumentQuality,
    GovernanceThreshold,
    ReviewActionRecord,
)
from app.models.knowledge import KnowledgeItem, QAPair
from app.models.pipeline import PipelineRun
from app.services.thresholds import (
    DEFAULT_THRESHOLDS,
    get_thresholds_async,
    quality_grade,
    sanitize_thresholds,
)

from tests.unit.test_governance_helpers import (
    SUPER_ADMIN,
    TENANT_ID,
    gov_admin_client,
    seed_knowledge_item,
    seed_tenant_kb,
)


# ==================== Task 0.1 阈值配置 ====================

async def test_thresholds_defaults_when_unconfigured(client, test_db):
    """未配置时返回后端统一默认值"""
    from app.core.security import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.get("/api/v1/governance/thresholds")
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["readonly"] is False
        assert data["values"] == DEFAULT_THRESHOLDS
        assert data["defaults"] == DEFAULT_THRESHOLDS
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_thresholds_tenant_row_overrides_global(client, gov_admin_client, test_db):
    """租户行 > 全局行 > 默认值"""
    # 全局行（super_admin，scope=None → tenant_id IS NULL）
    resp = await gov_admin_client.put("/api/v1/governance/thresholds", json={
        "low_confidence_threshold": 0.65,
    })
    assert resp.status_code == 200, resp.text
    # super_admin 读到全局行
    resp = await gov_admin_client.get("/api/v1/governance/thresholds")
    assert resp.json()["data"]["values"]["low_confidence_threshold"] == 0.65

    # 租户行覆盖全局行
    from app.core.security import get_current_user
    from app.main import app
    tenant_admin = {
        "user_id": "00000000-0000-0000-0000-000000000003",
        "role": "tenant_admin",
        "tenant_id": str(TENANT_ID),
    }
    app.dependency_overrides[get_current_user] = lambda: tenant_admin
    try:
        resp = await client.put("/api/v1/governance/thresholds", json={
            "low_confidence_threshold": 0.55,
        })
        assert resp.status_code == 200
        resp = await client.get("/api/v1/governance/thresholds")
        vals = resp.json()["data"]["values"]
        assert vals["low_confidence_threshold"] == 0.55
        # 其余字段仍来自全局行/默认值
        assert vals["graph_confirm_threshold"] == DEFAULT_THRESHOLDS["graph_confirm_threshold"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_thresholds_tenant_isolation(client, test_db):
    """租户 A 的阈值对租户 B 不可见（回退全局/默认）"""
    other_tenant = uuid.UUID("00000000-0000-0000-0000-000000000200")
    test_db.add(GovernanceThreshold(
        tenant_id=TENANT_ID,
        low_confidence_threshold=0.42,
    ))
    await test_db.flush()
    from app.core.security import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "00000000-0000-0000-0000-000000000004",
        "role": "tenant_admin",
        "tenant_id": str(other_tenant),
    }
    try:
        resp = await client.get("/api/v1/governance/thresholds")
        assert resp.status_code == 200
        assert resp.json()["data"]["values"]["low_confidence_threshold"] == DEFAULT_THRESHOLDS["low_confidence_threshold"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_thresholds_readonly_for_normal_user(client, test_db):
    """非治理角色：GET 可读（readonly=true），PUT 403"""
    from app.core.security import get_current_user
    from app.main import app
    from tests.unit.test_governance_helpers import TENANT_USER
    app.dependency_overrides[get_current_user] = lambda: TENANT_USER
    try:
        resp = await client.get("/api/v1/governance/thresholds")
        assert resp.status_code == 200
        assert resp.json()["data"]["readonly"] is True
        resp = await client.put("/api/v1/governance/thresholds", json={
            "low_confidence_threshold": 0.6,
        })
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_thresholds_invalid_grade_boundary_rejected(gov_admin_client):
    """分档边界不满足 高>中 → 400"""
    resp = await gov_admin_client.put("/api/v1/governance/thresholds", json={
        "quality_high_threshold": 0.6,
        "quality_medium_threshold": 0.8,
    })
    assert resp.status_code == 400


async def test_thresholds_out_of_range_field_rejected(gov_admin_client):
    """超出取值范围的字段被 Pydantic 边界拒绝（422）"""
    resp = await gov_admin_client.put("/api/v1/governance/thresholds", json={
        "low_confidence_threshold": 999,
    })
    assert resp.status_code == 422


def test_sanitize_thresholds_drops_invalid():
    """sanitize：类型可转换且在范围内的字段保留，其余丢弃"""
    out = sanitize_thresholds({"low_confidence_threshold": "0.5", "review_remind_days": 3.9})
    assert out["low_confidence_threshold"] == 0.5
    assert out["review_remind_days"] == 3
    assert sanitize_thresholds({"low_confidence_threshold": "abc"}) == {}
    assert sanitize_thresholds({"low_confidence_threshold": 999}) == {}
    assert sanitize_thresholds({"unknown": 1}) == {}


async def test_low_confidence_endpoint_uses_unified_threshold(gov_admin_client, test_db):
    """低置信口径统一：/jobs/{run_id}/low-confidence 按租户阈值过滤"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    test_db.add(PipelineRun(run_id=run_id, source_id=item_id, status="success", total_steps=6))
    # 0.72（高于默认 0.70）/ 0.65（低于默认）/ 无分数
    test_db.add(QAPair(knowledge_id=item_id, question="q-high", answer="a", quality_score=0.72, status="pending_review"))
    test_db.add(QAPair(knowledge_id=item_id, question="q-low", answer="a", quality_score=0.65, status="pending_review"))
    test_db.add(QAPair(knowledge_id=item_id, question="q-none", answer="a", quality_score=None, status="pending_review"))
    test_db.add(QAPair(knowledge_id=item_id, question="q-approved", answer="a", quality_score=0.65, status="approved"))
    await test_db.flush()

    # 默认阈值 0.70：q-high 被过滤，q-low/q-none 保留
    resp = await gov_admin_client.get(f"/api/v1/governance/jobs/{run_id}/low-confidence")
    assert resp.status_code == 200, resp.text
    questions = {i["question"] for i in resp.json()["data"]["items"]}
    assert questions == {"q-low", "q-none"}

    # 阈值调到 0.75：0.72 也进入低置信
    await gov_admin_client.put("/api/v1/governance/thresholds", json={"low_confidence_threshold": 0.75})
    resp = await gov_admin_client.get(f"/api/v1/governance/jobs/{run_id}/low-confidence")
    questions = {i["question"] for i in resp.json()["data"]["items"]}
    assert questions == {"q-high", "q-low", "q-none"}

    # include_all=true 保留旧行为（仅 pending_review 全量，不含 approved）
    resp = await gov_admin_client.get(f"/api/v1/governance/jobs/{run_id}/low-confidence?include_all=true")
    questions = {i["question"] for i in resp.json()["data"]["items"]}
    assert questions == {"q-high", "q-low", "q-none"}


def test_quality_grade_uses_threshold_config():
    """分档边界来自阈值配置（而非固定 0.9/0.6）"""
    th = dict(DEFAULT_THRESHOLDS, quality_high_threshold=0.8, quality_medium_threshold=0.5)
    assert quality_grade(0.85, th) == "high"
    assert quality_grade(0.6, th) == "medium"
    assert quality_grade(0.4, th) == "low"
    assert quality_grade(None, th) == "pending"


# ==================== Task 0.2 模型扩展 ====================

async def test_document_quality_and_conflict_models_persist(test_db):
    """DocumentQuality / ConflictRecord 可落库且字段完整"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    dq = DocumentQuality(
        knowledge_id=item_id,
        total_score=0.82,
        dimensions={"completeness": {"score": 0.9, "issues": []}},
        grade="medium",
        issue_count=2,
    )
    cr = ConflictRecord(
        topic="温度参数", detail={"kind": "conclusion_diff"},
        doc_a_id=item_id, confidence=0.7, severity="high",
    )
    test_db.add_all([dq, cr])
    await test_db.flush()

    row = (await test_db.execute(select(DocumentQuality))).scalar_one()
    assert row.total_score == 0.82
    assert row.grade == "medium"
    assert row.dimensions["completeness"]["score"] == 0.9
    c = (await test_db.execute(select(ConflictRecord))).scalar_one()
    assert c.status == "pending"
    assert c.severity == "high"
    assert str(c.doc_a_id) == str(item_id)


async def test_knowledge_item_lifecycle_fields(test_db):
    """知识条目生命周期阶段 / 复核状态字段可写"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    assert item.lifecycle_stage == "admission"
    assert item.review_status == "none"
    item.lifecycle_stage = "published"
    item.review_status = "overdue"
    await test_db.flush()
    assert (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one().lifecycle_stage == "published"


async def test_pipeline_run_result_summary_and_new_states(test_db):
    """PipelineRun 结果摘要落库 + awaiting_review/publishing 状态可写"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run = PipelineRun(
        run_id=f"pl-{uuid.uuid4().hex[:16]}",
        source_id=item_id,
        status="awaiting_review",
        total_steps=6,
        result_summary={
            "qa_count": 12, "pending_review_count": 3, "quality_score": 0.86,
            "entity_count": 8, "relation_count": 5, "conflict_count": 1,
            "step_durations": {"parse": 120},
        },
    )
    test_db.add(run)
    await test_db.flush()
    row = (await test_db.execute(select(PipelineRun))).scalar_one()
    assert row.status == "awaiting_review"
    assert row.result_summary["qa_count"] == 12
    row.status = "publishing"
    await test_db.flush()
    assert row.status == "publishing"


async def test_rule_type_doc_lifecycle_accepted(gov_admin_client, test_db):
    """doc_lifecycle / doc_quality 规则类型放行"""
    resp = await gov_admin_client.put("/api/v1/governance/rules", json={
        "name": "法规复核周期上限",
        "rule_type": "doc_lifecycle",
        "config": {"category": "法律法规", "max_review_interval_days": 180},
    })
    assert resp.status_code == 200, resp.text
    resp = await gov_admin_client.put("/api/v1/governance/rules", json={
        "name": "密级必填",
        "rule_type": "doc_quality",
        "config": {"require_classification": True},
    })
    assert resp.status_code == 200, resp.text
    from app.models.governance import GovernanceRule
    rows = (await test_db.execute(
        select(GovernanceRule).where(GovernanceRule.rule_type.in_(["doc_lifecycle", "doc_quality"]))
    )).scalars().all()
    assert len(rows) == 2


async def test_rule_type_unknown_rejected(gov_admin_client):
    """未知规则类型仍拒绝"""
    resp = await gov_admin_client.put("/api/v1/governance/rules", json={
        "name": "bad", "rule_type": "nope", "config": {},
    })
    assert resp.status_code == 422


def test_graph_builder_threshold_from_config(monkeypatch):
    """graph_builder 按统一阈值分流（替换硬编码 0.8）"""
    from app.rag.pipeline.graph_builder import split_by_confidence
    from app.rag.pipeline.types import Entities

    class E:
        def __init__(self, name, confidence):
            self.name = name
            self.confidence = confidence
            self.type = "param"

    class R:
        def __init__(self, confidence):
            self.confidence = confidence
            self.subject = "a"
            self.predicate = "p"
            self.object = "b"

    ents = Entities(entities=[E("hi", 0.9), E("lo", 0.5)], relations=[R(0.9), R(0.5)])
    # 显式阈值 0.6：0.9 高置信 / 0.5 低置信
    high, low = split_by_confidence(ents, threshold=0.6)
    assert [e.name for e in high.entities] == ["hi"]
    assert [e.name for e in low.entities] == ["lo"]
    # monkeypatch 统一配置读取：阈值 0.55
    import app.rag.pipeline.graph_builder as gb
    monkeypatch.setattr(gb, "_resolve_threshold", lambda kb_id="", explicit=None: 0.55)
    high, low = split_by_confidence(ents)
    assert [e.name for e in high.entities] == ["hi"]
    assert [e.name for e in low.entities] == ["lo"]
    assert len(low.relations) == 1


# ==================== Task 0.3 处置留痕 ====================

async def test_review_action_record_async_write(test_db):
    """留痕写入：处置人/动作/耗时/编辑差异完整落库"""
    from app.services.review_actions import record_review_action_async
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    pair = QAPair(knowledge_id=item_id, question="q", answer="a", status="pending_review")
    test_db.add(pair)
    await test_db.flush()

    from datetime import datetime, timedelta
    enqueued = datetime.utcnow() - timedelta(seconds=30)
    ok = await record_review_action_async(
        test_db, "qa", pair.id, "edit_approve",
        actor_id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
        tenant_id=TENANT_ID,
        enqueued_at=enqueued,
        edit_diff={"answer": {"before": "旧答案", "after": "新答案"}},
    )
    assert ok is True
    row = (await test_db.execute(select(ReviewActionRecord))).scalar_one()
    assert row.item_type == "qa"
    assert row.action == "edit_approve"
    assert row.duration_ms is not None and row.duration_ms >= 29000
    assert row.edit_diff["answer"]["before"] == "旧答案"
    assert str(row.item_id) == str(pair.id)


async def test_review_action_rejects_invalid_params(test_db):
    """非法 item_type/action 拒绝写入"""
    from app.services.review_actions import record_review_action_async
    ok = await record_review_action_async(test_db, "hack", uuid.uuid4(), "delete")
    assert ok is False
    assert (await test_db.execute(select(ReviewActionRecord))).scalars().first() is None


def test_review_action_sync_write_without_db(monkeypatch):
    """同步上下文（db=None）：独立 session 写入"""
    from contextlib import contextmanager

    from app.services.review_actions import record_review_action

    class _FakeSession:
        def __init__(self):
            self.objects = []

        def add(self, obj):
            self.objects.append(obj)

    fake = _FakeSession()

    @contextmanager
    def _scope():
        yield fake

    monkeypatch.setattr("app.workers.db.sync_session_scope", _scope)
    ok = record_review_action(None, "qa", uuid.uuid4(), "approve", actor_id=None)
    assert ok is True
    assert any(isinstance(o, ReviewActionRecord) for o in fake.objects)
