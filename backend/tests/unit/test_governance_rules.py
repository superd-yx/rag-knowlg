"""P1-13 数据治理中台：治理规则 CRUD / 版本化 / 租户隔离 单元测试"""
import uuid

import pytest
from sqlalchemy import select

from app.models.governance import GovernanceRule

from tests.unit.test_governance_helpers import (
    TENANT_USER,
    gov_admin_client,
    seed_tenant_kb,
)


async def test_rules_unauthorized(client):
    """无 token 访问治理规则 → 401"""
    resp = await client.get("/api/v1/governance/rules")
    assert resp.status_code == 401
    resp = await client.put("/api/v1/governance/rules", json={
        "name": "r1", "rule_type": "clean", "config": {},
    })
    assert resp.status_code == 401


async def test_rules_role_forbidden(client):
    """普通 user 访问治理规则 → 403（需 admin/治理角色）"""
    from app.core.security import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: TENANT_USER
    try:
        resp = await client.get("/api/v1/governance/rules")
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_upsert_and_list_rules(gov_admin_client, test_db):
    """规则创建 + 配置变化版本 +1 + 列表查询"""
    resp = await gov_admin_client.put("/api/v1/governance/rules", json={
        "name": "温度单位统一",
        "rule_type": "term",
        "config": {"term_rules": [{"mode": "replace", "pattern": "℃", "replacement": "度"}]},
    })
    assert resp.status_code == 200, resp.text
    rule_id = resp.json()["data"]["id"]
    assert resp.json()["data"]["version"] == 1

    # 配置变化 → 版本 +1
    resp = await gov_admin_client.put("/api/v1/governance/rules", json={
        "name": "温度单位统一",
        "rule_type": "term",
        "config": {"term_rules": [{"mode": "replace", "pattern": "℃", "replacement": "摄氏度"}]},
    })
    assert resp.status_code == 200
    assert resp.json()["data"]["version"] == 2
    assert resp.json()["data"]["id"] == rule_id

    # 列表查询
    resp = await gov_admin_client.get("/api/v1/governance/rules")
    assert resp.status_code == 200
    items = resp.json()["data"]
    assert any(r["name"] == "温度单位统一" and r["version"] == 2 for r in items)

    # DB 验证：同一条记录版本已更新
    row = (await test_db.execute(select(GovernanceRule))).scalar_one()
    assert row.version == 2
    assert row.config_json["term_rules"][0]["replacement"] == "摄氏度"


async def test_upsert_same_config_no_version_bump(gov_admin_client, test_db):
    """配置未变化时仅刷新 enabled，不重复升版本"""
    body = {"name": "去水印", "rule_type": "clean", "config": {"enabled": {"watermark": True}}}
    r1 = await gov_admin_client.put("/api/v1/governance/rules", json=body)
    assert r1.status_code == 200
    r2 = await gov_admin_client.put("/api/v1/governance/rules", json={**body, "enabled": False})
    assert r2.status_code == 200
    assert r2.json()["data"]["version"] == 1
    assert r2.json()["data"]["enabled"] is False


async def test_rules_tenant_isolation(client, test_db):
    """租户隔离：租户用户只能看到全局规则 + 本租户规则"""
    from app.core.security import get_current_user
    from app.main import app
    kb_id = await seed_tenant_kb(test_db)  # noqa: F841
    # super_admin 创建全局规则
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": "00000000-0000-0000-0000-000000000001",
        "role": "super_admin",
        "tenant_id": None,
    }
    try:
        resp = await client.put("/api/v1/governance/rules", json={
            "name": "全局校验规则", "rule_type": "validate", "config": {"pass_threshold": 0.7},
        })
        assert resp.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # 租户用户（role=user 被 403；改用 tenant_admin 角色）
    tenant_admin = {
        "user_id": "00000000-0000-0000-0000-000000000003",
        "role": "tenant_admin",
        "tenant_id": "00000000-0000-0000-0000-000000000100",
    }
    app.dependency_overrides[get_current_user] = lambda: tenant_admin
    try:
        resp = await client.put("/api/v1/governance/rules", json={
            "name": "租户专用规则", "rule_type": "clean", "config": {"enabled": {"dedup": False}},
        })
        assert resp.status_code == 200

        resp = await client.get("/api/v1/governance/rules")
        assert resp.status_code == 200
        items = resp.json()["data"]
        names = {r["name"] for r in items}
        # 全局规则 + 本租户规则可见
        assert "全局校验规则" in names
        assert "租户专用规则" in names
        # 租户规则 tenant_id 为本租户
        tenant_rules = [r for r in items if r["name"] == "租户专用规则"]
        assert tenant_rules and tenant_rules[0]["tenant_id"] == "00000000-0000-0000-0000-000000000100"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
