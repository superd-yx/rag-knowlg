"""kb_department: 知识库增加所属部门

改动：
- knowledge_bases 新增 department_id（可空，外键 departments.id）：
  - 历史数据无部门，保持为 NULL
  - 删除部门时置空（ondelete=SET NULL），避免误删知识库
- SQLite 不支持 ALTER TABLE ADD CONSTRAINT，故仅在支持外键的库上创建约束。

Revision ID: 0070
Revises: 0069
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0070"
down_revision: Union[str, None] = "0069"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_FK_NAME = "fk_knowledge_bases_department_id"


def upgrade() -> None:
    op.add_column("knowledge_bases", sa.Column("department_id", sa.Uuid(), nullable=True))
    # SQLite 无法在已有表上追加外键约束，仅在支持 ALTER TABLE 加约束的库上创建
    if op.get_bind().dialect.name != "sqlite":
        op.create_foreign_key(
            _FK_NAME, "knowledge_bases", "departments",
            ["department_id"], ["id"], ondelete="SET NULL",
        )


def downgrade() -> None:
    if op.get_bind().dialect.name != "sqlite":
        op.drop_constraint(_FK_NAME, "knowledge_bases", type_="foreignkey")
    op.drop_column("knowledge_bases", "department_id")
