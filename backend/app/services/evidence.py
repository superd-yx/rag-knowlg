"""
证据链泛化：数据库查询结果证据对象构造（纯函数）

问数（data_query）答案的「最小可复核支撑单元」不再局限于文档切片，
此模块为数据库命中构建统一的 database 类型证据（出自 docs/evidence-chain-data-query-design.md）。

安全内建（在此处集中、优先于展示完整度）：
- rows_sample 只采样（EVIDENCE_SAMPLE_ROWS，默认 50），大结果集全量不落库，仅存 row_count + rows_sample
- 敏感列按数据源 config.masked_columns 掩码为 "***"（跨列一致掩码），缺省不掩码
- 只持久化数据源名称/ID，不持久化连接串/凭据（连接信息本就不在 sql/exec_result 中）
- SQL 持久化为已执行、只读白名单通过的精确语句，保证可复跑复核

信创兼容性：仅依赖 Python 标准库，无新增外部依赖。
"""
import re
import uuid
from datetime import datetime, timezone
from typing import Any

# 命中行采样上限（安全约束，行采样后才会被持久化/展示）
EVIDENCE_SAMPLE_ROWS = 50

# 敏感列掩码占位符
MASK_PLACEHOLDER = "***"

# 从只读 SQL 提取主数据表名（形如 schema.table 或 table），与 chat._extract_sql_table 语义一致
_TABLE_RE = re.compile(r"\bFROM\s+([`\"\[]?[\w.]+[`\"\]]?)", re.IGNORECASE)
_JOIN_TABLE_RE = re.compile(r"\bJOIN\s+([`\"\[]?[\w.]+[`\"\]]?)", re.IGNORECASE)


def extract_sql_table(sql: str | None) -> str:
    """从只读 SQL 提取主数据表名（溯源展示用）"""
    if not sql:
        return ""
    m = _TABLE_RE.search(sql) or _JOIN_TABLE_RE.search(sql)
    if not m:
        return ""
    return m.group(1).strip('`"[]')


def _sample_and_mask(
    rows: list[dict] | None,
    masked_columns: list[str] | None,
    limit: int = EVIDENCE_SAMPLE_ROWS,
) -> list[dict]:
    """命中行采样 + 敏感列掩码（浅拷贝输出，避免改动 exec_result 原始 rows）"""
    if not rows:
        return []
    sample = rows[:limit]
    masked = masked_columns or []
    result = []
    for row in sample:
        if not isinstance(row, dict):
            # 非 dict 行（_normalize_data 理论都会转 dict，这里保守跳过）
            result.append(dict(row) if isinstance(row, (dict, list)) else row)
            continue
        copy = dict(row)
        for col in masked:
            if col in copy:
                copy[col] = MASK_PLACEHOLDER
        result.append(copy)
    return result


def build_database_evidence(
    *,
    ds: Any,
    sql: str | None,
    exec_result: dict | None,
    route: str | None,
    status: str = "success",
    reason: str | None = None,
    now: datetime | None = None,
    sample_rows: int = EVIDENCE_SAMPLE_ROWS,
) -> dict:
    """构造 evidence_type='database' 的统一证据对象（纯函数）

    ds         : AgentDataSource（须含 id / display_name 或 name / config）
    sql        : 已执行、只读、可复跑的精确 SQL（失败且无 SQL 时可省略）
    exec_result: data_source_engine.execute 的返回值（{columns, rows, row_count, elapsed_ms}）
    status     : success | failed（失败时记录 reason）
    """
    result = exec_result or {}
    masked_columns = ((ds.config or {}).get("masked_columns") or []) if getattr(ds, "config", None) else []

    rows = result.get("rows") or []
    rows_sample = _sample_and_mask(rows, masked_columns, limit=sample_rows)
    row_count = result.get("row_count") if "row_count" in result else (len(rows) or 0)

    evidence: dict[str, Any] = {
        "evidence_id": f"ev_db_{uuid.uuid4()}",
        "evidence_type": "database",
        "data_source_id": str(getattr(ds, "id", "") or ""),
        "data_source_name": (getattr(ds, "display_name", None) or getattr(ds, "name", None) or "数据源"),
        "schema_table": extract_sql_table(sql),
        "columns": result.get("columns") or (list(rows_sample[0].keys()) if rows_sample else []),
        "row_count": row_count,
        "rows_sample": rows_sample,
        "executed_at": (now or datetime.now(timezone.utc)).isoformat(),
    }
    # 只透传可复跑的精确 SQL；失败且无 SQL 时省略该字段
    if sql:
        evidence["sql"] = sql
    if status == "failed":
        evidence["status"] = "failed"
        if reason:
            evidence["reason"] = reason
    return evidence