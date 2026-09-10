"""chat_feedbacks.category: 反馈自动归类（P2-10 Task 16）

改动：
- chat_feedbacks 增加 category 列（missing|retrieval_failed|generation_error|permission），
  由 Celery 定时任务 classify_feedback 自动归类，供效果量化运营闭环使用。

Revision ID: 0060
Revises: 0059
Create Date: 2026-09-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0060"
down_revision: Union[str, None] = "0059"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_feedbacks", sa.Column("category", sa.String(30), nullable=True))
    op.create_index("ix_chat_feedbacks_category", "chat_feedbacks", ["category"])


def downgrade() -> None:
    op.drop_index("ix_chat_feedbacks_category", table_name="chat_feedbacks")
    op.drop_column("chat_feedbacks", "category")
