"""M7 审计强化——密级维度埋点 / 高危规则 / 密级周报 单测

覆盖：
- 埋点工具：detail 结构（build_document_access_detail / build_token_detail）、
  采样率边界（should_sample_retrieve）、统一写入 helper 落库（audit_classification_event）
- 403 必落：_check_document_access_permission 拦截路径产生 allowed=false 审计
- 规则类型注册/告警触发：secret_retrieve_spike / secret_403_storm / combination_attack /
  off_hours_secret 扫描判定 + _ensure_default_secret_rules 幂等种子
- 报表：_build_secret_access_weekly_summary 按用户聚合
"""
import contextlib
import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.models.analytics import AuditLog
from app.models.audit import AuditRule
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.services.audit_classification import (
    ACTION_DOCUMENT_ACCESS_ATTEMPT,
    ACTION_RETRIEVE,
    audit_classification_event,
    build_document_access_detail,
    build_token_detail,
    should_sample_retrieve,
)
from app.workers import audit_task

USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")
USER_ID_2 = uuid.UUID("00000000-0000-0000-0000-000000000502")
TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000500")


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""

    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


@pytest.fixture
def sync_db():
    """同步 SQLite 内存会话（audit_task 规则检测为同步 session 实现）"""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.database import Base

    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)
    session = Session()
    yield session
    session.close()
    engine.dispose()


def _now_naive() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _add_log(test_db, **kwargs):
    log = AuditLog(
        user_id=kwargs.get("user_id"),
        tenant_id=kwargs.get("tenant_id", TENANT_ID),
        action=kwargs.get("action"),
        resource_type=kwargs.get("resource_type", "knowledge"),
        resource_id=kwargs.get("resource_id"),
        detail=kwargs.get("detail", {}),
        ip_address=kwargs.get("ip_address"),
        created_at=kwargs.get("created_at", _now_naive()),
    )
    test_db.add(log)
    return log


# ==================== 1. 埋点工具函数 ====================


def test_should_sample_retrieve_boundaries(monkeypatch):
    """采样率边界：1.0 全量、0.0 全不、0.5 按随机值判定"""
    assert should_sample_retrieve(rate=1.0) is True
    assert should_sample_retrieve(rate=0.0) is False
    monkeypatch.setattr("app.core.config.settings.AUDIT_RETRIEVE_SAMPLE_RATE", 1.0)
    assert should_sample_retrieve() is True  # 默认 1.0 → 全量

    monkeypatch.setattr(random, "random", lambda: 0.3)
    assert should_sample_retrieve(rate=0.5) is True
    monkeypatch.setattr(random, "random", lambda: 0.8)
    assert should_sample_retrieve(rate=0.5) is False


def test_build_document_access_detail_structure():
    """document_access_attempt detail 遵循密级字段规范"""
    detail = build_document_access_detail(
        classification="secret",
        kb_id="kb-1",
        item_id="item-1",
        access_type="preview",
        allowed=False,
        reason="need_approval",
    )
    assert detail["classification"] == "secret"
    assert detail["kb_id"] == "kb-1"
    assert detail["item_id"] == "item-1"
    assert detail["access_type"] == "preview"
    assert detail["allowed"] is False
    assert detail["reason"] == "need_approval"

    allowed_detail = build_document_access_detail(
        classification="internal", kb_id=None, item_id=None,
        access_type="download", allowed=True,
    )
    assert allowed_detail["allowed"] is True
    assert "reason" not in allowed_detail


def test_build_token_detail_structure():
    """token 事件 detail 含 token_behavior / access_type / reason"""
    detail = build_token_detail(
        token_behavior="document_access",
        classification="secret",
        kb_id="kb-1",
        item_id="item-1",
        access_type="download",
        reason="no_membership",
        count=3,
    )
    assert detail["token_behavior"] == "document_access"
    assert detail["access_type"] == "download"
    assert detail["reason"] == "no_membership"
    assert detail["count"] == 3


async def test_audit_classification_event_persists(fake_session_factory, test_db):
    """统一写入 helper 落库（detail 结构 / tenant / action）"""
    await audit_classification_event(
        action=ACTION_RETRIEVE,
        user_id=str(USER_ID),
        tenant_id=str(TENANT_ID),
        resource_type="rag_retrieval",
        detail={
            "classification": ["secret"],
            "sensitive_classifications": ["secret"],
            "filtered_count": 3,
            "tenant": str(TENANT_ID),
            "permission_key": "role:user|kb:abc",
        },
        ip_address="127.0.0.1",
    )

    rows = (await test_db.execute(select(AuditLog))).scalars().all()
    assert len(rows) == 1
    log = rows[0]
    assert log.action == "retrieve"
    assert log.user_id == USER_ID
    assert log.tenant_id == TENANT_ID
    assert log.ip_address == "127.0.0.1"
    assert log.detail["classification"] == ["secret"]
    assert log.detail["filtered_count"] == 3
    assert log.detail["permission_key"] == "role:user|kb:abc"


async def test_audit_classification_event_failure_silent(test_db, monkeypatch):
    """写入失败静默（不抛异常）——mock factory 抛错"""
    async def _boom_factory():
        raise RuntimeError("db down")
        yield  # pragma: no cover

    monkeypatch.setattr("app.core.database.async_session_factory", _boom_factory)
    # 不抛异常即通过
    await audit_classification_event(action=ACTION_RETRIEVE, user_id=str(USER_ID), detail={})


# ==================== 2. 403 必落审计 ====================


async def _make_secret_item_kb():
    item = KnowledgeItem(id=uuid.uuid4(), title="绝密文档", content="x", classification="secret")
    kb = KnowledgeBase(id=uuid.uuid4(), name="KB", tenant_id=TENANT_ID,
                       allow_secret_preview=False, allow_secret_download=False)
    return item, kb


async def test_document_access_403_need_approval_is_audited(fake_session_factory, test_db):
    """403（需审批）必落 document_access_attempt allowed=false"""
    from app.api.v1.knowledge import _check_document_access_permission

    item, kb = await _make_secret_item_kb()
    current_user = {"user_id": str(USER_ID), "role": "user", "tenant_id": str(TENANT_ID)}

    with pytest.raises(HTTPException) as exc_info:
        await _check_document_access_permission(test_db, item, kb, current_user, "preview")
    assert exc_info.value.status_code == 403

    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "document_access_attempt")
    )).scalars().all()
    assert len(logs) == 1
    log = logs[0]
    assert log.detail["allowed"] is False
    assert log.detail["reason"] == "need_approval"
    assert log.detail["classification"] == "secret"
    assert log.detail["access_type"] == "preview"
    assert log.detail["item_id"] == str(item.id)


async def test_document_access_no_membership_403_is_audited(fake_session_factory, test_db):
    """403（策略放行但非成员）必落审计 reason=no_membership"""
    from app.api.v1.knowledge import _check_document_access_permission

    item = KnowledgeItem(id=uuid.uuid4(), title="机密文档", content="x", classification="secret")
    kb = KnowledgeBase(id=uuid.uuid4(), name="KB", tenant_id=TENANT_ID,
                       allow_secret_preview=True, allow_secret_download=False)
    current_user = {"user_id": str(USER_ID), "role": "user", "tenant_id": str(TENANT_ID)}

    with pytest.raises(HTTPException) as exc_info:
        await _check_document_access_permission(test_db, item, kb, current_user, "preview")
    assert exc_info.value.status_code == 403

    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "document_access_attempt")
    )).scalars().all()
    assert len(logs) == 1
    assert logs[0].detail["allowed"] is False
    assert logs[0].detail["reason"] == "no_membership"


async def test_document_access_allowed_path_is_audited(fake_session_factory, test_db):
    """放行路径（public）落审计 allowed=true"""
    from app.api.v1.knowledge import _check_document_access_permission

    item = KnowledgeItem(id=uuid.uuid4(), title="公开文档", content="x", classification="public")
    kb = KnowledgeBase(id=uuid.uuid4(), name="KB", tenant_id=TENANT_ID)
    current_user = {"user_id": str(USER_ID), "role": "user", "tenant_id": str(TENANT_ID)}

    await _check_document_access_permission(test_db, item, kb, current_user, "preview")

    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "document_access_attempt")
    )).scalars().all()
    assert len(logs) == 1
    assert logs[0].detail["allowed"] is True
    assert logs[0].detail["classification"] == "public"


# ==================== 3. 高危规则触发判定 ====================


async def test_secret_retrieve_spike_rule(sync_db):
    """secret_retrieve_spike：单用户 30 分钟内 secret 检索 >= threshold 触发告警"""
    rule = AuditRule(name="secret 检索突增", rule_type="secret_retrieve_spike",
                     enabled=True, config={"window_minutes": 30, "threshold": 20})
    now = _now_naive()
    for _ in range(25):
        _add_log(sync_db, user_id=USER_ID, action="retrieve",
                 detail={"classification": ["secret"], "filtered_count": 0},
                 created_at=now - timedelta(minutes=1))
    sync_db.commit()

    alerts = audit_task._check_secret_retrieve_spike(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["op_count"] == 25
    assert alerts[0]["context"]["rule_type"] == "secret_retrieve_spike"
    assert alerts[0]["severity"] == "warning"  # 25 >= 20 但 < 40（threshold*2）→ warning


async def test_secret_retrieve_spike_rule_below_threshold(sync_db):
    """低于阈值不触发"""
    rule = AuditRule(name="secret 检索突增", rule_type="secret_retrieve_spike",
                     enabled=True, config={"window_minutes": 30, "threshold": 20})
    now = _now_naive()
    for _ in range(5):
        _add_log(sync_db, user_id=USER_ID, action="retrieve",
                 detail={"classification": ["secret"]},
                 created_at=now - timedelta(minutes=1))
    sync_db.commit()
    assert audit_task._check_secret_retrieve_spike(sync_db, rule) == []


async def test_secret_403_storm_rule(sync_db):
    """secret_403_storm：单 IP 10 分钟内 403 拦截 >= threshold 触发告警"""
    rule = AuditRule(name="密集 403", rule_type="secret_403_storm",
                     enabled=True, config={"window_minutes": 10, "threshold": 10})
    now = _now_naive()
    for _ in range(12):
        _add_log(sync_db, user_id=USER_ID, action="document_access_attempt",
                 detail={"allowed": False, "classification": "secret"},
                 ip_address="203.0.113.9",
                 created_at=now - timedelta(minutes=1))
    sync_db.commit()

    alerts = audit_task._check_secret_403_storm(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["ip_address"] == "203.0.113.9"
    assert alerts[0]["context"]["op_count"] == 12


async def test_combination_attack_rule(sync_db):
    """combination_attack：同 IP 窗口内 secret 检索 + 密集 403 触发告警"""
    rule = AuditRule(name="组合攻击", rule_type="combination_attack",
                     enabled=True, config={"window_minutes": 10, "threshold": 10})
    now = _now_naive()
    # 同 IP：12 次 403 + 1 次 secret 检索
    for _ in range(12):
        _add_log(sync_db, user_id=USER_ID, action="document_access_attempt",
                 detail={"allowed": False, "classification": "secret"},
                 ip_address="198.51.100.7", created_at=now - timedelta(minutes=1))
    _add_log(sync_db, user_id=USER_ID, action="retrieve",
             detail={"classification": ["secret"]},
             ip_address="198.51.100.7", created_at=now - timedelta(minutes=1))
    # 另一 IP：仅 403（无检索探测），不应触发组合告警
    for _ in range(12):
        _add_log(sync_db, user_id=USER_ID, action="document_access_attempt",
                 detail={"allowed": False, "classification": "secret"},
                 ip_address="198.51.100.8", created_at=now - timedelta(minutes=1))
    sync_db.commit()

    alerts = audit_task._check_combination_attack(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["ip_address"] == "198.51.100.7"


async def test_combination_attack_realtime_log_triggers_alert(sync_db):
    """M5 联动：窗口内存在 action=combination_attack 审计日志即触发告警（即使 403 不足阈值）"""
    rule = AuditRule(name="组合攻击", rule_type="combination_attack",
                     enabled=True, config={"window_minutes": 10, "threshold": 10})
    now = _now_naive()
    # M5 实时降级写入的 combination_attack 审计（detail 含 session_id/total_hits）
    _add_log(sync_db, user_id=USER_ID, action="combination_attack",
             detail={"session_id": "sess-1", "secret_hits": 3, "total_hits": 15,
                     "limit": 10, "degraded": True, "classification": ["secret"]},
             created_at=now - timedelta(minutes=1))
    # 少量 403（低于阈值 10），不应产生 storm 告警
    for _ in range(3):
        _add_log(sync_db, user_id=USER_ID, action="document_access_attempt",
                 detail={"allowed": False, "classification": "secret"},
                 ip_address="203.0.113.10", created_at=now - timedelta(minutes=1))
    sync_db.commit()

    alerts = audit_task._check_combination_attack(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["source"] == "realtime_combination_attack"
    assert alerts[0]["context"]["session_id"] == "sess-1"
    assert alerts[0]["context"]["total_hits"] == 15
    assert alerts[0]["context"]["user_id"] == str(USER_ID)
    assert "实时降级" in alerts[0]["title"]


async def test_combination_attack_realtime_log_dedup(sync_db):
    """M5 联动：同一会话/用户的多条 combination_attack 日志窗口内只告警一次"""
    rule = AuditRule(name="组合攻击", rule_type="combination_attack",
                     enabled=True, config={"window_minutes": 10, "threshold": 10})
    now = _now_naive()
    for i in range(3):
        _add_log(sync_db, user_id=USER_ID, action="combination_attack",
                 detail={"session_id": "sess-dup", "total_hits": 11 + i},
                 created_at=now - timedelta(minutes=i + 1))
    sync_db.commit()

    alerts = audit_task._check_combination_attack(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["source"] == "realtime_combination_attack"


async def test_off_hours_secret_rule(sync_db, monkeypatch):
    """off_hours_secret：非工作时间 secret 访问触发告警（复用 off_hours 引擎）"""
    monkeypatch.setattr(audit_task, "_is_in_time_range", lambda *a: True)
    rule = AuditRule(name="非工作时间 secret", rule_type="off_hours_secret",
                     enabled=True, config={"window_minutes": 30, "severity": "warning"})
    now = _now_naive()
    for _ in range(3):
        _add_log(sync_db, user_id=USER_ID, action="retrieve",
                 detail={"classification": ["secret"]},
                 created_at=now - timedelta(minutes=2))
    sync_db.commit()

    alerts = audit_task._check_off_hours_secret(sync_db, rule)
    assert len(alerts) == 1
    assert alerts[0]["context"]["rule_type"] == "off_hours_secret"
    assert alerts[0]["context"]["op_count"] == 3


async def test_off_hours_secret_rule_in_work_hours(sync_db, monkeypatch):
    """工作时间内不触发"""
    monkeypatch.setattr(audit_task, "_is_in_time_range", lambda *a: False)
    rule = AuditRule(name="非工作时间 secret", rule_type="off_hours_secret",
                     enabled=True, config={})
    _add_log(sync_db, user_id=USER_ID, action="retrieve",
             detail={"classification": ["secret"]})
    sync_db.commit()
    assert audit_task._check_off_hours_secret(sync_db, rule) == []


# ==================== 4. 规则种子幂等注册 ====================


async def test_ensure_default_secret_rules_idempotent(sync_db):
    """M7 种子规则幂等注册：首次 4 条，二次 0 条"""
    assert audit_task._ensure_default_secret_rules(sync_db) == 4
    sync_db.commit()

    rules = sync_db.execute(select(AuditRule)).scalars().all()
    types = {r.rule_type for r in rules}
    assert {"secret_retrieve_spike", "secret_403_storm",
            "combination_attack", "off_hours_secret"} <= types

    # 幂等：再次调用不重复插入
    assert audit_task._ensure_default_secret_rules(sync_db) == 0
    sync_db.commit()
    assert len(sync_db.execute(select(AuditRule)).scalars().all()) == 4


# ==================== 5. 密级周报聚合 ====================


async def test_secret_access_weekly_summary_aggregation(sync_db):
    """secret_access_weekly 按用户汇总：敏感访问 / 拦截 / 令牌使用"""
    period_end = _now_naive()
    period_start = period_end - timedelta(days=7)
    # 插入时间取窗口内（早于 period_end，避免 created_at == period_end 被 < 排除）
    t = period_end - timedelta(hours=1)

    # U1: 2 次 retrieve secret + 1 次 document_access_attempt 拦截(secret)
    for _ in range(2):
        _add_log(sync_db, user_id=USER_ID, action="retrieve",
                 detail={"classification": ["secret"]}, created_at=t)
    _add_log(sync_db, user_id=USER_ID, action="document_access_attempt",
             detail={"allowed": False, "classification": "secret"}, created_at=t)
    # U2: 1 次 token_used(secret) + 1 次 retrieve internal（非敏感，不计）
    _add_log(sync_db, user_id=USER_ID_2, action="token_used",
             detail={"classification": "secret"}, created_at=t)
    _add_log(sync_db, user_id=USER_ID_2, action="retrieve",
             detail={"classification": ["internal"]}, created_at=t)
    # 全局：1 次 token_issued
    _add_log(sync_db, user_id=USER_ID, action="token_issued",
             detail={"classification": "secret"}, created_at=t)
    sync_db.commit()

    summary = audit_task._build_secret_access_weekly_summary(sync_db, period_start, period_end)
    assert summary["period_type"] == "secret_access_weekly"
    assert summary["total_sensitive_access"] == 4  # U1:3 + U2 token_used:1
    assert summary["blocked_count"] == 1
    assert summary["token_issued"] == 1
    assert summary["token_used"] == 1

    by_user = {u["user_id"]: u for u in summary["by_user"]}
    assert str(USER_ID) in by_user
    assert by_user[str(USER_ID)]["sensitive_access"] == 3
    assert by_user[str(USER_ID)]["blocked"] == 1
    assert by_user[str(USER_ID)]["classifications"] == ["secret"]
    assert by_user[str(USER_ID_2)]["token_used"] == 1
    assert by_user[str(USER_ID_2)]["sensitive_access"] == 1
