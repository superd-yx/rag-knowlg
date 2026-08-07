"""skill_favorites: 技能收藏表

改动：
- 新增 skill_favorites 表（用户收藏技能，同一用户对同一技能仅一条记录）

Revision ID: 0029
Revises: 0028
Create Date: 2026-08-05
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0029"
down_revision: Union[str, None] = "0028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "skill_favorites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["skill_id"], ["skills.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("skill_id", "user_id", name="uq_skill_user_favorite"),
    )
    op.create_index("ix_skill_favorites_skill_id", "skill_favorites", ["skill_id"])
    op.create_index("ix_skill_favorites_user_id", "skill_favorites", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_skill_favorites_user_id", table_name="skill_favorites")
    op.drop_index("ix_skill_favorites_skill_id", table_name="skill_favorites")
    op.drop_table("skill_favorites")