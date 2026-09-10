"""governance_tables: 数据治理中台表（P1-13 方案 4.13）

改动：
- governance_rules：治理规则（clean/dedup/term/validate），可版本化，租户隔离
- clean_tasks：加工任务执行记录（input_hash/output_hash 支持哈希级比对）
- lineage_records：血缘记录（文件/同步源 → 资产版本 → 段落哈希 → 质量分）
- governance_connectors：数据连接器（postgres/mysql/http_api 离线入库）
- connector_syncs：连接器同步历史（含健康监控：状态/心跳/失败）

Revision ID: 0058
Revises: 0057
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0058"
down_revision: Union[str, None] = "0057"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "governance_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("rule_type", sa.String(20), nullable=False),
        sa.Column("config_json", sa.JSON(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_governance_rules_name", "governance_rules", ["name"])
    op.create_index("ix_governance_rules_rule_type", "governance_rules", ["rule_type"])
    op.create_index("ix_governance_rules_tenant_id", "governance_rules", ["tenant_id"])

    op.create_table(
        "clean_tasks",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("task_type", sa.String(30), nullable=False),
        sa.Column("input_hash", sa.String(64), nullable=True),
        sa.Column("output_hash", sa.String(64), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_clean_tasks_run_id", "clean_tasks", ["run_id"])

    op.create_table(
        "lineage_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=False),
        sa.Column("source_id", sa.Uuid(), nullable=True),
        sa.Column("source_type", sa.String(30), nullable=False, server_default="document"),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("paragraph_hash", sa.String(64), nullable=True),
        sa.Column("quality_score", sa.Float(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_lineage_records_run_id", "lineage_records", ["run_id"])
    op.create_index("ix_lineage_records_source_id", "lineage_records", ["source_id"])
    op.create_index("ix_lineage_records_asset_id", "lineage_records", ["asset_id"])
    op.create_index("ix_lineage_records_created_at", "lineage_records", ["created_at"])

    op.create_table(
        "governance_connectors",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("connector_type", sa.String(20), nullable=False),
        sa.Column("config", sa.JSON(), nullable=True),
        sa.Column("schedule", sa.JSON(), nullable=True),
        sa.Column("owner_id", sa.Uuid(), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("last_sync_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_governance_connectors_tenant_id", "governance_connectors", ["tenant_id"])

    op.create_table(
        "connector_syncs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("connector_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.String(64), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("rows_synced", sa.Integer(), nullable=True),
        sa.Column("asset_id", sa.Uuid(), nullable=True),
        sa.Column("started_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
        sa.Column("heartbeat_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_connector_syncs_connector_id", "connector_syncs", ["connector_id"])
    op.create_index("ix_connector_syncs_run_id", "connector_syncs", ["run_id"])


def downgrade() -> None:
    op.drop_index("ix_connector_syncs_run_id", table_name="connector_syncs")
    op.drop_index("ix_connector_syncs_connector_id", table_name="connector_syncs")
    op.drop_table("connector_syncs")
    op.drop_index("ix_governance_connectors_tenant_id", table_name="governance_connectors")
    op.drop_table("governance_connectors")
    op.drop_index("ix_lineage_records_created_at", table_name="lineage_records")
    op.drop_index("ix_lineage_records_asset_id", table_name="lineage_records")
    op.drop_index("ix_lineage_records_source_id", table_name="lineage_records")
    op.drop_index("ix_lineage_records_run_id", table_name="lineage_records")
    op.drop_table("lineage_records")
    op.drop_index("ix_clean_tasks_run_id", table_name="clean_tasks")
    op.drop_table("clean_tasks")
    op.drop_index("ix_governance_rules_tenant_id", table_name="governance_rules")
    op.drop_index("ix_governance_rules_rule_type", table_name="governance_rules")
    op.drop_index("ix_governance_rules_name", table_name="governance_rules")
    op.drop_table("governance_rules")
