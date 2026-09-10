"""Task 19 (P2-18) Agentic 行动闭环测试

覆盖：
- apply：创建行动记录（pending）+ 审计
- approve：审批 → executed + 执行结果
- list：行动记录列表
- 非 pending 状态重复审批 → 400
"""
import uuid

from app.core.security import get_current_user
from app.main import app

SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


async def test_agent_action_apply_and_approve(client):
    """apply → approve 全链路"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.post(
            "/api/v1/agent/action/apply",
            json={
                "question": "如何补充设备台账知识？",
                "proposed_action": "新增知识条目《设备台账管理制度》",
                "action_type": "knowledge_writeback",
            },
        )
        assert resp.status_code == 200, resp.text
        action_id = resp.json()["data"]["action_id"]
        assert resp.json()["data"]["status"] == "pending"

        resp = await client.post(f"/api/v1/agent/action/{action_id}/approve")
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["status"] == "executed"
        assert data["executed_result"]["action_type"] == "knowledge_writeback"

        # 重复审批 → 400
        resp = await client.post(f"/api/v1/agent/action/{action_id}/approve")
        assert resp.status_code == 400
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_agent_action_list(client):
    """行动记录列表 → 200 + items"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.get("/api/v1/agent/actions", params={"status": "executed"})
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert "items" in data
        assert isinstance(data["items"], list)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_agent_action_approve_nonexistent(client):
    """审批不存在的行动 → 404"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.post(f"/api/v1/agent/action/{uuid.uuid4()}/approve")
        assert resp.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)
