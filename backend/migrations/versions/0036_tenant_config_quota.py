"""多租户管理：租户配置中心与资源配额表

Revision ID: 0036
Revises: 0035
Create Date: 2026-08-19
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision = "0036"
down_revision = "0035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tenant_configs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("semantic_cache_threshold", sa.Float(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_configs_tenant_id"),
    )
    op.create_table(
        "tenant_quotas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("max_users", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("max_knowledge_bases", sa.Integer(), nullable=False, server_default="50"),
        sa.Column("max_knowledge_items", sa.Integer(), nullable=False, server_default="10000"),
        sa.Column("max_storage_mb", sa.BigInteger(), nullable=False, server_default="1024"),
        sa.Column("max_api_calls_per_day", sa.Integer(), nullable=False, server_default="10000"),
        sa.Column("max_concurrent_chats", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"]),
        sa.ForeignKeyConstraint(["updated_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("tenant_id", name="uq_tenant_quotas_tenant_id"),
    )


def downgrade() -> None:
    op.drop_table("tenant_quotas")
    op.drop_table("tenant_configs")