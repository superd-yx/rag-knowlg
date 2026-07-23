"""知识库端点测试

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


async def test_list_bases_unauthorized(client):
    """无 token GET /knowledge/bases → 401"""
    resp = await client.get("/api/v1/knowledge/bases")
    assert resp.status_code == 401


async def test_list_items_unauthorized(client):
    """无 token GET /knowledge/items → 401"""
    resp = await client.get("/api/v1/knowledge/items")
    assert resp.status_code == 401


async def test_create_item_unauthorized(client):
    """无 token POST /knowledge/items → 401"""
    resp = await client.post("/api/v1/knowledge/items", json={
        "title": "测试条目",
        "kb_id": "00000000-0000-0000-0000-000000000001",
    })
    assert resp.status_code == 401


async def test_list_bases_authorized(client):
    """mock super_admin GET /knowledge/bases → 200，包含 data 字段"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.get("/api/v1/knowledge/bases")
        assert resp.status_code == 200
        body = resp.json()
        assert body["success"] is True
        assert "data" in body
    finally:
        app.dependency_overrides.pop(get_current_user, None)
