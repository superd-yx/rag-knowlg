"""审批请求完成时间列 approval_requests.completed_at

审批电子流增加"完成时间"，用于：
- 表格展示终态时间
- 平均耗时统计：completed_at - created_at
- 今日/本周已审统计（按完成时间）

Revision ID: 0046
Revises: 0045
Create Date: 2026-08-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0046"
down_revision: Union[str, None] = "0045"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "approval_requests",
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("approval_requests", "completed_at")