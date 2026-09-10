"""agent_actions.qa_record_id: 串联问答级审计（v12 A-1）

改动：
- agent_actions 新增 qa_record_id（FK qa_records.id）：把 Agentic 行动记录
  与 P0-04 问答级推理链审计（QARecord）串联，支撑"对话→审批→行动→回写"全链路追溯。

Revision ID: 0062
Revises: 0061
Create Date: 2026-09-09
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0062"
down_revision: Union[str, None] = "0061"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_actions", sa.Column("qa_record_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_agent_actions_qa_record_id", "agent_actions",
        "qa_records", ["qa_record_id"], ["id"],
    )
    op.create_index("ix_agent_actions_qa_record_id", "agent_actions", ["qa_record_id"])


def downgrade() -> None:
    op.drop_index("ix_agent_actions_qa_record_id", table_name="agent_actions")
    op.drop_constraint("fk_agent_actions_qa_record_id", "agent_actions", type_="foreignkey")
    op.drop_column("agent_actions", "qa_record_id")
