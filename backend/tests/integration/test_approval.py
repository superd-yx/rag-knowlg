"""审批工作流端点测试

覆盖：
- 无 token 访问 pending / approve → 401
- super_admin 访问 pending 空列表 → 200 + 空数据
- approve 不存在的 request_id → 404
"""
import uuid
from app.core.security import get_current_user
from app.main import app


SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


async def test_approval_pending_unauthorized(client):
    """无 token 访问 pending → 401"""
    resp = await client.get("/api/v1/approval/pending")
    assert resp.status_code == 401


async def test_approval_pending_authorized_empty(client):
    """super_admin 无待审数据 → 200 + 空列表"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.get("/api/v1/approval/pending")
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "items" in data
        assert isinstance(data["items"], list)
        assert data["items"] == []
        assert data["total"] == 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_approve_nonexistent_request_returns_404(client):
    """approve 不存在的 request_id → 404"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        random_id = str(uuid.uuid4())
        resp = await client.post(
            f"/api/v1/approval/{random_id}/approve",
            json={"comment": "测试审批通过"},
        )
        assert resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_approve_unauthorized(client):
    """无 token approve → 401"""
    random_id = str(uuid.uuid4())
    resp = await client.post(
        f"/api/v1/approval/{random_id}/approve",
        json={"comment": "测试审批通过"},
    )
    assert resp.status_code == 401
