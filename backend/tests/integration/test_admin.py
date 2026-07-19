"""admin 管理端点测试

覆盖关键端点的 401 鉴权与 super_admin 权限下的响应结构验证。
"""
from app.core.security import get_current_user
from app.main import app


# 测试用 super_admin 用户（valid UUID，兼容需要 uuid.UUID 转换的端点）
SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


async def test_users_simple_unauthorized(client):
    """无 token GET /admin/users/simple → 401"""
    resp = await client.get("/api/v1/admin/users/simple")
    assert resp.status_code == 401


async def test_users_list_unauthorized(client):
    """无 token GET /admin/users → 401"""
    resp = await client.get("/api/v1/admin/users")
    assert resp.status_code == 401


async def test_users_create_unauthorized(client):
    """无 token POST /admin/users → 401"""
    resp = await client.post("/api/v1/admin/users", json={
        "username": "testuser",
        "password": "Test@1234",
        "display_name": "测试用户",
    })
    assert resp.status_code == 401


async def test_users_simple_authorized_empty(client):
    """mock super_admin GET /admin/users/simple → 200，data 是 list"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.get("/api/v1/admin/users/simple")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert isinstance(body["data"], list)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
