"""agent_is_template: Agent 编排模板市场

改动：
- agent_templates 表新增 is_template 列（标记为编排模板，可在模板市场被浏览和复制）

Revision ID: 0031
Revises: 0030
Create Date: 2026-08-05
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0031"
down_revision: Union[str, None] = "0030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "agent_templates",
        sa.Column("is_template", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )


def downgrade() -> None:
    op.drop_column("agent_templates", "is_template")