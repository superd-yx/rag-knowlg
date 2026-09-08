"""ops_tenant_isolation: 运维测试数据租户隔离

改动：
- ops_test_runs / ops_test_suites / ops_test_baselines / ops_test_cases
  新增 tenant_id 列（UUID 可空、带索引），用于按租户隔离测试用例/套件/基线/运行记录。
- 数据回填：已有记录按 creator/triggered_by 所属用户的租户回填；creator 无租户则置为 NULL（视为平台级）。

Revision ID: 0053
Revises: 0052
Create Date: 2026-09-02
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0053"
down_revision: Union[str, None] = "0052"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _add_tenant_column(table: str) -> None:
    op.add_column(table, sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.create_index(f"ix_{table}_tenant_id", table, ["tenant_id"])


def _backfill(table: str, owner_col: str) -> None:
    """按记录 creator/triggered_by 关联 users.tenant_id 回填"""
    op.execute(
        f"""
        UPDATE {table} AS t
        SET tenant_id = u.tenant_id
        FROM users AS u
        WHERE u.id = t.{owner_col} AND t.tenant_id IS NULL
        """
    )


def upgrade() -> None:
    for table in ("ops_test_runs", "ops_test_suites", "ops_test_baselines", "ops_test_cases"):
        _add_tenant_column(table)

    _backfill("ops_test_runs", "triggered_by")
    _backfill("ops_test_suites", "created_by")
    _backfill("ops_test_baselines", "created_by")
    _backfill("ops_test_cases", "created_by")


def downgrade() -> None:
    for table in ("ops_test_cases", "ops_test_baselines", "ops_test_suites", "ops_test_runs"):
        op.drop_index(f"ix_{table}_tenant_id", table_name=table)
        op.drop_column(table, "tenant_id")