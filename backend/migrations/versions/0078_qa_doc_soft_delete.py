"""qa_doc_soft_delete: 知识条目与 QA 对支持软删除

改动：
- knowledge_items 新增 deleted_at（DateTime，可空）：软删除标记，非空表示该条目已删除
- qa_pairs 新增 deleted_at（DateTime，可空）：软删除标记，非空表示该 QA 对已删除
- 存量数据不回填（均为 NULL，即未删除）；查询层需主动过滤 deleted_at IS NULL。

Revision ID: 0078
Revises: 0077
Create Date: 2026-09-17
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0078"
down_revision: Union[str, None] = "0077"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("knowledge_items", sa.Column("deleted_at", sa.DateTime(), nullable=True))
    op.add_column("qa_pairs", sa.Column("deleted_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    op.drop_column("qa_pairs", "deleted_at")
    op.drop_column("knowledge_items", "deleted_at")