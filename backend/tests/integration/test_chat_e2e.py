"""正向业务流程端到端集成测试

覆盖：
- 创建会话 → 发送消息 → 接收 SSE 流式响应
- 缓存 miss → 第二次相同消息命中 Redis 精确缓存
- 缓存命中场景指标埋点（chat_cache_requests_total / chat_cache_hits_total）
- 多租户隔离：tenant A 写入缓存 → tenant B 查询相同 query 不命中
"""
import json
import pytest

from app.core.security import get_current_user
from app.main import app
from app.metrics import chat_cache_requests_total, chat_cache_hits_total


SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_A = {
    "user_id": "00000000-0000-0000-0000-000000000010",
    "role": "user",
    "tenant_id": "00000000-0000-0000-0000-000000000100",
}

TENANT_B = {
    "user_id": "00000000-0000-0000-0000-000000000020",
    "role": "user",
    "tenant_id": "00000000-0000-0000-0000-000000000200",
}


def _parse_sse_events(resp_bytes: bytes):
    """解析 SSE 流式响应，返回事件列表 [{event, data}, ...]"""
    text = resp_bytes.decode("utf-8") if isinstance(resp_bytes, bytes) else resp_bytes
    events = []
    cur_event = None
    cur_data_lines = []
    for line in text.split("\n"):
        if line.startswith("event: "):
            cur_event = line[len("event: "):].strip()
        elif line.startswith("data: "):
            cur_data_lines.append(line[len("data: "):])
        elif line.strip() == "" and cur_event is not None:
            data_str = "\n".join(cur_data_lines)
            try:
                data = json.loads(data_str)
            except Exception:
                data = data_str
            events.append({"event": cur_event, "data": data})
            cur_event = None
            cur_data_lines = []
    return events


async def test_create_session_and_send_message_stream(client, mock_llm_generator):
    """创建会话 → 发送消息 → 接收 SSE 流式响应（验证 thinking/token/done 事件）"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        # 1. 创建会话
        resp = await client.post("/api/v1/chat/sessions", json={"title": "e2e 测试"})
        assert resp.status_code == 200
        session_id = resp.json()["data"]["session_id"]

        # 2. 发送消息（SSE 流式响应）
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "测试问题"},
        )
        assert resp.status_code == 200
        # 解析 SSE 事件
        events = _parse_sse_events(resp.content)
        event_types = [e["event"] for e in events]
        # 应包含 thinking / token / done 三种事件
        assert "thinking" in event_types
        assert "token" in event_types
        assert "done" in event_types
        # done 事件应携带 message_id
        done_events = [e for e in events if e["event"] == "done"]
        assert len(done_events) >= 1
        assert "message_id" in done_events[0]["data"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_cache_miss_then_exact_hit(client, mock_llm_generator):
    """首次发送消息触发 RAG + LLM（mock）→ 第二次发送相同消息命中 Redis 精确缓存"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        # 创建会话
        resp = await client.post("/api/v1/chat/sessions", json={"title": "缓存测试"})
        session_id = resp.json()["data"]["session_id"]

        # 第一次发送：cache miss → 走 RAG + LLM
        resp1 = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "缓存命中测试问题"},
        )
        assert resp1.status_code == 200
        events1 = _parse_sse_events(resp1.content)
        done1 = [e for e in events1 if e["event"] == "done"][0]
        # 首次 cache_hit 应为 False 或 null
        assert not done1["data"].get("cache_hit"), "首次请求不应命中缓存"

        # 第二次发送相同消息：应命中 Redis 精确缓存
        resp2 = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "缓存命中测试问题"},
        )
        assert resp2.status_code == 200
        events2 = _parse_sse_events(resp2.content)
        done2 = [e for e in events2 if e["event"] == "done"][0]
        # 第二次 cache_hit 应为 True（exact）
        assert done2["data"].get("cache_hit") in (True, "exact"), \
            f"第二次请求应命中缓存，实际 cache_hit={done2['data'].get('cache_hit')}"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_cache_requests_metric_incremented(client, mock_llm_generator):
    """验证 chat_cache_requests_total 指标在缓存命中场景递增"""
    # 记录测试前的指标值
    def _get_metric_value(result_label: str) -> float:
        """从 prometheus_client REGISTRY 读取 chat_cache_requests_total 的总值"""
        from prometheus_client import REGISTRY
        total = 0.0
        for collector in REGISTRY.collect():
            if collector.name == "chat_cache_requests_total":
                for sample in collector.samples:
                    if sample.labels.get("result") == result_label:
                        total += sample.value
        return total

    miss_before = _get_metric_value("miss")
    exact_hit_before = _get_metric_value("exact_hit")

    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        # 创建会话
        resp = await client.post("/api/v1/chat/sessions", json={"title": "指标测试"})
        session_id = resp.json()["data"]["session_id"]

        # 第一次发送：cache miss
        await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "指标埋点验证问题"},
        )
        # 第二次发送相同：cache exact_hit
        await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "指标埋点验证问题"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # 验证指标递增
    miss_after = _get_metric_value("miss")
    exact_hit_after = _get_metric_value("exact_hit")
    assert miss_after >= miss_before + 1, \
        f"miss 指标应递增：before={miss_before}, after={miss_after}"
    assert exact_hit_after >= exact_hit_before + 1, \
        f"exact_hit 指标应递增：before={exact_hit_before}, after={exact_hit_after}"


async def test_multi_tenant_cache_isolation(client, mock_llm_generator):
    """多租户隔离：tenant A 写入缓存 → tenant B 查询相同 query 不命中

    验证 A3 租户隔离策略：super_admin 查 tenant_id IS NULL 的全局缓存，
    普通租户仅查 tenant_id = :tid 的本租户缓存。
    """
    # tenant A 写入缓存
    app.dependency_overrides[get_current_user] = lambda: TENANT_A
    try:
        resp = await client.post("/api/v1/chat/sessions", json={"title": "tenant A 会话"})
        session_a = resp.json()["data"]["session_id"]
        await client.post(
            f"/api/v1/chat/sessions/{session_a}/messages",
            json={"content": "租户隔离测试问题"},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # tenant B 用相同 query 查询：不应命中 tenant A 的缓存
    app.dependency_overrides[get_current_user] = lambda: TENANT_B
    try:
        resp = await client.post("/api/v1/chat/sessions", json={"title": "tenant B 会话"})
        session_b = resp.json()["data"]["session_id"]
        resp_b = await client.post(
            f"/api/v1/chat/sessions/{session_b}/messages",
            json={"content": "租户隔离测试问题"},
        )
        events_b = _parse_sse_events(resp_b.content)
        done_b = [e for e in events_b if e["event"] == "done"][0]
        # tenant B 不应命中 tenant A 的缓存
        assert not done_b["data"].get("cache_hit"), \
            "tenant B 不应命中 tenant A 的缓存（租户隔离应生效）"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_session_owner_check(client, mock_llm_generator):
    """会话归属校验：tenant A 创建的会话，tenant B 访问应返回 404"""
    # tenant A 创建会话
    app.dependency_overrides[get_current_user] = lambda: TENANT_A
    try:
        resp = await client.post("/api/v1/chat/sessions", json={"title": "A 的私有会话"})
        session_a = resp.json()["data"]["session_id"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    # tenant B 尝试访问 → 应 404
    app.dependency_overrides[get_current_user] = lambda: TENANT_B
    try:
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_a}/messages",
            json={"content": "越权访问"},
        )
        assert resp.status_code == 404, \
            f"tenant B 访问 tenant A 的会话应返回 404，实际 {resp.status_code}"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
