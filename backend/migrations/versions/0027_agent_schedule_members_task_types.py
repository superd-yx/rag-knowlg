"""agent_schedule_members_task_types: Agent 定时调度 + 成员权限 + 任务类型注册表

改动：
- agent_templates 新增 schedule JSON 列（定时调度配置）
- 新增 agent_members 表（Agent 成员权限 read/modify/execute）
- 新增 skill_members 表（技能成员权限 read/modify/execute）
- 新增 agent_task_types 表（任务类型注册表：系统预置 + 用户自定义）
- 预置系统任务类型数据（multi_doc_summary/compare_analysis/fault_diagnosis/
  report_generate/single_skill/free_qa）

Revision ID: 0027
Revises: 0026
Create Date: 2026-07-31
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("agent_templates", sa.Column("schedule", sa.JSON(), nullable=False, server_default="{}"))

    op.create_table(
        "agent_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("agent_template_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="execute"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["agent_template_id"], ["agent_templates.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("agent_template_id", "user_id", name="uq_agent_member"),
    )
    op.create_index("ix_agent_members_agent_template_id", "agent_members", ["agent_template_id"])
    op.create_index("ix_agent_members_user_id", "agent_members", ["user_id"])

    op.create_table(
        "skill_members",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("skill_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(20), nullable=False, server_default="execute"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["skill_id"], ["skills.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("skill_id", "user_id", name="uq_skill_member"),
    )
    op.create_index("ix_skill_members_skill_id", "skill_members", ["skill_id"])
    op.create_index("ix_skill_members_user_id", "skill_members", ["user_id"])

    op.create_table(
        "agent_task_types",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("value", sa.String(50), nullable=False),
        sa.Column("label", sa.String(100), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=True),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_agent_task_types_value", "agent_task_types", ["value"])

    # 预置系统任务类型
    agent_task_types = sa.table(
        "agent_task_types",
        sa.column("id", sa.Uuid()),
        sa.column("value", sa.String(50)),
        sa.column("label", sa.String(100)),
        sa.column("description", sa.Text()),
        sa.column("is_system", sa.Boolean()),
        sa.column("status", sa.String(20)),
    )
    op.bulk_insert(agent_task_types, [
        {"id": "00000000-0000-0000-0000-000000000101", "value": "multi_doc_summary", "label": "多文档摘要与整合", "description": "多文档摘要与整合", "is_system": True, "status": "active"},
        {"id": "00000000-0000-0000-0000-000000000102", "value": "compare_analysis", "label": "对比分析与差异识别", "description": "对比分析与差异识别", "is_system": True, "status": "active"},
        {"id": "00000000-0000-0000-0000-000000000103", "value": "fault_diagnosis", "label": "设备故障诊断与排查", "description": "设备故障诊断与排查", "is_system": True, "status": "active"},
        {"id": "00000000-0000-0000-0000-000000000104", "value": "report_generate", "label": "结构化报告生成", "description": "结构化报告生成", "is_system": True, "status": "active"},
        {"id": "00000000-0000-0000-0000-000000000105", "value": "single_skill", "label": "技能调用执行", "description": "技能调用执行", "is_system": True, "status": "active"},
        {"id": "00000000-0000-0000-0000-000000000106", "value": "free_qa", "label": "知识库问答", "description": "知识库问答", "is_system": True, "status": "active"},
    ])


def downgrade() -> None:
    op.drop_table("agent_task_types")
    op.drop_table("skill_members")
    op.drop_table("agent_members")
    op.drop_column("agent_templates", "schedule")
