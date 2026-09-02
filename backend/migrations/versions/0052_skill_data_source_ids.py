"""skill_data_source_ids: 技能绑定数据源

改动：
- skills 表新增 data_source_ids 列（JSON，默认 []），用于技能配置页可选绑定 Agent 数据源。

Revision ID: 0052
Revises: 0051
Create Date: 2026-09-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0052"
down_revision: Union[str, None] = "0051"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("skills", sa.Column("data_source_ids", sa.JSON(), nullable=True, server_default=sa.text("'[]'")))


def downgrade() -> None:
    op.drop_column("skills", "data_source_ids")