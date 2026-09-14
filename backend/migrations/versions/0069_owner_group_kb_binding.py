"""owner_group_kb_binding: 责任岗（知识库维护责任人组）与知识库绑定关系

改动：
- 新增 knowledge_group_bases 关联表，记录责任岗与知识库的多对多绑定：
  - id / group_id / kb_id / created_at
  - 唯一约束 uq_knowledge_group_base(group_id, kb_id)
  - group_id、kb_id 索引
- 责任岗的配置/管理权限由其绑定知识库的 kb_admin 及以上角色决定，
  租户可见性亦按绑定知识库的 tenant_id 过滤。

Revision ID: 0069
Revises: 0068
Create Date: 2026-09-14
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0069"
down_revision: Union[str, None] = "0068"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "knowledge_group_bases",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "kb_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("group_id", "kb_id", name="uq_knowledge_group_base"),
    )
    op.create_index("ix_knowledge_group_bases_group_id", "knowledge_group_bases", ["group_id"])
    op.create_index("ix_knowledge_group_bases_kb_id", "knowledge_group_bases", ["kb_id"])


def downgrade() -> None:
    op.drop_index("ix_knowledge_group_bases_kb_id", table_name="knowledge_group_bases")
    op.drop_index("ix_knowledge_group_bases_group_id", table_name="knowledge_group_bases")
    op.drop_table("knowledge_group_bases")
