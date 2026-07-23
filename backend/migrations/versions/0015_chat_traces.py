"""对话链路追踪表 chat_traces

记录一次对话请求从 session_check 到 persist 的 10 个必经数据节点的
耗时、状态（success/failed/skipped）、错误信息与节点元数据，供运维
管控平台可视化展示动态节点图与失败节点 AI 诊断。

Revision ID: 0015
Revises: 0014
Create Date: 2026-07-20

变更内容：
1. 新建 chat_traces 表（trace_id 串联一次请求的所有节点）
2. 5 个索引：trace_id / session_id / message_id / status / created_at
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "chat_traces",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("trace_id", sa.Uuid(), nullable=False),
        sa.Column(
            "session_id",
            sa.Uuid(),
            sa.ForeignKey("chat_sessions.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("message_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("node_name", sa.String(50), nullable=False),
        sa.Column("node_label", sa.String(100), nullable=False),
        sa.Column("node_order", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("node_metadata", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_chat_traces_trace_id", "chat_traces", ["trace_id"])
    op.create_index("ix_chat_traces_session_id", "chat_traces", ["session_id"])
    op.create_index("ix_chat_traces_message_id", "chat_traces", ["message_id"])
    op.create_index("ix_chat_traces_status", "chat_traces", ["status"])
    op.create_index("ix_chat_traces_created_at", "chat_traces", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_chat_traces_created_at", table_name="chat_traces")
    op.drop_index("ix_chat_traces_status", table_name="chat_traces")
    op.drop_index("ix_chat_traces_message_id", table_name="chat_traces")
    op.drop_index("ix_chat_traces_session_id", table_name="chat_traces")
    op.drop_index("ix_chat_traces_trace_id", table_name="chat_traces")
    op.drop_table("chat_traces")
