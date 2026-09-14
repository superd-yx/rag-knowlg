"""connector_capabilities_vault: 统一连接器能力抽象（P0-P3）

Revision ID: 0066
Revises: 0065
Create Date: 2026-09-10

变更内容：
1. vault_credentials：统一凭证保险库表（明文凭证加密落库，载体 config 改用引用）
2. governance_connectors 新增：
   - capabilities（JSON，能力标签 query|ingest|event|auth）
   - credential_ref（vault://cred/<id> 引用）
   - last_test_at / last_test_status（统一连通性检测）
3. connector_syncs 新增：
   - cursor（增量同步水位线游标）
   - consecutive_failures（健康监控连续失败次数）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0066"
down_revision: Union[str, None] = "0065"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "vault_credentials",
        sa.Column("id", sa.Uuid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("secret_kind", sa.String(20), nullable=False, server_default="generic"),
        sa.Column("ciphertext", sa.Text(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_vault_credentials_name", "vault_credentials", ["name"])
    op.create_index("ix_vault_credentials_tenant_id", "vault_credentials", ["tenant_id"])
    # governance_connectors 能力/凭证/连通性检测字段
    op.add_column(
        "governance_connectors",
        sa.Column("capabilities", sa.JSON(), nullable=True),
    )
    op.add_column(
        "governance_connectors",
        sa.Column("credential_ref", sa.String(255), nullable=True),
    )
    op.add_column(
        "governance_connectors",
        sa.Column("last_test_at", sa.DateTime(), nullable=True),
    )
    op.add_column(
        "governance_connectors",
        sa.Column("last_test_status", sa.String(20), nullable=True),
    )
    # connector_syncs 增量游标 + 连续失败次数
    op.add_column(
        "connector_syncs",
        sa.Column("cursor", sa.String(500), nullable=True),
    )
    op.add_column(
        "connector_syncs",
        sa.Column("consecutive_failures", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("connector_syncs", "consecutive_failures")
    op.drop_column("connector_syncs", "cursor")
    op.drop_column("governance_connectors", "last_test_status")
    op.drop_column("governance_connectors", "last_test_at")
    op.drop_column("governance_connectors", "credential_ref")
    op.drop_column("governance_connectors", "capabilities")
    op.drop_index("ix_vault_credentials_tenant_id", table_name="vault_credentials")
    op.drop_index("ix_vault_credentials_name", table_name="vault_credentials")
    op.drop_table("vault_credentials")