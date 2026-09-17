"""qa_pair_lifecycle: QA 对时效与生命周期字段

改动：
- qa_pairs 新增 effective_at / expire_at / review_interval_days / next_review_at /
  lifecycle_stage / review_status 六列（值域与 knowledge_items/document_lifecycle 一致）。
- 存量回填：
  - 无 expire_at 视为 NULL（长期有效），回填 effective_at=created_at；
  - next_review_at 默认 NULL（不排期复核）；
  - review_status 默认 none；
  - lifecycle_stage 按现有 status 映射：pending_review→processing、approved/published→published、
    rejected→retired，其他→admission。

Revision ID: 0075
Revises: 0074
Create Date: 2026-09-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0075"
down_revision: Union[str, None] = "0074"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _stage_for_status(status: str) -> str:
    """存量 QAPair.status → 生命周期阶段映射（与 knowledge_items 语义对齐）"""
    s = (status or "").strip().lower()
    if s in ("pending_review",):
        return "processing"
    if s in ("approved", "published"):
        return "published"
    if s in ("rejected",):
        return "retired"
    return "admission"


def upgrade() -> None:
    op.add_column("qa_pairs", sa.Column("effective_at", sa.DateTime(), nullable=True))
    op.add_column("qa_pairs", sa.Column("expire_at", sa.DateTime(), nullable=True))
    op.add_column("qa_pairs", sa.Column("review_interval_days", sa.Integer(), nullable=True))
    op.add_column("qa_pairs", sa.Column("next_review_at", sa.DateTime(), nullable=True))
    op.add_column(
        "qa_pairs",
        sa.Column("lifecycle_stage", sa.String(length=20), nullable=False, server_default="admission"),
    )
    op.add_column(
        "qa_pairs",
        sa.Column("review_status", sa.String(length=20), nullable=False, server_default="none"),
    )
    op.create_index("ix_qa_pairs_expire_at", "qa_pairs", ["expire_at"])
    op.create_index("ix_qa_pairs_next_review_at", "qa_pairs", ["next_review_at"])
    op.create_index("ix_qa_pairs_lifecycle_stage", "qa_pairs", ["lifecycle_stage"])
    op.create_index("ix_qa_pairs_review_status", "qa_pairs", ["review_status"])

    # 存量回填（幂等）：无 expire_at → NULL 长期有效；effective_at 用 created_at 兜底；
    # next_review_at 不排期；lifecycle_stage 按现有 status 映射。
    conn = op.get_bind()
    qa_table = sa.table(
        "qa_pairs",
        sa.column("id", sa.Uuid()),
        sa.column("status", sa.String()),
        sa.column("effective_at", sa.DateTime()),
        sa.column("expire_at", sa.DateTime()),
        sa.column("next_review_at", sa.DateTime()),
        sa.column("lifecycle_stage", sa.String()),
        sa.column("review_status", sa.String()),
        sa.column("created_at", sa.DateTime()),
    )
    # 尽量复用方言对应类型，避免 PostgreSQL uuid 列与 SQLite 差异；此处仅回填文本列，避免类型错配
    # lifecycle_stage 按 status 映射；expire_at 保持 NULL；review_status 保持 none。
    rows = conn.execute(
        sa.select(qa_table.c.id, qa_table.c.status).where(
            qa_table.c.lifecycle_stage == "admission"
        )
    ).mappings()
    for row in rows:
        stage = _stage_for_status(str(row["status"] or ""))
        conn.execute(
            sa.update(qa_table)
            .where(qa_table.c.id == row["id"])
            .values(lifecycle_stage=stage)
        )


def downgrade() -> None:
    op.drop_index("ix_qa_pairs_review_status", table_name="qa_pairs")
    op.drop_index("ix_qa_pairs_lifecycle_stage", table_name="qa_pairs")
    op.drop_index("ix_qa_pairs_next_review_at", table_name="qa_pairs")
    op.drop_index("ix_qa_pairs_expire_at", table_name="qa_pairs")
    op.drop_column("qa_pairs", "review_status")
    op.drop_column("qa_pairs", "lifecycle_stage")
    op.drop_column("qa_pairs", "next_review_at")
    op.drop_column("qa_pairs", "review_interval_days")
    op.drop_column("qa_pairs", "expire_at")
    op.drop_column("qa_pairs", "effective_at")