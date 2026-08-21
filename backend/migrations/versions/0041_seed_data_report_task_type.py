"""seed data_report 任务类型（Agent docx 报告生成）

data_report 是「数据源 → docx 模板渲染」的结构化计划，最早在 agent_engine.PLAN_TEMPLATES 引入，
但 0027 迁移种子未包含，导致前端任务类型下拉缺失、无法触发该计划。
这里幂等补种（存在则跳过）。

Revision ID: 0041
Revises: 0040
Create Date: 2026-08-19
"""
from typing import Sequence, Union

from alembic import op


revision: str = "0041"
down_revision: Union[str, None] = "0040"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "INSERT INTO agent_task_types (id, value, label, description, is_system, status) "
        "SELECT '00000000-0000-0000-0000-000000000110', 'data_report', '数据报告生成(docx)', "
        "'数据拉取并按 docx 模板渲染生成报告', true, 'active' "
        "WHERE NOT EXISTS (SELECT 1 FROM agent_task_types WHERE value = 'data_report')"
    )


def downgrade() -> None:
    op.execute("DELETE FROM agent_task_types WHERE value = 'data_report'")