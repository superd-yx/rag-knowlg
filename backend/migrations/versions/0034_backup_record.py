"""备份管理：新增 ops_backup_records 备份记录表（手动/定时、范围、进度、耗时）

Revision ID: 0034_backup_record
Revises: 0033_user_department
Create Date: 2026-08-07
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "0034"
down_revision = "0033"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ops_backup_records",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("task_type", sa.String(20), nullable=False, server_default="manual"),
        sa.Column("scope", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("progress", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("message", sa.Text(), nullable=True),
        sa.Column("file_name", sa.String(200), nullable=True),
        sa.Column("file_size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("triggered_by", sa.Uuid(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("started_at", sa.DateTime(), nullable=True),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["triggered_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_backup_records_status", "ops_backup_records", ["status"])
    op.create_index("ix_backup_records_created_at", "ops_backup_records", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_backup_records_created_at", table_name="ops_backup_records")
    op.drop_index("ix_backup_records_status", table_name="ops_backup_records")
    op.drop_table("ops_backup_records")
