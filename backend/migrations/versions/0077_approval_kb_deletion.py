"""approval_requests 支持知识库级删除审批（kb_deletion）

改动：
- approval_requests.knowledge_id 改为可空（kb_deletion 类型请求不关联具体知识条目）
- approval_requests 新增 kb_id（UUID，可空，FK knowledge_bases.id），
  用于 kb_deletion 审批请求定位待删除的知识库；审批通过后置空保留审批历史。

背景：高密级知识库（max_classification=confidential/secret 或开启绝密直访策略）删除
须走审批流，审批对象是知识库本身而非条目，因此引入 kb_id 引用。

Revision ID: 0077
Revises: 0076
Create Date: 2026-09-16
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0077"
down_revision: Union[str, None] = "0076"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("approval_requests", "knowledge_id", existing_type=sa.Uuid(), nullable=True)
    op.add_column(
        "approval_requests",
        sa.Column("kb_id", sa.Uuid(), sa.ForeignKey("knowledge_bases.id"), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("approval_requests", "kb_id")
    op.alter_column("approval_requests", "knowledge_id", existing_type=sa.Uuid(), nullable=False)
