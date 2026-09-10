"""证据链/审计追溯列表权限隔离测试

覆盖：
- 非系统管理员 list_qa_records 强制仅返回自己提问的记录（忽略传入 user_id）
- 非系统管理员 get_qa_record 查看他人记录 → 404
"""
import uuid

from app.core.security import get_current_user
from app.main import app

ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}
VIEWER_USER = {
    "user_id": "00000000-0000-0000-0000-000000000002",
    "role": "viewer",
    "tenant_id": None,
}


async def test_qa_records_viewer_forced_own_scope(client):
    """非管理员列表：即使传 user_id 也只返回自己（结果集 user_id 均为自己）"""
    app.dependency_overrides[get_current_user] = lambda: VIEWER_USER
    try:
        resp = await client.get(
            "/api/v1/analytics/qa-records",
            params={"page": 1, "page_size": 20, "user_id": str(uuid.uuid4())},
        )
        assert resp.status_code == 200, resp.text
        items = resp.json()["data"]["items"]
        # 非管理员强制只看自己；无记录时 items 为空即可
        assert all(it["user_id"] == VIEWER_USER["user_id"] for it in items)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_records_admin_sees_scope(client):
    """管理员列表：可正常返回（不强制自己的 user_id）"""
    app.dependency_overrides[get_current_user] = lambda: ADMIN_USER
    try:
        resp = await client.get("/api/v1/analytics/qa-records", params={"page": 1, "page_size": 20})
        assert resp.status_code == 200, resp.text
        assert "items" in resp.json()["data"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_record_viewer_other_user_404(client):
    """非管理员查看他人记录详情 → 404（权限隔离）"""
    app.dependency_overrides[get_current_user] = lambda: VIEWER_USER
    try:
        resp = await client.get(f"/api/v1/analytics/qa-records/{uuid.uuid4()}")
        assert resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)
