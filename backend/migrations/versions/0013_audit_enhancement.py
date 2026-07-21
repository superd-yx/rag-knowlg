"""审计日志增强：规则 / 告警 / 报表 三张表 + ops_config.audit 默认配置

Revision ID: 0013
Revises: 0012
Create Date: 2026-07-19

新增 3 张表：
- audit_rules: 异常检测规则
- audit_alerts: 异常告警事件
- audit_reports: 合规报表 + 归档记录

并在 ops_config 表中插入 audit 类默认配置：
- retention_days: 90
- realtime_push_enabled: True
- report_email_recipients: []
- off_hours_start: "22:00"
- off_hours_end: "06:00"
- anomaly_check_enabled: True
- risk_score_weights: {"failed": 2.0, "off_hours": 1.5, "delete": 1.0}
"""
import uuid
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. audit_rules
    op.create_table(
        "audit_rules",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("rule_type", sa.String(50), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("config", sa.JSON(), server_default="{}"),
        sa.Column("last_triggered_at", sa.DateTime(), nullable=True),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_audit_rules_enabled", "audit_rules", ["enabled"])
    op.create_index("ix_audit_rules_rule_type", "audit_rules", ["rule_type"])

    # 2. audit_alerts
    op.create_table(
        "audit_alerts",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "rule_id",
            sa.Uuid(),
            sa.ForeignKey("audit_rules.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("rule_name", sa.String(100), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("title", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("context", sa.JSON(), server_default="{}"),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("acknowledged_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("acknowledged_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_audit_alerts_status_created", "audit_alerts", ["status", "created_at"]
    )
    op.create_index("ix_audit_alerts_severity_created", "audit_alerts", ["severity", "created_at"])

    # 3. audit_reports
    op.create_table(
        "audit_reports",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("period_type", sa.String(20), nullable=False),
        sa.Column("period_start", sa.DateTime(), nullable=False),
        sa.Column("period_end", sa.DateTime(), nullable=False),
        sa.Column("summary", sa.JSON(), server_default="{}"),
        sa.Column("generated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("generated_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("file_path", sa.String(500), nullable=True),
    )
    op.create_index(
        "ix_audit_reports_period_type_start",
        "audit_reports",
        ["period_type", "period_start"],
    )

    # 4. 在 ops_config 表插入 audit 类默认配置
    # 使用 op.bulk_insert + Python uuid，避免依赖 pgcrypto 扩展
    ops_config_table = sa.table(
        "ops_config",
        sa.column("id", sa.Uuid()),
        sa.column("category", sa.String),
        sa.column("key", sa.String),
        sa.column("value", sa.JSON),
        sa.column("updated_at", sa.DateTime),
    )
    now = sa.func.now()
    op.bulk_insert(
        ops_config_table,
        [
            {"id": uuid.uuid4(), "category": "audit", "key": "retention_days", "value": 90},
            {"id": uuid.uuid4(), "category": "audit", "key": "realtime_push_enabled", "value": True},
            {"id": uuid.uuid4(), "category": "audit", "key": "report_email_recipients", "value": []},
            {"id": uuid.uuid4(), "category": "audit", "key": "off_hours_start", "value": "22:00"},
            {"id": uuid.uuid4(), "category": "audit", "key": "off_hours_end", "value": "06:00"},
            {"id": uuid.uuid4(), "category": "audit", "key": "anomaly_check_enabled", "value": True},
            {"id": uuid.uuid4(), "category": "audit", "key": "risk_score_weights",
             "value": {"failed": 2.0, "off_hours": 1.5, "delete": 1.0}},
        ],
    )


def downgrade() -> None:
    # 删除 audit 类配置
    op.execute("DELETE FROM ops_config WHERE category = 'audit'")

    op.drop_index("ix_audit_reports_period_type_start", table_name="audit_reports")
    op.drop_table("audit_reports")

    op.drop_index("ix_audit_alerts_severity_created", table_name="audit_alerts")
    op.drop_index("ix_audit_alerts_status_created", table_name="audit_alerts")
    op.drop_table("audit_alerts")

    op.drop_index("ix_audit_rules_rule_type", table_name="audit_rules")
    op.drop_index("ix_audit_rules_enabled", table_name="audit_rules")
    op.drop_table("audit_rules")
