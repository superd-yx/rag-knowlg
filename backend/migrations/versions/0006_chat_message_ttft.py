"""chat_messages 新增 ttft_ms（首 token 响应耗时，毫秒）

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-18 00:00:00

数据看板质量分析需要真实的首 token 耗时指标（替代 latency_ms/2 估算）。
- 仅 assistant 消息记录 ttft_ms，由 chat 流式生成阶段测量并写入
- 历史数据保留 NULL，统计时按非 NULL 行计算平均值与 TOP20
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "chat_messages",
        sa.Column("ttft_ms", sa.Integer(), nullable=True),
    )
    # 为 assistant 消息的 ttft_ms 创建索引，加速质量分析聚合查询
    op.create_index(
        "ix_chat_messages_ttft_ms",
        "chat_messages",
        ["ttft_ms"],
    )


def downgrade() -> None:
    op.drop_index("ix_chat_messages_ttft_ms", table_name="chat_messages")
    op.drop_column("chat_messages", "ttft_ms")
