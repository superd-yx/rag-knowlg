"""chat_messages 新增 rag_ms（RAG 检索阶段耗时，毫秒）

Revision ID: 0007
Revises: 0006
Create Date: 2026-07-19 00:00:00

数据看板质量分析需拆分 TTFT 为检索耗时 + LLM 首 token 耗时，便于定位瓶颈。
- 仅 assistant 消息记录 rag_ms，由 send_message 检索前后测量
- 历史数据保留 NULL
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("rag_ms", sa.Integer(), nullable=True),
    )
    op.create_index(
        "ix_chat_messages_rag_ms",
        "chat_messages",
        ["rag_ms"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_rag_ms", table_name="chat_messages")
    op.drop_column("chat_messages", "rag_ms")
