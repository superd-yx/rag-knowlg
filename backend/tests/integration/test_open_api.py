"""Task 17 (P2-11) API 开放生态测试

覆盖：
- API Key 生命周期：创建（明文一次）/列表/吊销/用量
- open/retrieve：无 key 401；有效 key 200 且返回结果结构正确
- open/graph/explore：无 key 401；有效 key 200
- open/approvals：有效 key 200 返回列表
"""
import uuid

from app.core.security import get_current_user
from app.main import app

SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


def _auth_headers(key: str) -> dict:
    return {"Authorization": f"Bearer {key}"}


async def _create_key(client, name="测试凭证") -> dict:
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.post(
            f"/api/v1/open/keys?name={name}&quota_per_day=1000"
        )
        assert resp.status_code == 200, resp.text
        return resp.json()["data"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_open_keys_unauthorized(client):
    """未登录创建 API Key → 401"""
    resp = await client.post("/api/v1/open/keys?name=test")
    assert resp.status_code == 401


async def test_api_key_lifecycle(client):
    """创建 → 列表 → 吊销 → 用量 全链路"""
    created = await _create_key(client)
    assert created["api_key"].startswith("sk-")
    assert created["key_prefix"].endswith("***")

    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        # 列表
        resp = await client.get("/api/v1/open/keys")
        assert resp.status_code == 200
        items = resp.json()["data"]["items"]
        assert any(it["id"] == created["id"] for it in items)

        # 用量
        resp = await client.get("/api/v1/open/usage")
        assert resp.status_code == 200
        usage = resp.json()["data"]
        assert usage["key_count"] >= 1
        assert usage["total_quota"] >= 1000

        # 吊销
        resp = await client.delete(f"/api/v1/open/keys/{created['id']}")
        assert resp.status_code == 200
        assert resp.json()["data"]["status"] == "revoked"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_open_retrieve_requires_key(client):
    """open/retrieve 无 api-key → 401"""
    resp = await client.get("/api/v1/open/retrieve", params={"query": "测试"})
    assert resp.status_code == 401


async def test_open_retrieve_with_key(client):
    """open/retrieve 有效 key → 200 + 结果结构正确"""
    created = await _create_key(client)
    resp = await client.get(
        "/api/v1/open/retrieve",
        params={"query": "什么是RAG", "top_k": 3},
        headers=_auth_headers(created["api_key"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["query"] == "什么是RAG"
    assert "results" in data
    assert "total" in data


async def test_open_retrieve_invalid_key(client):
    """open/retrieve 无效 key → 401"""
    resp = await client.get(
        "/api/v1/open/retrieve",
        params={"query": "测试"},
        headers=_auth_headers("sk-invalid-key-123456"),
    )
    assert resp.status_code == 401


async def test_open_graph_explore_requires_key(client):
    """open/graph/explore 无 api-key → 401"""
    resp = await client.get("/api/v1/open/graph/explore", params={"entity": "测试"})
    assert resp.status_code == 401


async def test_open_graph_explore_with_key(client):
    """open/graph/explore 有效 key → 200（图谱不可用时返回 available=false）"""
    created = await _create_key(client)
    resp = await client.get(
        "/api/v1/open/graph/explore",
        params={"entity": "测试实体"},
        headers=_auth_headers(created["api_key"]),
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert "data" in body


async def test_open_approvals_with_key(client):
    """open/approvals 有效 key → 200 + items 列表"""
    created = await _create_key(client)
    resp = await client.get(
        "/api/v1/open/approvals",
        params={"status": "pending"},
        headers=_auth_headers(created["api_key"]),
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert "items" in data
    assert isinstance(data["items"], list)
