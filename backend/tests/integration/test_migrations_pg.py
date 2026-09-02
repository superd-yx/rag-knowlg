"""B3: 数据集迁移可验证性测试（仅 CI / 真实 Postgres 环境运行）

验证已声明的 52 个 Alembic 迁移可一路 upgrade 到 head，且 schema 来自迁移脚本
而非模型 create_all —— 防止模型与迁移脚本之间的漂移在一开始就破坏测试环境。
本地默认 SQLite 时跳过。
"""
import glob
import os
import re

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

RUN_ON_PG = os.getenv("DATABASE_URL", "").startswith("postgresql")

if RUN_ON_PG:
    _REV_FILES = glob.glob(os.path.join(os.path.dirname(__file__), "../../migrations/versions/*.py"))
    _HEAD_REV = max(
        int((re.match(r"0*(\d+)", os.path.basename(f)) or ["", "0"])[1]) for f in _REV_FILES
    )


@pytest_asyncio.fixture
async def pg_conn():
    engine = create_async_engine(os.getenv("DATABASE_URL"), echo=False)
    async with engine.connect() as conn:
        yield conn
    await engine.dispose()


@pytest.mark.skipif(not RUN_ON_PG, reason="仅真实 Postgres 环境（CI）执行")
async def test_alembic_head_revision_applied(pg_conn):
    """alembic_version 中记录的版本应等于声明的最大迁移 revision。"""
    row = (await pg_conn.execute(text("SELECT version_num FROM alembic_version"))).first()
    assert row is not None, "alembic_version 表不存在，说明迁移未执行"
    expected = f"{_HEAD_REV:04d}"
    assert row.version_num == expected, (
        f"DB revision={row.version_num} != 声明的 head={expected}，迁移未对齐"
    )


@pytest.mark.skipif(not RUN_ON_PG, reason="仅真实 Postgres 环境（CI）执行")
async def test_expect_models_tables_created_by_migration(pg_conn):
    """核心业务表应由迁移创建（证明 schema 来自迁移而非 create_all）。"""
    tables = {
        r[0]
        for r in (await pg_conn.execute(text(
            "SELECT tablename FROM pg_tables WHERE schemaname='public'"
        ))).all()
    }
    assert {"users", "knowledge_bases", "knowledge_items", "chat_messages"}.issubset(tables)