"""P1-08 验收评测：预置业务库数据类问题 → Text-to-SQL → 比对 SQL 意图/结果正确性

用法（在 backend 容器内执行，需先运行 seed_demo_business_data.py）：
    python -m scripts.eval_text_to_sql

判定规则（每条用例）：
- ok=True：LLM 生成 SQL 且通过只读校验
- 表匹配：SQL 引用期望表（demo.demo_workorder / demo.demo_asset_ledger）
- 聚合/分组/排序匹配：与用例期望的 SQL 意图一致
- 可执行：SQL 在真实 PG 上执行成功（只读约束由 data_source_engine 执行侧兜底）

准确率 = 通过用例数 / 总用例数，目标 ≥80%。
LLM 依赖部分同时输出生成的 SQL，供人工抽验样例集。
"""
import asyncio
import re

from app.core.database import async_session_factory
from app.models.agent import AgentDataSource
from app.rag import text_to_sql

DATA_SOURCE_NAME = "demo_business_data"

EVAL_CASES = [
    {"question": "工单一共有多少条", "table": "demo.demo_workorder", "agg": "count", "group": False},
    {"question": "按状态统计工单数量", "table": "demo.demo_workorder", "agg": "count", "group": True},
    {"question": "本月创建的工单有多少", "table": "demo.demo_workorder", "agg": "count", "group": False},
    {"question": "各优先级工单数量分布", "table": "demo.demo_workorder", "agg": "count", "group": True},
    {"question": "待处理的工单一共有几条", "table": "demo.demo_workorder", "agg": "count", "group": False},
    {"question": "最近一个月完成工单的平均耗时", "table": "demo.demo_workorder", "agg": "avg", "group": False},
    {"question": "设备台账里共有多少台设备", "table": "demo.demo_asset_ledger", "agg": "count", "group": False},
    {"question": "按品类统计设备数量", "table": "demo.demo_asset_ledger", "agg": "count", "group": True},
    {"question": "设备台账的总采购金额是多少", "table": "demo.demo_asset_ledger", "agg": "sum", "group": False},
    {"question": "采购金额最高的设备是哪一台", "table": "demo.demo_asset_ledger", "agg": "max", "group": False},
]


def _match_case(sql: str, case: dict) -> tuple[bool, str]:
    """比对生成的 SQL 与期望意图（表名忽略 schema 前缀，max 允许 ORDER BY DESC LIMIT 1 等价写法）"""
    sql_norm = re.sub(r"\s+", " ", (sql or "").lower())
    table_norm = case["table"].split(".", 1)[-1]
    if table_norm not in sql_norm:
        return False, f"未引用期望表 {case['table']}"
    if case["agg"] == "count" and "count(" not in sql_norm:
        return False, "缺少 count 聚合"
    if case["agg"] == "avg" and "avg(" not in sql_norm:
        return False, "缺少 avg 聚合"
    if case["agg"] == "sum" and "sum(" not in sql_norm:
        return False, "缺少 sum 聚合"
    if case["agg"] == "max":
        # 等价实现：max() 或 ORDER BY <数值列> DESC LIMIT 1
        has_max = "max(" in sql_norm or (
            "order by" in sql_norm and "desc" in sql_norm and "limit 1" in sql_norm
        )
        if not has_max:
            return False, "缺少 max 聚合或等价排序取顶写法"
    if case["group"] and "group by" not in sql_norm:
        return False, "缺少 GROUP BY"
    return True, ""


async def main() -> None:
    # 读取数据源
    from sqlalchemy import text as sa_text
    async with async_session_factory() as db:
        row = (await db.execute(
            sa_text("SELECT id FROM agent_data_sources WHERE name = :name"),
            {"name": DATA_SOURCE_NAME},
        )).scalar_one_or_none()
        if not row:
            print(f"[ERROR] 数据源 {DATA_SOURCE_NAME} 未注册，请先运行 python -m scripts.seed_demo_business_data")
            return
        ds = await db.get(AgentDataSource, row)

    passed = 0
    print(f"=== Text-to-SQL 评测（{len(EVAL_CASES)} 例）===")
    for i, case in enumerate(EVAL_CASES, 1):
        gen = await text_to_sql.text_to_sql_query(case["question"], ds)
        if not gen["ok"]:
            print(f"[{i:02d}] FAIL  {case['question']}")
            print(f"       生成失败: {gen['error']}")
            continue
        sql = gen["sql"]
        ok, reason = _match_case(sql, case)
        # 执行校验（只读 + 真实 PG）
        exec_ok, exec_note = True, ""
        from app.rag.data_source_engine import data_source_engine
        import copy
        ds_exec = copy.copy(ds)
        ds_exec.config = dict(ds.config or {})
        ds_exec.config["sql"] = sql
        result = await data_source_engine.execute(ds_exec, {"user": {}, "session": {}})
        if "error" in result:
            exec_ok, exec_note = False, result["error"]
        if ok and exec_ok:
            passed += 1
            print(f"[{i:02d}] PASS  {case['question']}")
        else:
            print(f"[{i:02d}] FAIL  {case['question']}")
            if not ok:
                print(f"       意图不符: {reason}")
            if not exec_ok:
                print(f"       执行失败: {exec_note}")
        print(f"       SQL: {sql}")
    rate = passed / len(EVAL_CASES) * 100
    print(f"\n准确率: {passed}/{len(EVAL_CASES)} = {rate:.1f}%（目标 ≥80%）")
    print("判定说明：LLM 生成的 SQL 已列出，可人工抽验样例集核对。")
    if rate < 80:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
