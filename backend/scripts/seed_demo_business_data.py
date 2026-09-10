"""P1-08 演示业务库种子脚本

在 PostgreSQL 创建演示 schema（demo.demo_workorder 工单表、demo.demo_asset_ledger 台账表）
并灌入种子数据，然后注册为系统级数据源（AgentDataSource，tenant_id=None 全租户可见）。

幂等：可重复执行（表先 DROP 再建，数据源按 name upsert）。

用法：
    cd backend && python -m scripts.seed_demo_business_data
"""
import asyncio
import random
from datetime import date, timedelta

from sqlalchemy import text

from app.core.config import settings
from app.core.database import async_session_factory, engine
from app.core.logging import logger

DATA_SOURCE_NAME = "demo_business_data"
DATA_SOURCE_DISPLAY = "演示业务库（工单/台账）"

_WORKORDER_STATUSES = ["pending", "processing", "completed", "closed"]
_WORKORDER_PRIORITIES = ["low", "medium", "high", "urgent"]
_ASSIGNEES = ["张伟", "李娜", "王强", "刘敏", "陈杰", "杨雪", "赵磊", "孙丽"]
_WORKORDER_TITLES = [
    "数控机床主轴轴承更换", "空压机例行保养", "注塑机液压系统检修", "传送带张紧调整",
    "冲压模具翻新", "冷却塔填料更换", "叉车蓄电池更换", "变频器参数校准",
    "真空泵油路清洗", "激光切割机光路对中", "机器人夹爪更换", "流水线急停回路排查",
    "螺杆式空压机机头大修", "离心泵机械密封更换", "行车钢丝绳检查", "空压站管道测漏",
    "CNC 加工中心丝杆更换", "锅炉水质化验", "污水站潜污泵检修", "配电柜绝缘检测",
]
_ASSET_CATEGORIES = ["加工设备", "动力设备", "检测设备", "仓储设备", "输送设备", "辅助设备"]
_ASSET_STATUSES = ["normal", "maintenance", "scrapped"]
_LOCATIONS = ["一号车间", "二号车间", "三号车间", "动力站房", "仓储区", "检测中心"]
_ASSET_NAMES = [
    "数控车床", "立式加工中心", "卧式加工中心", "平面磨床", "数控铣床", "摇臂钻床",
    "螺杆空压机", "离心式空压机", "真空泵", "冷却塔", "锅炉", "污水处理设备",
    "三坐标测量仪", "硬度计", "光谱分析仪", "动平衡机", "叉车", "电动堆高车",
    "传送带", "提升机", "AGV 小车", "工业机器人", "行车", "配电柜", "变压器",
]


async def _create_demo_schema() -> None:
    """建表 + 灌种子数据（幂等：先 DROP 再 CREATE）"""
    async with engine.begin() as conn:
        await conn.execute(text("CREATE SCHEMA IF NOT EXISTS demo"))

        await conn.execute(text("DROP TABLE IF EXISTS demo.demo_workorder"))
        await conn.execute(text("DROP TABLE IF EXISTS demo.demo_asset_ledger"))

        await conn.execute(text("""
            CREATE TABLE demo.demo_workorder (
                id SERIAL PRIMARY KEY,
                workorder_no VARCHAR(32) NOT NULL UNIQUE,
                title VARCHAR(200) NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'pending',
                priority VARCHAR(20) NOT NULL DEFAULT 'medium',
                assignee VARCHAR(50),
                created_at DATE NOT NULL,
                completed_at DATE,
                duration_hours NUMERIC(8, 2)
            )
        """))
        await conn.execute(text("""
            CREATE TABLE demo.demo_asset_ledger (
                id SERIAL PRIMARY KEY,
                asset_no VARCHAR(32) NOT NULL UNIQUE,
                asset_name VARCHAR(100) NOT NULL,
                category VARCHAR(50) NOT NULL,
                status VARCHAR(20) NOT NULL DEFAULT 'normal',
                location VARCHAR(100),
                custodian VARCHAR(50),
                purchase_date DATE NOT NULL,
                purchase_price NUMERIC(14, 2) NOT NULL DEFAULT 0
            )
        """))

        # ---- 工单种子数据：40 条，状态/优先级/负责人/日期均有分布 ----
        today = date(2026, 9, 8)
        workorder_rows = []
        for i in range(1, 41):
            created = today - timedelta(days=random.randint(0, 180))
            status = random.choices(_WORKORDER_STATUSES, weights=[10, 15, 45, 30])[0]
            completed_at = None
            duration = None
            if status in ("completed", "closed"):
                completed_at = created + timedelta(days=random.randint(1, 14))
                duration = round(random.uniform(2, 120), 2)
            workorder_rows.append((
                f"WO-2026-{i:04d}",
                random.choice(_WORKORDER_TITLES),
                status,
                random.choices(_WORKORDER_PRIORITIES, weights=[15, 40, 30, 15])[0],
                random.choice(_ASSIGNEES),
                created,
                completed_at,
                duration,
            ))
        for row in workorder_rows:
            await conn.execute(text("""
                INSERT INTO demo.demo_workorder
                    (workorder_no, title, status, priority, assignee, created_at, completed_at, duration_hours)
                VALUES (:no, :title, :status, :priority, :assignee, :created, :completed, :duration)
            """), {
                "no": row[0], "title": row[1], "status": row[2], "priority": row[3],
                "assignee": row[4], "created": row[5], "completed": row[6], "duration": row[7],
            })

        # ---- 台账种子数据：35 条，品类/状态/存放地/金额均有分布 ----
        asset_rows = []
        for i in range(1, 36):
            name = random.choice(_ASSET_NAMES)
            category = random.choice(_ASSET_CATEGORIES)
            status = random.choices(_ASSET_STATUSES, weights=[75, 20, 5])[0]
            purchase_date = today - timedelta(days=random.randint(30, 3000))
            asset_rows.append((
                f"AST-{i:04d}",
                name,
                category,
                status,
                random.choice(_LOCATIONS),
                random.choice(_ASSIGNEES),
                purchase_date,
                round(random.uniform(5000, 1500000), 2),
            ))
        for row in asset_rows:
            await conn.execute(text("""
                INSERT INTO demo.demo_asset_ledger
                    (asset_no, asset_name, category, status, location, custodian, purchase_date, purchase_price)
                VALUES (:no, :name, :category, :status, :location, :custodian, :purchase, :price)
            """), {
                "no": row[0], "name": row[1], "category": row[2], "status": row[3],
                "location": row[4], "custodian": row[5], "purchase": row[6], "price": row[7],
            })

    logger.info(f"演示 schema 就绪：demo.demo_workorder={len(workorder_rows)} 条，demo.demo_asset_ledger={len(asset_rows)} 条")


def _build_schema_hint() -> list[dict]:
    """数据源 schema 提示（供 Text-to-SQL LLM 生成 SQL）"""
    return [
        {
            "name": "demo.demo_workorder",
            "description": "生产工单表：记录设备维修/生产任务工单，一条工单一行",
            "columns": [
                {"name": "id", "type": "int", "description": "自增主键"},
                {"name": "workorder_no", "type": "varchar", "description": "工单编号，如 WO-2026-0001"},
                {"name": "title", "type": "varchar", "description": "工单标题/任务描述"},
                {"name": "status", "type": "varchar", "description": "工单状态：pending 待处理 / processing 处理中 / completed 已完成 / closed 已关闭"},
                {"name": "priority", "type": "varchar", "description": "优先级：low / medium / high / urgent"},
                {"name": "assignee", "type": "varchar", "description": "负责人姓名"},
                {"name": "created_at", "type": "date", "description": "工单创建日期"},
                {"name": "completed_at", "type": "date", "description": "完成日期（未完成时为 null）"},
                {"name": "duration_hours", "type": "numeric", "description": "处理耗时（小时，未完成时为 null）"},
            ],
            "example": [
                {"workorder_no": "WO-2026-0001", "title": "数控机床主轴轴承更换", "status": "completed",
                 "priority": "high", "assignee": "张伟", "created_at": "2026-08-01", "duration_hours": 18.5}
            ],
        },
        {
            "name": "demo.demo_asset_ledger",
            "description": "设备资产台账表：一台设备一行，含购入金额与状态",
            "columns": [
                {"name": "id", "type": "int", "description": "自增主键"},
                {"name": "asset_no", "type": "varchar", "description": "资产编号，如 AST-0001"},
                {"name": "asset_name", "type": "varchar", "description": "设备名称"},
                {"name": "category", "type": "varchar", "description": "资产品类：加工设备/动力设备/检测设备/仓储设备/输送设备/辅助设备"},
                {"name": "status", "type": "varchar", "description": "设备状态：normal 正常 / maintenance 维保中 / scrapped 已报废"},
                {"name": "location", "type": "varchar", "description": "存放地点"},
                {"name": "custodian", "type": "varchar", "description": "保管人"},
                {"name": "purchase_date", "type": "date", "description": "购入日期"},
                {"name": "purchase_price", "type": "numeric", "description": "购入金额（元）"},
            ],
            "example": [
                {"asset_no": "AST-0001", "asset_name": "数控车床", "category": "加工设备",
                 "status": "normal", "location": "一号车间", "purchase_price": 850000.0}
            ],
        },
    ]


async def _register_data_source() -> None:
    """注册系统级只读数据源（name upsert；tenant_id=None → 全部启用租户可见）"""
    # 先导入 user 模型（含 tenants/users 表定义），确保 AgentDataSource 的 FK 目标表已注册到 metadata
    from app.models import user as _user  # noqa: F401
    from app.models.agent import AgentDataSource
    config = {
        "sql": "",  # Text-to-SQL 生成的 SQL 在执行前注入（data_source_engine 只读复用）
        "params": {},
        "max_rows": 500,
        "schema_hint": _build_schema_hint(),
    }
    async with async_session_factory() as db:
        existing = (await db.execute(
            text("SELECT id FROM agent_data_sources WHERE name = :name"), {"name": DATA_SOURCE_NAME}
        )).scalar_one_or_none()
        if existing:
            ds = await db.get(AgentDataSource, existing)
            if ds:
                ds.display_name = DATA_SOURCE_DISPLAY
                ds.description = "演示业务库：生产工单 + 设备资产台账（只读 SELECT）"
                ds.source_type = "postgres"
                ds.config = config
                ds.status = "active"
                ds.tenant_id = None
                await db.commit()
                logger.info(f"数据源已更新: {DATA_SOURCE_NAME} ({ds.id})")
                return
        ds = AgentDataSource(
            name=DATA_SOURCE_NAME,
            display_name=DATA_SOURCE_DISPLAY,
            description="演示业务库：生产工单 + 设备资产台账（只读 SELECT）",
            source_type="postgres",
            config=config,
            status="active",
            tenant_id=None,
            owner_id=None,
        )
        db.add(ds)
        await db.commit()
        logger.info(f"数据源已注册: {DATA_SOURCE_NAME} ({ds.id})")


async def main() -> None:
    await _create_demo_schema()
    await _register_data_source()
    logger.info("P1-08 演示业务库种子完成（可重复执行，幂等）")


if __name__ == "__main__":
    asyncio.run(main())
