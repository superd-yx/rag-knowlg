"""租户访问权限申请表（租户切换申请 + 单级审批）

Revision ID: 0040
Revises: 0039
Create Date: 2026-08-19
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision = "0040"
down_revision = "0039"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tenant_access_applications",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("requester_id", sa.Uuid(), nullable=False),
        sa.Column("requester_reason", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("approver_id", sa.Uuid(), nullable=True),
        sa.Column("approver_comment", sa.Text(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["approver_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["requester_id"], ["users.id"]),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_tenant_access_applications_tenant", "tenant_access_applications", ["tenant_id"])
    op.create_index("ix_tenant_access_applications_status", "tenant_access_applications", ["status"])


def downgrade() -> None:
    op.drop_index("ix_tenant_access_applications_status", table_name="tenant_access_applications")
    op.drop_index("ix_tenant_access_applications_tenant", table_name="tenant_access_applications")
    op.drop_table("tenant_access_applications")