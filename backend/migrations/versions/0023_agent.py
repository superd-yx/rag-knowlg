"""agent: Agent 功能 MVP - AgentTemplate / AgentSession / AgentStep 表

Phase 1 MVP：
- AgentTemplate: Agent 模板（系统预置 + 用户自定义）
- AgentSession: Agent 执行会话
- AgentStep: Agent 执行步骤记录

Revision ID: 0023
Revises: 0022
Create Date: 2026-07-30
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "0023"
down_revision: Union[str, None] = "0022"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# ===== 3 个系统预置 Agent 模板 =====
SYSTEM_AGENT_TEMPLATES = [
    {
        "name": "knowledge_agent",
        "display_name": "知识问答Agent",
        "description": "智能知识问答Agent，支持多文档摘要与对比分析，可调用知识库检索与技能",
        "icon": "RobotOutlined",
        "allowed_skill_ids": [],
        "allowed_tool_types": ["prompt_skill", "rag_search"],
        "enable_rag": True,
        "enable_memory": True,
        "task_type": "free_qa",
        "plan_template": {},
        "max_steps": 5,
        "max_duration_ms": 60000,
        "llm_config": {},
        "system_prompt": "你是一个企业知识库智能助手，可以回答知识库相关问题、总结文档、对比分析。请基于知识库检索结果回答，不要编造信息。",
        "is_system": True,
        "visibility": "marketplace",
        "status": "published",
        "version": "1.0",
    },
    {
        "name": "doc_analysis_agent",
        "display_name": "文档分析Agent",
        "description": "多文档智能分析Agent，支持并行摘要、对比分析、报告生成",
        "icon": "FileTextOutlined",
        "allowed_skill_ids": [],
        "allowed_tool_types": ["prompt_skill", "rag_search"],
        "enable_rag": True,
        "enable_memory": True,
        "task_type": "multi_doc_summary",
        "plan_template": {
            "name": "多文档摘要",
            "steps": [
                {"step_index": 0, "step_name": "并行摘要", "tool_type": "prompt_skill", "depends_on": [], "parallel": True, "params": {"skill_name": "document_summary", "input_per_doc": True}},
                {"step_index": 1, "step_name": "结果合并", "tool_type": "function", "depends_on": [0], "params": {"function": "merge_summaries", "strategy": "topic_cluster"}},
                {"step_index": 2, "step_name": "整合输出", "tool_type": "prompt_skill", "depends_on": [1], "params": {"skill_name": "report_generator", "input": "{{step_1_output}}"}}
            ],
            "aggregation_strategy": "last_step"
        },
        "max_steps": 5,
        "max_duration_ms": 120000,
        "llm_config": {},
        "system_prompt": "你是一个文档分析专家，可以对多份文档进行并行摘要、对比分析和报告生成。",
        "is_system": True,
        "visibility": "marketplace",
        "status": "published",
        "version": "1.0",
    },
    {
        "name": "fault_diagnosis_agent",
        "display_name": "故障诊断Agent",
        "description": "设备故障智能诊断Agent，支持故障现象分析、检索维护规程、生成诊断报告",
        "icon": "ExperimentOutlined",
        "allowed_skill_ids": [],
        "allowed_tool_types": ["prompt_skill", "rag_search"],
        "enable_rag": True,
        "enable_memory": True,
        "task_type": "fault_diagnosis",
        "plan_template": {
            "name": "故障诊断",
            "steps": [
                {"step_index": 0, "step_name": "检索规程", "tool_type": "rag_search", "depends_on": [], "params": {"query_per_topic": False}},
                {"step_index": 1, "step_name": "诊断分析", "tool_type": "prompt_skill", "depends_on": [0], "params": {"skill_name": "fault_diagnosis"}},
                {"step_index": 2, "step_name": "生成方案", "tool_type": "prompt_skill", "depends_on": [1], "params": {"skill_name": "report_generator"}}
            ],
            "aggregation_strategy": "last_step"
        },
        "max_steps": 5,
        "max_duration_ms": 120000,
        "llm_config": {},
        "system_prompt": "你是一个设备维护专家，可以根据故障现象检索相关维护规程，分析故障原因并提供解决方案。",
        "is_system": True,
        "visibility": "marketplace",
        "status": "published",
        "version": "1.0",
    },
]


def upgrade() -> None:
    # 1. 创建 agent_templates 表
    op.create_table(
        "agent_templates",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("name", sa.String(100), nullable=False, index=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("icon", sa.String(50), nullable=False, server_default="RobotOutlined"),
        sa.Column("allowed_skill_ids", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("allowed_tool_types", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("enable_rag", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("enable_memory", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("task_type", sa.String(50), nullable=True),
        sa.Column("plan_template", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("max_steps", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("max_duration_ms", sa.Integer(), nullable=False, server_default="60000"),
        sa.Column("llm_config", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("system_prompt", sa.Text(), nullable=True),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("owner_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="private"),
        sa.Column("status", sa.String(20), nullable=False, server_default="published"),
        sa.Column("version", sa.String(20), nullable=False, server_default="1.0"),
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_unique_constraint("uq_agent_templates_name", "agent_templates", ["name"])

    # 2. 创建 agent_sessions 表
    op.create_table(
        "agent_sessions",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("chat_session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False, index=True),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("agent_template_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_templates.id", ondelete="SET NULL"), nullable=True, index=True),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
        sa.Column("task_type", sa.String(50), nullable=True),
        sa.Column("input_text", sa.Text(), nullable=True),
        sa.Column("plan", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("current_step", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("final_output", sa.Text(), nullable=True),
        sa.Column("total_duration_ms", sa.Integer(), nullable=True),
        sa.Column("total_tokens", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("tool_call_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )

    # 3. 创建 agent_steps 表
    op.create_table(
        "agent_steps",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, server_default=sa.text("gen_random_uuid()")),
        sa.Column("agent_session_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("step_name", sa.String(200), nullable=True),
        sa.Column("tool_type", sa.String(50), nullable=True),
        sa.Column("skill_id", postgresql.UUID(as_uuid=True), sa.ForeignKey("skills.id", ondelete="SET NULL"), nullable=True),
        sa.Column("input_text", sa.Text(), nullable=True),
        sa.Column("input_params", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("output_text", sa.Text(), nullable=True),
        sa.Column("output_structured", postgresql.JSONB(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending", index=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("depends_on", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
    )

    # 4. 插入 3 个系统预置 Agent 模板
    for tmpl in SYSTEM_AGENT_TEMPLATES:
        op.execute(
            sa.text(
                "INSERT INTO agent_templates "
                "(name, display_name, description, icon, allowed_skill_ids, allowed_tool_types, "
                "enable_rag, enable_memory, task_type, plan_template, max_steps, max_duration_ms, "
                "llm_config, system_prompt, is_system, visibility, status, version, created_at, updated_at) "
                "VALUES (:name, :display_name, :description, :icon, :allowed_skill_ids, :allowed_tool_types, "
                ":enable_rag, :enable_memory, :task_type, :plan_template, :max_steps, :max_duration_ms, "
                ":llm_config, :system_prompt, :is_system, :visibility, :status, :version, NOW(), NOW())"
            ).bindparams(
                sa.bindparam("name", tmpl["name"]),
                sa.bindparam("display_name", tmpl["display_name"]),
                sa.bindparam("description", tmpl["description"]),
                sa.bindparam("icon", tmpl["icon"]),
                sa.bindparam("allowed_skill_ids", json.dumps(tmpl["allowed_skill_ids"])),
                sa.bindparam("allowed_tool_types", json.dumps(tmpl["allowed_tool_types"])),
                sa.bindparam("enable_rag", tmpl["enable_rag"]),
                sa.bindparam("enable_memory", tmpl["enable_memory"]),
                sa.bindparam("task_type", tmpl["task_type"]),
                sa.bindparam("plan_template", json.dumps(tmpl["plan_template"], ensure_ascii=False)),
                sa.bindparam("max_steps", tmpl["max_steps"]),
                sa.bindparam("max_duration_ms", tmpl["max_duration_ms"]),
                sa.bindparam("llm_config", json.dumps(tmpl["llm_config"])),
                sa.bindparam("system_prompt", tmpl["system_prompt"]),
                sa.bindparam("is_system", tmpl["is_system"]),
                sa.bindparam("visibility", tmpl["visibility"]),
                sa.bindparam("status", tmpl["status"]),
                sa.bindparam("version", tmpl["version"]),
            )
        )


def downgrade() -> None:
    op.drop_table("agent_steps")
    op.drop_table("agent_sessions")
    op.drop_table("agent_templates")