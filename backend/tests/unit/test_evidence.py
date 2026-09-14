"""证据链泛化：数据库证据对象构造 单元测试

覆盖 docs/evidence-chain-data-query-design.md 的 database 证据：
- build_database_evidence：成功组装字段完备、行采样截断、敏感列掩码、failure 分支
"""
import uuid

from app.services.evidence import build_database_evidence, extract_sql_table

MASK = "***"


# 轻量 ds 替身（对齐 AgentDataSource 读取的 id/display_name/name/config）
class _FakeDS:
    def __init__(self, *, config=None, name="生产台账"):
        self.id = uuid.uuid4()
        self.display_name = name
        self.name = name
        self.config = config or {}


def _exec_result(rows=None, columns=None, row_count=None, elapsed_ms=96):
    rows = rows or []
    return {
        "columns": columns if columns is not None else (list(rows[0].keys()) if rows else []),
        "rows": rows,
        "row_count": row_count if row_count is not None else len(rows),
        "elapsed_ms": elapsed_ms,
    }


def test_extract_sql_table():
    assert extract_sql_table("SELECT id FROM public.work_orders LIMIT 50") == "public.work_orders"
    assert extract_sql_table("SELECT * FROM \"order_items\"") == "order_items"
    assert extract_sql_table("") == ""
    assert extract_sql_table("SELECT 1") == ""


def test_build_database_evidence_success_shape():
    """成功组装：evidence_type=database，含数据源/表/SQL/列/行数/采样/executed_at，无 status"""
    ds = _FakeDS()
    sql = "SELECT id, status, count FROM public.work_orders LIMIT 50"
    ev = build_database_evidence(
        ds=ds, sql=sql,
        exec_result=_exec_result(
            rows=[{"id": 1, "status": "open", "count": 42}],
            row_count=137, elapsed_ms=96,
        ),
        route="data", status="success",
    )
    assert ev["evidence_type"] == "database"
    assert ev["evidence_id"].startswith("ev_db_")
    assert ev["data_source_name"] == "生产台账"
    assert ev["schema_table"] == "public.work_orders"
    assert ev["sql"] == sql
    assert ev["columns"] == ["id", "status", "count"]
    assert ev["row_count"] == 137
    assert ev["columns"] == ["id", "status", "count"]
    assert len(ev["rows_sample"]) == 1
    assert ev["rows_sample"][0]["id"] == 1
    assert "status" not in ev  # success 不写 status 字段
    assert ev["executed_at"]


def test_rows_sample_truncated_to_limit():
    """行采样截断：超过 EVIDENCE_SAMPLE_ROWS 只保留前 N 行，row_count 仍为全量"""
    ds = _FakeDS()
    rows = [{"id": i} for i in range(200)]
    ev = build_database_evidence(
        ds=ds, sql="SELECT id FROM t", exec_result=_exec_result(rows=rows, row_count=1000),
        route="data", status="success", sample_rows=50,
    )
    assert len(ev["rows_sample"]) == 50
    assert ev["row_count"] == 1000


def test_sensitive_columns_masked():
    """敏感列掩码：masked_columns 声明的列为 '***'，其余列原样；不篡改传入 rows"""
    ds = _FakeDS(config={"masked_columns": ["id_card", "phone"]})
    row = {"id": 1, "name": "张三", "id_card": "110101199001011234", "phone": "13800000000"}
    ev = build_database_evidence(
        ds=ds, sql="SELECT * FROM users",
        exec_result=_exec_result(rows=[row], row_count=7),
        route="data", status="success",
    )
    assert ev["rows_sample"][0]["id_card"] == MASK
    assert ev["rows_sample"][0]["phone"] == MASK
    assert ev["rows_sample"][0]["name"] == "张三"
    assert row["id_card"] == "110101199001011234"  # 原始数据未被篡改


def test_no_masked_columns_by_default():
    ds = _FakeDS()
    ev = build_database_evidence(
        ds=ds, sql="SELECT * FROM users",
        exec_result=_exec_result(rows=[{"id_card": "1101"}], row_count=1),
        route="data", status="success",
    )
    assert ev["rows_sample"][0]["id_card"] == "1101"


def test_failure_mode_keeps_sql_and_reason():
    """failure 分支：status=failed + reason，保留可复跑 sql"""
    ds = _FakeDS()
    sql = "SELECT id FROM public.work_orders"
    ev = build_database_evidence(
        ds=ds, sql=sql, exec_result={}, route="data",
        status="failed", reason="ds_exec_failed",
    )
    assert ev["status"] == "failed"
    assert ev["reason"] == "ds_exec_failed"
    assert ev["sql"] == sql
    assert ev["row_count"] == 0
    assert ev["rows_sample"] == []
    # failure 无 rows_sample 时的列兜底为空
    assert ev["columns"] == []


def test_failure_without_sql_omits_sql_field():
    """文本生成失败（无 SQL）：省略 sql 字段"""
    ds = _FakeDS()
    ev = build_database_evidence(
        ds=ds, sql=None, exec_result={}, route="data",
        status="failed", reason="text2sql_failed",
    )
    assert ev["status"] == "failed"
    assert "sql" not in ev
    assert ev["reason"] == "text2sql_failed"