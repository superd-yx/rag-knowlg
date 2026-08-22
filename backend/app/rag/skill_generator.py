"""
技能智能生成：业务需求描述 → 规范化技能草稿

复用项目既有模式（参考 agent.py auto-plan + qa_generator）：
- get_llm_for(TASK_SKILL_GENERATE) 获取 per-task LLM 客户端
- llm.ainvoke → parse_json_llm_output 解析 JSON（剥 markdown 代码块 + 重试）
- 白名单 + 类型/枚举/长度收敛的规范化层，防小模型输出不稳定
- LLM 不可用/解析失败/缺必要字段时返回兜底草稿（fallback=True）

本模块纯内存、无状态：不落库，落库由调用方走现有 POST /skill。
"""
import json
import re
from typing import Any, Dict, List, Optional

from app.core.logging import logger
from app.rag.llm_router import get_llm_for, TASK_SKILL_GENERATE
from app.rag.llm_output import parse_json_llm_output, strip_markdown_code_block

# 分类 -> 图标 映射（与 skill.py SKILL_CATEGORIES 对齐）
_CATEGORY_ICONS = {
    "document_processing": "FileTextOutlined",
    "knowledge_qa": "SearchOutlined",
    "data_analysis": "BarChartOutlined",
    "workflow_guide": "ExperimentOutlined",
    "translation": "TranslationOutlined",
    "other": "ToolOutlined",
}
_VALID_CATEGORIES = set(_CATEGORY_ICONS)
_VALID_OUTPUT_FORMATS = {"paragraph", "list", "markdown", "json"}
_VALID_PARAM_TYPES = {"text", "number", "select", "file"}


def _str(v: Any, default: str = "", limit: int = 200) -> str:
    """字符串收敛：None/非字符串 → default；超长截断"""
    if v is None:
        return default
    s = str(v).strip()
    return s[:limit] if s else default


def _str_list(v: Any, limit_items: int = 10, limit_len: int = 200) -> List[str]:
    """字符串数组收敛：过滤空项、限长、限条数"""
    if not isinstance(v, (list, tuple)):
        return []
    out: List[str] = []
    for item in v:
        s = _str(item, limit=limit_len)
        if s and len(out) < limit_items:
            out.append(s)
    return out


def _clean_skill_name(display_name: str) -> str:
    """从显示名推导合法 skill_name（中英文字母开头，仅中英文/数字/下划线，1-50）"""
    cleaned = re.sub(r"[^a-zA-Z0-9\u4e00-\u9fa5_]", "", display_name or "").strip("_")
    if not cleaned:
        cleaned = "ai_skill"
    if cleaned[0].isdigit():
        cleaned = "s" + cleaned
    return cleaned[:50]


def _normalize_prompt_config(raw: Any, requirement: str) -> Dict[str, Any]:
    """白名单规范化 prompt_config（对齐前端 SkillPromptConfig 结构）"""
    if not isinstance(raw, dict):
        raw = {}
    cfg: Dict[str, Any] = {}

    cfg["role"] = _str(raw.get("role"), default="企业知识库助手", limit=200)
    task = _str(raw.get("task"), limit=1000)
    if not task:
        task = _str(requirement, default="根据用户需求完成任务", limit=1000)
    cfg["task"] = task

    of = _str(raw.get("output_format"), limit=20)
    cfg["output_format"] = of if of in _VALID_OUTPUT_FORMATS else "paragraph"

    cfg["constraints"] = _str_list(raw.get("constraints"), limit_items=10, limit_len=200)

    cfg["examples"] = []
    if isinstance(raw.get("examples"), list):
        for ex in raw["examples"][:2]:
            if isinstance(ex, dict):
                cfg["examples"].append({
                    "input": _str(ex.get("input"), limit=500),
                    "output": _str(ex.get("output"), limit=2000),
                })

    # metadata（可选）
    md = raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {}
    meta: Dict[str, Any] = {}
    if isinstance(md.get("tags"), list):
        meta["tags"] = _str_list(md.get("tags"), limit_items=10, limit_len=50)
    if isinstance(md.get("allowed_tools"), list):
        meta["allowed_tools"] = _str_list(md.get("allowed_tools"), limit_items=10, limit_len=50)
    for k in ("license", "compatibility", "author"):
        v = _str(md.get(k), limit=100)
        if v:
            meta[k] = v
    if meta:
        cfg["metadata"] = meta

    # trigger（可选）
    tr = raw.get("trigger") if isinstance(raw.get("trigger"), dict) else {}
    trigger: Dict[str, Any] = {}
    keywords = _str_list(tr.get("keywords"), limit_items=10, limit_len=50)
    if keywords:
        trigger["keywords"] = keywords
    required_params = _str_list(tr.get("required_params"), limit_items=10, limit_len=50)
    if required_params:
        trigger["required_params"] = required_params
    rejection_scenarios = _str_list(tr.get("rejection_scenarios"), limit_items=10, limit_len=200)
    if rejection_scenarios:
        trigger["rejection_scenarios"] = rejection_scenarios
    if trigger:
        cfg["trigger"] = trigger

    # input_params
    input_params: List[Dict[str, Any]] = []
    if isinstance(raw.get("input_params"), list):
        for p in raw["input_params"][:8]:
            if not isinstance(p, dict):
                continue
            name = _str(p.get("name"), limit=50)
            if not name:
                continue
            ptype = _str(p.get("type"), limit=20)
            if ptype not in _VALID_PARAM_TYPES:
                ptype = "text"
            param: Dict[str, Any] = {
                "name": name,
                "label": _str(p.get("label"), default=name, limit=100),
                "type": ptype,
                "required": bool(p.get("required", False)),
                "description": _str(p.get("description"), limit=200),
            }
            if ptype == "select":
                options = _str_list(p.get("options"), limit_items=20, limit_len=100)
                if options:
                    param["options"] = options
            v = p.get("validation") if isinstance(p.get("validation"), dict) else {}
            validation: Dict[str, str] = {}
            rule = _str(v.get("rule"), limit=200)
            if rule:
                validation["rule"] = rule
            err_msg = _str(v.get("error_msg"), limit=200)
            if err_msg:
                validation["error_msg"] = err_msg
            if validation:
                param["validation"] = validation
            input_params.append(param)
    if input_params:
        cfg["input_params"] = input_params

    # execution_steps
    execution_steps: List[Dict[str, str]] = []
    if isinstance(raw.get("execution_steps"), list):
        for idx, s in enumerate(raw["execution_steps"][:10], start=1):
            if not isinstance(s, dict):
                continue
            name = _str(s.get("name"), limit=100)
            if not name:
                continue
            step: Dict[str, str] = {
                "step_no": _str(s.get("step_no"), default=str(idx), limit=20),
                "name": name,
            }
            for field, limit_len in (
                ("action", 500), ("params", 300), ("checkpoint", 300),
                ("safety", 300), ("error_code", 50),
            ):
                val = _str(s.get(field), limit=limit_len)
                if val:
                    step[field] = val
            execution_steps.append(step)
    if execution_steps:
        cfg["execution_steps"] = execution_steps

    # output_spec
    ospec = raw.get("output_spec") if isinstance(raw.get("output_spec"), dict) else {}
    output_spec: Dict[str, Any] = {}
    if ospec.get("format"):
        fmt = _str(ospec.get("format"), limit=20)
        if fmt in _VALID_OUTPUT_FORMATS:
            output_spec["format"] = fmt
    required_fields = _str_list(ospec.get("required_fields"), limit_items=20, limit_len=100)
    if required_fields:
        output_spec["required_fields"] = required_fields
    template = _str(ospec.get("template"), limit=2000)
    if template:
        output_spec["template"] = template
    if output_spec:
        cfg["output_spec"] = output_spec

    # follow_up
    fu = raw.get("follow_up") if isinstance(raw.get("follow_up"), dict) else {}
    mandatory_actions = _str_list(fu.get("mandatory_actions"), limit_items=10, limit_len=200)
    if mandatory_actions:
        cfg["follow_up"] = {"mandatory_actions": mandatory_actions}

    return cfg


def _parameter_schema_from_input_params(input_params: List[Dict[str, Any]]) -> Dict[str, Any]:
    """由 input_params 生成简单 JSON Schema"""
    schema: Dict[str, Any] = {}
    for p in input_params:
        item: Dict[str, Any] = {"type": p.get("type", "text")}
        if p.get("required"):
            item["required"] = True
        if p.get("description"):
            item["description"] = p["description"]
        if p.get("options"):
            item["options"] = p["options"]
        schema[p["name"]] = item
    return schema


def _parse_json_text(text: str) -> Optional[Any]:
    """剥 markdown 代码块后尝试 json.loads（返回解析结果或 None）"""
    try:
        return json.loads(strip_markdown_code_block(text))
    except (json.JSONDecodeError, TypeError, ValueError):
        return None


def _extract_json_object(text: str) -> Optional[Any]:
    """宽松提取：在文本中查找第一个括号平衡的 JSON 对象并解析

    小模型常输出"前缀说明 + JSON + 后缀说明"，严格解析失败时用此兜底。
    """
    text = (text or "").strip()
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    in_str = False
    esc = False
    for i in range(start, len(text)):
        ch = text[i]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                candidate = text[start:i + 1]
                try:
                    return json.loads(candidate)
                except (json.JSONDecodeError, TypeError, ValueError):
                    return None
    return None


def _normalize_skill_draft(raw: Any, requirement: str) -> Dict[str, Any]:
    """将 LLM 返回的原始 JSON 收敛为合规技能草稿"""
    if not isinstance(raw, dict):
        raise ValueError("LLM 输出非对象")

    display_name = _str(raw.get("display_name"), limit=200)
    if not display_name:
        display_name = _str(requirement, limit=50) or "AI 生成技能"
    description = _str(raw.get("description"), limit=1000)
    category = _str(raw.get("category"), limit=50)
    if category not in _VALID_CATEGORIES:
        category = "other"

    prompt_config = _normalize_prompt_config(raw.get("prompt_config"), requirement)
    output_format = prompt_config.get("output_format", "paragraph")
    if output_format not in _VALID_OUTPUT_FORMATS:
        output_format = "markdown"
    input_params = prompt_config.get("input_params", [])

    return {
        "skill_name": _clean_skill_name(raw.get("skill_name") or display_name),
        "display_name": display_name,
        "description": description,
        "icon": _CATEGORY_ICONS[category],
        "category": category,
        # 简单模式下 prompt_template 留空，执行时由 assemble_prompt_from_config 拼装
        "prompt_template": "",
        "prompt_config": prompt_config,
        "parameter_schema": _parameter_schema_from_input_params(input_params),
        "kb_ids": [],
        "enable_rag": True,
        "enable_attachment": True,
        "llm_config": {},
        "output_format": output_format,
    }


def _fallback_draft(requirement: str) -> Dict[str, Any]:
    """LLM 不可用/解析失败时的兜底草稿（通用知识问答）"""
    desc = _str(requirement, limit=200)
    return {
        "skill": {
            "skill_name": "ai_knowledge_qa",
            "display_name": "通用知识问答",
            "description": f"根据用户需求回答：{desc}" if desc else "根据用户需求回答",
            "icon": "SearchOutlined",
            "category": "knowledge_qa",
            "prompt_template": "",
            "prompt_config": {
                "role": "企业知识库助手",
                "task": desc or "根据用户需求完成任务",
                "output_format": "markdown",
            },
            "parameter_schema": {},
            "kb_ids": [],
            "enable_rag": True,
            "enable_attachment": True,
            "llm_config": {},
            "output_format": "markdown",
        },
        "fallback": True,
        "message": "当前模型生成技能失败，已返回基础技能草稿，请人工完善后保存。",
    }


_GENERATION_PROMPT = """你是一位技能设计专家。请根据用户的业务需求，设计一个可执行的工作流技能。

可用分类（category 只能取以下 value）：
- document_processing: 文档处理
- knowledge_qa: 知识问答
- data_analysis: 数据分析
- workflow_guide: 流程引导
- translation: 翻译
- other: 其他

{available_kbs}

用户需求：
{requirement}

请返回一个 JSON 对象，字段说明：
- display_name: 技能显示名称（简洁中文）
- description: 技能功能描述（100 字内）
- category: 上述分类 value 之一
- prompt_config: 对象，包含：
  - role: 角色定位（如"企业知识库助手"）
  - task: 任务描述（必填，明确该技能做什么）
  - output_format: paragraph/list/markdown/json 之一
  - constraints: 字符串数组，输出约束（如字数、格式、禁止事项）
  - execution_steps: 数组（必须至少包含 1 个步骤），每项含 step_no(如"1")/name/action/checkpoint/safety
  - input_params: 数组（按需，可为空），输入参数，每项含 name/label/type(text|number|select|file)/required(bool)/description
  - output_spec: 对象（按需），含 format/required_fields(必含字段数组)/template(输出文档模板)
  - follow_up: 对象（按需），含 mandatory_actions(执行后必须完成的动作数组)
  - trigger: 对象（按需），含 keywords/required_params
  - examples: 数组（可选），每项含 input/output

输出示例（格式参考，内容按需求调整）：
{{"display_name": "设备维护报告生成", "description": "将维护工单整理为结构化报告", "category": "workflow_guide", "prompt_config": {{"role": "报告专家", "task": "将设备维护工单整理为结构化报告", "output_format": "markdown", "constraints": ["输出为表格"], "execution_steps": [{{"step_no": "1", "name": "收集工单", "action": "汇总待处理工单"}}, {{"step_no": "2", "name": "生成报告", "action": "输出表格并给出建议"}}]}}}}

只返回 JSON 对象，不要任何其他文字、注释或 markdown 代码块。"""


_RETRY_PROMPT = """你刚才的输出不是合法 JSON。请根据下面的要求，只输出一个合法的 JSON 对象，不要任何解释或代码块。

要求字段（仅保留这些）：
- display_name: 技能显示名称（简洁中文）
- category: document_processing / knowledge_qa / data_analysis / workflow_guide / translation / other 之一
- prompt_config: 对象，含 role(角色)、task(任务描述，必填)、output_format(paragraph/list/markdown/json 之一)、constraints(字符串数组)、execution_steps(数组，每项含 step_no/name/action)、input_params(数组，每项含 name/label/type/required)、output_spec(对象，含 required_fields 数组)、follow_up(对象，含 mandatory_actions 数组)

用户需求：
{requirement}

上次错误输出（请忽略，仅作参考）：
{bad_output}

请只输出修复后的 JSON 对象："""


async def generate_skill_from_requirement(
    requirement: str,
    available_kbs: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """需求描述 → 规范化技能草稿（一次性生成）

    三级解析容错（针对小模型）：
    1. 严格解析（剥 markdown 代码块）
    2. 宽松提取（文本中第一个括号平衡的 JSON 对象）
    3. 简化纠正重试（短 prompt 让模型只输出 JSON）

    Returns:
        {"skill": {...草稿字段...}, "fallback": bool, "message": Optional[str]}
    """
    try:
        from langchain_core.messages import HumanMessage
    except ImportError:
        logger.warning("skill_generator: langchain 不可用，返回兜底草稿")
        return _fallback_draft(requirement)

    requirement = (requirement or "").strip()
    if not requirement:
        return _fallback_draft("")

    kbs_text = ""
    if available_kbs:
        lines = [f"- ID: {kb.get('id')}, 名称: {kb.get('name')}" for kb in available_kbs if kb.get("id")]
        if lines:
            kbs_text = "可用知识库（供绑定参考）：\n" + "\n".join(lines)

    prompt = _GENERATION_PROMPT.format(
        available_kbs=kbs_text or "（无可绑定知识库）",
        requirement=requirement[:2000],
    )

    llm = get_llm_for(TASK_SKILL_GENERATE)
    if llm is None:
        logger.warning("skill_generator: LLM 不可用，返回兜底草稿")
        return _fallback_draft(requirement)

    raw = None
    try:
        # 第 1 级：严格解析（剥 markdown 代码块 + json.loads）
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        text = getattr(response, "content", "") or ""
        raw = parse_json_llm_output(text)

        # 第 2 级：宽松提取（前缀/后缀文本中第一个括号平衡的 JSON 对象）
        if raw is None:
            raw = _extract_json_object(text)

        # 第 3 级：简化纠正重试（短 prompt 强制只输出 JSON）
        if raw is None:
            retry_prompt = _RETRY_PROMPT.format(
                requirement=requirement[:500],
                bad_output=(text or "")[:800],
            )
            try:
                resp2 = await llm.ainvoke([HumanMessage(content=retry_prompt)])
                text2 = getattr(resp2, "content", "") or ""
                raw = parse_json_llm_output(text2)
                if raw is None:
                    raw = _extract_json_object(text2)
            except Exception as e2:
                logger.warning(f"skill_generator: 纠正重试失败: {e2}")

        if not isinstance(raw, dict):
            logger.warning("skill_generator: LLM 输出非 JSON 对象，返回兜底草稿")
            return _fallback_draft(requirement)

        draft = _normalize_skill_draft(raw, requirement)
        return {"skill": draft, "fallback": False, "message": None}
    except Exception as e:
        logger.warning(f"skill_generator: LLM 生成失败，返回兜底草稿: {e}")
        return _fallback_draft(requirement)
