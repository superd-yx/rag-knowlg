"""skill_market: 技能市场模块（skill_templates + skills + skill_executions 三表 + 6 个预置系统模板）

Revision ID: 0021
Revises: 0020
Create Date: 2026-07-28
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0021"
down_revision: Union[str, None] = "0020"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ===== 表 1: skill_templates =====
    op.create_table(
        "skill_templates",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("icon", sa.String(50), nullable=False, server_default="ToolOutlined"),
        sa.Column("category", sa.String(50), nullable=False, server_default="other"),
        sa.Column("parameter_schema", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("kb_binding_strategy", sa.String(20), nullable=False, server_default="optional"),
        sa.Column("enable_rag", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("enable_attachment", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("llm_config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_format", sa.String(20), nullable=False, server_default="markdown"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("author_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("version", sa.String(20), nullable=False, server_default="1.0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="published"),
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_skill_templates_name", "skill_templates", ["name"])
    op.create_index("ix_skill_templates_category", "skill_templates", ["category"])

    # ===== 表 2: skills =====
    op.create_table(
        "skills",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("skill_name", sa.String(100), nullable=False),
        sa.Column("display_name", sa.String(200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("icon", sa.String(50), nullable=False, server_default="ToolOutlined"),
        sa.Column("category", sa.String(50), nullable=False, server_default="other"),
        sa.Column("template_id", sa.Uuid(), sa.ForeignKey("skill_templates.id", ondelete="SET NULL"), nullable=True),
        sa.Column("prompt_template", sa.Text(), nullable=False),
        sa.Column("parameter_schema", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("kb_ids", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("enable_rag", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("enable_attachment", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("llm_config", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("output_format", sa.String(20), nullable=False, server_default="markdown"),
        sa.Column("owner_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), sa.ForeignKey("tenants.id"), nullable=True),
        sa.Column("visibility", sa.String(20), nullable=False, server_default="private"),
        sa.Column("version", sa.String(20), nullable=False, server_default="1.0"),
        sa.Column("status", sa.String(20), nullable=False, server_default="published"),
        sa.Column("usage_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("rating_avg", sa.Float(), nullable=False, server_default="0.0"),
        sa.Column("rating_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
        sa.UniqueConstraint("tenant_id", "skill_name", name="uq_skills_tenant_skill_name"),
    )
    op.create_index("ix_skills_skill_name", "skills", ["skill_name"])
    op.create_index("ix_skills_category", "skills", ["category"])

    # ===== 表 3: skill_executions =====
    op.create_table(
        "skill_executions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("skill_id", sa.Uuid(), sa.ForeignKey("skills.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("session_id", sa.Uuid(), sa.ForeignKey("chat_sessions.id", ondelete="SET NULL"), nullable=True),
        sa.Column("message_id", sa.Uuid(), sa.ForeignKey("chat_messages.id", ondelete="SET NULL"), nullable=True),
        sa.Column("input_text", sa.Text(), nullable=True),
        sa.Column("input_params", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("rendered_prompt", sa.Text(), nullable=True),
        sa.Column("output_text", sa.Text(), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="running"),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("llm_tokens_used", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_skill_executions_skill_id", "skill_executions", ["skill_id"])

    # ===== 预置 6 个系统模板 =====
    _seed_system_templates()


def _seed_system_templates():
    """插入 6 个系统预置技能模板"""
    import json

    templates = [
        {
            "name": "document_summary",
            "display_name": "文档整理",
            "description": "提取文档关键要点，按摘要/要点/大纲结构化输出",
            "icon": "FileTextOutlined",
            "category": "document_processing",
            "parameter_schema": {"output_format": {"type": "string", "default": "full", "description": "输出格式: full(完整)/outline(仅大纲)"}},
            "prompt_template": (
                "你是一位专业的文档整理专家。请根据以下内容进行整理：\n\n"
                "{% if rag_context %}\n## 知识库参考\n{{ rag_context }}\n\n{% endif %}\n"
                "## 用户输入\n{{ input_text }}\n\n"
                "请按以下格式输出：\n"
                "1. **摘要**：一段话概括核心内容\n"
                "2. **关键要点**：提炼 3-5 个要点\n"
                "3. **结构化大纲**：按逻辑层级组织内容\n"
                "{% if params.output_format == 'outline' %}\n请仅输出大纲层级结构。\n{% endif %}"
            ),
            "kb_binding_strategy": "optional",
            "enable_rag": True,
            "enable_attachment": True,
            "llm_config": {"temperature": 0.3, "max_tokens": 2048},
            "output_format": "markdown",
        },
        {
            "name": "precise_qa",
            "display_name": "精准问答",
            "description": "基于绑定知识库精准回答，要求引用来源",
            "icon": "SearchOutlined",
            "category": "knowledge_qa",
            "parameter_schema": {},
            "prompt_template": (
                "你是一位企业知识库问答专家。请基于以下知识库内容回答用户问题。\n\n"
                "## 知识库参考\n{{ rag_context }}\n\n"
                "## 用户问题\n{{ input_text }}\n\n"
                "要求：\n"
                "- 仅基于知识库参考内容回答，不要编造信息\n"
                "- 回答末尾标注引用来源\n"
                "- 若知识库中无相关信息，明确告知用户"
            ),
            "kb_binding_strategy": "required",
            "enable_rag": True,
            "enable_attachment": False,
            "llm_config": {"temperature": 0.1, "max_tokens": 2048},
            "output_format": "markdown",
        },
        {
            "name": "fault_diagnosis",
            "display_name": "故障诊断",
            "description": "设备维护专家角色，按现象→原因→措施引导排查",
            "icon": "BugOutlined",
            "category": "workflow_guide",
            "parameter_schema": {},
            "prompt_template": (
                "你是一位资深的设备维护工程师。请根据故障现象引导用户排查问题。\n\n"
                "{% if rag_context %}\n## 设备维护规程参考\n{{ rag_context }}\n\n{% endif %}\n"
                "## 故障现象\n{{ input_text }}\n\n"
                "请按以下结构引导排查：\n"
                "1. **可能原因分析**：列出 2-3 个可能的原因\n"
                "2. **排查步骤**：按优先级排序的检查步骤\n"
                "3. **处理措施**：针对每个原因的修复方案\n"
                "4. **预防建议**：避免问题再次发生的建议"
            ),
            "kb_binding_strategy": "required",
            "enable_rag": True,
            "enable_attachment": False,
            "llm_config": {"temperature": 0.2, "max_tokens": 2048},
            "output_format": "markdown",
        },
        {
            "name": "translation",
            "display_name": "翻译",
            "description": "多语言翻译，支持 target_language 参数",
            "icon": "TranslationOutlined",
            "category": "translation",
            "parameter_schema": {"target_language": {"type": "string", "default": "英文", "description": "目标语言"}},
            "prompt_template": (
                "你是一位专业的多语言翻译专家。请将以下内容翻译为{{ params.target_language }}。\n\n"
                "## 待翻译内容\n{{ input_text }}\n\n"
                "要求：\n"
                "- 保持原文的语义和语气\n"
                "- 专业术语使用标准译法\n"
                "- 如有歧义，提供多个译法选项"
            ),
            "kb_binding_strategy": "none",
            "enable_rag": False,
            "enable_attachment": True,
            "llm_config": {"temperature": 0.3, "max_tokens": 2048},
            "output_format": "text",
        },
        {
            "name": "process_guide",
            "display_name": "工艺指导",
            "description": "工艺工程师角色，提供参数调整建议",
            "icon": "ExperimentOutlined",
            "category": "workflow_guide",
            "parameter_schema": {},
            "prompt_template": (
                "你是一位经验丰富的工艺工程师。请根据工艺规范为用户提供指导。\n\n"
                "{% if rag_context %}\n## 工艺规范参考\n{{ rag_context }}\n\n{% endif %}\n"
                "## 用户需求\n{{ input_text }}\n\n"
                "请提供：\n"
                "1. **工艺参数建议**：基于规范的推荐参数范围\n"
                "2. **操作要点**：关键操作步骤和注意事项\n"
                "3. **质量风险提示**：可能的质量风险和防控措施"
            ),
            "kb_binding_strategy": "required",
            "enable_rag": True,
            "enable_attachment": False,
            "llm_config": {"temperature": 0.2, "max_tokens": 2048},
            "output_format": "markdown",
        },
        {
            "name": "report_generator",
            "display_name": "报表生成",
            "description": "根据数据/内容生成结构化报表",
            "icon": "BarChartOutlined",
            "category": "data_analysis",
            "parameter_schema": {},
            "prompt_template": (
                "你是一位数据分析师。请根据以下内容生成结构化报表。\n\n"
                "{% if rag_context %}\n## 数据参考\n{{ rag_context }}\n\n{% endif %}\n"
                "## 用户需求\n{{ input_text }}\n\n"
                "请按以下格式输出报表：\n"
                "1. **报表标题**\n"
                "2. **数据概览**：关键指标汇总\n"
                "3. **详细分析**：分类分项说明\n"
                "4. **结论与建议**：基于数据的行动建议"
            ),
            "kb_binding_strategy": "optional",
            "enable_rag": True,
            "enable_attachment": True,
            "llm_config": {"temperature": 0.3, "max_tokens": 2048},
            "output_format": "markdown",
        },
    ]

    for t in templates:
        op.execute(
            sa.text(
                "INSERT INTO skill_templates "
                "(id, name, display_name, description, icon, category, parameter_schema, "
                "prompt_template, kb_binding_strategy, enable_rag, enable_attachment, "
                "llm_config, output_format, is_system, version, status, usage_count) "
                "VALUES (gen_random_uuid(), :name, :display_name, :description, :icon, :category, "
                "CAST(:parameter_schema AS jsonb), :prompt_template, :kb_binding_strategy, :enable_rag, "
                ":enable_attachment, CAST(:llm_config AS jsonb), :output_format, true, '1.0', 'published', 0)"
            ).bindparams(
                sa.bindparam("name", t["name"]),
                sa.bindparam("display_name", t["display_name"]),
                sa.bindparam("description", t["description"]),
                sa.bindparam("icon", t["icon"]),
                sa.bindparam("category", t["category"]),
                sa.bindparam("parameter_schema", json.dumps(t["parameter_schema"])),
                sa.bindparam("prompt_template", t["prompt_template"]),
                sa.bindparam("kb_binding_strategy", t["kb_binding_strategy"]),
                sa.bindparam("enable_rag", t["enable_rag"]),
                sa.bindparam("enable_attachment", t["enable_attachment"]),
                sa.bindparam("llm_config", json.dumps(t["llm_config"])),
                sa.bindparam("output_format", t["output_format"]),
            )
        )


def downgrade() -> None:
    op.drop_table("skill_executions")
    op.drop_table("skills")
    op.drop_table("skill_templates")
