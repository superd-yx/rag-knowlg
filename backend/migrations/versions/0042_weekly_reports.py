"""运营周报（weekly_reports）表

v2 新增：Analytics 运营周报导出（docx/pptx/pdf/png 四格式 + 模板 + 历史记录）。
- 与 audit_reports（审计合规报表）隔离，避免污染审计保留策略清理逻辑
- 纯新增表，downgrade 可安全回滚（只删新表，不影响既有 41 个迁移）

Revision ID: 0042
Revises: 0041
Create Date: 2026-08-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID, JSONB


revision: str = "0042"
down_revision: Union[str, None] = "0041"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "weekly_reports",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "report_type",
            sa.String(20),
            nullable=False,
            server_default="weekly",
        ),  # daily|weekly|monthly
        sa.Column("period_start", sa.DateTime(), nullable=False),
        sa.Column("period_end", sa.DateTime(), nullable=False),
        sa.Column("summary", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
        sa.Column("template_name", sa.String(100), nullable=True),
        sa.Column("format", sa.String(10), nullable=True),  # docx|pptx|pdf|png
        sa.Column("file_path", sa.String(500), nullable=True),
        sa.Column(
            "status",
            sa.String(20),
            nullable=False,
            server_default="pending",
        ),  # pending|generating|success|failed
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column(
            "generated_by",
            sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
    )
    op.create_index("ix_weekly_reports_created_at", "weekly_reports", ["created_at"])
    op.create_index("ix_weekly_reports_period", "weekly_reports", ["period_start", "period_end"])


def downgrade() -> None:
    op.drop_index("ix_weekly_reports_period", table_name="weekly_reports")
    op.drop_index("ix_weekly_reports_created_at", table_name="weekly_reports")
    op.drop_table("weekly_reports")
