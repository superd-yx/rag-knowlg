"""
Text-to-SQL：对话层数据查询（P1-08）

职责：
- 基于数据源 schema 提示（schema_hint：表结构/字段/示例）由 LLM 生成只读 SQL
- 生成结果**必须**经 data_source_engine 的只读校验（_assert_read_only）与行数上限（_enforce_limit）
- 生成失败 / 校验失败 → 降级返回友好错误（不暴露 SQL 细节，细节仅进日志）

安全边界（复用 data_source_engine 既有约束，不改动其实现）：
- 仅允许单条 SELECT（含 WITH ... SELECT），拒绝多语句与写操作关键字
- 未显式 LIMIT 时强制追加 DATA_SOURCE_MAX_ROWS 上限
- 执行由 data_source_engine 完成（白名单 / 超时 / SSRF 检查均在执行侧兜底）
"""
import json
import re
import time
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.rag.data_source_engine import _assert_read_only, _enforce_limit
from app.rag.llm_router import TASK_TEXT2SQL, get_task_llm_config

# LLM 输出可能携带的 ```sql 代码块围栏
_SQL_FENCE_RE = re.compile(r"```(?:sql)?\s*(.*?)```", re.IGNORECASE | re.DOTALL)


def build_schema_hint_text(schema_hint: Any) -> str:
    """将数据源 config.schema_hint 格式化为 LLM 可读的表结构描述

    schema_hint 结构（与 seed_demo_business_data.py 注册的数据源一致）：
    [
      {
        "name": "demo.demo_workorder",
        "description": "生产工单表",
        "columns": [
          {"name": "workorder_no", "type": "varchar", "description": "工单编号"},
          ...
        ],
        "example": [{"...": "..."}],   # 可选，示例行
      },
      ...
    ]
    """
    if not schema_hint:
        return ""
    lines = ["可用数据表结构（只能查询以下表，不要臆造不存在的表/字段）："]
    for tbl in schema_hint:
        name = tbl.get("name") or tbl.get("table") or "?"
        desc = tbl.get("description") or ""
        lines.append(f"- {name}：{desc}")
        cols = tbl.get("columns") or []
        for c in cols:
            cname = c.get("name")
            ctype = c.get("type") or ""
            cdesc = c.get("description") or ""
            lines.append(f"    · {cname} ({ctype})：{cdesc}")
        example = tbl.get("example")
        if example:
            lines.append(f"    示例行：{json.dumps(example, ensure_ascii=False)[:500]}")
    return "\n".join(lines)


def _strip_sql_fence(sql: str) -> str:
    """去除 LLM 输出中常见的 ```sql 围栏与尾部分号，保留纯 SQL 文本

    仅移除"末尾唯一"的分号（单语句规范化）；含多条语句的分号仍保留，
    由 data_source_engine 的只读校验（禁止任何分号）拒绝。
    """
    m = _SQL_FENCE_RE.search(sql or "")
    if m:
        sql = m.group(1)
    cleaned = (sql or "").strip()
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    return cleaned


async def generate_sql(query: str, schema_text: str, ds_name: str = "") -> tuple[str | None, str | None]:
    """调用 LLM 生成只读 SQL

    Returns:
        (sql, error)：成功时 error 为 None；失败时 sql 为 None、error 为面向用户/日志的错误说明。
    """
    cfg = get_task_llm_config(TASK_TEXT2SQL)
    if not cfg.get("api_key") or not cfg.get("base_url"):
        return None, "Text-to-SQL LLM 未配置"

    import httpx

    system_prompt = (
        "你是企业数据库查询助手。根据用户问题与提供的表结构，生成一条 PostgreSQL 只读 SQL 查询。\n"
        "约束：\n"
        "1. 仅允许单条 SELECT 语句（可使用 WITH），禁止 INSERT/UPDATE/DELETE/DROP/ALTER/CREATE 等任何写操作；\n"
        "2. 禁止使用分号拼接多条语句；\n"
        "3. 只能查询提供的表中存在的字段；\n"
        "4. 若需要限制返回行数请使用 LIMIT；\n"
        "5. 只输出 SQL 本身，不要输出任何解释、注释或 markdown 代码块围栏。"
    )
    user_prompt = f"数据源：{ds_name}\n\n{schema_text}\n\n用户问题：{query}\n\nSQL："

    try:
        timeout = float(getattr(settings, "TEXT2SQL_LLM_TIMEOUT", 10))
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(
                f"{cfg['base_url']}/chat/completions",
                json={
                    "model": cfg["model"],
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": 512,
                    "stream": False,
                },
                headers={"Authorization": f"Bearer {cfg['api_key']}"},
            )
            resp.raise_for_status()
            content = resp.json()["choices"][0]["message"]["content"]
    except Exception as e:
        logger.warning(f"[text2sql] LLM 生成失败: {e}")
        return None, "数据查询生成失败，请稍后重试"

    sql = _strip_sql_fence(content)
    if not sql:
        return None, "无法为您的数据问题生成查询语句，请尝试更具体的表述"
    return sql, None


def validate_sql(sql: str, max_rows: int | None = None) -> tuple[str | None, str | None]:
    """只读校验生成的 SQL：复用 data_source_engine 的安全约束

    Returns:
        (safe_sql, error)：通过时返回追加 LIMIT 后的 SQL；失败时 error 为友好说明
        （不携带原始 SQL / 具体违规细节，细节仅进日志）。
    """
    if not sql or not sql.strip():
        return None, "查询语句为空"
    try:
        _assert_read_only(sql)
    except ValueError as e:
        logger.warning(f"[text2sql] 只读校验拒绝（不向上透出详情）: {e}")
        return None, "该查询未通过安全校验，已拒绝执行"
    limit = int(max_rows or settings.DATA_SOURCE_MAX_ROWS)
    safe_sql = _enforce_limit(sql, limit)
    return safe_sql, None


def suggest_chart(columns: list[str], rows: list[dict], query: str = "") -> dict:
    """基于查询结果启发式推断图表类型（bar/line/null）

    规则：
    - 无数据/仅 1 行 → 无图表
    - 存在数值列（int/float）且存在非数值分类列 → bar
    - x 轴列名含日期语义（date/time/日/月/年/周）→ line
    - 否则 → 无图表
    """
    if not rows or not columns:
        return {"type": None, "x": None, "y": None}
    if len(rows) <= 1:
        return {"type": None, "x": None, "y": None}

    def _is_numeric_col(name: str) -> bool:
        return any(v is not None and isinstance(v, (int, float)) for v in (r.get(name) for r in rows[:20]))

    num_cols = [c for c in columns if _is_numeric_col(c)]
    cat_cols = [c for c in columns if c not in num_cols]
    if not num_cols or not cat_cols:
        # 全部为数值列时退化为横轴用第一列（如"按月统计"只有月份+数值）
        if num_cols and len(num_cols) >= 2:
            x, y = num_cols[0], num_cols[-1]
            return {"type": "line", "x": x, "y": y}
        return {"type": None, "x": None, "y": None}

    x = cat_cols[0]
    y = num_cols[0]
    _time_hint = ("date", "time", "日", "月", "年", "周", "day", "month", "year")
    if any(h in x.lower() for h in _time_hint):
        return {"type": "line", "x": x, "y": y}
    return {"type": "bar", "x": x, "y": y}


async def text_to_sql_query(query: str, ds: Any, max_rows: int | None = None) -> dict:
    """完整 Text-to-SQL 编排：生成 → 校验 → 返回可执行 SQL

    Returns:
        {"ok": bool, "sql": str|None, "error": str|None}
        - ok=True：sql 为已通过只读校验并追加 LIMIT 的语句（可直接交给 data_source_engine 执行）
        - ok=False：error 为面向用户的友好说明（不暴露 SQL 细节）
    """
    start = time.time()
    config = (ds.config or {}) if hasattr(ds, "config") else {}
    schema_text = build_schema_hint_text(config.get("schema_hint"))
    ds_name = getattr(ds, "display_name", None) or getattr(ds, "name", "数据源")

    sql, gen_err = await generate_sql(query, schema_text, ds_name)
    if gen_err is not None:
        return {"ok": False, "sql": None, "error": gen_err}

    safe_sql, val_err = validate_sql(sql, max_rows)
    if val_err is not None:
        return {"ok": False, "sql": None, "error": val_err}

    logger.info(f"[text2sql] 生成成功: ds={ds_name}, sql={safe_sql[:200]}, cost_ms={int((time.time() - start) * 1000)}")
    return {"ok": True, "sql": safe_sql, "error": None}
