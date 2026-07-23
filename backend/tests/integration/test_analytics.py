"""数据分析端点测试"""
from app.core.security import get_current_user
from app.main import app


# 测试用 super_admin 用户（valid UUID，兼容需要 uuid.UUID 转换的端点）
SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


async def test_overview_unauthorized(client):
    """无 token 返回 401"""
    resp = await client.get("/api/v1/analytics/overview")
    assert resp.status_code == 401


async def test_overview_returns_structure(client):
    """mock super_admin，验证响应包含知识库/对话/用户统计字段（即使值为 0）"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.get("/api/v1/analytics/overview")
        assert resp.status_code == 200
        data = resp.json()["data"]
        # 知识库统计
        assert "knowledge" in data
        assert "total_bases" in data["knowledge"]
        assert "total_items" in data["knowledge"]
        # 对话统计
        assert "chat" in data
        assert "total_sessions" in data["chat"]
        # 用户统计
        assert "users" in data
        assert "total_users" in data["users"]
        # 质量指标
        assert "quality" in data
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_ttft_top_returns_rag_ms(client):
    """验证 ttft_top 响应 items 每条含 rag_ms 字段"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.get("/api/v1/analytics/quality/ttft_top")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "items" in data
        assert isinstance(data["items"], list)
        for item in data["items"]:
            assert "rag_ms" in item
    finally:
        app.dependency_overrides.pop(get_current_user, None)
