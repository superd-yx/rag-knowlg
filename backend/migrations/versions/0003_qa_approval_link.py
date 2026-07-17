"""QA 对审批关联：approval_requests.request_type + qa_pairs.approval_request_id

Revision ID: 0003
Revises: 0002
Create Date: 2026-07-17 00:00:00

Phase D：QA 对审批工作台修复
- approval_requests 新增 request_type 列（默认 'knowledge_item'，区分 'qa_pairs'）
- qa_pairs 新增 approval_request_id 外键列（nullable，指向 approval_requests.id）
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. approval_requests 新增 request_type 列（默认 'knowledge_item'）
    op.add_column(
        "approval_requests",
        sa.Column(
            "request_type",
            sa.String(length=20),
            nullable=False,
            server_default="knowledge_item",
        ),
    )

    # 2. qa_pairs 新增 approval_request_id 外键列（nullable）
    op.add_column(
        "qa_pairs",
        sa.Column(
            "approval_request_id",
            postgresql.UUID(as_uuid=True),
            nullable=True,
        ),
    )
    op.create_foreign_key(
        "fk_qa_pairs_approval_request_id",
        "qa_pairs",
        "approval_requests",
        ["approval_request_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint("fk_qa_pairs_approval_request_id", "qa_pairs", type_="foreignkey")
    op.drop_column("qa_pairs", "approval_request_id")
    op.drop_column("approval_requests", "request_type")
