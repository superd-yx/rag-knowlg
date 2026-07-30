"""
技能执行引擎

职责：
1. Jinja2 沙箱渲染 prompt 模板（防注入）
2. RAG 检索（限定技能绑定的 KB）
3. LLM 流式/非流式生成（支持 skill 级 llm_config 覆盖）
4. SkillExecution 记录持久化（独立 session，避免生成器内 session 关闭问题）

被两处调用：
- skill.py API: skill_engine.execute(stream=False) → 返回完整结果
- chat.py 对话: skill_engine.execute_stream() → async generator yielding chunks
"""
import asyncio
import time
import uuid
from dataclasses import dataclass
from typing import Dict, Any, Optional, AsyncGenerator, List, Union

from jinja2.sandbox import SandboxedEnvironment
from sqlalchemy import select, func

from app.core.config import settings
from app.core.logging import logger
from app.core.database import async_session_factory
from app.models.skill import Skill, SkillExecution


# 沙箱 Jinja2 环境：禁用危险操作（如 __import__），未定义变量渲染为空
_jinja_env = SandboxedEnvironment(
    autoescape=False,
    trim_blocks=True,
    lstrip_blocks=True,
)


@dataclass
class SkillProgressEvent:
    """多文档处理进度事件（通过 execute_stream yield 传递给 chat.py）

    execute_stream yield Union[str, SkillProgressEvent]：
    - str: 文本 token，chat.py 发 SSE token 事件
    - SkillProgressEvent: 进度事件，chat.py 发 SSE progress 事件
    """
    completed: int   # 已完成文档数
    total: int       # 文档总数
    doc_name: str    # 最近完成的文档名
    status: str      # "started" | "completed" | "all_done"


class SkillEngine:
    """技能执行引擎（单例）"""

    def render_prompt(
        self,
        template_str: str,
        input_text: str,
        rag_context: str = "",
        params: Optional[Dict[str, Any]] = None,
    ) -> str:
        """渲染 Jinja2 prompt 模板

        可用变量：
        - input_text: 用户命令后的输入文本
        - rag_context: RAG 检索结果拼接的上下文（可能为空字符串）
        - params: 参数字典（来自 parameter_schema 默认值或用户输入）
        """
        try:
            template = _jinja_env.from_string(template_str)
            return template.render(
                input_text=input_text or "",
                rag_context=rag_context or "",
                params=params or {},
            )
        except Exception as e:
            logger.warning(f"技能 prompt 渲染失败: {e}, 模板: {template_str[:100]}...")
            # 渲染失败时降级：直接拼接 input_text
            return f"{{ rag_context }}\n\n{{ input_text }}".replace(
                "{{ rag_context }}", rag_context or ""
            ).replace("{{ input_text }}", input_text or "")

    def assemble_prompt_from_config(
        self,
        skill: Skill,
        input_text: str,
        rag_context: str = "",
        doc_text: str = "",
        doc_name: Optional[str] = None,
        doc_index: Optional[int] = None,
        total_docs: Optional[int] = None,
    ) -> Optional[str]:
        """从结构化 prompt_config 拼装优化 prompt（简单模式）

        prompt_config 结构：
        {
            "role": "企业知识库助手",                    # 角色定位
            "task": "总结文档核心要点，保留关键流程",     # 任务描述
            "output_format": "paragraph",               # paragraph/list/markdown/json
            "constraints": [                             # 约束条件列表
                "字数控制在 200 字以内",
                "保留原文术语",
                "禁止编造"
            ],
            "examples": [                                # 输出示例（可选）
                {"input": "...", "output": "..."}
            ]
        }

        返回 None 表示未配置 prompt_config，调用方应回退到 prompt_template。
        """
        cfg = getattr(skill, "prompt_config", None) or {}
        if not cfg or not isinstance(cfg, dict):
            return None
        # 至少要有 role 或 task 才认为是有效配置
        if not cfg.get("role") and not cfg.get("task"):
            return None

        role = cfg.get("role", "企业知识库助手").strip()
        task = (cfg.get("task") or "").strip()
        output_format = cfg.get("output_format", "paragraph")
        constraints = cfg.get("constraints") or []
        # 兼容字符串形式（用户可能直接写成字符串而非列表）
        if isinstance(constraints, str):
            constraints = [c.strip() for c in constraints.split("\n") if c.strip()]
        constraints = [c for c in constraints if c]
        examples = cfg.get("examples") or []

        # 输出格式映射
        format_desc = {
            "paragraph": "完整段落（不要使用列表、编号、小标题）",
            "list": "条目列表（每条一行，带编号）",
            "markdown": "Markdown 格式（可使用标题、列表、加粗）",
            "json": "JSON 对象（必须是合法 JSON，不要输出其他内容）",
        }.get(output_format, "完整段落")

        # 拼装各段
        parts: List[str] = []
        parts.append(f"你是{role}。")

        if task:
            parts.append(f"\n任务：{task}")

        # 多文档上下文（_build_single_doc_prompt 调用时传入）
        if doc_name and doc_index and total_docs:
            parts.append(
                f"\n当前处理文档：「{doc_name}」（第 {doc_index}/{total_docs} 个）"
                f"，请仅针对这一个文档执行任务。"
            )

        parts.append(f"\n输出格式：{format_desc}")

        if constraints:
            parts.append("\n约束：")
            for c in constraints:
                parts.append(f"- {c}")

        # 文档内容（多文档模式下传入）
        if doc_text:
            truncated = doc_text[:4000]
            if len(doc_text) > 4000:
                truncated += "\n...(文档内容已截断)"
            parts.append(f"\n## 文档内容\n{truncated}")

        # RAG 上下文（单文档模式或技能 enable_rag 时传入）
        if rag_context:
            parts.append(f"\n## 知识库参考\n{rag_context}")

        # 用户需求
        parts.append(f"\n## 用户需求\n{input_text}")

        # 示例
        if examples and isinstance(examples, list):
            parts.append("\n## 示例")
            for ex in examples[:2]:  # 最多 2 个示例
                if isinstance(ex, dict):
                    ex_in = ex.get("input", "")
                    ex_out = ex.get("output", "")
                    parts.append(f"输入：{ex_in}")
                    parts.append(f"输出：{ex_out}")

        # ===== SKILL_TEMPLATE.md 扩展段（仅当对应字段存在时追加）=====

        # 执行步骤（execution_steps）
        execution_steps = cfg.get("execution_steps") or []
        if isinstance(execution_steps, list) and execution_steps:
            parts.append("\n## 执行步骤")
            for step in execution_steps:
                if not isinstance(step, dict):
                    continue
                step_no = step.get("step_no", "")
                step_name = step.get("name", "")
                step_action = step.get("action", "")
                step_params = step.get("params", "")
                step_checkpoint = step.get("checkpoint", "")
                step_safety = step.get("safety", "")
                step_error = step.get("error_code", "")

                line = f"步骤 {step_no}：{step_name}"
                if step_action:
                    line += f" — {step_action}"
                if step_params:
                    line += f"（参数：{step_params}）"
                parts.append(line)
                if step_checkpoint:
                    parts.append(f"  检查点：{step_checkpoint}")
                if step_safety:
                    parts.append(f"  安全/合规：{step_safety}")
                if step_error:
                    parts.append(f"  错误码：{step_error}")

        # 输出规范（output_spec）
        output_spec = cfg.get("output_spec") or {}
        if isinstance(output_spec, dict) and output_spec:
            spec_format = output_spec.get("format", "")
            spec_template = output_spec.get("template", "")
            required_fields = output_spec.get("required_fields") or []
            if spec_format or spec_template or required_fields:
                parts.append("\n## 输出规范")
                if spec_format:
                    format_map = {
                        "paragraph": "完整段落",
                        "list": "条目列表",
                        "markdown": "Markdown 格式",
                        "json": "JSON 对象",
                    }
                    parts.append(f"输出格式：{format_map.get(spec_format, spec_format)}")
                if required_fields:
                    parts.append(f"必含字段：{', '.join(required_fields)}")
                if spec_template:
                    parts.append(f"文档结构：\n{spec_template}")

        # 后续要求（follow_up）
        follow_up = cfg.get("follow_up") or {}
        if isinstance(follow_up, dict):
            mandatory_actions = follow_up.get("mandatory_actions") or []
            if isinstance(mandatory_actions, str):
                mandatory_actions = [mandatory_actions]
            if mandatory_actions:
                parts.append("\n## 后续要求")
                for action in mandatory_actions:
                    if action:
                        parts.append(f"- {action}")

        parts.append(
            "\n请直接输出结果，不要添加额外说明、前缀或文档标题。"
        )

        return "\n".join(parts)

    async def _retrieve_rag_context(
        self,
        skill: Skill,
        input_text: str,
        user_context: Dict[str, Any],
    ) -> str:
        """RAG 检索：仅在技能绑定的 KB 中检索

        策略：
        1. 调用 HybridRetriever.retrieve()（带 user_context 权限过滤）
        2. 过滤仅保留 skill.kb_ids 中的结果
        3. 拼接为上下文文本
        """
        if not skill.enable_rag or not skill.kb_ids:
            return ""

        try:
            from app.rag.retriever import HybridRetriever
            retriever = HybridRetriever()

            # 构造 user_context（若上游未传则从 current_user 构造）
            ctx = user_context or {}
            user_context_for_retriever = {
                "user_id": ctx.get("user_id"),
                "tenant_id": ctx.get("tenant_id"),
                "role": ctx.get("role"),
                "kb_memberships": ctx.get("kb_memberships") or {},
            }

            retrieved = await retriever.retrieve(
                input_text,
                top_k=5,
                use_vector=True,
                use_keyword=True,
                user_context=user_context_for_retriever,
            )

            # 过滤仅保留绑定的 KB
            kb_id_set = {str(kid) for kid in skill.kb_ids}
            filtered = [
                r for r in retrieved
                if str(r.get("knowledge_base_id") or r.get("kb_id") or "") in kb_id_set
            ]

            if not filtered:
                return ""

            # 拼接上下文
            parts = []
            for i, r in enumerate(filtered, 1):
                content = r.get("content") or ""
                title = r.get("title") or r.get("item_title") or ""
                source = f"（来源：{title}）" if title else ""
                parts.append(f"[{i}]{source}\n{content}")
            return "\n\n".join(parts)

        except asyncio.TimeoutError:
            logger.warning(f"技能 RAG 检索超时: {skill.skill_name}")
            return ""
        except Exception as e:
            logger.warning(f"技能 RAG 检索失败: {skill.skill_name}, error: {e}")
            return ""

    def _augment_context(
        self,
        rag_context: str,
        attachment_texts: Optional[List[str]] = None,
        knowledge_texts: Optional[List[str]] = None,
    ) -> str:
        """在 RAG 检索结果之后追加附件与知识条目上下文段

        - 附件段标注 [附件 N]，多附件时添加"需全部处理"引导语
        - 知识条目段标注 [知识条目 N]，多条目时添加"需全部处理"引导语
        - 空文本跳过，非空才拼接
        """
        context = rag_context or ""

        if attachment_texts:
            valid = [t for t in attachment_texts if t]
            if valid:
                if len(valid) > 1:
                    header = f"以下共有 {len(valid)} 个附件，请逐一处理所有附件内容，不要遗漏："
                else:
                    header = "附件内容："
                section = header + "\n\n" + "\n\n".join(
                    f"===== 附件 {i+1} =====\n{text}" for i, text in enumerate(valid)
                )
                context = (context + "\n\n" if context else "") + section

        if knowledge_texts:
            valid = [t for t in knowledge_texts if t]
            if valid:
                if len(valid) > 1:
                    header = f"以下共有 {len(valid)} 个知识条目文档，请逐一处理所有文档内容，不要遗漏任何一个："
                else:
                    header = "知识条目内容："
                section = header + "\n\n" + "\n\n".join(
                    f"===== 知识条目 {i+1} =====\n{text}" for i, text in enumerate(valid)
                )
                context = (context + "\n\n" if context else "") + section

        return context

    def _build_llm(self, skill: Skill):
        """构建 LLM 客户端（使用 skill.llm_config 覆盖全局配置）"""
        from app.rag.generator import generator
        from langchain_core.messages import HumanMessage

        if generator._llm is None:
            return None, HumanMessage

        llm = generator._llm
        llm_config = skill.llm_config or {}
        if llm_config:
            update = {}
            if "temperature" in llm_config:
                update["temperature"] = llm_config["temperature"]
            if "max_tokens" in llm_config:
                update["max_tokens"] = llm_config["max_tokens"]
            if "top_p" in llm_config:
                update["top_p"] = llm_config["top_p"]
            if update:
                try:
                    llm = llm.model_copy(update=update)
                except Exception as e:
                    logger.warning(f"LLM 配置覆盖失败，使用默认配置: {e}")
                    llm = generator._llm
        return llm, HumanMessage

    @staticmethod
    def _extract_word_limit(skill: Optional["Skill"], user_input: str) -> Optional[int]:
        """从用户输入和技能约束中提取字数限制

        优先级：
        1. 用户输入中的字数要求（如「200字以内」「150字」）
        2. 技能 prompt_config.constraints 中的字数约束（如「字数在150字以内」）

        小模型对 prompt 中字数约束的遵循能力很弱，需要后置硬性压缩兜底。
        此方法确保技能约束中的字数限制也能触发 _compress_to_limit。
        """
        import re

        # 1. 优先从用户输入提取
        match = re.search(r'(\d+)\s*字', user_input or "")
        if match:
            return int(match.group(1))

        # 2. 从技能约束提取
        if skill:
            cfg = getattr(skill, "prompt_config", None) or {}
            if isinstance(cfg, dict):
                constraints = cfg.get("constraints") or []
                if isinstance(constraints, str):
                    constraints = [constraints]
                for c in constraints:
                    if not isinstance(c, str):
                        continue
                    m = re.search(r'(\d+)\s*字', c)
                    if m:
                        return int(m.group(1))

        return None

    # ==================== SKILL_TEMPLATE.md 扩展：触发校验/参数校验/输出格式化 ====================

    @staticmethod
    def _validate_trigger(skill: Optional["Skill"], input_text: str) -> tuple:
        """校验触发条件（SKILL_TEMPLATE.md 第一章）

        检查拒绝场景和必填参数。
        关键词匹配不用于自动触发（保持 /command + UI 选择），仅做信息记录。

        返回 (passed: bool, reason: str)：
        - passed=True, reason="" 表示通过
        - passed=False, reason="拒绝原因" 表示拒绝
        """
        if not skill:
            return True, ""

        cfg = getattr(skill, "prompt_config", None) or {}
        if not isinstance(cfg, dict):
            return True, ""

        trigger = cfg.get("trigger") or {}
        if not isinstance(trigger, dict):
            return True, ""

        # 1. 检查拒绝场景（rejection_scenarios）
        # 拒绝场景是描述性文本列表，通过关键词匹配检测
        rejection_scenarios = trigger.get("rejection_scenarios") or []
        if isinstance(rejection_scenarios, str):
            rejection_scenarios = [rejection_scenarios]
        if rejection_scenarios and input_text:
            for scenario in rejection_scenarios:
                if not isinstance(scenario, str) or not scenario:
                    continue
                # 提取拒绝场景中的关键词进行匹配
                # 如"未提供流程名称或工艺参数"→检查输入是否缺少流程名称
                if "未提供" in scenario or "缺少" in scenario:
                    # 提取需要检查的关键词
                    keywords = []
                    for part in scenario.replace("未提供", "").replace("缺少", "").split("或"):
                        part = part.strip().strip("，。、")
                        if part and len(part) <= 20:
                            keywords.append(part)
                    # 如果输入中不包含任何关键词，且场景描述包含"未提供"，则拒绝
                    if keywords and not any(kw in input_text for kw in keywords):
                        return False, scenario

        # 2. 检查必填参数（required_params）
        required_params = trigger.get("required_params") or []
        if isinstance(required_params, str):
            required_params = [required_params]
        if required_params:
            # 从 input_params 或 input_text 中检查必填参数
            for param in required_params:
                if not isinstance(param, str) or not param:
                    continue
                # 简化检查：参数名是否出现在输入中
                if param not in (input_text or ""):
                    return False, f"缺少必填参数: {param}"

        return True, ""

    @staticmethod
    def _validate_input_params(
        skill: Optional["Skill"],
        input_text: str,
        params: Optional[Dict[str, Any]] = None,
    ) -> List[str]:
        """校验输入参数（SKILL_TEMPLATE.md 第二章）

        遍历 input_params 定义，对每个参数应用 validation.rule。
        支持的规则格式：
        - max_length:N — 字符串最大长度
        - min_length:N — 字符串最小长度
        - regex:PATTERN — 正则匹配
        - range:MIN,MAX — 数值范围

        返回错误消息列表（空列表表示全部通过）。
        """
        if not skill:
            return []

        cfg = getattr(skill, "prompt_config", None) or {}
        if not isinstance(cfg, dict):
            return []

        input_params_def = cfg.get("input_params") or []
        if not isinstance(input_params_def, list) or not input_params_def:
            return []

        errors = []
        params = params or {}
        import re

        for param_def in input_params_def:
            if not isinstance(param_def, dict):
                continue
            name = param_def.get("name", "")
            label = param_def.get("label", name)
            required = param_def.get("required", False)
            validation = param_def.get("validation") or {}
            rule = validation.get("rule", "") if isinstance(validation, dict) else ""
            error_msg = validation.get("error_msg", "") if isinstance(validation, dict) else ""

            # 获取参数值：优先从 params dict，回退到 input_text
            value = params.get(name) if params else None
            if value is None and input_text:
                # 简化：将整个 input_text 作为该参数的值
                value = input_text

            # 必填检查
            if required and (value is None or str(value).strip() == ""):
                errors.append(error_msg or f"{label}为必填项")
                continue

            if value is None or not rule:
                continue

            str_value = str(value)

            # 应用校验规则
            try:
                if rule.startswith("max_length:"):
                    n = int(rule.split(":")[1])
                    if len(str_value) > n:
                        errors.append(error_msg or f"{label}不超过{n}字符")

                elif rule.startswith("min_length:"):
                    n = int(rule.split(":")[1])
                    if len(str_value) < n:
                        errors.append(error_msg or f"{label}不少于{n}字符")

                elif rule.startswith("regex:"):
                    pattern = rule[6:]
                    if not re.search(pattern, str_value):
                        errors.append(error_msg or f"{label}格式不正确")

                elif rule.startswith("range:"):
                    parts = rule[6:].split(",")
                    if len(parts) == 2:
                        min_val, max_val = float(parts[0]), float(parts[1])
                        try:
                            num_val = float(str_value)
                            if num_val < min_val or num_val > max_val:
                                errors.append(error_msg or f"{label}应在{min_val}~{max_val}之间")
                        except ValueError:
                            errors.append(error_msg or f"{label}必须是数值")

            except (ValueError, IndexError):
                # 规则解析失败，跳过校验
                pass

        return errors

    @staticmethod
    def _format_output(skill: Optional["Skill"], output_text: str) -> str:
        """格式化输出（SKILL_TEMPLATE.md 第四章+后续要求）

        - 若 follow_up.mandatory_actions 存在，在输出末尾追加「后续要求」提示
        - 若 output_spec.template 存在，尝试套用模板（最佳努力，失败则原样返回）

        返回格式化后的输出文本。
        """
        if not skill or not output_text:
            return output_text

        cfg = getattr(skill, "prompt_config", None) or {}
        if not isinstance(cfg, dict):
            return output_text

        result = output_text

        # 追加后续要求
        follow_up = cfg.get("follow_up") or {}
        if isinstance(follow_up, dict):
            mandatory_actions = follow_up.get("mandatory_actions") or []
            if isinstance(mandatory_actions, str):
                mandatory_actions = [mandatory_actions]
            if mandatory_actions:
                actions_text = "\n".join(f"⚠️ {a}" for a in mandatory_actions if a)
                result = result.rstrip() + "\n\n---\n**后续要求：**\n" + actions_text

        return result

    def _build_single_doc_prompt(
        self,
        skill: Skill,
        user_input: str,
        doc_text: str,
        doc_index: int,
        total_docs: int,
        doc_name: Optional[str] = None,
    ) -> str:
        """为单个文档构建独立的 prompt（多文档 map 阶段使用）

        优先级：
        1. 若 skill.prompt_config 非空，用 assemble_prompt_from_config 拼装（简单模式）
        2. 否则用硬编码结构化指令（专业模式 fallback，含字数强化）

        针对小模型指令遵循弱的问题：
        - 明确要求"完整段落摘要"，禁止列表化输出
        - 字数限制改为"接近 N 字"而非"以内"，避免过度压缩
        - 设定字数区间（下限 80% × limit，上限 limit），引导合理长度
        """
        import re

        doc_label = doc_name or f"文档 {doc_index}"

        # 提取字数限制：优先从用户输入，其次从技能约束（prompt_config.constraints）
        limit_val = self._extract_word_limit(skill, user_input)
        if limit_val:
            lower_bound = max(int(limit_val * 0.8), 30)
            limit_instruction = (
                f"\n\n**【字数要求 - 极其重要】**"
                f"摘要长度必须接近 {limit_val} 字（{lower_bound}~{limit_val} 字）。"
                f"- 不要低于 {lower_bound} 字：过短的摘要会丢失关键信息"
                f"- 不要超过 {limit_val} 字：超长将被压缩"
                f"- 必须是完整段落，不要使用列表、编号、小标题"
                f"- 保留文档的核心信息、关键流程、重要参数"
            )
        else:
            limit_instruction = ""

        # 优先用 prompt_config 拼装（简单模式）
        assembled = self.assemble_prompt_from_config(
            skill=skill,
            input_text=user_input,
            rag_context="",
            doc_text=doc_text,
            doc_name=doc_label,
            doc_index=doc_index,
            total_docs=total_docs,
        )
        if assembled:
            # prompt_config 已包含任务/约束，追加字数强化指令（若有）
            return assembled + limit_instruction

        # fallback：硬编码结构化指令
        truncated = doc_text[:4000]
        if len(doc_text) > 4000:
            truncated += "\n...(文档内容已截断)"

        return (
            f"你是企业知识库助手。现在有 {total_docs} 个文档需要处理，"
            f"当前处理的是「{doc_label}」（第 {doc_index}/{total_docs} 个）。"
            f"请仅针对这一个文档执行用户需求。"
            f"{limit_instruction}\n\n"
            f"## 文档内容：{doc_label}\n{truncated}\n\n"
            f"## 用户需求\n{user_input}\n\n"
            f"请严格按用户需求输出这一个文档的结果。"
            f"输出格式：直接输出完整段落的摘要，不要添加额外说明、前缀或文档标题。"
        )

    async def _compress_to_limit(
        self,
        llm,
        text: str,
        user_input: str,
        skill: Optional["Skill"] = None,
    ) -> str:
        """如果文本超过字数限制，用 LLM 做异步压缩（最多 2 轮）；仍超长则硬截断

        针对小模型指令遵循弱的问题：
        1. prompt 用明确的角色/指令/输入/输出边界标记，避免模型把描述性语句当作输出
        2. 压缩后验证字数，仍超长则再压一次（最多 2 轮）
        3. 压缩目标改为"接近 N 字"而非"越短越好"，避免过度压缩
        4. 最终兜底硬截断，保证输出严格 ≤ word_limit

        字数限制来源：优先 user_input 中的明确要求，其次 skill.prompt_config.constraints。
        """
        import re

        word_limit = self._extract_word_limit(skill, user_input) if skill else None
        if not word_limit:
            # skill 为空或约束中无字数限制时，回退到仅从 user_input 提取
            word_limit_match = re.search(r'(\d+)\s*字', user_input)
            if not word_limit_match:
                return text
            word_limit = int(word_limit_match.group(1))

        lower_bound = max(int(word_limit * 0.7), 30)  # 下限 70%，最少 30 字

        def _char_count(s: str) -> int:
            return len(re.sub(r'\s', '', s))

        def _hard_truncate(s: str) -> str:
            cc = _char_count(s)
            if cc <= word_limit:
                return s
            # 按字符数截断到 word_limit，保留完整内容
            truncated = s[:word_limit].rstrip()
            return truncated + "..."

        current = text
        for round_idx in range(2):  # 最多 2 轮压缩
            cc = _char_count(current)
            if cc <= word_limit:
                return current

            # 强化 prompt：明确目标字数区间，避免过度压缩
            # 注意：f-string 内避免使用双引号（Python 3.11 不允许与外层相同），
            # 引导语示例用「」书名号包裹
            compress_prompt = (
                f"你是文本压缩助手。\n"
                f"任务：将下方【待压缩文本】压缩到接近 {word_limit} 字（{lower_bound}~{word_limit} 字，不含空格）。\n"
                f"要求：\n"
                f"- 保留核心信息、关键流程、重要参数\n"
                f"- 必须是完整段落，不要使用列表、编号、小标题\n"
                f"- 不要低于 {lower_bound} 字：过短会丢失关键信息\n"
                f"- 直接输出压缩后的文本，不要任何前缀、说明、解释\n"
                f"- 不要复述任务描述\n"
                f"- 不要输出「以下是压缩后的文本」等引导语\n\n"
                f"【待压缩文本开始】\n{current}\n【待压缩文本结束】\n\n"
                f"压缩结果："
            )
            try:
                from langchain_core.messages import HumanMessage as _HM
                response = await llm.ainvoke([_HM(content=compress_prompt)])
                compressed = getattr(response, "content", "") or ""
                if compressed and _char_count(compressed) < cc:
                    # 至少要变短才算有效压缩
                    current = compressed
                else:
                    # LLM 返回无效或更长，直接硬截断
                    return _hard_truncate(current)
            except Exception as e:
                logger.warning(f"字数压缩失败 (round {round_idx+1}): {e}")
                return _hard_truncate(current)

        # 2 轮后仍超长，硬截断兜底
        return _hard_truncate(current)

    async def _process_single_doc(
        self,
        llm,
        skill: Skill,
        user_input: str,
        doc_text: str,
        doc_index: int,
        total_docs: int,
        doc_name: Optional[str],
        semaphore: asyncio.Semaphore,
    ) -> tuple:
        """处理单个文档（ainvoke + 字数压缩），受 semaphore 限流

        返回 (0-based-idx, doc_name, summary)
        """
        import re as _re
        async with semaphore:
            doc_prompt = self._build_single_doc_prompt(
                skill, user_input, doc_text, doc_index, total_docs, doc_name=doc_name
            )
            from langchain_core.messages import HumanMessage as _HM
            try:
                response = await llm.ainvoke([_HM(content=doc_prompt)])
                summary = getattr(response, "content", "") or ""
            except Exception as e:
                label = doc_name or f"文档 {doc_index}"
                logger.warning(f"{label} 处理失败: {e}")
                summary = f"[{label} 处理失败: {e}]"

            # 过短 summary 检测：可能是 LLM 复述标题或返回不完整
            label = doc_name or f"文档 {doc_index}"
            summary_cc = len(_re.sub(r'\s', '', summary))
            if summary_cc < 20 and not summary.startswith("["):
                logger.warning(f"{label} 摘要过短 ({summary_cc} 字): {summary[:50]}")

            has_word_limit = self._extract_word_limit(skill, user_input) is not None
            if has_word_limit and summary and not summary.startswith("["):
                summary = await self._compress_to_limit(llm, summary, user_input, skill=skill)

            return doc_index - 1, doc_name or f"文档 {doc_index}", summary

    async def _execute_multi_doc(
        self,
        skill: Skill,
        user_input: str,
        docs: List[str],
        params: Dict[str, Any],
        stream: bool = False,
        doc_names: Optional[List[str]] = None,
    ) -> tuple:
        """多文档并行执行：asyncio.gather + Semaphore 有界并行

        每篇文档独立调用 LLM 生成摘要，含字数限制时对每篇单独压缩。
        返回 (output_text, rendered_prompt_for_record)
        """
        llm, HumanMessage = self._build_llm(skill)
        if llm is None:
            return "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。", ""

        names = doc_names or [None] * len(docs)
        concurrency = min(settings.SKILL_MULTI_DOC_CONCURRENCY, len(docs))
        semaphore = asyncio.Semaphore(concurrency)

        tasks = [
            asyncio.create_task(
                self._process_single_doc(
                    llm, skill, user_input, doc, idx + 1, len(docs), names[idx], semaphore
                )
            )
            for idx, doc in enumerate(docs)
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        sections: List[str] = []
        for idx in range(len(docs)):
            result = results[idx]
            if isinstance(result, Exception):
                label = names[idx] or f"文档 {idx + 1}"
                logger.warning(f"{label} 处理失败: {result}")
                sections.append(f"## {label}\n\n[{label} 处理失败: {result}]")
            else:
                _, doc_name, summary = result
                sections.append(f"## {doc_name}\n\n{summary}")

        return "\n\n".join(sections), "[多文档并行执行]"

    async def execute(
        self,
        skill: Skill,
        input_text: str,
        input_params: Optional[Dict[str, Any]] = None,
        user_context: Optional[Dict[str, Any]] = None,
        session_id: Optional[uuid.UUID] = None,
        message_id: Optional[uuid.UUID] = None,
        stream: bool = False,
        attachment_texts: Optional[List[str]] = None,
        knowledge_texts: Optional[List[str]] = None,
        attachment_names: Optional[List[str]] = None,
        knowledge_names: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """非流式执行技能（API 直接调用）

        返回 dict: {output_text, duration_ms, tokens_used, execution_id}
        """
        start_time = time.time()
        params = input_params or {}

        # 0. 触发条件校验（SKILL_TEMPLATE.md 第一章）
        triggered, reason = self._validate_trigger(skill, input_text)
        if not triggered:
            return {
                "execution_id": "",
                "output_text": f"[技能拒绝执行] {reason}",
                "duration_ms": 0,
                "tokens_used": 0,
                "rag_context_used": False,
            }

        # 0.1 输入参数校验（SKILL_TEMPLATE.md 第二章）
        param_errors = self._validate_input_params(skill, input_text, params)
        if param_errors:
            error_text = "[参数校验失败]\n" + "\n".join(f"- {e}" for e in param_errors)
            return {
                "execution_id": "",
                "output_text": error_text,
                "duration_ms": 0,
                "tokens_used": 0,
                "rag_context_used": False,
            }

        # 1. RAG 检索（当用户已通过 # 引用知识条目或上传附件时，跳过 RAG 检索避免冗余干扰）
        has_explicit_context = bool(knowledge_texts or attachment_texts)
        if skill.enable_rag and not has_explicit_context:
            rag_context = await self._retrieve_rag_context(skill, input_text, user_context or {})
        else:
            rag_context = ""

        # 1.1 多文档分批处理：当有多个知识条目/附件时，对每个文档单独执行技能再合并
        # 避免 Qwen2.5-1.5B 小模型面对长 context 时的"首文档偏见"和"指令遵循弱"问题
        all_docs: List[str] = []
        all_names: List[str] = []
        if knowledge_texts:
            kn = knowledge_names or []
            for i, t in enumerate(knowledge_texts):
                if t:
                    all_docs.append(t)
                    all_names.append(kn[i] if i < len(kn) else None)
                else:
                    # 空 content 条目（未解析/解析失败），记录日志便于排查
                    skipped_name = kn[i] if i < len(kn) else f"index_{i}"
                    logger.warning(f"技能执行跳过空内容知识条目: {skipped_name}")
        if attachment_texts:
            an = attachment_names or []
            for i, t in enumerate(attachment_texts):
                if t:
                    all_docs.append(t)
                    all_names.append(an[i] if i < len(an) else None)

        if len(all_docs) > 1:
            # 多文档分批：逐文档执行技能，每篇独立压缩字数
            output_text, rendered_prompt = await self._execute_multi_doc(
                skill, input_text, all_docs, params, stream=False, doc_names=all_names
            )
            rag_context = ""  # 多文档模式下 context 已在 _execute_multi_doc 内处理
        else:
            # 单文档或无文档：走原逻辑
            rag_context = self._augment_context(rag_context, attachment_texts, knowledge_texts)
            # 优先使用 prompt_config 拼装（简单模式，含约束），
            # 否则回退到 Jinja2 模板渲染（专业模式）。
            assembled = self.assemble_prompt_from_config(
                skill=skill,
                input_text=input_text,
                rag_context=rag_context,
            )
            if assembled:
                rendered_prompt = assembled
            else:
                rendered_prompt = self.render_prompt(
                    skill.prompt_template, input_text, rag_context, params
                )

        # 3. 创建执行记录
        user_id = uuid.UUID(user_context["user_id"]) if user_context else None
        execution_id = uuid.uuid4()
        await self._create_execution_record(
            execution_id, skill.id, user_id, session_id, message_id,
            input_text, params, rendered_prompt,
        )

        # 4. LLM 生成（多文档模式已在 _execute_multi_doc 内完成，跳过）
        if len(all_docs) <= 1:
            output_text = ""
            try:
                llm, HumanMessage = self._build_llm(skill)
                if llm is None:
                    output_text = "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。"
                else:
                    from langchain_core.messages import HumanMessage as _HM
                    response = await llm.ainvoke([_HM(content=rendered_prompt)])
                    output_text = getattr(response, "content", "") or ""
                    # 字数约束压缩（与 execute_stream 保持一致）
                    word_limit = self._extract_word_limit(skill, input_text)
                    if word_limit and output_text:
                        output_text = await self._compress_to_limit(
                            llm, output_text, input_text, skill=skill
                        )
            except Exception as e:
                duration_ms = int((time.time() - start_time) * 1000)
                await self._update_execution_record(
                    execution_id, status="failed", error_message=str(e),
                    duration_ms=duration_ms,
                )
                raise

        duration_ms = int((time.time() - start_time) * 1000)
        # 输出格式化（追加后续要求等，SKILL_TEMPLATE.md 第四章）
        output_text = self._format_output(skill, output_text)
        await self._update_execution_record(
            execution_id, status="success", output_text=output_text,
            duration_ms=duration_ms, tokens_used=len(output_text),
        )
        await self._increment_usage_count(skill.id)

        return {
            "execution_id": str(execution_id),
            "output_text": output_text,
            "duration_ms": duration_ms,
            "tokens_used": len(output_text),
            "rag_context_used": bool(rag_context),
        }

    async def execute_stream(
        self,
        skill: Skill,
        input_text: str,
        input_params: Optional[Dict[str, Any]] = None,
        user_context: Optional[Dict[str, Any]] = None,
        session_id: Optional[uuid.UUID] = None,
        message_id: Optional[uuid.UUID] = None,
        attachment_texts: Optional[List[str]] = None,
        knowledge_texts: Optional[List[str]] = None,
        attachment_names: Optional[List[str]] = None,
        knowledge_names: Optional[List[str]] = None,
    ) -> AsyncGenerator[Union[str, SkillProgressEvent], None]:
        """流式执行技能（对话内 /skill_name 命令调用）

        yield Union[str, SkillProgressEvent]：
        - str: 文本 token
        - SkillProgressEvent: 多文档处理进度事件
        执行记录在流结束后持久化。
        """
        start_time = time.time()
        params = input_params or {}

        # 0. 触发条件校验（SKILL_TEMPLATE.md 第一章）
        triggered, reason = self._validate_trigger(skill, input_text)
        if not triggered:
            yield f"[技能拒绝执行] {reason}"
            return

        # 0.1 输入参数校验（SKILL_TEMPLATE.md 第二章）
        param_errors = self._validate_input_params(skill, input_text, params)
        if param_errors:
            yield "[参数校验失败]\n" + "\n".join(f"- {e}" for e in param_errors)
            return

        # 1. RAG 检索（当用户已通过 # 引用知识条目或上传附件时，跳过 RAG 检索避免冗余干扰）
        has_explicit_context = bool(knowledge_texts or attachment_texts)
        if skill.enable_rag and not has_explicit_context:
            rag_context = await self._retrieve_rag_context(skill, input_text, user_context or {})
        else:
            rag_context = ""

        # 1.1 多文档分批处理：当有多个知识条目/附件时，对每个文档单独执行技能再合并
        all_docs: List[str] = []
        all_names: List[str] = []
        if knowledge_texts:
            kn = knowledge_names or []
            for i, t in enumerate(knowledge_texts):
                if t:
                    all_docs.append(t)
                    all_names.append(kn[i] if i < len(kn) else None)
                else:
                    # 空 content 条目（未解析/解析失败），记录日志便于排查
                    skipped_name = kn[i] if i < len(kn) else f"index_{i}"
                    logger.warning(f"技能执行跳过空内容知识条目: {skipped_name}")
        if attachment_texts:
            an = attachment_names or []
            for i, t in enumerate(attachment_texts):
                if t:
                    all_docs.append(t)
                    all_names.append(an[i] if i < len(an) else None)

        # 3. 创建执行记录
        user_id = uuid.UUID(user_context["user_id"]) if user_context else None
        execution_id = uuid.uuid4()
        full_response = ""
        rendered_prompt = ""

        try:
            if len(all_docs) > 1:
                # 多文档并行：asyncio.Semaphore 有界并行 + asyncio.Queue 有序输出 + 进度事件
                llm, HumanMessage = self._build_llm(skill)
                if llm is None:
                    full_response = "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。"
                    rendered_prompt = ""
                    await self._create_execution_record(
                        execution_id, skill.id, user_id, session_id, message_id,
                        input_text, params, rendered_prompt,
                    )
                    yield full_response
                else:
                    rendered_prompt = "[多文档并行执行]"
                    await self._create_execution_record(
                        execution_id, skill.id, user_id, session_id, message_id,
                        input_text, params, rendered_prompt,
                    )

                    concurrency = min(settings.SKILL_MULTI_DOC_CONCURRENCY, len(all_docs))
                    semaphore = asyncio.Semaphore(concurrency)
                    queue: asyncio.Queue = asyncio.Queue()

                    async def _run_doc(idx: int, doc_text: str, doc_name: Optional[str]):
                        try:
                            result = await self._process_single_doc(
                                llm, skill, input_text, doc_text,
                                idx + 1, len(all_docs), doc_name, semaphore,
                            )
                            await queue.put(result)  # (0-based-idx, doc_name, summary)
                        except Exception as e:
                            label = doc_name or f"文档 {idx + 1}"
                            await queue.put((idx, label, f"[{label} 处理失败: {e}]"))

                    # 启动所有文档任务（并行，受 semaphore 限制）
                    tasks = [
                        asyncio.create_task(
                            _run_doc(i, doc, all_names[i] if i < len(all_names) else None)
                        )
                        for i, doc in enumerate(all_docs)
                    ]

                    # 立即发送 started 进度
                    yield SkillProgressEvent(
                        completed=0, total=len(all_docs), doc_name="", status="started"
                    )

                    # 有序消费：按 doc index 顺序输出，缓冲乱序完成的结果
                    next_to_yield = 0
                    buffered: dict = {}
                    completed_count = 0

                    try:
                        while completed_count < len(all_docs):
                            idx, doc_name, summary = await queue.get()
                            buffered[idx] = (doc_name, summary)
                            completed_count += 1

                            # 发送进度事件
                            yield SkillProgressEvent(
                                completed=completed_count, total=len(all_docs),
                                doc_name=doc_name, status="completed",
                            )

                            # 按序输出已缓冲的结果
                            while next_to_yield in buffered:
                                d_name, d_summary = buffered.pop(next_to_yield)
                                section = f"## {d_name}\n\n{d_summary}"
                                if next_to_yield < len(all_docs) - 1:
                                    section += "\n\n"
                                full_response += section
                                yield section  # yield 字符串（token）
                                next_to_yield += 1

                        yield SkillProgressEvent(
                            completed=len(all_docs), total=len(all_docs),
                            doc_name="", status="all_done",
                        )
                    finally:
                        for t in tasks:
                            if not t.done():
                                t.cancel()
            else:
                # 单文档或无文档：走原逻辑
                rag_context = self._augment_context(rag_context, attachment_texts, knowledge_texts)

                # 优先使用 prompt_config 拼装（简单模式，含约束），
                # 否则回退到 Jinja2 模板渲染（专业模式）。
                assembled = self.assemble_prompt_from_config(
                    skill=skill,
                    input_text=input_text,
                    rag_context=rag_context,
                )
                if assembled:
                    rendered_prompt = assembled
                else:
                    rendered_prompt = self.render_prompt(
                        skill.prompt_template, input_text, rag_context, params
                    )

                # 检测字数限制：技能约束或用户输入中含字数限制时，
                # 小模型对 prompt 中字数约束的遵循能力很弱，
                # 必须用非流式 ainvoke + 后置 _compress_to_limit 硬压缩兜底。
                # 流式输出无法替换已发送内容，因此字数限制场景强制走非流式。
                word_limit = self._extract_word_limit(skill, input_text)

                await self._create_execution_record(
                    execution_id, skill.id, user_id, session_id, message_id,
                    input_text, params, rendered_prompt,
                )

                llm, HumanMessage = self._build_llm(skill)
                if llm is None:
                    full_response = "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。"
                    yield full_response
                elif word_limit:
                    # 字数限制场景：非流式获取完整响应 → 压缩 → 一次性推送
                    from langchain_core.messages import HumanMessage as _HM
                    try:
                        response = await llm.ainvoke([_HM(content=rendered_prompt)])
                        full_response = getattr(response, "content", "") or ""
                    except Exception as e:
                        logger.warning(f"技能执行失败(ainvoke): {e}")
                        full_response = f"技能执行失败: {e}"

                    if full_response and not full_response.startswith("技能执行失败"):
                        full_response = await self._compress_to_limit(
                            llm, full_response, input_text, skill=skill
                        )
                    yield full_response
                else:
                    # 无字数限制：正常流式输出
                    from langchain_core.messages import HumanMessage as _HM
                    async for chunk in llm.astream([_HM(content=rendered_prompt)]):
                        content = getattr(chunk, "content", None)
                        if content:
                            full_response += content
                            yield content

            duration_ms = int((time.time() - start_time) * 1000)
            # 输出格式化（追加后续要求等，SKILL_TEMPLATE.md 第四章）
            # 流式场景：后续要求段需额外 yield 给客户端
            formatted = self._format_output(skill, full_response)
            if len(formatted) > len(full_response):
                # 格式化增加了内容（如后续要求），yield 增加的部分
                extra = formatted[len(full_response):]
                full_response = formatted
                yield extra
            await self._update_execution_record(
                execution_id, status="success", output_text=full_response,
                duration_ms=duration_ms, tokens_used=len(full_response),
            )
            await self._increment_usage_count(skill.id)
        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            await self._update_execution_record(
                execution_id, status="failed", error_message=str(e),
                duration_ms=duration_ms, output_text=full_response,
            )
            if not full_response:
                yield f"技能执行失败: {e}"

    async def _create_execution_record(
        self,
        execution_id: uuid.UUID,
        skill_id: uuid.UUID,
        user_id: Optional[uuid.UUID],
        session_id: Optional[uuid.UUID],
        message_id: Optional[uuid.UUID],
        input_text: str,
        input_params: dict,
        rendered_prompt: str,
    ):
        """创建执行记录（独立 session）"""
        try:
            async with async_session_factory() as db:
                execution = SkillExecution(
                    id=execution_id,
                    skill_id=skill_id,
                    user_id=user_id,
                    session_id=session_id,
                    message_id=message_id,
                    input_text=input_text,
                    input_params=input_params,
                    rendered_prompt=rendered_prompt,
                    status="running",
                )
                db.add(execution)
                await db.commit()
        except Exception as e:
            logger.warning(f"创建技能执行记录失败: {e}")

    async def _update_execution_record(
        self,
        execution_id: uuid.UUID,
        status: str,
        output_text: Optional[str] = None,
        duration_ms: Optional[int] = None,
        tokens_used: int = 0,
        error_message: Optional[str] = None,
    ):
        """更新执行记录状态（独立 session）"""
        try:
            async with async_session_factory() as db:
                execution = await db.get(SkillExecution, execution_id)
                if execution:
                    execution.status = status
                    if output_text is not None:
                        execution.output_text = output_text
                    if duration_ms is not None:
                        execution.duration_ms = duration_ms
                    execution.llm_tokens_used = tokens_used
                    if error_message:
                        execution.error_message = error_message
                    await db.commit()
        except Exception as e:
            logger.warning(f"更新技能执行记录失败: {e}")

    async def _increment_usage_count(self, skill_id: uuid.UUID):
        """原子递增技能使用计数（独立 session）"""
        try:
            async with async_session_factory() as db:
                from app.models.skill import Skill as SkillModel
                skill = await db.get(SkillModel, skill_id)
                if skill:
                    skill.usage_count = func.coalesce(skill.usage_count, 0) + 1
                    await db.commit()
        except Exception as e:
            logger.warning(f"递增技能使用计数失败: {e}")


# 单例
skill_engine = SkillEngine()
