"""M1 密级上限校验：knowledge_bases 新增 max_classification（密级上限）

Revision ID: 0063
Revises: 0062
Create Date: 2026-09-10

变更内容：
1. knowledge_bases 新增 max_classification 字段（public/internal/confidential/secret，默认 internal）
2. 回填：库内条目的密级最大值（密级排序 public=0<internal=1<confidential=2<secret=3），空库取 default_classification
3. downgrade 删除该列
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0063"
down_revision: Union[str, None] = "0062"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 密级排序：public=0 < internal=1 < confidential=2 < secret=3（未知值按 internal=1）
_CLS_ORDER_SQL = (
    "CASE classification "
    "WHEN 'public' THEN 0 "
    "WHEN 'internal' THEN 1 "
    "WHEN 'confidential' THEN 2 "
    "WHEN 'secret' THEN 3 "
    "ELSE 1 END"
)


def upgrade() -> None:
    # 1. 新增 max_classification 列（先加可空列，回填后再收紧 NOT NULL，
    #    避免大表逐行 server_default 常量导致全表重写）
    op.add_column(
        "knowledge_bases",
        sa.Column("max_classification", sa.String(20), nullable=True),
    )

    # 2. 回填：库内条目的密级最大值（无条目时取 default_classification）
    op.execute(
        f"""
        UPDATE knowledge_bases kb
        SET max_classification = COALESCE(
            (
                SELECT ki.classification
                FROM knowledge_items ki
                WHERE ki.kb_id = kb.id
                ORDER BY {_CLS_ORDER_SQL.replace('classification', 'ki.classification')} DESC
                LIMIT 1
            ),
            kb.default_classification
        )
        """
    )

    # 3. 收紧为 NOT NULL + server_default（新增库默认 internal，与模型 default 一致）
    op.alter_column(
        "knowledge_bases",
        "max_classification",
        existing_type=sa.String(20),
        nullable=False,
        server_default="internal",
    )

    # ==================== M2 双人复核（并入本迁移，不新建迁移文件） ====================
    # 4. approval_requests: 所需复核人数 + 已复核人列表
    op.add_column(
        "approval_requests",
        sa.Column("required_approvals", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "approval_requests",
        sa.Column("approved_by_ids", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
    )

    # 5. knowledge_bases: 审批人来源路由 / 审批组 / 绝密复核人数
    op.add_column(
        "knowledge_bases",
        sa.Column("approver_source", sa.String(20), nullable=False, server_default="kb_admins"),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column("approver_group_id", sa.Uuid(), nullable=True),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column("secret_required_approvals", sa.Integer(), nullable=False, server_default="2"),
    )

    # ==================== M8 权限申请扩展 + 维护责任人（并入本迁移，不新建迁移文件） ====================
    # 6. 责任岗表 knowledge_groups（密级条目的维护责任人组；自关联 parent_group_id 层级）
    op.create_table(
        "knowledge_groups",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column(
            "parent_group_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_groups.id", ondelete="RESTRICT"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_knowledge_groups_parent_group_id", "knowledge_groups", ["parent_group_id"])

    # 7. 责任岗成员表 knowledge_group_members（unique(group_id, user_id)）
    op.create_table(
        "knowledge_group_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "group_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_groups.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("group_id", "user_id", name="uq_knowledge_group_member"),
    )
    op.create_index("ix_knowledge_group_members_user_id", "knowledge_group_members", ["user_id"])

    # 8. knowledge_base_members + expires_at（DateTime 可空，NULL=永久）
    op.add_column(
        "knowledge_base_members",
        sa.Column("expires_at", sa.DateTime(), nullable=True),
    )

    # 9. knowledge_items: owner_group_id / review_interval_days / next_review_at
    op.add_column(
        "knowledge_items",
        sa.Column(
            "owner_group_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_groups.id", ondelete="RESTRICT"),
            nullable=True,
        ),
    )
    op.add_column(
        "knowledge_items",
        sa.Column("review_interval_days", sa.Integer(), nullable=True),
    )
    op.add_column(
        "knowledge_items",
        sa.Column("next_review_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_knowledge_items_owner_group_id", "knowledge_items", ["owner_group_id"])
    op.create_index("ix_knowledge_items_next_review_at", "knowledge_items", ["next_review_at"])

    # 10. knowledge_bases + review_interval_days（库级复核周期覆盖默认）
    op.add_column(
        "knowledge_bases",
        sa.Column("review_interval_days", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("knowledge_bases", "max_classification")
    # M2 字段
    op.drop_column("knowledge_bases", "secret_required_approvals")
    op.drop_column("knowledge_bases", "approver_group_id")
    op.drop_column("knowledge_bases", "approver_source")
    op.drop_column("approval_requests", "approved_by_ids")
    op.drop_column("approval_requests", "required_approvals")
    # M8 字段
    op.drop_column("knowledge_bases", "review_interval_days")
    op.drop_index("ix_knowledge_items_next_review_at", table_name="knowledge_items")
    op.drop_index("ix_knowledge_items_owner_group_id", table_name="knowledge_items")
    op.drop_column("knowledge_items", "next_review_at")
    op.drop_column("knowledge_items", "review_interval_days")
    op.drop_column("knowledge_items", "owner_group_id")
    op.drop_column("knowledge_base_members", "expires_at")
    op.drop_index("ix_knowledge_group_members_user_id", table_name="knowledge_group_members")
    op.drop_table("knowledge_group_members")
    op.drop_index("ix_knowledge_groups_parent_group_id", table_name="knowledge_groups")
    op.drop_table("knowledge_groups")
