"""content_vector_hash: KnowledgeItem 新增内容哈希字段（三写一致性）

背景：
- Milvus/ES/DB 三写一致性：审批通过后会重复触发 embed_chunks_task 产生重复向量化
- 增加 content_hash（内容哈希，解析/编辑后写入）与 vector_hash（最近一次成功向量化
  的内容哈希），embed 前比对两者相等且状态已索引/审批则跳过，消除重复向量化

Revision ID: 0026
Revises: 0025
Create Date: 2026-07-31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0026"
down_revision: Union[str, None] = "0025"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("knowledge_items", sa.Column("content_hash", sa.String(64), nullable=True))
    op.add_column("knowledge_items", sa.Column("vector_hash", sa.String(64), nullable=True))


def downgrade() -> None:
    op.drop_column("knowledge_items", "vector_hash")
    op.drop_column("knowledge_items", "content_hash")
