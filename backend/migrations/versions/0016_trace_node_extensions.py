"""chat_traces 表扩展：新增 user_query + intent 列

支持 Trace 列表页"对话问题"列展示与按意图筛选。
- user_query: 触发本次对话的用户原始问题（便于列表页直接展示，无需 JOIN chat_messages）
- intent: 意图识别结果标签（knowledge_qa/chitchat/data_query/calculation/other）

Revision ID: 0016
Revises: 0015
Create Date: 2026-07-21
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("chat_traces", sa.Column("user_query", sa.Text(), nullable=True))
    op.add_column("chat_traces", sa.Column("intent", sa.String(30), nullable=True))
    op.create_index("ix_chat_traces_intent", "chat_traces", ["intent"])


def downgrade() -> None:
    op.drop_index("ix_chat_traces_intent", table_name="chat_traces")
    op.drop_column("chat_traces", "intent")
    op.drop_column("chat_traces", "user_query")
