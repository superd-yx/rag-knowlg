"""审计日志增强（Phase 14-16）端点测试

覆盖：AuditRule CRUD / AuditAlert 查询 / 操作回放 / 合规报表 / 风险用户 / 保留策略 / SSE 鉴权
"""
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import get_current_user
from app.main import app
from app.models.audit import AuditRule, AuditAlert, AuditReport

SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


@pytest.fixture
def admin_client(client):
    """注入 super_admin 上下文的 client"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


# ============================================================
# 1. AuditRule CRUD
# ============================================================


async def test_create_audit_rule(admin_client):
    """POST /ops/audit/rules 创建规则"""
    resp = await admin_client.post("/api/v1/ops/audit/rules", json={
        "name": "测试-失败率突增",
        "rule_type": "failure_rate_spike",
        "enabled": True,
        "config": {"window_minutes": 5, "threshold": 0.5, "min_total": 10},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["name"] == "测试-失败率突增"
    assert body["data"]["rule_type"] == "failure_rate_spike"


async def test_list_audit_rules(admin_client, test_db):
    """GET /ops/audit/rules 列表"""
    # 直接插入一条规则
    rule = AuditRule(
        name="列表测试规则",
        rule_type="ip_concentration",
        enabled=True,
        config={"window_minutes": 10, "max_unique_users": 5, "min_operations": 30},
    )
    test_db.add(rule)
    await test_db.commit()

    resp = await admin_client.get("/api/v1/ops/audit/rules")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert body["data"]["total"] >= 1
    names = [r["name"] for r in body["data"]["items"]]
    assert "列表测试规则" in names


async def test_update_audit_rule(admin_client, test_db):
    """PUT /ops/audit/rules/{id} 更新"""
    rule = AuditRule(
        name="待更新规则",
        rule_type="user_frequency_spike",
        enabled=True,
        config={"window_minutes": 5, "threshold": 50},
    )
    test_db.add(rule)
    await test_db.commit()
    await test_db.refresh(rule)

    resp = await admin_client.put(f"/api/v1/ops/audit/rules/{rule.id}", json={
        "name": "已更新规则",
        "enabled": False,
        "config": {"window_minutes": 10, "threshold": 100},
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["name"] == "已更新规则"
    assert body["data"]["enabled"] is False


async def test_delete_audit_rule(admin_client, test_db):
    """DELETE /ops/audit/rules/{id} 删除"""
    rule = AuditRule(
        name="待删除规则",
        rule_type="off_hours_sensitive",
        enabled=True,
        config={"actions": ["delete"], "severity": "warning"},
    )
    test_db.add(rule)
    await test_db.commit()
    await test_db.refresh(rule)
    rule_id = rule.id

    resp = await admin_client.delete(f"/api/v1/ops/audit/rules/{rule_id}")
    assert resp.status_code == 200
    assert resp.json()["success"] is True


# ============================================================
# 2. AuditAlert
# ============================================================


async def test_get_audit_alerts(admin_client, test_db):
    """GET /ops/audit/alerts 列表"""
    rule = AuditRule(name="告警测试规则", rule_type="failure_rate_spike", enabled=True, config={})
    test_db.add(rule)
    await test_db.commit()
    await test_db.refresh(rule)

    alert = AuditAlert(
        rule_id=rule.id,
        rule_name="告警测试规则",
        severity="warning",
        title="测试告警",
        description="测试描述",
        context={"count": 10},
        status="open",
    )
    test_db.add(alert)
    await test_db.commit()

    resp = await admin_client.get("/api/v1/ops/audit/alerts")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["total"] >= 1


async def test_ack_audit_alert(admin_client, test_db):
    """POST /ops/audit/alerts/{id}/ack 确认告警"""
    rule = AuditRule(name="确认测试规则", rule_type="failure_rate_spike", enabled=True, config={})
    test_db.add(rule)
    await test_db.commit()
    await test_db.refresh(rule)

    alert = AuditAlert(
        rule_id=rule.id,
        rule_name="确认测试规则",
        severity="critical",
        title="待确认告警",
        description="",
        context={},
        status="open",
    )
    test_db.add(alert)
    await test_db.commit()
    await test_db.refresh(alert)

    resp = await admin_client.post(f"/api/v1/ops/audit/alerts/{alert.id}/ack")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["status"] == "acknowledged"


# ============================================================
# 3. 操作回放
# ============================================================


async def test_replay_by_user(admin_client, test_db):
    """GET /ops/audit/replay/user/{user_id} 按用户回放"""
    from app.models.analytics import AuditLog

    user_id = uuid.uuid4()
    now = datetime.now(timezone.utc)
    for i in range(3):
        log = AuditLog(
            user_id=user_id,
            tenant_id=None,
            action="login",
            resource_type="auth",
            resource_id=None,
            ip_address="127.0.0.1",
            user_agent="test-agent",
            detail={"status": 200, "path": "/api/v1/auth/login", "method": "POST", "duration_ms": 50},
            created_at=now - timedelta(minutes=i),
        )
        test_db.add(log)
    await test_db.commit()

    resp = await admin_client.get(f"/api/v1/ops/audit/replay/user/{user_id}")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["total"] >= 3


async def test_replay_sessions_list(admin_client, test_db):
    """GET /ops/audit/replay/sessions 会话列表"""
    from app.models.analytics import AuditLog

    now = datetime.now(timezone.utc)
    log = AuditLog(
        user_id=uuid.uuid4(),
        tenant_id=None,
        action="create",
        resource_type="knowledge",
        resource_id=None,
        ip_address="192.168.1.100",
        user_agent="Mozilla/5.0",
        detail={"status": 200, "path": "/api/v1/knowledge", "method": "POST", "duration_ms": 100},
        created_at=now,
    )
    test_db.add(log)
    await test_db.commit()

    resp = await admin_client.get("/api/v1/ops/audit/replay/sessions")
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["data"]["items"]) >= 1


# ============================================================
# 4. 合规报表
# ============================================================


async def test_generate_audit_report(admin_client, monkeypatch):
    """POST /ops/audit/reports/generate 手动生成报表（mock 同步线程执行）"""
    import asyncio
    from app.models.audit import AuditReport

    fake_report = AuditReport(
        period_type="daily",
        period_start=datetime(2026, 7, 18),
        period_end=datetime(2026, 7, 19),
        summary={"total": 0, "failed": 0, "active_users": 0},
        file_path=None,
    )

    async def _fake_to_thread(fn, *args, **kwargs):
        return fake_report

    monkeypatch.setattr(asyncio, "to_thread", _fake_to_thread)

    resp = await admin_client.post("/api/v1/ops/audit/reports/generate", json={
        "period_type": "daily",
        "period_start": "2026-07-18T00:00:00",
        "period_end": "2026-07-19T00:00:00",
    })
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert "id" in body["data"]


async def test_list_audit_reports(admin_client, test_db):
    """GET /ops/audit/reports 列表"""
    report = AuditReport(
        period_type="daily",
        period_start=datetime.now(timezone.utc) - timedelta(days=1),
        period_end=datetime.now(timezone.utc),
        summary={"total": 100, "failed": 5},
        file_path=None,
    )
    test_db.add(report)
    await test_db.commit()

    resp = await admin_client.get("/api/v1/ops/audit/reports")
    assert resp.status_code == 200
    body = resp.json()
    assert body["data"]["total"] >= 1


# ============================================================
# 5. 风险用户 + 保留策略
# ============================================================


async def test_get_risk_users(admin_client):
    """GET /ops/audit/risk-users 风险用户列表"""
    resp = await admin_client.get("/api/v1/ops/audit/risk-users?limit=10")
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is True
    assert isinstance(body["data"]["items"], list)


async def test_get_and_update_retention(admin_client):
    """GET + PUT /ops/audit/retention 查询+更新保留策略"""
    # 查询初始状态
    resp_get = await admin_client.get("/api/v1/ops/audit/retention")
    assert resp_get.status_code == 200
    assert resp_get.json()["data"]["retention_days"] == 90  # 默认值

    # 更新
    resp_put = await admin_client.put("/api/v1/ops/audit/retention", json={
        "retention_days": 180,
        "realtime_push_enabled": True,
        "off_hours_start": "23:00",
        "off_hours_end": "05:00",
    })
    assert resp_put.status_code == 200
    assert resp_put.json()["success"] is True

    # 再次 GET 验证更新已生效
    resp_get2 = await admin_client.get("/api/v1/ops/audit/retention")
    assert resp_get2.status_code == 200
    assert resp_get2.json()["data"]["retention_days"] == 180


# ============================================================
# 6. SSE 鉴权
# ============================================================


async def test_audit_stream_requires_auth(client):
    """无 token GET /ops/audit/stream → 401"""
    resp = await client.get("/api/v1/ops/audit/stream")
    assert resp.status_code == 401


async def test_audit_alerts_stream_requires_auth(client):
    """无 token GET /ops/audit/alerts/stream → 401"""
    resp = await client.get("/api/v1/ops/audit/alerts/stream")
    assert resp.status_code == 401
