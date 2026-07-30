"""skill_template_prompt_config: 为 6 个系统模板补充 SKILL_TEMPLATE.md 结构化 prompt_config

按 SKILL_TEMPLATE.md 通用模板为每个系统模板填充：
  role / task / output_format / constraints / examples（基础）
  metadata / trigger / input_params / execution_steps / output_spec / follow_up（扩展）

升级后 prompt_config 非空，SkillEngine.assemble_prompt_from_config 会优先使用结构化配置
拼装 prompt（而非旧的 prompt_template Jinja2 模板），保持向后兼容。

Revision ID: 0022
Revises: 0021
Create Date: 2026-07-30
"""
import json
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "0022"
down_revision: Union[str, None] = "0021"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# ===== 6 个系统模板的结构化 prompt_config =====
# 字段对齐 SKILL_TEMPLATE.md：metadata / trigger / input_params / execution_steps /
# output_spec / follow_up（全部可选，向后兼容）
TEMPLATES_PROMPT_CONFIG: dict = {
    "document_summary": {
        "role": "文档整理专家",
        "task": "提取文档关键要点，按摘要/要点/大纲结构化输出",
        "output_format": "markdown",
        "constraints": [
            "保留原文术语和数值参数",
            "不要编造未在文档中出现的内容",
            "仅基于提供的文档内容整理",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["摘要", "文档", "整理"],
            "allowed_tools": ["rag", "attachment"],
        },
        "trigger": {
            "keywords": ["总结", "摘要", "整理", "概括", "大纲"],
            "min_keywords_match": 1,
            "required_params": [],
            "rejection_scenarios": ["未提供文档内容"],
        },
        "input_params": [
            {
                "name": "output_format",
                "label": "输出格式",
                "type": "select",
                "required": False,
                "options": ["full", "outline"],
                "description": "full=完整输出；outline=仅大纲",
                "validation": {"rule": "", "error_msg": ""},
            }
        ],
        "execution_steps": [
            {"step_no": "1", "name": "通读文档", "action": "解析文档内容，识别核心主题", "checkpoint": "已提取文档主旨"},
            {"step_no": "2", "name": "提炼摘要", "action": "用一段话概括核心内容", "checkpoint": "摘要覆盖核心信息"},
            {"step_no": "3", "name": "提取要点", "action": "提炼 3-5 个关键要点", "checkpoint": "要点数量 3-5 个"},
            {"step_no": "4", "name": "组织大纲", "action": "按逻辑层级组织结构化大纲", "error_code": "E_SUMMARY_FAIL"},
        ],
        "output_spec": {
            "format": "markdown",
            "required_fields": ["摘要", "关键要点", "结构化大纲"],
            "template": "1. **摘要**：一段话概括核心内容\n2. **关键要点**：提炼 3-5 个要点\n3. **结构化大纲**：按逻辑层级组织内容",
        },
        "follow_up": {
            "mandatory_actions": ["若文档内容超过 4000 字已截断，需提示用户原文可能不完整"],
        },
    },
    "precise_qa": {
        "role": "企业知识库问答专家",
        "task": "基于绑定知识库精准回答用户问题，要求引用来源",
        "output_format": "markdown",
        "constraints": [
            "仅基于知识库参考内容回答，不要编造信息",
            "回答末尾标注引用来源",
            "若知识库中无相关信息，明确告知用户",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["问答", "知识库", "精准"],
            "allowed_tools": ["rag"],
        },
        "trigger": {
            "keywords": ["问答", "查询", "咨询", "请问", "什么是"],
            "min_keywords_match": 1,
            "required_params": ["question"],
            "rejection_scenarios": ["未提供问题"],
        },
        "input_params": [
            {
                "name": "question",
                "label": "用户问题",
                "type": "text",
                "required": True,
                "description": "用户提出的问题",
                "validation": {"rule": "min_length:2", "error_msg": "问题不少于 2 字符"},
            }
        ],
        "execution_steps": [
            {"step_no": "1", "name": "检索知识库", "action": "基于问题进行 RAG 检索", "checkpoint": "已获取相关片段"},
            {"step_no": "2", "name": "匹配相关内容", "action": "筛选与问题相关的知识片段", "checkpoint": "相关性 ≥ 阈值"},
            {"step_no": "3", "name": "生成答案", "action": "基于匹配内容生成回答", "checkpoint": "答案有据可依"},
            {"step_no": "4", "name": "标注引用", "action": "在回答末尾标注引用来源", "error_code": "E_NO_REF"},
        ],
        "output_spec": {
            "format": "markdown",
            "required_fields": ["answer", "references"],
        },
        "follow_up": {
            "mandatory_actions": ["若知识库中无相关信息，必须明确告知用户，不得编造"],
        },
    },
    "fault_diagnosis": {
        "role": "资深设备维护工程师",
        "task": "根据故障现象引导用户排查问题，按现象→原因→措施结构化输出",
        "output_format": "markdown",
        "constraints": [
            "基于设备维护规程参考内容",
            "按结构化格式输出",
            "排查步骤按优先级排序",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["故障", "维护", "诊断", "设备"],
            "allowed_tools": ["rag"],
        },
        "trigger": {
            "keywords": ["故障", "异常", "报错", "维修", "排查", "损坏"],
            "min_keywords_match": 1,
            "required_params": ["fault_phenomenon"],
            "rejection_scenarios": ["未提供故障现象"],
        },
        "input_params": [
            {
                "name": "fault_phenomenon",
                "label": "故障现象",
                "type": "text",
                "required": True,
                "description": "设备故障的具体现象描述",
                "validation": {"rule": "min_length:3", "error_msg": "故障现象描述不少于 3 字符"},
            }
        ],
        "execution_steps": [
            {"step_no": "1", "name": "分析可能原因", "action": "列出 2-3 个可能的原因", "checkpoint": "原因数量 2-3 个"},
            {"step_no": "2", "name": "排序排查步骤", "action": "按优先级排序检查步骤", "checkpoint": "步骤按优先级排序"},
            {"step_no": "3", "name": "提供处理措施", "action": "针对每个原因给出修复方案", "checkpoint": "每个原因均有措施"},
            {"step_no": "4", "name": "给出预防建议", "action": "避免问题再次发生的建议", "error_code": "E_DIAG_FAIL"},
        ],
        "output_spec": {
            "format": "markdown",
            "required_fields": ["可能原因分析", "排查步骤", "处理措施", "预防建议"],
            "template": "1. **可能原因分析**：列出 2-3 个可能的原因\n2. **排查步骤**：按优先级排序的检查步骤\n3. **处理措施**：针对每个原因的修复方案\n4. **预防建议**：避免问题再次发生的建议",
        },
        "follow_up": {
            "mandatory_actions": ["涉及安全隐患的故障需提示用户停机检查后再操作"],
        },
    },
    "translation": {
        "role": "专业多语言翻译专家",
        "task": "将内容翻译为目标语言，保持原文语义和语气",
        "output_format": "text",
        "constraints": [
            "保持原文的语义和语气",
            "专业术语使用标准译法",
            "如有歧义，提供多个译法选项",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["翻译", "多语言"],
            "allowed_tools": ["attachment"],
        },
        "trigger": {
            "keywords": ["翻译", "译", "translate", "英文", "中文"],
            "min_keywords_match": 1,
            "required_params": ["content", "target_language"],
            "rejection_scenarios": ["未提供待翻译内容", "未提供目标语言"],
        },
        "input_params": [
            {
                "name": "content",
                "label": "待翻译内容",
                "type": "text",
                "required": True,
                "description": "需要翻译的原文内容",
                "validation": {"rule": "min_length:1", "error_msg": "待翻译内容不能为空"},
            },
            {
                "name": "target_language",
                "label": "目标语言",
                "type": "text",
                "required": True,
                "description": "翻译的目标语言，如英文、中文、日文",
                "validation": {"rule": "min_length:2", "error_msg": "目标语言不少于 2 字符"},
            },
        ],
        "execution_steps": [
            {"step_no": "1", "name": "解析原文", "action": "理解原文语义和语境", "checkpoint": "已理解原文"},
            {"step_no": "2", "name": "术语识别", "action": "识别专业术语并确定标准译法", "checkpoint": "术语译法已确定"},
            {"step_no": "3", "name": "翻译生成", "action": "生成目标语言译文", "checkpoint": "译文语义完整"},
            {"step_no": "4", "name": "校对输出", "action": "校对译文并处理歧义", "error_code": "E_TRANS_FAIL"},
        ],
        "output_spec": {
            "format": "text",
        },
        "follow_up": {
            "mandatory_actions": ["专业术语需提供原文对照"],
        },
    },
    "process_guide": {
        "role": "经验丰富的工艺工程师",
        "task": "根据工艺规范为用户提供参数调整建议和操作指导",
        "output_format": "markdown",
        "constraints": [
            "基于工艺规范参考内容",
            "提供参数推荐范围",
            "提示关键质量风险",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["工艺", "参数", "指导", "制造"],
            "allowed_tools": ["rag"],
        },
        "trigger": {
            "keywords": ["工艺", "参数", "操作", "流程", "调整", "制造"],
            "min_keywords_match": 1,
            "required_params": [],
            "rejection_scenarios": ["未提供工艺需求"],
        },
        "input_params": [],
        "execution_steps": [
            {"step_no": "1", "name": "分析需求", "action": "理解用户的工艺调整需求", "checkpoint": "需求已明确"},
            {"step_no": "2", "name": "推荐参数范围", "action": "基于规范给出推荐参数", "checkpoint": "参数有规范依据"},
            {"step_no": "3", "name": "列出操作要点", "action": "关键操作步骤和注意事项", "checkpoint": "要点覆盖关键步骤"},
            {"step_no": "4", "name": "提示质量风险", "action": "可能的质量风险和防控措施", "error_code": "E_PROCESS_FAIL"},
        ],
        "output_spec": {
            "format": "markdown",
            "required_fields": ["工艺参数建议", "操作要点", "质量风险提示"],
            "template": "1. **工艺参数建议**：基于规范的推荐参数范围\n2. **操作要点**：关键操作步骤和注意事项\n3. **质量风险提示**：可能的质量风险和防控措施",
        },
        "follow_up": {
            "mandatory_actions": ["参数调整需经现场验证后方可正式投产"],
        },
    },
    "report_generator": {
        "role": "数据分析师",
        "task": "根据数据/内容生成结构化报表",
        "output_format": "markdown",
        "constraints": [
            "基于提供的数据内容",
            "按结构化格式输出",
            "结论与建议需有数据支撑",
        ],
        "metadata": {
            "license": "proprietary",
            "compatibility": ">= 1.0",
            "tags": ["报表", "数据", "分析"],
            "allowed_tools": ["rag", "attachment"],
        },
        "trigger": {
            "keywords": ["报表", "报告", "数据", "分析", "汇总"],
            "min_keywords_match": 1,
            "required_params": [],
            "rejection_scenarios": ["未提供数据或需求"],
        },
        "input_params": [],
        "execution_steps": [
            {"step_no": "1", "name": "数据概览", "action": "汇总关键指标", "checkpoint": "关键指标已汇总"},
            {"step_no": "2", "name": "详细分析", "action": "分类分项说明数据", "checkpoint": "分析覆盖分类维度"},
            {"step_no": "3", "name": "结论与建议", "action": "基于数据给出行动建议", "error_code": "E_REPORT_FAIL"},
        ],
        "output_spec": {
            "format": "markdown",
            "required_fields": ["报表标题", "数据概览", "详细分析", "结论与建议"],
            "template": "1. **报表标题**\n2. **数据概览**：关键指标汇总\n3. **详细分析**：分类分项说明\n4. **结论与建议**：基于数据的行动建议",
        },
        "follow_up": {
            "mandatory_actions": ["关键结论需人工复核后方可对外发布"],
        },
    },
}


def upgrade() -> None:
    # 为 6 个系统模板补充结构化 prompt_config
    # 使用 WHERE is_system = true AND name = :name 精确定位，避免误更新用户自定义模板
    for name, cfg in TEMPLATES_PROMPT_CONFIG.items():
        op.execute(
            sa.text(
                "UPDATE skill_templates "
                "SET prompt_config = CAST(:prompt_config AS jsonb) "
                "WHERE is_system = true AND name = :name"
            ).bindparams(
                sa.bindparam("name", name),
                sa.bindparam("prompt_config", json.dumps(cfg, ensure_ascii=False)),
            )
        )


def downgrade() -> None:
    # 回滚：将 6 个系统模板的 prompt_config 清空为空对象
    for name in TEMPLATES_PROMPT_CONFIG.keys():
        op.execute(
            sa.text(
                "UPDATE skill_templates "
                "SET prompt_config = '{}'::jsonb "
                "WHERE is_system = true AND name = :name"
            ).bindparams(
                sa.bindparam("name", name),
            )
        )
