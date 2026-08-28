"""test_baselines: 测试套件 + 版本基线（多基线并存，互不继承执行历史）

改动：
- 新增 ops_test_suites 表：name/module/case_ids/status
- 新增 ops_test_baselines 表：name/description/suite_id/case_ids/status
- ops_test_runs 新增 baseline_id 列（可空，按基线隔离执行历史）

设计要点：新建基线默认无任何执行记录（空基线）；执行历史通过 TestRun.baseline_id
关联，按基线查询，互不继承。

Revision ID: 0050
Revises: 0049
Create Date: 2026-08-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0050"
down_revision: Union[str, None] = "0049"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ops_test_suites",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("module", sa.String(50), nullable=True),
        sa.Column("case_ids", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "ops_test_baselines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("suite_id", sa.Uuid(), nullable=True),
        sa.Column("case_ids", sa.JSON(), nullable=True),
        sa.Column("status", sa.String(10), nullable=False, server_default="active"),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.ForeignKeyConstraint(["suite_id"], ["ops_test_suites.id"], name="fk_test_baselines_suite"),
    )
    op.add_column(
        "ops_test_runs",
        sa.Column("baseline_id", sa.Uuid(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("ops_test_runs", "baseline_id")
    op.drop_table("ops_test_baselines")
    op.drop_table("ops_test_suites")