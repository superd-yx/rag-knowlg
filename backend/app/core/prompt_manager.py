"""
Prompt 模板管理器

职责：
- 从 OpsConfig 表读取 prompt 模板（category='prompt'）
- 未配置时返回代码内置默认值（DEFAULT_PROMPTS）
- 用 Jinja2 渲染模板，校验必需变量
- 60 秒内存缓存避免每次 LLM 调用都查 DB
- 提供 reload() 清空缓存

设计参考：
- LangChain PromptTemplate：Jinja2 语法 + input_variables 校验
- Dify 提示词编排：模板 + 变量 + 预览
"""
import asyncio
import time
from typing import Any

from jinja2 import Environment, StrictUndefined, TemplateSyntaxError, meta

from app.core.logging import logger

# Jinja2 环境：不转义 HTML，未定义变量直接报错
_jinja_env = Environment(
    autoescape=False,
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
)

# 缓存 TTL
_CACHE_TTL_SEC = 60

# 6 个 prompt 的元数据定义
PROMPT_DEFINITIONS = {
    "rag_main": {
        "name": "RAG 主回答",
        "description": "RAG 检索后 LLM 生成主回答的 prompt 模板。包含参考文档、附件、历史对话、用户问题。",
        "required_vars": ["query", "context_text", "instruction"],
        "optional_vars": ["attachment_section", "history_section", "entity_mismatch_warning"],
    },
    "chitchat": {
        "name": "闲聊回复",
        "description": "闲聊意图下的回复 prompt，不走 RAG context。",
        "required_vars": ["query"],
        "optional_vars": ["history_text"],
    },
    "intent_classify": {
        "name": "意图分类",
        "description": "用户查询意图分类 prompt，输出 knowledge_qa/chitchat/data_query/calculation/other 标签。",
        "required_vars": ["query"],
        "optional_vars": ["history_text"],
    },
    "query_rewrite": {
        "name": "查询改写",
        "description": "根据对话历史改写用户查询为完整独立查询的 prompt（user prompt 部分）。",
        "required_vars": ["query"],
        "optional_vars": ["history_text"],
    },
    "container_diagnose": {
        "name": "容器日志诊断",
        "description": "容器故障时拉取日志让 LLM 诊断的系统 prompt。",
        "required_vars": ["service_name"],
        "optional_vars": [],
    },
    "trace_diagnose": {
        "name": "Trace 节点诊断",
        "description": "对话链路节点失败时让 LLM 诊断的系统 prompt。",
        "required_vars": ["node_name"],
        "optional_vars": [],
    },
}


# 6 个 prompt 的代码内置默认模板（Jinja2 语法）
# 语义与改造前硬编码 prompt 保持一致；仅把 {var} 替换为 {{ var }}
DEFAULT_PROMPTS: dict[str, str] = {
    # 1. RAG 主回答（提取自 generator.py 原 _build_prompt）
    # 注意：块顺序与 Ollama 的截断方向强相关。
    # Ollama 在 prompt 超出 num_ctx 时从**开头**截断、保留尾部，
    # 因此低价值内容（历史对话）放在前面，把参考文档、附件、用户问题、
    # 回答指令依次推向尾部，确保高价值内容最后被丢弃。勿随意调整顺序。
    "rag_main": """你是企业知识库助手，请基于以下资料回答用户问题。
{{ history_section }}
参考文档：
{{ context_text }}
{{ attachment_section }}
{{ entity_mismatch_warning }}
用户【新问题】：{{ query }}

{{ instruction }}""",
    # 2. 闲聊回复（提取自 generator.py 原 _build_chitchat_prompt）
    "chitchat": """你是企业知识库助手。对于闲聊问题，请按以下要求回复：

1. 先直接回应用户的闲聊（如果是天气/时间等你无法获取的信息，坦诚说明你无法查询）
2. 简要介绍你能提供的功能（如：制造业知识问答、设备维护规程查询、工艺流程咨询等）
3. 回复要简短友好（不超过 150 字），引导用户提出知识库相关问题

历史对话：
{{ history_text }}

用户问题：{{ query }}

回复：""",
    # 3. 意图分类（提取自 intent.py 原 _build_classify_prompt）
    "intent_classify": """你是企业知识库助手的意图分类器。请将用户查询分类为以下意图之一，仅输出标签：

- knowledge_qa: 知识问答（询问制造业专业知识，如设备维护、工艺流程、操作规程、故障诊断、安全生产等）
- chitchat: 闲聊（与企业知识库无关的所有话题）
- data_query: 数据查询（统计、数量、排名、列表展示等）
- calculation: 计算推理（数学计算、公式求值、百分比等）
- other: 其他

chitchat 判定原则（重要）：
只要用户询问的不是制造业专业知识，都归为 chitchat。包括但不限于：
- 问候/感谢/告别（你好、谢谢、再见）
- 天气/时间/日期（今天天气、几点了、今天星期几）
- 娱乐/生活（讲笑话、讲故事、猜谜语、你吃饭了吗）
- 情感/个人（你喜欢什么、你有女朋友吗、你累不累）
- 新闻/体育/政治/明星/股市/电影/音乐等外部话题
- 文学创作（写诗、写小说、写作文）
- 关于助手自身的问题（你是谁、你能做什么）

示例：
- "数控机床维护规程" → knowledge_qa
- "主轴轴承温度标准" → knowledge_qa
- "今天天气如何" → chitchat
- "讲个笑话" → chitchat
- "NBA总决赛谁赢了" → chitchat
- "今天股市怎么样" → chitchat
- "帮我写一首诗" → chitchat
- "推荐一部电影" → chitchat
- "统计设备故障次数" → data_query
- "计算 25*4" → calculation

对话历史：
{{ history_text }}

用户查询：{{ query }}

意图标签：""",
    # 4. 查询改写（提取自 query_rewrite.py 原 _build_rewrite_prompt，仅 user prompt）
    "query_rewrite": """对话历史：
{{ history_text }}

最新问题：{{ query }}

改写后的完整查询：""",
    # 5. 容器日志诊断（提取自 ops.py diagnose_service 的 system_prompt）
    #    原硬编码未引用 service_name，此处自然引入以支撑配置化变量校验
    "container_diagnose": """你是一位资深的 DevOps 工程师和系统排障专家，正在诊断服务：{{ service_name }}。
请基于提供的服务容器日志，分析可能存在的问题，并给出处理建议。
输出请使用 Markdown 格式，包含以下章节：
## 问题摘要
（简明扼要描述日志中暴露的核心问题，2-3 句话）

## 关键错误日志
（引用 1-3 条最关键的错误/警告日志原文，用 ``` 包裹）

## 可能原因
（分点列出可能的原因，每点 1 句话）

## 处理建议
（分点列出可执行的处理步骤，按优先级排序）

## 预防措施
（可选，1-2 条预防同类问题的建议）""",
    # 6. Trace 节点诊断（提取自 ops.py diagnose_trace_node 的 system_prompt）
    #    原硬编码未引用 node_name，此处自然引入以支撑配置化变量校验
    "trace_diagnose": """你是一位资深的 RAG 系统排障专家，正在诊断节点：{{ node_name }}。
请基于提供的对话链路追踪节点信息，分析该节点失败的可能原因，并给出处理建议。
输出请使用 Markdown 格式，包含以下章节：
## 节点信息
（节点名称、状态、耗时等）

## 错误详情
（引用错误信息原文）

## 可能原因
（分点列出可能的原因，每点 1 句话）

## 处理建议
（分点列出可执行的处理步骤，按优先级排序）

## 上下游影响
（分析上下游节点的状态，判断故障范围）

## 预防措施
（1-2 条预防同类问题的建议）""",
}


class PromptManager:
    """Prompt 模板管理器单例"""

    def __init__(self):
        self._cache: dict[str, tuple[str, float]] = {}  # key -> (template, fetched_at)
        self._lock = asyncio.Lock()

    def _get_default_template(self, name: str) -> str:
        """从代码内置 DEFAULT_PROMPTS 取默认模板"""
        return DEFAULT_PROMPTS.get(name, "")

    async def get_prompt(self, name: str) -> str:
        """从 OpsConfig 表读取 prompt 模板，未配置时返回默认值。

        带 60 秒内存缓存。
        """
        # 检查缓存
        cached = self._cache.get(name)
        if cached:
            template, fetched_at = cached
            if time.time() - fetched_at < _CACHE_TTL_SEC:
                return template

        # 查 DB
        async with self._lock:
            # double-check
            cached = self._cache.get(name)
            if cached and time.time() - cached[1] < _CACHE_TTL_SEC:
                return cached[0]

            template = await self._fetch_from_db(name)
            self._cache[name] = (template, time.time())
            return template

    async def _fetch_from_db(self, name: str) -> str:
        """从 ops_config 表查询 prompt 模板"""
        try:
            from sqlalchemy import and_, select

            from app.core.database import async_session_factory
            from app.models.ops import OpsConfig

            async with async_session_factory() as db:
                row = (
                    await db.execute(
                        select(OpsConfig).where(
                            and_(OpsConfig.category == "prompt", OpsConfig.key == name)
                        )
                    )
                ).scalar_one_or_none()
                if row and row.value and "template" in row.value:
                    return row.value["template"]
        except Exception as e:
            logger.warning(f"读取 prompt 模板失败 {name}: {e}, 使用默认值")
        return self._get_default_template(name)

    async def render_prompt(self, name: str, variables: dict[str, Any]) -> str:
        """渲染 prompt 模板

        - 用 Jinja2 渲染
        - 校验必需变量
        - 缺失变量抛 ValueError
        """
        template_str = await self.get_prompt(name)

        # 校验语法
        try:
            ast = _jinja_env.parse(template_str)
        except TemplateSyntaxError as e:
            logger.error(f"prompt 模板 {name} 语法错误: {e}")
            # 语法错误时回退到默认模板
            template_str = self._get_default_template(name)
            ast = _jinja_env.parse(template_str)

        # 校验必需变量
        required = PROMPT_DEFINITIONS.get(name, {}).get("required_vars", [])
        missing = [v for v in required if v not in variables]
        if missing:
            raise ValueError(f"prompt {name} 缺失必需变量: {missing}")

        # 渲染（可选变量未传时用空字符串兜底，避免 StrictUndefined 报错）
        referenced = meta.find_undeclared_variables(ast)
        render_vars = {k: "" for k in referenced}
        render_vars.update(variables)

        template = _jinja_env.from_string(template_str)
        return template.render(**render_vars)

    def reload(self):
        """清空缓存，下次 get_prompt 时重新查 DB"""
        self._cache.clear()
        logger.info("PromptManager 缓存已清空")

    def validate_template(self, name: str, template_str: str) -> dict[str, Any]:
        """校验模板语法 + 必需变量引用（供 API 调用）

        返回 {"valid": bool, "error": str | None, "referenced_vars": list}
        """
        try:
            ast = _jinja_env.parse(template_str)
        except TemplateSyntaxError as e:
            return {"valid": False, "error": f"语法错误（行 {e.lineno}）: {e.message}", "referenced_vars": []}

        referenced = meta.find_undeclared_variables(ast)
        required = PROMPT_DEFINITIONS.get(name, {}).get("required_vars", [])
        missing_refs = [v for v in required if v not in referenced]
        if missing_refs:
            return {
                "valid": False,
                "error": f"模板未引用必需变量: {missing_refs}",
                "referenced_vars": sorted(referenced),
            }

        return {"valid": True, "error": None, "referenced_vars": sorted(referenced)}


# 单例
prompt_manager = PromptManager()
