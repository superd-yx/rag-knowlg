"""A1: 负缓存（Negative Cache）专项测试

验证负缓存在 send_message 完整流程中的行为：
- RAG 召回为空时写入负缓存标记
- TTL 内相同 query 命中负缓存，返回降级响应（跳过 RAG + LLM）
- 不同 tenant 的负缓存互相隔离
- CHAT_NEGATIVE_CACHE_ENABLED=False 时禁用负缓存

依赖：fakeredis（autouse fixture）+ mock_external_services（autouse fixture）
不依赖 pgvector，使用 SQLite 内存数据库 + client fixture 走 HTTP 流程。
"""
import uuid
import pytest
from app.core.security import get_current_user
from app.main import app


# 复用 conftest.py 的 auth_token_super_admin / tenant_user fixtures
TEST_USER_A = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": "00000000-0000-0000-0000-000000000002",  # 普通租户便于负缓存测试
    "username": "user_a",
}

TEST_USER_B = {
    "user_id": "00000000-0000-0000-0000-000000000003",
    "role": "user",
    "tenant_id": "00000000-0000-0000-0000-000000000099",  # 不同租户
    "username": "user_b",
}


async def _create_session_and_send_message(client, user_dict, content):
    """辅助：mock 用户 → 创建会话 → 发送消息，返回响应文本"""
    app.dependency_overrides[get_current_user] = lambda: user_dict
    # 创建会话
    resp = await client.post("/api/v1/chat/sessions", json={"title": "测试"})
    assert resp.status_code == 200
    session_id = resp.json()["data"]["session_id"]
    # 发送消息
    resp = await client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        json={"content": content},
    )
    return resp, session_id


async def test_negative_cache_prevents_repeated_miss(client, monkeypatch):
    """A1: RAG 召回为空 → 写入负缓存 → 第二次相同 query 命中负缓存返回降级响应"""
    # mock RAG 返回空（触发负缓存写入）
    async def _fake_retrieve_empty(*args, **kwargs):
        return []
    monkeypatch.setattr("app.rag.retriever.HybridRetriever.retrieve", _fake_retrieve_empty)

    query = "查无此知识的 query"

    # 第一次：未命中缓存 + RAG 空 → 写入负缓存 → 返回 fallback 响应
    resp1, _ = await _create_session_and_send_message(client, TEST_USER_A, query)
    assert resp1.status_code == 200
    body1 = resp1.text
    # 第一次走 RAG 空逻辑，应包含 fallback 响应（generator._fallback_response）
    assert "event: done" in body1

    # 第二次相同 query：应命中负缓存，返回降级响应
    # 注意：第二次需要新会话，避免 fingerprint 因知识库未变而命中精确缓存（这里 RAG 空不会写精确缓存）
    resp2, _ = await _create_session_and_send_message(client, TEST_USER_A, query)
    assert resp2.status_code == 200
    body2 = resp2.text
    # 第二次应包含 negative_cache_hit 标记
    assert "negative_cache_hit" in body2 or "暂时无法回答" in body2

    app.dependency_overrides.pop(get_current_user, None)


async def test_negative_cache_tenant_isolation(client, monkeypatch):
    """A1: tenant A 写入负缓存 → tenant B 相同 query 不命中负缓存"""
    # mock RAG 返回空
    async def _fake_retrieve_empty(*args, **kwargs):
        return []
    monkeypatch.setattr("app.rag.retriever.HybridRetriever.retrieve", _fake_retrieve_empty)

    query = "跨租户隔离测试 query"

    # tenant A 写入负缓存
    resp_a1, _ = await _create_session_and_send_message(client, TEST_USER_A, query)
    assert resp_a1.status_code == 200

    # tenant B 相同 query：不应命中 tenant A 的负缓存
    resp_b, _ = await _create_session_and_send_message(client, TEST_USER_B, query)
    assert resp_b.status_code == 200
    body_b = resp_b.text
    # tenant B 第一次查询，应走 RAG（返回空）而非命中 tenant A 的负缓存
    assert "negative_cache_hit" not in body_b

    app.dependency_overrides.pop(get_current_user, None)


async def test_negative_cache_disabled_when_config_off(client, monkeypatch):
    """A1: CHAT_NEGATIVE_CACHE_ENABLED=False 时不启用负缓存

    场景：RAG 返回空，但负缓存禁用 → 第二次相同 query 仍走 RAG（不返回 negative_cache_hit）
    """
    from app.core.config import settings

    # mock RAG 返回空
    async def _fake_retrieve_empty(*args, **kwargs):
        return []
    monkeypatch.setattr("app.rag.retriever.HybridRetriever.retrieve", _fake_retrieve_empty)

    # 临时禁用负缓存
    original = settings.CHAT_NEGATIVE_CACHE_ENABLED
    settings.CHAT_NEGATIVE_CACHE_ENABLED = False
    try:
        query = "禁用负缓存测试 query"

        # 第一次：RAG 空
        resp1, _ = await _create_session_and_send_message(client, TEST_USER_A, query)
        assert resp1.status_code == 200

        # 第二次：负缓存禁用，不应命中
        resp2, _ = await _create_session_and_send_message(client, TEST_USER_A, query)
        assert resp2.status_code == 200
        body2 = resp2.text
        assert "negative_cache_hit" not in body2
    finally:
        settings.CHAT_NEGATIVE_CACHE_ENABLED = original
        app.dependency_overrides.pop(get_current_user, None)


async def test_negative_cache_key_namespace(client, monkeypatch):
    """A1: 验证负缓存 key 命名空间为 chat:neg:* 不与 chat:answer:* 冲突"""
    from app.api.v1.chat import _negative_cache_key, _cache_key
    import uuid as _uuid

    tenant_id = _uuid.uuid4()
    query = "命名空间测试"
    fingerprint = "fp_test"

    neg_key = _negative_cache_key(tenant_id, query, fingerprint)
    answer_key = _cache_key(tenant_id, query, fingerprint)

    # 两个 key 不应相同（命名空间不同）
    assert neg_key != answer_key
    assert neg_key.startswith("chat:neg:")
    assert answer_key.startswith("chat:answer:")
