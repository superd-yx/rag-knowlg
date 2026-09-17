"""权限安全回归测试

覆盖：
- 注册接口忽略客户端传入的 role/tenant_id：落库角色恒为 viewer，租户由服务端默认租户机制决定
- 全局搜索必须登录（未登录 401）
- 全局搜索 knowledge 按当前用户租户过滤，且仅返回可检索（approved 且内容非空）条目
- 全局搜索 users 对普通用户不暴露 email/role，admin/super_admin 可见
"""
import uuid

from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User

TENANT_A = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
TENANT_B = uuid.UUID("00000000-0000-0000-0000-0000000000a2")
OTHER_TENANT = uuid.UUID("00000000-0000-0000-0000-0000000000ff")
VIEWER = uuid.UUID("10000000-0000-0000-0000-000000000001")


def _ctx(user_id: uuid.UUID, role: str = "user", tenant_id: uuid.UUID = TENANT_A) -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(tenant_id) if tenant_id else None,
        "username": f"u{user_id.hex[:8]}",
    }


# ==================== Task 1: 注册角色/租户注入防护 ====================

async def test_register_forces_viewer_and_server_tenant(test_db, client):
    """以 role=super_admin + 指定 tenant_id 注册 → 落库角色恒为 viewer、tenant 为服务端默认租户"""
    default_tenant = Tenant(name="默认租户", code="default", status="active")
    test_db.add(default_tenant)
    await test_db.flush()

    resp = await client.post("/api/v1/auth/register", json={
        "username": "evil_register",
        "password": "Str0ng!Passw0rd",
        "email": "evil@example.com",
        "role": "super_admin",
        "tenant_id": str(OTHER_TENANT),
    })
    assert resp.status_code == 200
    assert resp.json()["data"]["role"] == "viewer"

    user = (await test_db.execute(
        select(User).where(User.username == "evil_register")
    )).scalar_one()
    assert user.role == "viewer"
    assert user.tenant_id == default_tenant.id


async def test_register_without_default_tenant_leaves_none(test_db, client):
    """系统无任何启用租户时，新注册用户 tenant_id 为 None（不归属租户）"""
    resp = await client.post("/api/v1/auth/register", json={
        "username": "nobody_tenant",
        "password": "Str0ng!Passw0rd",
    })
    assert resp.status_code == 200

    user = (await test_db.execute(
        select(User).where(User.username == "nobody_tenant")
    )).scalar_one()
    assert user.role == "viewer"
    assert user.tenant_id is None


# ==================== Task 2: 全局搜索鉴权与权限过滤 ====================

async def test_global_search_requires_auth(client):
    """未登录调用全局搜索 → 401"""
    resp = await client.get("/api/v1/search/global", params={"q": "doc"})
    assert resp.status_code == 401


async def test_global_search_knowledge_tenant_scoped_and_searchable(test_db, client):
    """登录后跨租户知识条目不可见；非可检索（非 approved）条目不返回"""
    kb_a = KnowledgeBase(tenant_id=TENANT_A, name="kb-a",
                         default_classification="internal", max_classification="internal")
    kb_b = KnowledgeBase(tenant_id=TENANT_B, name="kb-b",
                         default_classification="internal", max_classification="internal")
    test_db.add_all([kb_a, kb_b])
    await test_db.flush()
    test_db.add_all([
        KnowledgeItem(kb_id=kb_a.id, title="alpha doc", content="alpha content", status="approved"),
        KnowledgeItem(kb_id=kb_a.id, title="draft doc", content="draft content", status="draft"),
        KnowledgeItem(kb_id=kb_b.id, title="beta doc", content="beta content", status="approved"),
    ])
    await test_db.flush()

    app.dependency_overrides[get_current_user] = lambda: _ctx(VIEWER, tenant_id=TENANT_A)
    try:
        resp = await client.get("/api/v1/search/global", params={"q": "doc", "scope": "knowledge"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200
    titles = [r["title"] for r in resp.json()["data"]["results"]["knowledge"]]
    assert "alpha doc" in titles
    assert "draft doc" not in titles
    assert "beta doc" not in titles


async def test_global_search_users_strips_email_role_for_normal_user(test_db, client):
    """普通用户搜索 users：结果不含 email/role"""
    test_db.add_all([
        User(id=VIEWER, username="alice", role="user", status="active",
             email="alice@example.com", tenant_id=TENANT_A),
    ])
    await test_db.flush()

    app.dependency_overrides[get_current_user] = lambda: _ctx(VIEWER, tenant_id=TENANT_A)
    try:
        resp = await client.get("/api/v1/search/global", params={"q": "alice", "scope": "users"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200
    items = resp.json()["data"]["results"]["users"]
    assert items and items[0]["username"] == "alice"
    assert "email" not in items[0]
    assert "role" not in items[0]
    assert {"id", "username", "display_name", "type"} <= set(items[0].keys())


async def test_global_search_users_admin_sees_email_role(test_db, client):
    """admin 搜索 users：结果保留 email/role"""
    test_db.add_all([
        User(id=VIEWER, username="alice", role="user", status="active",
             email="alice@example.com", tenant_id=TENANT_A),
    ])
    await test_db.flush()

    app.dependency_overrides[get_current_user] = lambda: _ctx(VIEWER, role="admin", tenant_id=None)
    try:
        resp = await client.get("/api/v1/search/global", params={"q": "alice", "scope": "users"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200
    items = resp.json()["data"]["results"]["users"]
    assert items and items[0]["username"] == "alice"
    assert "email" in items[0]
    assert "role" in items[0]
