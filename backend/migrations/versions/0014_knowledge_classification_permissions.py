"""知识库密级与权限管理：条目密级 + KB 策略开关 + 成员表 + 访问令牌表

Revision ID: 0014
Revises: 0013
Create Date: 2026-07-20

变更内容：
1. knowledge_items 新增 classification 字段（public/internal/confidential/secret，默认 internal）
2. knowledge_bases 新增 default_classification + 4 个密级策略开关字段
3. 新增 knowledge_base_members 表（KB 级成员关系，role=kb_admin/kb_editor/kb_viewer）
4. 新增 document_access_tokens 表（机密/绝密文档临时访问令牌，30 分钟有效）
5. approval_requests.request_type 扩展取值范围说明（数据库不强制约束，仅应用层校验）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. knowledge_items 新增 classification 字段
    op.add_column(
        "knowledge_items",
        sa.Column(
            "classification",
            sa.String(20),
            nullable=False,
            server_default="internal",
        ),
    )
    op.create_index(
        "ix_knowledge_items_classification",
        "knowledge_items",
        ["classification"],
    )

    # 2. knowledge_bases 新增 default_classification + 4 个密级策略开关
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "default_classification",
            sa.String(20),
            nullable=False,
            server_default="internal",
        ),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "allow_confidential_preview",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "allow_confidential_download",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "allow_secret_preview",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "knowledge_bases",
        sa.Column(
            "allow_secret_download",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )

    # 3. knowledge_base_members 表
    op.create_table(
        "knowledge_base_members",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "kb_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_bases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("role", sa.String(20), nullable=False, server_default="kb_viewer"),
        sa.Column("granted_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column(
            "granted_by",
            sa.Uuid(),
            sa.ForeignKey("users.id"),
            nullable=True,
        ),
        sa.UniqueConstraint("kb_id", "user_id", name="uq_kb_member"),
    )
    op.create_index(
        "ix_kb_members_kb_id", "knowledge_base_members", ["kb_id"]
    )
    op.create_index(
        "ix_kb_members_user_id", "knowledge_base_members", ["user_id"]
    )

    # 4. document_access_tokens 表
    op.create_table(
        "document_access_tokens",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "request_id",
            sa.Uuid(),
            sa.ForeignKey("approval_requests.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "knowledge_id",
            sa.Uuid(),
            sa.ForeignKey("knowledge_items.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("access_type", sa.String(20), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("used_at", sa.DateTime(), nullable=True),
        sa.Column(
            "status", sa.String(20), nullable=False, server_default="active"
        ),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index(
        "ix_doc_access_tokens_expires",
        "document_access_tokens",
        ["expires_at"],
    )
    op.create_index(
        "ix_doc_access_tokens_user_knowledge",
        "document_access_tokens",
        ["user_id", "knowledge_id", "access_type"],
    )


def downgrade() -> None:
    # 删除 token 表
    op.drop_index(
        "ix_doc_access_tokens_user_knowledge", table_name="document_access_tokens"
    )
    op.drop_index("ix_doc_access_tokens_expires", table_name="document_access_tokens")
    op.drop_table("document_access_tokens")

    # 删除 members 表
    op.drop_index("ix_kb_members_user_id", table_name="knowledge_base_members")
    op.drop_index("ix_kb_members_kb_id", table_name="knowledge_base_members")
    op.drop_table("knowledge_base_members")

    # 删除 KB 策略字段
    op.drop_column("knowledge_bases", "allow_secret_download")
    op.drop_column("knowledge_bases", "allow_secret_preview")
    op.drop_column("knowledge_bases", "allow_confidential_download")
    op.drop_column("knowledge_bases", "allow_confidential_preview")
    op.drop_column("knowledge_bases", "default_classification")

    # 删除 item classification 字段
    op.drop_index(
        "ix_knowledge_items_classification", table_name="knowledge_items"
    )
    op.drop_column("knowledge_items", "classification")
