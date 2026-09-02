"""agent_data_source_members: 数据源成员权限白名单

改动：
- 新增 agent_data_sources_members 表：数据源可执行访问的成员白名单
- 字段：id/data_source_id(外键 cascade)/user_id(外键 cascade)/role(read|execute)/created_at
- 唯一约束 (data_source_id, user_id)

用途：Agent 执行前校验数据源成员访问权限（未配置成员时回退租户内开放）。

Revision ID: 0051
Revises: 0050
Create Date: 2026-09-01
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0051"
down_revision: Union[str, None] = "0050"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "agent_data_sources_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("data_source_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="execute"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["data_source_id"], ["agent_data_sources.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("data_source_id", "user_id", name="uq_data_source_member"),
    )
    op.create_index("ix_agent_ds_members_ds", "agent_data_sources_members", ["data_source_id"])
    op.create_index("ix_agent_ds_members_user", "agent_data_sources_members", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_ds_members_user", table_name="agent_data_sources_members")
    op.drop_index("ix_agent_ds_members_ds", table_name="agent_data_sources_members")
    op.drop_table("agent_data_sources_members")