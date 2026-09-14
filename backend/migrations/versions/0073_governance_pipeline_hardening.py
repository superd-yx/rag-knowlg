"""governance_pipeline_hardening: 冲突记录 / 处置留痕 / 流水线结果摘要

改动：
- 新增 conflict_records 表（跨文档冲突落库，替代批次内存计数）
- 新增 review_action_records 表（统一处置留痕）
- pipeline_runs 新增 result_summary JSON 列（QA 数/待确认数/质量分/实体数/关系数/冲突数/步骤耗时）

Revision ID: 0073
Revises: 0072
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0073"
down_revision: Union[str, None] = "0072"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONFLICTS = "conflict_records"
_ACTIONS = "review_action_records"


def upgrade() -> None:
    bind = op.get_bind()
    is_sqlite = bind.dialect.name == "sqlite"

    op.create_table(
        _CONFLICTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.String(64), nullable=True, index=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("doc_a_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("doc_b_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("topic", sa.String(500), nullable=False),
        sa.Column("detail", sa.JSON(), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("severity", sa.String(20), nullable=False, server_default="medium"),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
        sa.Column("resolved_by", sa.Uuid(), nullable=True),
        sa.Column("resolved_at", sa.DateTime(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False, index=True),
    )
    if not is_sqlite:
        op.create_foreign_key(
            "fk_conflict_records_doc_a", _CONFLICTS, "knowledge_items",
            ["doc_a_id"], ["id"], ondelete="SET NULL")
        op.create_foreign_key(
            "fk_conflict_records_doc_b", _CONFLICTS, "knowledge_items",
            ["doc_b_id"], ["id"], ondelete="SET NULL")

    op.create_table(
        _ACTIONS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("tenant_id", sa.Uuid(), nullable=True, index=True),
        sa.Column("item_type", sa.String(20), nullable=False, index=True),
        sa.Column("item_id", sa.Uuid(), nullable=False, index=True),
        sa.Column("run_id", sa.String(64), nullable=True, index=True),
        sa.Column("action", sa.String(20), nullable=False, index=True),
        sa.Column("actor_id", sa.Uuid(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("edit_diff", sa.JSON(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False, index=True),
    )

    op.add_column("pipeline_runs", sa.Column("result_summary", sa.JSON(), nullable=True))
    # QA 来源加工批次（治理确认队列回溯）
    op.add_column("qa_pairs", sa.Column("source_run_id", sa.String(64), nullable=True))
    op.create_index("ix_qa_pairs_source_run_id", "qa_pairs", ["source_run_id"])


def downgrade() -> None:
    op.drop_index("ix_qa_pairs_source_run_id", table_name="qa_pairs")
    op.drop_column("qa_pairs", "source_run_id")
    op.drop_column("pipeline_runs", "result_summary")
    op.drop_table(_ACTIONS)
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint("fk_conflict_records_doc_b", _CONFLICTS, type_="foreignkey")
        op.drop_constraint("fk_conflict_records_doc_a", _CONFLICTS, type_="foreignkey")
    op.drop_table(_CONFLICTS)
