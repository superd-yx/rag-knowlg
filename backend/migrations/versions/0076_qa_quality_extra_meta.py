"""qa_quality_extra_meta: QAPair 增加 QA 质量评估元数据列

改动：
- qa_pairs 新增 extra_meta（JSON，默认 {}）列，用于承载 qa_quality 规则
  产出的质量评估元数据（分档 grade / 问题项 issues / 规则 rule）。

Revision ID: 0076
Revises: 0075
Create Date: 2026-09-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0076"
down_revision: Union[str, None] = "0075"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # JSON 列默认 {}；已有行由模型 default 兜底读取为空 dict
    op.add_column("qa_pairs", sa.Column("extra_meta", sa.JSON(), nullable=False, server_default="{}"))


def downgrade() -> None:
    op.drop_column("qa_pairs", "extra_meta")