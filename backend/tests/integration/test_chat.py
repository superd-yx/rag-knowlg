"""对话会话端点测试"""
from app.core.security import get_current_user
from app.main import app


# 测试用 super_admin 用户：user_id / tenant_id 均为有效 UUID
# （chat 会话创建会调用 uuid.UUID 转换，且 ChatSession.tenant_id 为 NOT NULL）
TEST_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": "00000000-0000-0000-0000-000000000002",
}


async def test_create_session_unauthorized(client):
    """无 token 返回 401"""
    resp = await client.post("/api/v1/chat/sessions", json={"title": "测试会话"})
    assert resp.status_code == 401


async def test_create_session_authorized(client):
    """mock get_current_user，验证返回 200 + session_id"""
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        resp = await client.post("/api/v1/chat/sessions", json={"title": "测试会话"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["success"] is True
        assert "session_id" in data["data"]
        assert data["data"]["session_id"]  # 非空
    finally:
        app.dependency_overrides.pop(get_current_user, None)
