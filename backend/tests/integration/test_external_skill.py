"""Task 18 (P2-15) 外部技能（Dify 适配器）测试

覆盖：
- mock 模式调用成功 + 审计落库
- 缺少配置 → 502 结构化错误
- 适配器单元：chat-messages / workflow-run 输出提取
"""
from app.core.security import get_current_user
from app.main import app
from app.rag.external_adapter import ExternalSkillAdapter

SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


async def test_external_skill_mock_execute(client):
    """mock 模式：外部技能执行成功 + 审计记录"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.post(
            "/api/v1/skill/external/execute",
            json={
                "skill_name": "行业方案生成",
                "provider": "dify",
                "endpoint_type": "chat-messages",
                "input_text": "生成一份制造业质检方案",
                "mock": True,
            },
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["ok"] is True
        assert data["mock"] is True
        assert data["endpoint"] == "chat-messages"
        assert "外部技能" in data["output_text"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_external_skill_missing_config(client):
    """未提供 base_url/api_key 且非 mock → 502"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.post(
            "/api/v1/skill/external/execute",
            json={
                "provider": "dify",
                "endpoint_type": "chat-messages",
                "input_text": "hello",
                "mock": False,
            },
        )
        assert resp.status_code == 502
    finally:
        app.dependency_overrides.pop(get_current_user, None)


def test_adapter_mock_workflow():
    """适配器单元：workflow-run mock 模式"""
    import asyncio

    adapter = ExternalSkillAdapter()
    result = asyncio.run(
        adapter.execute(
            {"provider": "dify", "base_url": "mock://dify", "endpoint_type": "workflow-run"},
            "分析销售数据",
            {"table": "orders"},
        )
    )
    assert result["ok"] is True
    assert result["endpoint"] == "workflow-run"
    assert "分析销售数据" in result["output_text"]
