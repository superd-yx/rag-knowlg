"""向量检索失败模拟 + AI 诊断链路验证测试

测试目标：
1. 在 retriever.vector_search 中注入临时失败（query 包含 SIMULATE_VECTOR_FAILURE 标记）
2. 发送知识问答请求，触发 RAG 流程
3. 验证 chat_traces 表中 vector_search 节点状态为 failed，error_message 完整写入
4. 验证 AI 诊断 SSE 接口返回结构化诊断报告
5. 验证单点失败不中断主链路（keyword_search 仍可降级召回）

测试方式：
- 使用 pytest + httpx（AsyncClient）调用真实 API
- 通过 monkeypatch 注入失败，无需修改源码
- 测试完成后自动还原

前置条件：
- 后端服务运行中（API_BASE 可访问）
- 已有管理员账号（admin/admin123）
- Milvus/ES/Redis/Postgres 容器健康
"""
import json
import os
import time
import uuid

import httpx
import pytest

API_BASE = os.environ.get("API_BASE", "http://localhost:8000/api/v1")
ADMIN_CREDENTIALS = {"username": "admin", "password": "admin123"}

# 失败标记（必须与 retriever.vector_search 中的检查一致）
FAILURE_MARKER = "SIMULATE_VECTOR_FAILURE"


@pytest.fixture
def auth_token():
    """登录获取 access_token"""
    with httpx.Client(timeout=30) as client:
        r = client.post(f"{API_BASE}/auth/login", json=ADMIN_CREDENTIALS)
        r.raise_for_status()
        return r.json()["data"]["access_token"]


@pytest.fixture
def auth_headers(auth_token):
    return {"Authorization": f"Bearer {auth_token}"}


def _inject_failure(monkeypatch):
    """注入 vector_search 失败

    通过 monkeypatch 替换 HybridRetriever.vector_search，当 query 包含 FAILURE_MARKER 时抛异常。
    """
    from app.rag.retriever import HybridRetriever

    original = HybridRetriever.vector_search

    async def mocked(self, query, top_k=10, query_embedding=None):
        if query and FAILURE_MARKER in query:
            raise RuntimeError(
                "Milvus 连接超时（模拟）：search() 调用超时 30s，"
                "客户端在 wait_for_warmup 阶段未能建立 gRPC 连接"
            )
        return await original(self, query, top_k, query_embedding)

    monkeypatch.setattr(HybridRetriever, "vector_search", mocked)


def _send_message_stream(client, headers, session_id, content):
    """发送消息并收集 SSE 流式响应，返回 (answer, sources, intent)"""
    answer = ""
    sources = []
    intent = None
    cur_event = None
    with client.stream(
        "POST",
        f"{API_BASE}/chat/sessions/{session_id}/messages",
        headers=headers,
        json={"content": content, "attachments": []},
        timeout=120,
    ) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line:
                continue
            if line.startswith("event: "):
                cur_event = line[7:].strip()
            elif line.startswith("data: "):
                try:
                    d = json.loads(line[6:])
                except Exception:
                    continue
                if cur_event == "token" and "content" in d:
                    answer += d["content"]
                elif cur_event == "done":
                    sources = d.get("sources", [])
                    intent = d.get("intent")
                    break
    return answer, sources, intent


def _get_latest_trace(client, headers):
    """获取最新 trace_id"""
    r = client.get(f"{API_BASE}/ops/traces", headers=headers, params={"page": 1, "page_size": 1})
    r.raise_for_status()
    items = r.json()["data"].get("items", [])
    return items[0]["trace_id"] if items else None


def _get_trace_nodes(client, headers, trace_id):
    """获取 trace 的所有节点"""
    r = client.get(f"{API_BASE}/ops/traces/{trace_id}", headers=headers)
    r.raise_for_status()
    return r.json()["data"].get("nodes", [])


@pytest.mark.integration
def test_vector_search_failure_triggers_ai_diagnose(auth_headers, monkeypatch):
    """测试向量检索失败 → trace 记录 failed 节点 → AI 诊断接口返回结构化报告

    步骤：
    1. 注入 vector_search 失败
    2. 发送带 FAILURE_MARKER 的知识问答
    3. 验证 trace 中 vector_search 节点为 failed
    4. 调用 AI 诊断接口，验证返回包含 4 个章节
    """
    _inject_failure(monkeypatch)

    with httpx.Client(timeout=120) as client:
        # 1. 创建会话
        r = client.post(
            f"{API_BASE}/chat/sessions",
            headers=auth_headers,
            json={"title": "向量检索失败测试"},
        )
        r.raise_for_status()
        session_id = r.json()["data"]["session_id"]

        # 2. 发送带 FAILURE_MARKER 的知识问答（加时间戳避免缓存命中）
        content = f"工业机器人的安全操作规程 {FAILURE_MARKER} {time.time()}"
        answer, sources, intent = _send_message_stream(client, auth_headers, session_id, content)

        # 3. 验证响应不空（即使 vector_search 失败，keyword_search 应降级召回）
        assert intent == "knowledge_qa", f"期望 intent=knowledge_qa，实际 {intent}"

        # 4. 获取最新 trace
        trace_id = _get_latest_trace(client, auth_headers)
        assert trace_id, "未找到 trace 记录"

        nodes = _get_trace_nodes(client, auth_headers, trace_id)
        assert len(nodes) > 0, "trace 节点为空"

        # 5. 找到 vector_search 节点，验证状态为 failed
        vs_node = next((n for n in nodes if n.get("node_name") == "vector_search"), None)
        assert vs_node is not None, "未找到 vector_search 节点"
        assert vs_node["status"] == "failed", f"期望 vector_search=failed，实际 {vs_node['status']}"
        assert "Milvus" in (vs_node.get("error_message") or ""), \
            f"error_message 应包含 'Milvus'，实际：{vs_node.get('error_message')}"

        # 6. 验证 keyword_search 仍为 success（降级召回）
        ks_node = next((n for n in nodes if n.get("node_name") == "keyword_search"), None)
        if ks_node:
            assert ks_node["status"] == "success", \
                f"keyword_search 应降级 success，实际 {ks_node['status']}"

        # 7. 调用 AI 诊断接口（SSE 流式）
        diag_text = ""
        event_count = {"meta": 0, "chunk": 0, "done": 0, "error": 0}
        with client.stream(
            "GET",
            f"{API_BASE}/ops/traces/{trace_id}/nodes/vector_search/diagnose",
            headers=auth_headers,
            timeout=120,
        ) as resp:
            resp.raise_for_status()
            for line in resp.iter_lines():
                if not line or not line.startswith("data: "):
                    continue
                try:
                    d = json.loads(line[6:])
                except Exception:
                    continue
                t = d.get("type")
                if t == "meta":
                    event_count["meta"] += 1
                    assert d["data"]["node_name"] == "vector_search"
                    assert d["data"]["node_status"] == "failed"
                elif t == "chunk":
                    event_count["chunk"] += 1
                    diag_text += d.get("data", "")
                elif t == "done":
                    event_count["done"] += 1
                elif t == "error":
                    event_count["error"] += 1

        # 8. 验证 AI 诊断输出
        assert event_count["meta"] == 1, f"期望 1 个 meta 事件，实际 {event_count['meta']}"
        assert event_count["done"] == 1, f"期望 1 个 done 事件，实际 {event_count['done']}"
        assert event_count["error"] == 0, f"不应有 error 事件，实际 {event_count['error']}"
        assert event_count["chunk"] > 10, f"chunk 事件应 >10，实际 {event_count['chunk']}"
        assert len(diag_text) > 500, f"诊断文本应 >500 字符，实际 {len(diag_text)}"

        # 验证诊断文本包含关键章节
        assert "节点信息" in diag_text or "节点名称" in diag_text, "诊断文本应包含「节点信息/节点名称」"
        assert "可能原因" in diag_text or "原因" in diag_text, "诊断文本应包含「可能原因」"
        assert "处理建议" in diag_text or "建议" in diag_text, "诊断文本应包含「处理建议」"
