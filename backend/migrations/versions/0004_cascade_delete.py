"""会话删除级联：chat_messages.session_id + chat_feedbacks.message_id FK ON DELETE CASCADE

Revision ID: 0004
Revises: 0003
Create Date: 2026-07-18 00:00:00

Issue 3 修复：会话删除失败根因
- ChatSession.messages / ChatMessage.feedbacks 关系无 cascade
- FK 无 ondelete=CASCADE → 删除会话时 PG 报约束违规
- 本迁移给 FK 加 ON DELETE CASCADE；ORM 关系已同步加 cascade="all, delete-orphan"
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # chat_messages.session_id → chat_sessions.id：加 ON DELETE CASCADE
    op.drop_constraint("chat_messages_session_id_fkey", "chat_messages", type_="foreignkey")
    op.create_foreign_key(
        "chat_messages_session_id_fkey",
        "chat_messages",
        "chat_sessions",
        ["session_id"],
        ["id"],
        ondelete="CASCADE",
    )

    # chat_feedbacks.message_id → chat_messages.id：加 ON DELETE CASCADE
    op.drop_constraint("chat_feedbacks_message_id_fkey", "chat_feedbacks", type_="foreignkey")
    op.create_foreign_key(
        "chat_feedbacks_message_id_fkey",
        "chat_feedbacks",
        "chat_messages",
        ["message_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    # 恢复无 ondelete 的 FK
    op.drop_constraint("chat_feedbacks_message_id_fkey", "chat_feedbacks", type_="foreignkey")
    op.create_foreign_key(
        "chat_feedbacks_message_id_fkey",
        "chat_feedbacks",
        "chat_messages",
        ["message_id"],
        ["id"],
    )

    op.drop_constraint("chat_messages_session_id_fkey", "chat_messages", type_="foreignkey")
    op.create_foreign_key(
        "chat_messages_session_id_fkey",
        "chat_messages",
        "chat_sessions",
        ["session_id"],
        ["id"],
    )
