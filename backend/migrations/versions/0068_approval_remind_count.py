"""approval_remind_count: 审批催单次数

改动：
- approval_requests 新增 remind_count 列（Integer, 非空, 默认 0），
  记录提交人对当前审批人的催办提醒次数。

Revision ID: 0068
Revises: 0067
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0068"
down_revision: Union[str, None] = "0067"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "approval_requests",
        sa.Column("remind_count", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("approval_requests", "remind_count")