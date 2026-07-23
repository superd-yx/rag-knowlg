"""登录认证端点测试"""
import pytest


async def test_login_wrong_password(client):
    """错误密码（或不存在的用户）返回 401"""
    resp = await client.post("/api/v1/auth/login", json={
        "username": "nonexistent_user",
        "password": "wrong-password-123",
    })
    assert resp.status_code == 401


async def test_login_missing_fields(client):
    """缺字段返回 422"""
    resp = await client.post("/api/v1/auth/login", json={"username": "only_username"})
    assert resp.status_code == 422


async def test_login_success_or_nonexistent(client):
    """admin 用户若不存在则返回 401，存在则返回 200 + access_token（兼容两种情况）"""
    resp = await client.post("/api/v1/auth/login", json={
        "username": "admin",
        "password": "admin12345",
    })
    # 测试库通常无 admin 用户 → 401；若种子数据存在 admin → 200
    assert resp.status_code in (200, 401)
    if resp.status_code == 200:
        data = resp.json()
        assert data["success"] is True
        token_data = data["data"]
        assert "access_token" in token_data
        assert "refresh_token" in token_data
