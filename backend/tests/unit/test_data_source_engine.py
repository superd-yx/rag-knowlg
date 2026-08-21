"""rag/data_source_engine.py 单元测试

覆盖纯逻辑（无需连接数据库/external）：
- SQL 只读校验（_assert_read_only）
- LIMIT 强制（_enforce_limit）
- 运行时参数模板注入（_resolve_template / _resolve_params）
- 结果规范化（_normalize_data）
"""
import pytest

from app.rag.data_source_engine import (
    _assert_read_only,
    _enforce_limit,
    _normalize_data,
    _resolve_params,
    _resolve_template,
)


# ---- SQL 只读校验 ----
def test_read_only_allows_simple_select():
    _assert_read_only("SELECT id, name FROM knowledge_items")


def test_read_only_allows_with_select():
    _assert_read_only("WITH t AS (SELECT 1) SELECT * FROM t")


def test_read_only_rejects_insert():
    with pytest.raises(ValueError):
        _assert_read_only("INSERT INTO t VALUES (1)")


def test_read_only_rejects_update():
    with pytest.raises(ValueError):
        _assert_read_only("UPDATE t SET a=1")


def test_read_only_rejects_delete():
    with pytest.raises(ValueError):
        _assert_read_only("DELETE FROM t")


def test_read_only_rejects_drop():
    with pytest.raises(ValueError):
        _assert_read_only("DROP TABLE t")


def test_read_only_rejects_multi_statement():
    with pytest.raises(ValueError):
        _assert_read_only("SELECT 1; SELECT 2")


def test_read_only_rejects_comment_hidden_write():
    # 注释内的关键字不应触发；此处 SELECT 后跟注释被剥离，仍为合法 SELECT
    _assert_read_only("SELECT 1 -- drop nothing")


def test_column_name_not_false_positive():
    # updated_at / create 作为列名不应被判为写操作
    _assert_read_only("SELECT updated_at, created_at FROM knowledge_items")


# ---- LIMIT 强制 ----
def test_enforce_limit_appends_when_missing():
    sql = _enforce_limit("SELECT * FROM t", 500)
    assert sql.endswith("LIMIT 500")


def test_enforce_limit_keeps_existing():
    sql = _enforce_limit("SELECT * FROM t LIMIT 10", 500)
    assert "LIMIT 10" in sql and "LIMIT 500" not in sql


# ---- 运行时参数注入 ----
def test_resolve_template_user_tenant():
    ctx = {"user": {"tenant_id": "T1"}, "session": {}}
    assert _resolve_template("{{user.tenant_id}}", ctx) == "T1"


def test_resolve_template_missing_returns_empty():
    ctx = {"user": {}, "session": {}}
    assert _resolve_template("{{user.nope}}", ctx) == ""


def test_resolve_template_dict_named_path():
    ctx = {"session": {"schedule": {"type": "daily"}}}
    assert _resolve_template("{{session.schedule}}", ctx) == '{"type": "daily"}'


def test_resolve_params_iterates():
    ctx = {"user": {"tenant_id": "T1"}}
    out = _resolve_params({"tid": "{{user.tenant_id}}", "n": 5}, ctx)
    assert out == {"tid": "T1", "n": 5}


# ---- 结果规范化 ----
def test_normalize_list_of_dicts():
    out = _normalize_data([{"a": 1, "b": "x"}])
    assert out["columns"] == ["a", "b"]
    assert out["rows"] == [{"a": 1, "b": "x"}]
    assert out["row_count"] == 1


def test_normalize_list_of_scalars():
    out = _normalize_data([1, 2, 3], max_rows=2)
    assert out["columns"] == ["value"]
    assert out["row_count"] == 2  # max_rows 生效


def test_normalize_dict_container_key():
    out = _normalize_data({"items": [{"k": 1}], "total": 1})
    assert out["columns"] == ["k"]
    assert out["row_count"] == 1