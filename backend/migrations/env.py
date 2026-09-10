"""Alembic 环境配置 (S-相关: 数据库迁移)
从 app.core.config 读取 DATABASE_URL，自动转换为同步驱动供 Alembic 使用。
"""
from logging.config import fileConfig
from sqlalchemy import engine_from_config, pool
from alembic import context
import os

# 确保能 import app 包
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from app.core.config import settings
from app.core.database import Base
# 导入所有 model 以便 autogenerate 能检测到
from app.models import user, knowledge, chat, approval, analytics, skill  # noqa
from app.models import tenant_config  # noqa: F401  多租户配置/配额
from app.models import system_config  # noqa: F401  全局系统配置
from app.models import department  # noqa: F401  部门组织
from app.models import pipeline  # noqa: F401  P1-06 知识加工流水线
from app.models import governance  # noqa: F401  P1-13 数据治理中台

config = context.config

# 将 DATABASE_URL 转为同步驱动（Alembic 默认同步）
db_url = settings.DATABASE_URL
# asyncpg -> psycopg2 同步
db_url_sync = db_url.replace("postgresql+asyncpg://", "postgresql+psycopg2://")
if db_url.startswith("sqlite+aiosqlite://"):
    db_url_sync = db_url.replace("sqlite+aiosqlite://", "sqlite:///")
config.set_main_option("sqlalchemy.url", db_url_sync)

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
