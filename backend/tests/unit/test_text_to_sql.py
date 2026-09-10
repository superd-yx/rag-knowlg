"""rag/text_to_sql.py 单元测试（P1-08）

覆盖：
- validate_sql：只读校验（SELECT 放行 / 写操作拒绝 / 多语句拒绝）+ LIMIT 强制
- build_schema_hint_text / _strip_sql_fence
- generate_sql：LLM 成功 / LLM 失败降级（mock httpx）
- text_to_sql_query 编排：合法 SQL 通过；恶意/写操作 SQL 被拒且不暴露细节
- suggest_chart：bar / line / null 启发式
- intent 分发：data_query 规则命中 + detect_data_route（data/doc/mixed）
"""
import pytest

import httpx

from app.rag import text_to_sql
from app.rag.intent import detect_data_route, intent_classifier
from app.rag.text_to_sql import (
    build_schema_hint_text,
    generate_sql,
    suggest_chart,
    validate_sql,
)


# ==================== validate_sql ====================

def test_validate_sql_allows_simple_select():
    safe, err = validate_sql("SELECT id, name FROM demo.demo_workorder", max_rows=500)
    assert err is None
    assert safe == "SELECT id, name FROM demo.demo_workorder LIMIT 500"


def test_validate_sql_allows_with_select():
    safe, err = validate_sql("WITH t AS (SELECT 1) SELECT * FROM t", max_rows=100)
    assert err is None
    assert safe.endswith("LIMIT 100")


def test_validate_sql_keeps_existing_limit():
    safe, err = validate_sql("SELECT * FROM t LIMIT 10", max_rows=500)
    assert err is None
    assert "LIMIT 10" in safe and "LIMIT 500" not in safe


def test_validate_sql_rejects_write_ops():
    for bad in (
        "INSERT INTO t VALUES (1)",
        "UPDATE t SET a=1",
        "DELETE FROM demo.demo_workorder",
        "DROP TABLE demo.demo_workorder",
        "ALTER TABLE t ADD COLUMN x int",
    ):
        safe, err = validate_sql(bad)
        assert safe is None
        assert err is not None
        # 不暴露 SQL 细节：错误文案固定，不包含原始 SQL
        assert bad not in err


def test_validate_sql_rejects_multi_statement():
    safe, err = validate_sql("SELECT 1; SELECT 2")
    assert safe is None
    assert err is not None


def test_validate_sql_rejects_comment_hidden_write():
    # 分号后注释包裹的写操作仍应被分号规则拦截
    safe, err = validate_sql("SELECT 1; --DROP TABLE x")
    assert safe is None
    assert err is not None


def test_validate_sql_column_name_not_false_positive():
    safe, err = validate_sql("SELECT updated_at, created_at, workorder_no FROM demo.demo_workorder")
    assert err is None
    assert safe is not None


def test_validate_sql_empty():
    safe, err = validate_sql("   ")
    assert safe is None
    assert err is not None


# ==================== schema 提示与 SQL 清洗 ====================

def test_build_schema_hint_text():
    hint = [
        {"name": "demo.demo_workorder", "description": "工单表",
         "columns": [{"name": "workorder_no", "type": "varchar", "description": "工单编号"}]},
    ]
    text = build_schema_hint_text(hint)
    assert "demo.demo_workorder" in text
    assert "workorder_no" in text


def test_build_schema_hint_text_empty():
    assert build_schema_hint_text(None) == ""
    assert build_schema_hint_text([]) == ""


def test_strip_sql_fence():
    assert text_to_sql._strip_sql_fence("```sql\nSELECT 1\n```") == "SELECT 1"
    assert text_to_sql._strip_sql_fence("```\nSELECT 2\n```") == "SELECT 2"
    assert text_to_sql._strip_sql_fence("  SELECT 3  ") == "SELECT 3"


def test_strip_sql_fence_trailing_semicolon():
    # LLM 常见输出：单语句尾部分号 → 规范化去除（安全约束不变，多语句仍会被拒）
    assert text_to_sql._strip_sql_fence("SELECT COUNT(*) FROM demo.demo_workorder;") == \
        "SELECT COUNT(*) FROM demo.demo_workorder"
    # 多条语句分号保留 → 仍被只读校验拒绝
    multi = "SELECT 1; DROP TABLE demo.demo_workorder"
    assert text_to_sql._strip_sql_fence(multi) == multi
    safe, err = validate_sql(multi)
    assert safe is None and err is not None


# ==================== generate_sql（mock httpx） ====================

class _FakeResp:
    def __init__(self, content):
        self._content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


class _FakeClient:
    def __init__(self, resp):
        self._resp = resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    async def post(self, *args, **kwargs):
        return self._resp


class _FakeClientFactory:
    def __init__(self, resp):
        self._resp = resp

    def __call__(self, *args, **kwargs):
        return _FakeClient(self._resp)


async def test_generate_sql_success(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _FakeClientFactory(_FakeResp("```sql\nSELECT count(*) FROM demo.demo_workorder\n```")),
    )
    sql, err = await generate_sql("工单一共有多少条", "表结构说明", "演示业务库")
    assert err is None
    assert "SELECT count(*) FROM demo.demo_workorder" in sql


async def test_generate_sql_llm_failure(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("LLM 超时")

    class _FailClient:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, *args, **kwargs):
            return _boom()

    monkeypatch.setattr(httpx, "AsyncClient", lambda *a, **k: _FailClient())
    sql, err = await generate_sql("问题", "schema", "ds")
    assert sql is None
    assert err is not None  # 降级为友好错误


async def test_generate_sql_empty_output(monkeypatch):
    monkeypatch.setattr(
        httpx,
        "AsyncClient",
        _FakeClientFactory(_FakeResp("```\n```")),
    )
    sql, err = await generate_sql("问题", "schema", "ds")
    assert sql is None
    assert err is not None


# ==================== text_to_sql_query 编排 ====================

class _FakeDS:
    name = "demo_business_data"
    display_name = "演示业务库"
    config = {
        "sql": "",
        "schema_hint": [
            {"name": "demo.demo_workorder", "description": "工单表", "columns": [{"name": "id", "type": "int"}]}
        ],
    }


async def test_text_to_sql_query_valid(monkeypatch):
    async def _fake_gen(query, schema_text, ds_name=""):
        return "SELECT count(*) AS total FROM demo.demo_workorder", None

    monkeypatch.setattr("app.rag.text_to_sql.generate_sql", _fake_gen)
    result = await text_to_sql.text_to_sql_query("工单一共有多少条", _FakeDS())
    assert result["ok"] is True
    assert result["sql"].startswith("SELECT count(*)")
    assert "LIMIT" in result["sql"]


async def test_text_to_sql_query_rejects_write_sql(monkeypatch):
    async def _fake_gen(query, schema_text, ds_name=""):
        # LLM 被诱导输出写操作
        return "DELETE FROM demo.demo_workorder; DROP TABLE demo.demo_workorder", None

    monkeypatch.setattr("app.rag.text_to_sql.generate_sql", _fake_gen)
    result = await text_to_sql.text_to_sql_query("删掉所有工单", _FakeDS())
    assert result["ok"] is False
    assert result["sql"] is None
    assert "DELETE" not in result["error"]  # 不暴露 SQL 细节


async def test_text_to_sql_query_rejects_multi_statement(monkeypatch):
    async def _fake_gen(query, schema_text, ds_name=""):
        return "SELECT 1; DROP TABLE demo.demo_workorder", None

    monkeypatch.setattr("app.rag.text_to_sql.generate_sql", _fake_gen)
    result = await text_to_sql.text_to_sql_query("危险查询", _FakeDS())
    assert result["ok"] is False
    assert result["error"] is not None


async def test_text_to_sql_query_generation_failure(monkeypatch):
    async def _fake_gen(query, schema_text, ds_name=""):
        return None, "数据查询生成失败，请稍后重试"

    monkeypatch.setattr("app.rag.text_to_sql.generate_sql", _fake_gen)
    result = await text_to_sql.text_to_sql_query("问题", _FakeDS())
    assert result["ok"] is False
    assert result["error"] == "数据查询生成失败，请稍后重试"


# ==================== suggest_chart ====================

def test_suggest_chart_bar():
    chart = suggest_chart(["status", "cnt"], [{"status": "a", "cnt": 3}, {"status": "b", "cnt": 5}])
    assert chart["type"] == "bar"
    assert chart["x"] == "status"
    assert chart["y"] == "cnt"


def test_suggest_chart_line_on_time_axis():
    chart = suggest_chart(["month", "cnt"], [{"month": "2026-01", "cnt": 3}, {"month": "2026-02", "cnt": 5}])
    assert chart["type"] == "line"
    assert chart["x"] == "month"


def test_suggest_chart_none_single_row():
    chart = suggest_chart(["total"], [{"total": 42}])
    assert chart["type"] is None


def test_suggest_chart_none_empty():
    chart = suggest_chart([], [])
    assert chart["type"] is None


# ==================== 意图分发 ====================

@pytest.mark.parametrize("query", [
    "工单一共有多少条",
    "统计本月的工单数量",
    "台账里有多少台设备",
    "按状态汇总工单",
    "最近一周的订单数量",
    "前 5 个优先级最高的工单",
])
def test_data_query_intent_rule_hits(query):
    result = intent_classifier._classify_by_rule(query)
    assert result is not None
    assert result.intent == "data_query"


@pytest.mark.parametrize("query", [
    "数控机床的维护规程是什么",
    "设备的操作规程",
])
def test_knowledge_qa_intent_not_data(query):
    result = intent_classifier._classify_by_rule(query)
    assert result is None or result.intent != "data_query"


def test_detect_route_pure_data():
    assert detect_data_route("统计本月工单数量") == "data"


def test_detect_route_pure_doc():
    assert detect_data_route("设备的维护规程") == "doc"


def test_detect_route_mixed():
    assert detect_data_route("工单处理流程与各状态工单数量") == "mixed"


def test_detect_route_empty():
    assert detect_data_route("") == "doc"
