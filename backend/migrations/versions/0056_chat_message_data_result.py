"""chat_message_data_result: chat_messages 新增 data_result 列（P1-08 Text-to-SQL 活数据检索）

改动：
- chat_messages 新增 data_result JSON 列（可空）：数据类回答的结构化结果，
  结构 {table:{columns,rows}, chart:{type,x,y}, summary, sql, data_source, ...}，
  供前端表格/图表渲染与历史会话复现。

Revision ID: 0056
Revises: 0055
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0056"
down_revision: Union[str, None] = "0055"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("data_result", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "data_result")
