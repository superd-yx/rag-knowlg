"""pipeline_run_template: 流水线链路模板字段

改动：
- pipeline_runs 新增可空列 pipeline_template（document / qa_generate / qa_import）
  创建批次时按 source_type 回填；旧数据（NULL）在读取侧按 source_type 推导，
  执行侧沿用旧 6 步序列保证续跑行为不回归。

Revision ID: 0074
Revises: 0073
Create Date: 2026-09-15
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0074"
down_revision: Union[str, None] = "0073"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "pipeline_runs",
        sa.Column("pipeline_template", sa.String(50), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_index("ix_pipeline_runs_pipeline_template", table_name="pipeline_runs")
    op.drop_column("pipeline_runs", "pipeline_template")
