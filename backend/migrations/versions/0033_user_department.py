"""P0: 为 User 增加 department 字段，支持数据看板部门活跃度统计

Revision ID: 0033_user_department
Revises: 0032_incident_monitor_panel
Create Date: 2026-08-05
"""
from alembic import op
import sqlalchemy as sa


revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("department", sa.String(100), nullable=True),
    )
    op.create_index("ix_users_department", "users", ["department"])


def downgrade() -> None:
    op.drop_index("ix_users_department", table_name="users")
    op.drop_column("users", "department")
