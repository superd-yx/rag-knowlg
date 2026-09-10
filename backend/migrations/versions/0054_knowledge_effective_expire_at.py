"""knowledge_effective_expire_at: 知识条目增加生效/失效时间

改动：
- knowledge_items 新增 effective_at / expire_at 列（DateTime 可空，UTC），
  用于 P0-02 知识生命周期：生效前不向量化不召回，失效后立即不再召回。

Revision ID: 0054
Revises: 0053
Create Date: 2026-09-08
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0054"
down_revision: Union[str, None] = "0053"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("knowledge_items", sa.Column("effective_at", sa.DateTime(), nullable=True))
    op.add_column("knowledge_items", sa.Column("expire_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("knowledge_items", "expire_at")
    op.drop_column("knowledge_items", "effective_at")
