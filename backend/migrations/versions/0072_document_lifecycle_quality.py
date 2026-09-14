"""document_lifecycle_quality: 文档级质量评估表 + 知识条目生命周期字段

改动：
- 新增 document_quality 表（knowledge_id 唯一）：总分/五维度/分档/问题项
- knowledge_items 新增 lifecycle_stage（默认按既有 status 回填）与
  review_status（默认 none；已有 next_review_at 的回填 pending）

Revision ID: 0072
Revises: 0071
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0072"
down_revision: Union[str, None] = "0071"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "document_quality"


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    op.create_table(
        _TABLE,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("knowledge_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("total_score", sa.Float(), nullable=True),
        sa.Column("dimensions", sa.JSON(), nullable=True),
        sa.Column("grade", sa.String(10), nullable=False, server_default="pending", index=True),
        sa.Column("issue_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("run_id", sa.String(64), nullable=True, index=True),
        sa.Column("evaluated_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("knowledge_id", name="uq_document_quality_knowledge"),
    )
    if not is_sqlite:
        op.create_foreign_key(
            "fk_document_quality_knowledge_id", _TABLE, "knowledge_items",
            ["knowledge_id"], ["id"], ondelete="CASCADE",
        )

    # 生命周期阶段：按既有 status 回填（approved/indexed → published；parsed → processing；其余 → admission）
    op.add_column("knowledge_items", sa.Column(
        "lifecycle_stage", sa.String(20), nullable=False, server_default="admission"))
    op.add_column("knowledge_items", sa.Column(
        "review_status", sa.String(20), nullable=False, server_default="none"))
    op.create_index("ix_knowledge_items_lifecycle_stage", "knowledge_items", ["lifecycle_stage"])
    op.create_index("ix_knowledge_items_review_status", "knowledge_items", ["review_status"])
    op.execute("""
        UPDATE knowledge_items SET lifecycle_stage = 'published'
        WHERE status IN ('approved', 'indexed')
    """)
    op.execute("""
        UPDATE knowledge_items SET lifecycle_stage = 'processing'
        WHERE status = 'parsed'
    """)
    op.execute("""
        UPDATE knowledge_items SET review_status = 'pending'
        WHERE next_review_at IS NOT NULL
    """)


def downgrade() -> None:
    op.drop_index("ix_knowledge_items_review_status", table_name="knowledge_items")
    op.drop_index("ix_knowledge_items_lifecycle_stage", table_name="knowledge_items")
    op.drop_column("knowledge_items", "review_status")
    op.drop_column("knowledge_items", "lifecycle_stage")
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint("fk_document_quality_knowledge_id", _TABLE, type_="foreignkey")
    op.drop_table(_TABLE)
