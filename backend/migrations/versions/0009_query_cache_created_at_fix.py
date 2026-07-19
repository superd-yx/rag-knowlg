"""query_cache.created_at 加固：补 server_default + NOT NULL

Revision ID: 0009
Revises: 0008
Create Date: 2026-07-19 00:00:00

修复 0008 迁移中 created_at 列 nullable=True 且无 server_default 的瑕疵：
- 任何绕过 ORM 的插入（原生 SQL、批量导入）会让 created_at 为 NULL
- PostgreSQL 默认 NULLS FIRST for ASC，LRU ORDER BY created_at ASC 会优先误删新插入的 NULL 行

本迁移：
1. 将已有 NULL 行填充为 NOW()
2. 设置 server_default=NOW() 与 nullable=False
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0009"
down_revision: Union[str, None] = "0008"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. 填充已有 NULL 行（防御性，正常情况下不应有 NULL）
    op.execute("UPDATE query_cache SET created_at = NOW() WHERE created_at IS NULL")
    # 2. 设置 server_default + NOT NULL
    op.alter_column(
        "query_cache",
        "created_at",
        server_default=sa.func.now(),
        nullable=False,
    )
    # 3. 刷新统计信息（PostgreSQL）
    op.execute("ANALYZE query_cache")


def downgrade() -> None:
    op.alter_column(
        "query_cache",
        "created_at",
        server_default=None,
        nullable=True,
    )
