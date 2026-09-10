"""P1-08: chat.py data_query 分支集成测试（mock LLM / data_source_engine）

覆盖：
- 已配置数据源：data_query 问题 → Text-to-SQL（mock）→ 只读执行（mock）→
  SSE done 事件携带 data_result（table/chart/summary）
- 未配置数据源：降级"数据源未配置"引导话术（done.data_result 为 None）
- Text-to-SQL 校验失败：友好降级且不暴露 SQL 细节
- 多行结果：chart.type 推断为 bar
"""
import json
import uuid

from app.core.security import get_current_user
from app.main import app
from app.models.agent import AgentDataSource

TEST_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": "00000000-0000-0000-0000-000000000002",
}

_SCHEMA_HINT = [
    {
        "name": "demo.demo_workorder",
        "description": "生产工单表",
        "columns": [
            {"name": "status", "type": "varchar", "description": "工单状态"},
            {"name": "cnt", "type": "int", "description": "数量"},
        ],
    }
]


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


def _done_event(events):
    done = [e for e in events if e["event"] == "done"]
    assert done, "缺少 done 事件"
    return done[-1]["data"]


async def _create_session(client) -> str:
    resp = await client.post("/api/v1/chat/sessions", json={"title": "数据查询测试"})
    assert resp.status_code == 200
    return resp.json()["data"]["session_id"]


async def _add_demo_data_source(test_db) -> AgentDataSource:
    ds = AgentDataSource(
        name="demo_business_data",
        display_name="演示业务库",
        description="工单/台账演示数据",
        source_type="postgres",
        config={"sql": "", "params": {}, "max_rows": 500, "schema_hint": _SCHEMA_HINT},
        status="active",
        tenant_id=None,
        owner_id=None,
    )
    test_db.add(ds)
    await test_db.commit()
    await test_db.refresh(ds)
    return ds


async def test_data_query_success(client, test_db, mock_llm_generator, monkeypatch):
    """已配置数据源：data_query 问题返回结构化 data_result（表格+摘要）"""
    await _add_demo_data_source(test_db)

    async def _fake_text2sql(query, ds, max_rows=None):
        return {
            "ok": True,
            "sql": "SELECT count(*) AS total FROM demo.demo_workorder",
            "error": None,
        }

    async def _fake_execute(ds, runtime_ctx=None):
        return {
            "columns": ["total"],
            "rows": [{"total": 40}],
            "row_count": 1,
            "elapsed_ms": 12,
        }

    monkeypatch.setattr("app.rag.text_to_sql.text_to_sql_query", _fake_text2sql)
    monkeypatch.setattr("app.rag.data_source_engine.data_source_engine.execute", _fake_execute)
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        session_id = await _create_session(client)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "工单一共有多少条"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        event_types = [e["event"] for e in events]
        assert "thinking" in event_types and "token" in event_types and "done" in event_types

        done = _done_event(events)
        assert done["intent"] == "data_query"
        dr = done["data_result"]
        assert dr is not None
        assert dr["table"]["columns"] == ["total"]
        assert dr["table"]["rows"] == [{"total": 40}]
        assert dr["chart"]["type"] is None  # 单行 → 无图表
        assert dr["summary"]  # 摘要非空（mock_llm_generator 返回固定文本）
        assert dr["data_source"] == "演示业务库"
        assert "SELECT" in dr["sql"]
        # P0-03 兼容：chain_trace 仍在 done 事件中
        assert done["chain_trace"] is not None
        assert done["chain_trace"]["route"] == "data_query"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_data_query_chart_bar(client, test_db, mock_llm_generator, monkeypatch):
    """多行聚合结果 → chart.type 推断为 bar"""
    await _add_demo_data_source(test_db)

    async def _fake_text2sql(query, ds, max_rows=None):
        return {
            "ok": True,
            "sql": "SELECT status, count(*) AS cnt FROM demo.demo_workorder GROUP BY status",
            "error": None,
        }

    async def _fake_execute(ds, runtime_ctx=None):
        return {
            "columns": ["status", "cnt"],
            "rows": [{"status": "pending", "cnt": 10}, {"status": "completed", "cnt": 22}],
            "row_count": 2,
            "elapsed_ms": 8,
        }

    monkeypatch.setattr("app.rag.text_to_sql.text_to_sql_query", _fake_text2sql)
    monkeypatch.setattr("app.rag.data_source_engine.data_source_engine.execute", _fake_execute)
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        session_id = await _create_session(client)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "按状态统计工单数量"},
        )
        assert resp.status_code == 200
        done = _done_event(_parse_sse_events(resp.content))
        assert done["data_result"]["chart"]["type"] == "bar"
        assert done["data_result"]["chart"]["x"] == "status"
        assert done["data_result"]["chart"]["y"] == "cnt"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_data_query_no_source(client, mock_llm_generator):
    """未配置数据源：返回"数据源未配置"引导话术，done.data_result 为 None"""
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        session_id = await _create_session(client)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "工单一共有多少条"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        done = _done_event(events)
        assert done["data_result"] is None
        token_content = "".join(
            e["data"].get("content", "") for e in events if e["event"] == "token"
        )
        assert "数据源" in token_content
        assert "工单" in token_content
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_data_query_text2sql_rejected_no_sql_leak(client, test_db, mock_llm_generator, monkeypatch):
    """Text-to-SQL 校验失败：友好降级，不暴露 SQL 细节"""
    await _add_demo_data_source(test_db)

    async def _fake_text2sql(query, ds, max_rows=None):
        return {
            "ok": False,
            "sql": None,
            "error": "该查询未通过安全校验，已拒绝执行",
        }

    monkeypatch.setattr("app.rag.text_to_sql.text_to_sql_query", _fake_text2sql)
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        session_id = await _create_session(client)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "删除所有工单记录"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        done = _done_event(events)
        assert done["data_result"] is None
        token_content = "".join(
            e["data"].get("content", "") for e in events if e["event"] == "token"
        )
        # 不暴露 SQL 细节（如 DELETE / 表名）
        assert "DELETE" not in token_content
        assert "demo_workorder" not in token_content
        assert "无法完成" in token_content or "安全校验" in token_content
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_data_query_exec_error_graceful(client, test_db, mock_llm_generator, monkeypatch):
    """执行失败（数据源返回 error）：友好降级"""
    await _add_demo_data_source(test_db)

    async def _fake_text2sql(query, ds, max_rows=None):
        return {
            "ok": True,
            "sql": "SELECT * FROM demo.demo_workorder",
            "error": None,
        }

    async def _fake_execute(ds, runtime_ctx=None):
        return {"error": "数据源查询超时"}

    monkeypatch.setattr("app.rag.text_to_sql.text_to_sql_query", _fake_text2sql)
    monkeypatch.setattr("app.rag.data_source_engine.data_source_engine.execute", _fake_execute)
    app.dependency_overrides[get_current_user] = lambda: TEST_USER
    try:
        session_id = await _create_session(client)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/messages",
            json={"content": "工单列表"},
        )
        assert resp.status_code == 200
        done = _done_event(_parse_sse_events(resp.content))
        assert done["data_result"] is None
    finally:
        app.dependency_overrides.pop(get_current_user, None)
