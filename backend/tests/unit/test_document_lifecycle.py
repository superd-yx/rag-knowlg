"""文档全生命周期治理服务单元测试（治理工作台 Task 1.5）

覆盖：
- stage / review_status 推导
- 合法与非法阶段流转（领域异常 + 审计）
- 复核到期扫描 / 过期流转扫描
- doc_lifecycle 规则违规检测
- 统计函数
"""
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.services.document_lifecycle import (
    InvalidStageTransition,
    LIFECYCLE_STAGES,
    advance_lifecycle_to,
    REVIEW_DUE,
    REVIEW_NONE,
    REVIEW_OK,
    REVIEW_OVERDUE,
    REVIEW_PENDING,
    STAGE_ARCHIVED,
    STAGE_EXPIRED,
    STAGE_ONBOARDING,
    STAGE_PROCESSING,
    STAGE_PUBLISHED,
    STAGE_REVIEW,
    check_lifecycle_rule_violations,
    compute_lifecycle,
    document_lifecycle_stats,
    normalize_review_status,
    normalize_stage,
    review_status_filter_values,
    review_status_label,
    stage_label,
    sweep_expired,
    sweep_review_due,
    transition_stage,
)
from app.services.thresholds import DEFAULT_THRESHOLDS

from tests.unit.test_governance_helpers import seed_tenant_kb


NOW = datetime.utcnow()


def _item(**overrides):
    base = dict(
        id=uuid.uuid4(),
        title="生命周期文档",
        content_type="manual",
        tags=[],
        status="draft",
        lifecycle_stage="admission",
        review_status="none",
        effective_at=None,
        expire_at=None,
        next_review_at=None,
        review_interval_days=None,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


# ==================== 常量与归一化 ====================

def test_stage_constants_and_labels():
    assert LIFECYCLE_STAGES == [
        STAGE_ONBOARDING, STAGE_PROCESSING, STAGE_PUBLISHED,
        STAGE_REVIEW, STAGE_EXPIRED, STAGE_ARCHIVED,
    ]
    assert stage_label(STAGE_ONBOARDING) == "准入"
    assert stage_label(STAGE_REVIEW) == "复核"
    assert stage_label(STAGE_ARCHIVED) == "淘汰"


def test_normalize_stage_legacy_aliases():
    """历史列默认值 admission/reviewing/retired 兼容映射"""
    assert normalize_stage("admission") == STAGE_ONBOARDING
    assert normalize_stage("reviewing") == STAGE_REVIEW
    assert normalize_stage("retired") == STAGE_ARCHIVED
    assert normalize_stage(None) == STAGE_ONBOARDING
    assert normalize_stage("published") == STAGE_PUBLISHED


def test_normalize_review_status():
    """复核状态归一：due/overdue 原样；none/pending/ok/空/未知值 → ok"""
    assert normalize_review_status(REVIEW_DUE) == REVIEW_DUE
    assert normalize_review_status(REVIEW_OVERDUE) == REVIEW_OVERDUE
    assert normalize_review_status(REVIEW_OK) == REVIEW_OK
    # 历史/迁移默认值 none(未评估)、pending(待复核) 均归入「无逾期风险」的 ok
    assert normalize_review_status(REVIEW_NONE) == REVIEW_OK
    assert normalize_review_status(REVIEW_PENDING) == REVIEW_OK
    assert normalize_review_status(None) == REVIEW_OK
    assert normalize_review_status("") == REVIEW_OK
    assert normalize_review_status("unknown") == REVIEW_OK


def test_review_status_filter_values():
    """过滤取值：ok 需命中历史 none/pending，due/overdue 精确，未知值原样"""
    assert review_status_filter_values(REVIEW_OK) == [REVIEW_OK, REVIEW_NONE, REVIEW_PENDING]
    assert review_status_filter_values(REVIEW_DUE) == [REVIEW_DUE]
    assert review_status_filter_values(REVIEW_OVERDUE) == [REVIEW_OVERDUE]
    assert review_status_filter_values("legacy-x") == ["legacy-x"]


def test_review_status_labels_cover_history():
    """标签表覆盖历史值，避免界面回退显示英文"""
    assert review_status_label(REVIEW_OK) == "正常"
    assert review_status_label(REVIEW_NONE) == "未评估"
    assert review_status_label(REVIEW_PENDING) == "待复核"


# ==================== stage / review_status 推导 ====================

def test_compute_lifecycle_stage_from_status():
    """status → 阶段映射"""
    assert compute_lifecycle(_item(status="draft"), DEFAULT_THRESHOLDS)[0] == STAGE_ONBOARDING
    assert compute_lifecycle(_item(status="parsed"), DEFAULT_THRESHOLDS)[0] == STAGE_PROCESSING
    assert compute_lifecycle(_item(status="approved"), DEFAULT_THRESHOLDS)[0] == STAGE_PUBLISHED
    assert compute_lifecycle(_item(status="reviewing"), DEFAULT_THRESHOLDS)[0] == STAGE_REVIEW


def test_compute_lifecycle_expired_and_archived():
    """expire_at 已过 → expired；archived 为终态"""
    it = _item(status="indexed", expire_at=NOW - timedelta(days=1))
    assert compute_lifecycle(it, DEFAULT_THRESHOLDS)[0] == STAGE_EXPIRED
    it2 = _item(status="indexed", lifecycle_stage=STAGE_ARCHIVED)
    assert compute_lifecycle(it2, DEFAULT_THRESHOLDS)[0] == STAGE_ARCHIVED


def test_compute_lifecycle_review_status_and_promotion():
    """复核状态推导 + 发布态在 due/overdue 时升入 review 阶段"""
    # 逾期
    it = _item(status="approved", next_review_at=NOW - timedelta(days=1))
    stage, rs = compute_lifecycle(it, DEFAULT_THRESHOLDS)
    assert rs == REVIEW_OVERDUE
    assert stage == STAGE_REVIEW
    # 临近到期（提醒 7 天内）
    it2 = _item(status="approved", next_review_at=NOW + timedelta(days=3))
    stage2, rs2 = compute_lifecycle(it2, DEFAULT_THRESHOLDS)
    assert rs2 == REVIEW_DUE
    assert stage2 == STAGE_REVIEW
    # 距到期较远 → ok，保持发布态
    it3 = _item(status="approved", next_review_at=NOW + timedelta(days=30))
    stage3, rs3 = compute_lifecycle(it3, DEFAULT_THRESHOLDS)
    assert rs3 == REVIEW_OK
    assert stage3 == STAGE_PUBLISHED


def test_compute_lifecycle_unknown_status_keeps_explicit_stage():
    """status 无法判定时，保留已推进的显式阶段"""
    it = _item(status="weird", lifecycle_stage="published")
    assert compute_lifecycle(it, DEFAULT_THRESHOLDS)[0] == STAGE_PUBLISHED


# ==================== 阶段流转 ====================

class _FakeDb:
    def __init__(self):
        self.objects = []

    def add(self, obj):
        self.objects.append(obj)


def test_transition_stage_valid_writes_audit():
    from app.models.analytics import AuditLog

    db = _FakeDb()
    it = _item(lifecycle_stage=STAGE_ONBOARDING)
    out = transition_stage(it, STAGE_PROCESSING, actor_id=uuid.uuid4(), db=db)
    assert out["transitioned"] is True
    assert out["before"] == STAGE_ONBOARDING
    assert out["after"] == STAGE_PROCESSING
    assert it.lifecycle_stage == STAGE_PROCESSING
    assert any(isinstance(o, AuditLog) for o in db.objects)


def test_transition_stage_noop_same_stage():
    it = _item(lifecycle_stage="published")
    out = transition_stage(it, "published", db=_FakeDb())
    assert out["transitioned"] is False
    assert it.lifecycle_stage == "published"


def test_transition_stage_invalid_raises():
    """非法流转抛领域异常"""
    it = _item(lifecycle_stage=STAGE_ONBOARDING)
    with pytest.raises(InvalidStageTransition):
        transition_stage(it, STAGE_PUBLISHED, db=_FakeDb())
    # archived 为终态，不可再流转
    it2 = _item(lifecycle_stage=STAGE_ARCHIVED)
    with pytest.raises(InvalidStageTransition):
        transition_stage(it2, STAGE_PUBLISHED, db=_FakeDb())


def test_transition_stage_unknown_target_raises():
    with pytest.raises(InvalidStageTransition):
        transition_stage(_item(), "nope", db=_FakeDb())


def test_transition_stage_allows_legacy_current_value():
    """当前值为历史 admission 时仍可正常流转"""
    it = _item(lifecycle_stage="admission")
    out = transition_stage(it, STAGE_PROCESSING, db=_FakeDb())
    assert out["before"] == STAGE_ONBOARDING
    assert it.lifecycle_stage == STAGE_PROCESSING


# ==================== 扫描：复核到期 / 过期 ====================

async def test_sweep_review_due_updates_statuses(test_db):
    """复核扫描：逾期→overdue、临近→due、较远→ok"""
    from app.models.knowledge import KnowledgeItem

    kb_id = await seed_tenant_kb(test_db)
    overdue = KnowledgeItem(kb_id=kb_id, title="逾期", status="approved",
                            next_review_at=NOW - timedelta(days=2))
    due = KnowledgeItem(kb_id=kb_id, title="临近", status="approved",
                        next_review_at=NOW + timedelta(days=3))
    far = KnowledgeItem(kb_id=kb_id, title="较远", status="approved",
                        next_review_at=NOW + timedelta(days=30))
    test_db.add_all([overdue, due, far])
    await test_db.flush()

    res = await sweep_review_due(test_db)
    assert res["due"] == 1
    assert res["overdue"] == 1
    assert res["scanned"] == 3

    await test_db.refresh(overdue)
    await test_db.refresh(due)
    await test_db.refresh(far)
    assert overdue.review_status == REVIEW_OVERDUE
    assert due.review_status == REVIEW_DUE
    assert far.review_status == REVIEW_OK


async def test_sweep_review_due_idempotent(test_db):
    """重复扫描：状态未变则不重复计数"""
    from app.models.knowledge import KnowledgeItem

    kb_id = await seed_tenant_kb(test_db)
    test_db.add(KnowledgeItem(kb_id=kb_id, title="逾期2", status="approved",
                              next_review_at=NOW - timedelta(days=2), review_status=REVIEW_OVERDUE))
    await test_db.flush()
    res = await sweep_review_due(test_db)
    assert res["overdue"] == 0  # 已是 overdue，不重复处理
    assert res["scanned"] == 1


async def test_sweep_expired(monkeypatch, test_db):
    """过期扫描：置 expired + 清向量 + 写 extra_meta 标记"""
    from app.models.knowledge import DocumentChunk, KnowledgeItem

    calls = {"ids": [], "classification": None}

    def _fake_delete(chunk_ids, classification):
        calls["ids"] = list(chunk_ids)
        calls["classification"] = classification

    monkeypatch.setattr("app.services.document_lifecycle._delete_vectors", _fake_delete)

    kb_id = await seed_tenant_kb(test_db)
    item = KnowledgeItem(
        kb_id=kb_id, title="过期文档", status="indexed",
        classification="internal", expire_at=NOW - timedelta(days=1),
        vector_hash="vhash-1", lifecycle_stage="published",
    )
    test_db.add(item)
    await test_db.flush()
    test_db.add(DocumentChunk(knowledge_id=item.id, chunk_index=0,
                              content="正文", embedding_id="emb-0"))
    await test_db.flush()

    res = await sweep_expired(test_db)
    assert res["expired"] == 1
    await test_db.refresh(item)
    assert item.lifecycle_stage == STAGE_EXPIRED
    assert item.vector_hash is None
    assert item.extra_meta.get("lifecycle_expired") is True
    assert calls["ids"]  # 清向量被调用且带上切片 ID
    assert calls["classification"] == "internal"

    # 幂等：再次扫描不重复处理
    res2 = await sweep_expired(test_db)
    assert res2["expired"] == 0


# ==================== doc_lifecycle 规则违规检测 ====================

def test_check_lifecycle_rule_violations_by_review_interval():
    """复核周期超过上限 → 违规（含规则名与原因）"""
    items = [
        _item(title="法规A", content_type="法律法规", review_interval_days=365),
        _item(title="法规B", content_type="法律法规", review_interval_days=90),
    ]
    rules = [{"name": "法规复核周期上限", "config": {
        "category": "法律法规", "max_review_interval_days": 180}}]
    out = check_lifecycle_rule_violations(items, rules)
    assert len(out) == 1
    assert out[0]["rule"] == "法规复核周期上限"
    assert "180" in out[0]["reason"]
    assert out[0]["title"] == "法规A"


def test_check_lifecycle_rule_violations_category_mismatch():
    """规则分类不匹配 → 不违规"""
    items = [_item(title="普通文档", content_type="manual", review_interval_days=365)]
    rules = [{"name": "法规上限", "config": {
        "category": "法律法规", "max_review_interval_days": 180}}]
    assert check_lifecycle_rule_violations(items, rules) == []


def test_check_lifecycle_rule_violations_require_and_valid_days():
    """未配置复核周期（require）+ 有效期限超限均能检出"""
    items = [_item(title="X", review_interval_days=None,
                   effective_at=NOW - timedelta(days=800),
                   expire_at=NOW + timedelta(days=100))]
    rules = [{"name": "R", "config": {
        "require_review_interval": True, "max_review_interval_days": 180,
        "max_valid_days": 365}}]
    out = check_lifecycle_rule_violations(items, rules)
    reasons = " ".join(v["reason"] for v in out)
    assert "未配置复核周期" in reasons
    assert "有效期限" in reasons


# ==================== 统计 ====================

async def test_document_lifecycle_stats(test_db):
    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeItem

    kb_id = await seed_tenant_kb(test_db)
    items = [
        KnowledgeItem(kb_id=kb_id, title="p1", status="approved",
                      lifecycle_stage=STAGE_PUBLISHED, review_status=REVIEW_OK),
        KnowledgeItem(kb_id=kb_id, title="p2", status="approved",
                      lifecycle_stage=STAGE_PUBLISHED, review_status=REVIEW_OVERDUE),
        KnowledgeItem(kb_id=kb_id, title="e1", status="indexed",
                      lifecycle_stage=STAGE_EXPIRED, review_status=REVIEW_OK),
        KnowledgeItem(kb_id=kb_id, title="o1", status="draft",
                      lifecycle_stage=STAGE_ONBOARDING, review_status=REVIEW_OK),
    ]
    test_db.add_all(items)
    await test_db.flush()
    test_db.add_all([
        DocumentQuality(knowledge_id=items[0].id, grade="high", total_score=0.95),
        DocumentQuality(knowledge_id=items[1].id, grade="medium", total_score=0.7),
        DocumentQuality(knowledge_id=items[2].id, grade="pending", total_score=None),
    ])
    await test_db.flush()

    stats = await document_lifecycle_stats(test_db)
    assert stats["total"] == 4
    assert stats["stage_distribution"][STAGE_PUBLISHED] == 2
    assert stats["stage_distribution"][STAGE_EXPIRED] == 1
    assert stats["stage_distribution"][STAGE_ONBOARDING] == 1
    assert stats["quality_distribution"]["high"] == 1
    assert stats["quality_distribution"]["medium"] == 1
    assert stats["quality_distribution"]["pending"] == 1
    assert stats["quality_distribution"]["low"] == 0
    assert stats["review_overdue"] == 1
    assert stats["expired"] == 1


async def test_document_lifecycle_stats_normalizes_review(test_db):
    """review 分布归一：none/pending/ok 合并入 ok，三桶之和等于总数（不重复不漏）"""
    from app.models.knowledge import KnowledgeItem

    kb_id = await seed_tenant_kb(test_db)
    test_db.add_all([
        KnowledgeItem(kb_id=kb_id, title="r-none", status="approved", review_status=REVIEW_NONE),
        KnowledgeItem(kb_id=kb_id, title="r-pending", status="approved", review_status=REVIEW_PENDING),
        KnowledgeItem(kb_id=kb_id, title="r-ok", status="approved", review_status=REVIEW_OK),
        KnowledgeItem(kb_id=kb_id, title="r-due", status="approved", review_status=REVIEW_DUE),
        KnowledgeItem(kb_id=kb_id, title="r-overdue", status="approved", review_status=REVIEW_OVERDUE),
    ])
    await test_db.flush()

    stats = await document_lifecycle_stats(test_db)
    assert stats["total"] == 5
    assert stats["review_distribution"] == {REVIEW_OK: 3, REVIEW_DUE: 1, REVIEW_OVERDUE: 1}
    assert stats["review_due"] == 1
    assert stats["review_overdue"] == 1
    # 归一无重复：三桶计数之和等于总数
    assert sum(stats["review_distribution"].values()) == stats["total"]


# ==================== 多跳推进（advance_lifecycle_to） ====================

def test_advance_lifecycle_to_multi_hop(monkeypatch):
    """admission → processing → published 多跳推进，最终 published，transitioned=True"""
    monkeypatch.setattr("app.services.document_lifecycle._write_lifecycle_audit",
                        lambda *a, **k: None)
    it = _item(lifecycle_stage=STAGE_ONBOARDING)
    out = advance_lifecycle_to(it, STAGE_PUBLISHED)
    assert out["transitioned"] is True
    assert out["before"] == STAGE_ONBOARDING
    assert out["after"] == STAGE_PUBLISHED
    assert it.lifecycle_stage == STAGE_PUBLISHED


def test_advance_lifecycle_to_idempotent(monkeypatch):
    """幂等：已是 published 再推进 published → transitioned=False，阶段不变"""
    monkeypatch.setattr("app.services.document_lifecycle._write_lifecycle_audit",
                        lambda *a, **k: None)
    it = _item(lifecycle_stage=STAGE_PUBLISHED)
    out = advance_lifecycle_to(it, STAGE_PUBLISHED)
    assert out["transitioned"] is False
    assert out["before"] == out["after"] == STAGE_PUBLISHED
    assert it.lifecycle_stage == STAGE_PUBLISHED


def test_advance_lifecycle_to_invalid_path_no_raise(monkeypatch):
    """非法目标（终态 retired 已无任何出边，无路径可达 published）：不抛出，transitioned=False"""
    monkeypatch.setattr("app.services.document_lifecycle._write_lifecycle_audit",
                        lambda *a, **k: None)
    it = _item(lifecycle_stage=STAGE_ARCHIVED)
    out = advance_lifecycle_to(it, STAGE_PUBLISHED)
    assert out["transitioned"] is False
    assert it.lifecycle_stage == STAGE_ARCHIVED


def test_advance_lifecycle_to_unknown_target_no_raise(monkeypatch):
    """未知目标阶段：不抛出，transitioned=False，阶段保持不变"""
    monkeypatch.setattr("app.services.document_lifecycle._write_lifecycle_audit",
                        lambda *a, **k: None)
    it = _item(lifecycle_stage=STAGE_ONBOARDING)
    out = advance_lifecycle_to(it, "nope")
    assert out["transitioned"] is False
    assert out["before"] == out["after"] == STAGE_ONBOARDING
    assert it.lifecycle_stage == STAGE_ONBOARDING
