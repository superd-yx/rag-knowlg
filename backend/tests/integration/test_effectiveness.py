"""P2-10 (Task 16) 效果量化闭环测试

覆盖：
- 反馈自动归类启发式规则（权限/检索失败/生成错误/缺失）
- /analytics/kb-health 仪表盘端点（知识/反馈/质量 KPI）
"""
import uuid

from app.core.security import get_current_user
from app.main import app
from app.workers.feedback_task import classify_single

SUPER_ADMIN_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}


def _fake_message(content: str):
    """构造最小 ChatMessage 对象（仅 content 属性）"""
    class _Msg:
        def __init__(self):
            self.content = content
    return _Msg()


def _fake_feedback():
    class _Fb:
        category = None
    return _Fb()


def test_classify_permission():
    assert classify_single(_fake_feedback(), _fake_message("抱歉，您没有权限访问该知识库"), None) == "permission"


def test_classify_retrieval_failed():
    assert classify_single(_fake_feedback(), _fake_message("未找到相关知识文档，请尝试更换关键词"), None) == "retrieval_failed"


def test_classify_generation_error():
    assert classify_single(_fake_feedback(), _fake_message("生成失败，请稍后重试"), None) == "generation_error"
    assert classify_single(_fake_feedback(), _fake_message(""), None) == "generation_error"


def test_classify_missing_default():
    assert classify_single(_fake_feedback(), _fake_message("根据现有资料，答案如下……"), None) == "missing"


async def test_kb_health_endpoint(client):
    """kb-health 端点 → 200 + 三组 KPI 结构"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN_USER
    try:
        resp = await client.get("/api/v1/analytics/kb-health", params={"days": 30})
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert "knowledge" in data
        assert "feedback" in data
        assert "quality" in data
        assert data["window_days"] == 30
        # 反馈四类计数结构
        cats = data["feedback"]["categories"]
        assert set(cats) == {"missing", "retrieval_failed", "generation_error", "permission", "unclassified"}
    finally:
        app.dependency_overrides.pop(get_current_user, None)
