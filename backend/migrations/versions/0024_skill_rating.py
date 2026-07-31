"""skill_rating: 技能评分表（用户对技能的 1-5 星评分 + 评论）

新增 skill_ratings 表：
- 同一用户对同一技能仅一条评分记录（uq_skill_user_rating 唯一约束）
- skill_id 外键 CASCADE 删除（技能删除时评分一并删除）
- skill_id / user_id 索引便于按技能或用户查询

Revision ID: 0024
Revises: 0023
Create Date: 2026-07-31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "skill_ratings",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("skill_id", sa.Uuid(), sa.ForeignKey("skills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("score", sa.Integer(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("skill_id", "user_id", name="uq_skill_user_rating"),
    )
    op.create_index("ix_skill_ratings_skill_id", "skill_ratings", ["skill_id"])
    op.create_index("ix_skill_ratings_user_id", "skill_ratings", ["user_id"])


def downgrade() -> None:
    op.drop_table("skill_ratings")
