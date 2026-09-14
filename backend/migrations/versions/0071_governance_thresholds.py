"""governance_thresholds: 租户级治理阈值配置

改动：
- 新增 governance_thresholds 表（tenant_id 唯一，NULL=全局默认行）：
  低置信阈值 / 图谱确认阈值 / 质量分档边界 / 文档质量合格阈值 /
  复核提前提醒天数 / 人工确认节省工时基线
- 未配置行时由代码默认值兜底（services.thresholds.DEFAULT_THRESHOLDS），
  故无需数据回填

Revision ID: 0071
Revises: 0070
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0071"
down_revision: Union[str, None] = "0070"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "governance_thresholds"


def upgrade() -> None:
    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("low_confidence_threshold", sa.Float(), nullable=False, server_default="0.7"),
        sa.Column("graph_confirm_threshold", sa.Float(), nullable=False, server_default="0.8"),
        sa.Column("quality_high_threshold", sa.Float(), nullable=False, server_default="0.9"),
        sa.Column("quality_medium_threshold", sa.Float(), nullable=False, server_default="0.6"),
        sa.Column("doc_quality_pass_threshold", sa.Float(), nullable=False, server_default="0.75"),
        sa.Column("review_remind_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("manual_review_minutes_per_item", sa.Integer(), nullable=False, server_default="15"),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("tenant_id", name="uq_governance_thresholds_tenant"),
    )


def downgrade() -> None:
    op.drop_table(_TABLE)
