"""qa_record: 问答级推理链审计表 + chat_traces 检索链字段

改动：
- 新建 qa_records 表（P0-04 问答级审计）：一次对话回答一条记录，
  完整链路 = 提问人 → 问题 → 意图路由 → 命中文档(版本) → 命中段落 → 答案 → 证据链引用 → chain_trace。
  JSON 字段（hit_documents / hit_chunks / citations / chain_trace / feedback）用 sa.JSON，
  PostgreSQL 存 jsonb、SQLite 自动落 TEXT，两种后端兼容。
  retention_hold / retention_until 为保留策略标记（对接现有 Legal Hold 语义）。
- chat_traces 新增 chain_trace 列（P0-03 检索/推理链 JSON，仅 rag_retrieval 节点携带）。

Revision ID: 0055
Revises: 0054
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0055"
down_revision: Union[str, None] = "0054"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "qa_records",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("user_name", sa.String(200), nullable=True),
        sa.Column("session_id", sa.Uuid(), nullable=True),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("intent_route", sa.String(30), nullable=True),
        sa.Column("hit_documents", sa.JSON(), nullable=True),
        sa.Column("hit_chunks", sa.JSON(), nullable=True),
        sa.Column("answer", sa.Text(), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=True),
        sa.Column("chain_trace", sa.JSON(), nullable=True),
        sa.Column("feedback", sa.JSON(), nullable=True),
        sa.Column("retention_hold", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("retention_until", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_qa_records_tenant_id", "qa_records", ["tenant_id"])
    op.create_index("ix_qa_records_user_id", "qa_records", ["user_id"])
    op.create_index("ix_qa_records_session_id", "qa_records", ["session_id"])
    op.create_index("ix_qa_records_message_id", "qa_records", ["message_id"])
    op.create_index("ix_qa_records_intent_route", "qa_records", ["intent_route"])
    op.create_index("ix_qa_records_created_at", "qa_records", ["created_at"])

    op.add_column("chat_traces", sa.Column("chain_trace", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_traces", "chain_trace")

    op.drop_index("ix_qa_records_created_at", table_name="qa_records")
    op.drop_index("ix_qa_records_intent_route", table_name="qa_records")
    op.drop_index("ix_qa_records_message_id", table_name="qa_records")
    op.drop_index("ix_qa_records_session_id", table_name="qa_records")
    op.drop_index("ix_qa_records_user_id", table_name="qa_records")
    op.drop_index("ix_qa_records_tenant_id", table_name="qa_records")
    op.drop_table("qa_records")
