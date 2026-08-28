"""个人中心补充字段：users 表加 phone / position

v2 整改（P1）：profile「补字段」→ 手机 / 部门 / 职位。
- department 已在 0033 提供
- 本迁移新增 phone(手机号) 与 position(职位)，均为可空字符串
- 纯新增列，downgrade 可安全回滚

Revision ID: 0044
Revises: 0043
Create Date: 2026-08-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0044"
down_revision: Union[str, None] = "0043"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("phone", sa.String(30), nullable=True))
    op.add_column("users", sa.Column("position", sa.String(80), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "position")
    op.drop_column("users", "phone")