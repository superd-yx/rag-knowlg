"""M10 端到端血缘：qa_records 新增 source_chain（用户→会话→片段→条目回溯）

Revision ID: 0064
Revises: 0063
Create Date: 2026-09-10

变更内容：
1. qa_records 新增 source_chain（JSON 可空）：
   {question, session_id, hits: [{chunk_id, item_id, kb_id, classification, version,
   source, relevance_score}], generated: {model, duration_ms, status}}
2. downgrade 删除该列
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0064"
down_revision: Union[str, None] = "0063"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 纯 JSON 可空列，无 server_default（历史数据为 NULL 即"未记录血缘"）
    op.add_column(
        "qa_records",
        sa.Column("source_chain", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("qa_records", "source_chain")
