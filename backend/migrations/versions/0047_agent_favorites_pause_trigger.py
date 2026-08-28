"""agent_favorites_pause_trigger: Agent 收藏表 + 暂停开关 + 会话触发方式

改动：
- 新增 agent_favorites 表（用户收藏 Agent 模板）
- agent_templates 增加 is_paused 列（运行暂停开关）
- agent_sessions 增加 trigger 列（定时/API/手动）

Revision ID: 0047
Revises: 0046
Create Date: 2026-08-25
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0047"
down_revision: Union[str, None] = "0046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_templates", sa.Column("is_paused", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("agent_sessions", sa.Column("trigger", sa.String(20), nullable=True))

    op.create_table(
        "agent_favorites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("agent_template_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["agent_template_id"], ["agent_templates.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_template_id", "user_id", name="uq_agent_favorite"),
    )
    op.create_index("ix_agent_favorites_agent_template_id", "agent_favorites", ["agent_template_id"])
    op.create_index("ix_agent_favorites_user_id", "agent_favorites", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_favorites_user_id", table_name="agent_favorites")
    op.drop_index("ix_agent_favorites_agent_template_id", table_name="agent_favorites")
    op.drop_table("agent_favorites")
    op.drop_column("agent_sessions", "trigger")
    op.drop_column("agent_templates", "is_paused")