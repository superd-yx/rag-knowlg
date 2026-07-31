"""agent_rating: Agent 评分表 + AgentTemplate 评分字段

新增 agent_ratings 表：
- 同一用户对同一 Agent 模板仅一条评分记录（uq_agent_user_rating 唯一约束）
- agent_template_id 外键 CASCADE 删除（Agent 删除时评分一并删除）
- agent_template_id / user_id 索引便于按 Agent 或用户查询

AgentTemplate 新增 rating_avg / rating_count 字段，用于缓存总体评分。

Revision ID: 0025
Revises: 0024
Create Date: 2026-07-31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0025"
down_revision: Union[str, None] = "0024"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. AgentTemplate 新增评分缓存字段
    op.add_column("agent_templates", sa.Column("rating_avg", sa.Float(), nullable=False, server_default="0.0"))
    op.add_column("agent_templates", sa.Column("rating_count", sa.Integer(), nullable=False, server_default="0"))

    # 2. 创建 agent_ratings 表
    op.create_table(
        "agent_ratings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("agent_template_id", sa.Uuid(), sa.ForeignKey("agent_templates.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("agent_template_id", "user_id", name="uq_agent_user_rating"),
    )
    op.create_index("ix_agent_ratings_agent_template_id", "agent_ratings", ["agent_template_id"])
    op.create_index("ix_agent_ratings_user_id", "agent_ratings", ["user_id"])


def downgrade() -> None:
    op.drop_table("agent_ratings")
    op.drop_column("agent_templates", "rating_count")
    op.drop_column("agent_templates", "rating_avg")
