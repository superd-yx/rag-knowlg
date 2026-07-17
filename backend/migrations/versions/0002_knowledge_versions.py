"""知识版本表 knowledge_versions

Revision ID: 0002
Revises: 0001
Create Date: 2026-07-17 00:00:00

新增 knowledge_versions 表，用于保存知识条目的历史版本快照，
支持版本回滚与差异对比（Task 13 / Task 14）。
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_versions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("item_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("knowledge_items.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=500), nullable=True),
        sa.Column("content", sa.Text(), nullable=True),
        sa.Column("tags", sa.JSON(), nullable=True),
        sa.Column("changed_by", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("change_reason", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("now()"), nullable=False),
    )
    # 按条目 + 版本号查询/排序的常用索引
    op.create_index("ix_knowledge_versions_item_id", "knowledge_versions", ["item_id"])
    op.create_index("ix_knowledge_versions_item_version", "knowledge_versions", ["item_id", "version"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_versions_item_version", table_name="knowledge_versions")
    op.drop_index("ix_knowledge_versions_item_id", table_name="knowledge_versions")
    op.drop_table("knowledge_versions")
