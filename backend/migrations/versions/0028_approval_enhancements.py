"""approval_enhancements: workflow_id 可空 + 批量/超时字段 + 审批通知表

改动：
- approval_requests.workflow_id 改为 nullable=True（兼容无审批流的提交）
- approval_requests 新增 batch_group / timeout_hours / timeout_action 列
- 新增 approval_notifications 表（审批通知，支持待办/超时提醒等）

Revision ID: 0028
Revises: 0027
Create Date: 2026-08-03
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0028"
down_revision: Union[str, None] = "0027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # approval_requests.workflow_id 改为可空（兼容 workflow_id=workflow.id if workflow else None）
    op.alter_column(
        "approval_requests",
        "workflow_id",
        existing_type=sa.Uuid(),
        nullable=True,
    )

    # 批量上传分组 / 超时配置
    op.add_column(
        "approval_requests",
        sa.Column("batch_group", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "approval_requests",
        sa.Column("timeout_hours", sa.Integer(), nullable=True),
    )
    op.add_column(
        "approval_requests",
        sa.Column("timeout_action", sa.String(length=20), nullable=True),
    )

    # 审批通知表
    op.create_table(
        "approval_notifications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("notification_type", sa.String(length=30), nullable=False, server_default="info"),
        sa.Column("is_read", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["request_id"], ["approval_requests.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_approval_notifications_user_id", "approval_notifications", ["user_id"])
    op.create_index("ix_approval_notifications_is_read", "approval_notifications", ["is_read"])


def downgrade() -> None:
    op.drop_index("ix_approval_notifications_is_read", table_name="approval_notifications")
    op.drop_index("ix_approval_notifications_user_id", table_name="approval_notifications")
    op.drop_table("approval_notifications")

    op.drop_column("approval_requests", "timeout_action")
    op.drop_column("approval_requests", "timeout_hours")
    op.drop_column("approval_requests", "batch_group")

    op.alter_column(
        "approval_requests",
        "workflow_id",
        existing_type=sa.Uuid(),
        nullable=False,
    )
