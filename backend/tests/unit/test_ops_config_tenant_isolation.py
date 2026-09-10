"""配置中心按租户隔离 + 仅管理员可配置 单元测试

覆盖：
- 租户隔离：A 租户配置不出现在 B 租户的 list；B 只看到自己 + 全局
- 全局回退：租户未配置某项时回退全局默认值
- 写隔离：A 租户 admin 写入后只影响 A；B 租户看不到 A 的配置
- 权限：非 admin（viewer）写配置 → 403
- super_admin：可写全局默认 / 可显式指定租户写入
"""
import uuid

import pytest

from app.api.v1.ops import _require_config_admin
from app.core.security import get_current_user
from app.main import app
from app.models.ops import OpsConfig

TENANT_A = uuid.UUID("00000000-0000-0000-0000-000000000100")
TENANT_B = uuid.UUID("00000000-0000-0000-0000-000000000200")
ADMIN_A = uuid.UUID("10000000-0000-0000-0000-000000000001")
ADMIN_B = uuid.UUID("10000000-0000-0000-0000-000000000002")
SUPER = uuid.UUID("10000000-0000-0000-0000-000000000003")
VIEWER = uuid.UUID("10000000-0000-0000-0000-000000000004")


def _ctx(user_id, role="admin", tenant_id=None):
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(tenant_id) if tenant_id else None,
        "username": f"u{user_id.hex[:8]}",
    }


async def _seed(test_db, category="monitoring", key="k1", value=None, tenant_id=None, updated_by=None):
    row = OpsConfig(
        category=category,
        key=key,
        value=value if value is not None else {"v": 1},
        tenant_id=tenant_id,
        updated_by=updated_by,
    )
    test_db.add(row)
    await test_db.flush()
    return row


async def _get(client, path, user, **params):
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        return await client.get(path, params=params or None)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _put(client, path, payload, user, **params):
    app.dependency_overrides[get_current_user] = lambda: user
    try:
        return await client.put(path, json=payload, params=params or None)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1. 租户隔离（list） ====================

async def test_list_tenant_isolation(client, test_db):
    """A 租户配置不出现在 B 租户的 list；B 只看到自己 + 全局"""
    await _seed(test_db, category="monitoring", key="a_key", value={"v": "a"}, tenant_id=TENANT_A)
    await _seed(test_db, category="monitoring", key="b_key", value={"v": "b"}, tenant_id=TENANT_B)
    await _seed(test_db, category="monitoring", key="global_key", value={"v": "g"})  # tenant_id=None

    resp_a = await _get(client, "/api/v1/ops/config/list", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.status_code == 200, resp_a.text
    keys_a = {it["key"] for it in resp_a.json()["data"]["items"]}
    assert "a_key" in keys_a
    assert "global_key" in keys_a
    assert "b_key" not in keys_a  # B 租户配置不可见

    resp_b = await _get(client, "/api/v1/ops/config/list", _ctx(ADMIN_B, tenant_id=TENANT_B))
    assert resp_b.status_code == 200, resp_b.text
    keys_b = {it["key"] for it in resp_b.json()["data"]["items"]}
    assert "b_key" in keys_b
    assert "global_key" in keys_b
    assert "a_key" not in keys_b  # A 租户配置不可见


async def test_list_scope_and_tenant_overrides_global(client, test_db):
    """scope 字段标识；同 key 租户级优先时不重复返回全局"""
    await _seed(test_db, category="monitoring", key="dup_key", value={"v": "global"}, updated_by=None)
    await _seed(test_db, category="monitoring", key="dup_key", value={"v": "tenant"}, tenant_id=TENANT_A)
    await _seed(test_db, category="monitoring", key="global_only", value={"v": "g"}, updated_by=None)

    resp = await _get(client, "/api/v1/ops/config/list", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    dup = [it for it in items if it["key"] == "dup_key"]
    # 租户级优先：只返回一条 scope=tenant 的记录
    assert len(dup) == 1
    assert dup[0]["scope"] == "tenant"
    assert dup[0]["value"] == {"v": "tenant"}

    global_items = [it for it in items if it["scope"] == "global"]
    assert global_items, "应包含全局默认项"
    assert any(it["key"] == "global_only" for it in global_items)
    assert global_items[0]["updated_by"] == "系统默认/全局默认"


# ==================== 2. 全局回退（GET 读取） ====================

async def test_get_monitoring_tenant_fallback_to_global(client, test_db):
    """租户未配置某项时回退全局默认值"""
    await _seed(test_db, category="monitoring", key="ttft_threshold_sec", value=5)  # 全局 5

    # A 未配置 → 回退全局 5
    resp_a = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.status_code == 200, resp_a.text
    assert resp_a.json()["data"]["ttft_threshold_sec"] == 5


async def test_get_monitoring_tenant_overrides_global(client, test_db):
    """租户配置优先于全局"""
    await _seed(test_db, category="monitoring", key="ttft_threshold_sec", value=5)  # 全局 5
    await _seed(test_db, category="monitoring", key="ttft_threshold_sec", value=8, tenant_id=TENANT_A)

    resp_a = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.status_code == 200, resp_a.text
    assert resp_a.json()["data"]["ttft_threshold_sec"] == 8  # A 取租户级

    resp_b = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_B, tenant_id=TENANT_B))
    assert resp_b.status_code == 200, resp_b.text
    assert resp_b.json()["data"]["ttft_threshold_sec"] == 5  # B 未配置 → 回退全局


# ==================== 3. 写隔离（A 租户写入只影响 A） ====================

async def test_update_monitoring_writes_own_tenant_only(client, test_db):
    """A 租户 admin 写入后只影响 A；B 租户看不到 A 的配置"""
    await _seed(test_db, category="monitoring", key="ttft_threshold_sec", value=5)  # 全局 5

    resp = await _put(
        client, "/api/v1/ops/config/monitoring",
        {"ttft_threshold_sec": 8}, _ctx(ADMIN_A, tenant_id=TENANT_A),
    )
    assert resp.status_code == 200, resp.text

    # A 看到 8
    resp_a = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.json()["data"]["ttft_threshold_sec"] == 8
    # B 仍是全局 5（看不到 A 的租户覆盖）
    resp_b = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_B, tenant_id=TENANT_B))
    assert resp_b.json()["data"]["ttft_threshold_sec"] == 5
    # 全局默认未被污染（super_admin 全局视角仍是 5）
    resp_super = await _get(client, "/api/v1/ops/config/monitoring", _ctx(SUPER, role="super_admin"))
    assert resp_super.json()["data"]["ttft_threshold_sec"] == 5

    # list：B 视角不含 A 的租户记录
    list_b = await _get(client, "/api/v1/ops/config/list", _ctx(ADMIN_B, tenant_id=TENANT_B))
    keys_b = {it["key"] for it in list_b.json()["data"]["items"]}
    assert "ttft_threshold_sec" in keys_b  # 全局项可见
    for it in list_b.json()["data"]["items"]:
        if it["key"] == "ttft_threshold_sec":
            assert it["scope"] == "global"  # B 看到的仍是全局作用域


async def test_update_backup_config_tenant_isolation(client, test_db):
    """备份配置同样按租户隔离写入"""
    resp = await _put(
        client, "/api/v1/ops/backup/config",
        {"enabled": True, "frequency": "daily", "hour": 3, "minute": 0},
        _ctx(ADMIN_A, tenant_id=TENANT_A),
    )
    assert resp.status_code == 200, resp.text

    resp_a = await _get(client, "/api/v1/ops/backup/config", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.json()["data"]["enabled"] is True
    resp_b = await _get(client, "/api/v1/ops/backup/config", _ctx(ADMIN_B, tenant_id=TENANT_B))
    assert resp_b.json()["data"]["enabled"] is False  # B 回退全局默认


# ==================== 4. 权限：非 admin 写 → 403 ====================

async def test_viewer_cannot_write_config(client, test_db):
    """viewer 写配置 → 403"""
    resp = await _put(
        client, "/api/v1/ops/config/monitoring",
        {"ttft_threshold_sec": 9}, _ctx(VIEWER, role="viewer"),
    )
    assert resp.status_code == 403

    resp_test = await _put(
        client, "/api/v1/ops/tests/config",
        {"timeout": 999}, _ctx(VIEWER, role="viewer"),
    )
    assert resp_test.status_code == 403

    resp_backup = await _put(
        client, "/api/v1/ops/backup/config",
        {"enabled": True}, _ctx(VIEWER, role="viewer"),
    )
    assert resp_backup.status_code == 403


def test_require_config_admin_role_gate():
    """显式角色兜底：非 admin/super_admin 直接 403「仅管理员可配置」"""
    with pytest.raises(Exception) as exc:
        _require_config_admin(_ctx(VIEWER, role="viewer"))
    assert exc.value.status_code == 403
    assert "仅管理员可配置" in exc.value.detail

    # admin / super_admin 通过
    _require_config_admin(_ctx(ADMIN_A, role="admin", tenant_id=TENANT_A))
    _require_config_admin(_ctx(SUPER, role="super_admin"))


# ==================== 5. super_admin：可写全局 / 指定租户 ====================

async def test_super_admin_write_global_default(client, test_db):
    """super_admin（无归属租户）不带 tenant_id 写入 → 全局默认"""
    resp = await _put(
        client, "/api/v1/ops/config/monitoring",
        {"ttft_threshold_sec": 6}, _ctx(SUPER, role="super_admin"),
    )
    assert resp.status_code == 200, resp.text

    # 全局视角可见
    resp_super = await _get(client, "/api/v1/ops/config/monitoring", _ctx(SUPER, role="super_admin"))
    assert resp_super.json()["data"]["ttft_threshold_sec"] == 6
    # 任意租户回退到该全局值
    resp_a = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.json()["data"]["ttft_threshold_sec"] == 6
    # DB 中确为全局（tenant_id NULL）
    from sqlalchemy import select
    row = (await test_db.execute(
        select(OpsConfig).where(
            OpsConfig.category == "monitoring", OpsConfig.key == "ttft_threshold_sec",
            OpsConfig.tenant_id.is_(None),
        )
    )).scalars().first()
    assert row is not None


async def test_super_admin_write_specified_tenant(client, test_db):
    """super_admin 可经 tenant_id 参数写入指定租户，且与全局互不影响"""
    await _seed(test_db, category="monitoring", key="ttft_threshold_sec", value=5)  # 全局 5

    resp = await _put(
        client, "/api/v1/ops/config/monitoring",
        {"ttft_threshold_sec": 7}, _ctx(SUPER, role="super_admin"),
        tenant_id=str(TENANT_A),
    )
    assert resp.status_code == 200, resp.text

    # A 租户视角 7
    resp_a = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_A, tenant_id=TENANT_A))
    assert resp_a.json()["data"]["ttft_threshold_sec"] == 7
    # B 租户回退全局 5（未受 A 影响）
    resp_b = await _get(client, "/api/v1/ops/config/monitoring", _ctx(ADMIN_B, tenant_id=TENANT_B))
    assert resp_b.json()["data"]["ttft_threshold_sec"] == 5
    # 全局视角仍是 5
    resp_super = await _get(client, "/api/v1/ops/config/monitoring", _ctx(SUPER, role="super_admin"))
    assert resp_super.json()["data"]["ttft_threshold_sec"] == 5


async def test_super_admin_list_specified_tenant(client, test_db):
    """super_admin list 可经 tenant_id 查看指定租户配置"""
    await _seed(test_db, category="monitoring", key="a_key", value={"v": "a"}, tenant_id=TENANT_A)
    await _seed(test_db, category="monitoring", key="global_key", value={"v": "g"})

    resp = await _get(
        client, "/api/v1/ops/config/list", _ctx(SUPER, role="super_admin"), tenant_id=str(TENANT_A)
    )
    assert resp.status_code == 200, resp.text
    keys = {it["key"] for it in resp.json()["data"]["items"]}
    assert "a_key" in keys
    assert "global_key" in keys
