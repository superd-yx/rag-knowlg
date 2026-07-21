"""Ops Console 表结构 + audit_logs 索引优化

Revision ID: 0012
Revises: 0011
Create Date: 2026-07-19 23:30:00

运维管控平台（Ops Console）新增 3 张表：
- ops_deploy_history: 部署历史
- ops_test_runs: 测试运行记录
- ops_config: 运维配置（key-value JSON）

并追加 audit_logs 索引以支持多维度查询：
- ix_audit_logs_user_id
- ix_audit_logs_action
- ix_audit_logs_resource_type
- ix_audit_logs_tenant_created（复合索引）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0012"
down_revision: Union[str, None] = "0011"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. ops_deploy_history
    op.create_table(
        "ops_deploy_history",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("environment", sa.String(20), nullable=False),
        sa.Column("image_tag", sa.String(100), nullable=False),
        sa.Column("triggered_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("log", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_ops_deploy_history_status", "ops_deploy_history", ["status"])
    op.create_index("ix_ops_deploy_history_env_started", "ops_deploy_history", ["environment", "started_at"])

    # 2. ops_test_runs
    op.create_table(
        "ops_test_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("scope", sa.String(20), nullable=False),
        sa.Column("triggered_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("total", sa.Integer(), server_default="0"),
        sa.Column("passed", sa.Integer(), server_default="0"),
        sa.Column("failed", sa.Integer(), server_default="0"),
        sa.Column("skipped", sa.Integer(), server_default="0"),
        sa.Column("duration_ms", sa.Integer(), server_default="0"),
        sa.Column("report_json", sa.JSON(), server_default="{}"),
        sa.Column("started_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_ops_test_runs_status", "ops_test_runs", ["status"])
    op.create_index("ix_ops_test_runs_scope_started", "ops_test_runs", ["scope", "started_at"])

    # 3. ops_config
    op.create_table(
        "ops_config",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("key", sa.String(100), nullable=False),
        sa.Column("value", sa.JSON(), server_default="{}"),
        sa.Column("updated_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("category", "key", name="uq_ops_config_category_key"),
    )

    # 4. audit_logs 追加索引（支持多维度查询）
    op.create_index("ix_audit_logs_user_id", "audit_logs", ["user_id"])
    op.create_index("ix_audit_logs_action", "audit_logs", ["action"])
    op.create_index("ix_audit_logs_resource_type", "audit_logs", ["resource_type"])
    op.create_index(
        "ix_audit_logs_tenant_created",
        "audit_logs",
        ["tenant_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_logs_tenant_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_resource_type", table_name="audit_logs")
    op.drop_index("ix_audit_logs_action", table_name="audit_logs")
    op.drop_index("ix_audit_logs_user_id", table_name="audit_logs")

    op.drop_table("ops_config")
    op.drop_index("ix_ops_test_runs_scope_started", table_name="ops_test_runs")
    op.drop_index("ix_ops_test_runs_status", table_name="ops_test_runs")
    op.drop_table("ops_test_runs")

    op.drop_index("ix_ops_deploy_history_env_started", table_name="ops_deploy_history")
    op.drop_index("ix_ops_deploy_history_status", table_name="ops_deploy_history")
    op.drop_table("ops_deploy_history")
