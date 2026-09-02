"""
Agent 执行引擎 - Phase 1 MVP

核心组件：
- Planner: 模板化规划（规则优先 + LLM 兜底分类）
- MemoryManager: L2 短期记忆（Redis）
- ToolOrchestrator: 工具编排器（串行/并行执行）
- AgentOrchestrator: 顶层编排器（整合上述组件）

任务类型：
- single_skill: 单技能执行（复用已有 SkillEngine）
- multi_doc_summary: 多文档摘要（并行摘要 → 合并）
- free_qa: 普通知识问答（RAG 检索 → LLM 生成）
"""
import asyncio
import time
import uuid
import re
import json
from datetime import datetime
from dataclasses import dataclass, field
from typing import Dict, Any, Optional, AsyncGenerator, List, Union, Tuple

from sqlalchemy import select, func

from app.core.logging import logger
from app.core.config import settings
from app.core.database import async_session_factory
from app.models.agent import AgentTemplate, AgentSession, AgentStep
from app.models.skill import Skill, SkillTemplate
from app.rag.skill_engine import skill_engine, SkillProgressEvent


# ===== 预设计划模板 =====
PLAN_TEMPLATES = {
    "multi_doc_summary": {
        "name": "多文档摘要",
        "steps": [
            {
                "step_index": 0,
                "step_name": "并行摘要",
                "tool_type": "prompt_skill",
                "depends_on": [],
                "parallel": True,
                "params": {
                    "skill_name": "document_summary",
                    "input_per_doc": True,
                },
            },
            {
                "step_index": 1,
                "step_name": "结果合并",
                "tool_type": "function",
                "depends_on": [0],
                "params": {
                    "function": "merge_summaries",
                    "strategy": "topic_cluster",
                },
            },
            {
                "step_index": 2,
                "step_name": "整合输出",
                "tool_type": "prompt_skill",
                "depends_on": [1],
                "params": {
                    "skill_name": "report_generator",
                    "input": "{{step_1_output}}",
                },
            },
        ],
        "aggregation_strategy": "last_step",
    },
    "compare_analysis": {
        "name": "对比分析",
        "steps": [
            {
                "step_index": 0,
                "step_name": "并行检索",
                "tool_type": "rag_search",
                "depends_on": [],
                "parallel": True,
                "params": {"query_per_topic": True},
            },
            {
                "step_index": 1,
                "step_name": "并行分析",
                "tool_type": "prompt_skill",
                "depends_on": [0],
                "parallel": True,
                "params": {"skill_name": "fault_diagnosis"},
            },
            {
                "step_index": 2,
                "step_name": "对比整合",
                "tool_type": "prompt_skill",
                "depends_on": [1],
                "params": {
                    "skill_name": "report_generator",
                    "prompt_suffix": "请对比分析以上结果，输出差异表格",
                },
            },
        ],
        "aggregation_strategy": "last_step",
    },
    "fault_diagnosis": {
        "name": "故障诊断",
        "steps": [
            {
                "step_index": 0,
                "step_name": "检索规程",
                "tool_type": "rag_search",
                "depends_on": [],
                "params": {"query_per_topic": False},
            },
            {
                "step_index": 1,
                "step_name": "诊断分析",
                "tool_type": "prompt_skill",
                "depends_on": [0],
                "params": {"skill_name": "fault_diagnosis"},
            },
            {
                "step_index": 2,
                "step_name": "生成方案",
                "tool_type": "prompt_skill",
                "depends_on": [1],
                "params": {"skill_name": "report_generator"},
            },
        ],
        "aggregation_strategy": "last_step",
    },
    "report_generate": {
        "name": "报告生成",
        "steps": [
            {
                "step_index": 0,
                "step_name": "数据检索",
                "tool_type": "rag_search",
                "depends_on": [],
                "params": {"query_per_topic": True},
            },
            {
                "step_index": 1,
                "step_name": "分析",
                "tool_type": "prompt_skill",
                "depends_on": [0],
                "params": {"skill_name": "document_summary"},
            },
            {
                "step_index": 2,
                "step_name": "报告生成",
                "tool_type": "prompt_skill",
                "depends_on": [1],
                "params": {"skill_name": "report_generator"},
            },
        ],
        "aggregation_strategy": "last_step",
    },
    "data_report": {
        "name": "数据报告生成",
        "steps": [
            {
                "step_index": 0,
                "step_name": "数据拉取",
                "tool_type": "data_source",
                "depends_on": [],
                "params": {"data_source_id": "__template_configured__"},
            },
            {
                "step_index": 1,
                "step_name": "文档渲染",
                "tool_type": "docx_render",
                "depends_on": [0],
                "params": {
                    "template_id": "__template_configured__",
                    "data_ref": "step_0",
                    "filename": "{{display_name}}_{{date}}.docx",
                },
            },
        ],
        "aggregation_strategy": "last_step",
    },
}


@dataclass
class AgentProgressEvent:
    """Agent 执行进度事件"""
    step_index: int
    step_name: str
    status: str  # "running" | "success" | "failed"
    total_steps: int
    message: str = ""


# ===== Planner =====

class Planner:
    """模板化规划器：规则优先 + LLM 兜底分类"""

    # 任务类型分类规则（正则匹配）
    TASK_RULES = [
        (r"总结|摘要|概括|summarize", "multi_doc_summary"),
        (r"对比|比较|区别|compare|vs", "compare_analysis"),
        (r"故障|异常|报错|维修|排查|诊断|fault", "fault_diagnosis"),
        (r"docx|生成.*文档|汇总.*文档|导出.*(文档|docx)|生成.*(周报|月报|日报).*(文档|docx)", "data_report"),
        (r"报告|报表|生成|report", "report_generate"),
        (r"^/\S+", "single_skill"),  # /skill_name 命令
    ]

    @classmethod
    async def classify_task_type(cls, user_input: str) -> str:
        """分类任务类型：规则优先 + LLM 兜底

        返回: single_skill / multi_doc_summary / compare_analysis /
              fault_diagnosis / report_generate / free_qa
        """
        # 1. 规则匹配
        text_lower = user_input.lower()
        for pattern, task_type in cls.TASK_RULES:
            if re.search(pattern, text_lower):
                return task_type

        # 2. LLM 兜底分类（复用 intent classifier）
        try:
            from app.rag.intent import IntentClassifier
            # 仅使用 LLM 部分做简单分类
            # 如果意图是 knowledge_qa，则返回 free_qa
            return "free_qa"
        except Exception:
            return "free_qa"

    @classmethod
    def build_plan(cls, task_type: str, template_plan: Optional[dict] = None) -> dict:
        """根据任务类型构建执行计划

        优先使用 Agent 模板自定义的 plan_template，
        其次使用系统预定义模板，
        最后 fallback 到 free_qa 单步计划。
        """
        # 1. 优先使用 Agent 模板自定义计划
        if template_plan and template_plan.get("steps"):
            return template_plan

        # 2. 使用系统预定义模板
        if task_type in PLAN_TEMPLATES:
            return PLAN_TEMPLATES[task_type]

        # 3. free_qa/single_skill：单步计划
        return {
            "name": "自由问答",
            "steps": [
                {
                    "step_index": 0,
                    "step_name": "RAG检索与生成",
                    "tool_type": "rag_search",
                    "depends_on": [],
                    "params": {},
                },
            ],
            "aggregation_strategy": "last_step",
        }


# ===== Memory Manager =====

class MemoryManager:
    """L2 短期记忆管理器（Redis，TTL 30min）"""

    MEMORY_PREFIX = "agent_mem"
    DEFAULT_TTL = 1800  # 30 分钟

    @staticmethod
    async def _get_redis():
        from app.core.security import get_redis
        return await get_redis()

    @classmethod
    async def write_short_term(
        cls, session_id: str, key: str, value: str, ttl: int = DEFAULT_TTL
    ):
        """写入短期记忆"""
        try:
            redis = await cls._get_redis()
            rkey = f"{cls.MEMORY_PREFIX}:{session_id}:{key}"
            await redis.setex(rkey, ttl, value)
        except Exception as e:
            logger.warning(f"Agent 短期记忆写入失败: {e}")

    @classmethod
    async def read_short_term(cls, session_id: str) -> dict:
        """读取短期记忆"""
        try:
            redis = await cls._get_redis()
            keys = await redis.keys(f"{cls.MEMORY_PREFIX}:{session_id}:*")
            result = {}
            for key in keys:
                k = (key.decode() if isinstance(key, bytes) else key).split(":")[-1]
                val = await redis.get(key)
                result[k] = val.decode() if isinstance(val, bytes) else val
            return result
        except Exception as e:
            logger.warning(f"Agent 短期记忆读取失败: {e}")
            return {}

    @classmethod
    async def clear_short_term(cls, session_id: str):
        """清除短期记忆"""
        try:
            redis = await cls._get_redis()
            keys = await redis.keys(f"{cls.MEMORY_PREFIX}:{session_id}:*")
            if keys:
                await redis.delete(*keys)
        except Exception as e:
            logger.warning(f"Agent 短期记忆清除失败: {e}")


# ===== Tool Orchestrator =====

class ToolOrchestrator:
    """工具编排器：按计划执行工具调用，支持串行/并行"""

    @staticmethod
    async def _execute_rag_search(
        input_text: str, user_context: dict, params: dict
    ) -> str:
        """执行 RAG 检索工具"""
        try:
            from app.rag.retriever import HybridRetriever
            retriever = HybridRetriever()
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
            ) if not settings.RAG_ENABLE_MULTI_QUERY else await retriever.retrieve_multi_query(
                input_text,
                use_vector=True,
                use_keyword=True,
                user_context=user_context_for_retriever,
            )
            if not retrieved:
                return ""
            parts = []
            for i, r in enumerate(retrieved, 1):
                content = r.get("content") or ""
                title = r.get("title") or r.get("item_title") or ""
                source = f"（来源：{title}）" if title else ""
                parts.append(f"[{i}]{source}\n{content}")
            return "\n\n".join(parts)
        except Exception as e:
            logger.warning(f"Agent RAG 检索失败: {e}")
            return ""

    @staticmethod
    async def _execute_prompt_skill(
        input_text: str,
        skill_name: str,
        user_context: dict,
        rag_context: str = "",
        knowledge_texts: Optional[List[str]] = None,
        attachment_texts: Optional[List[str]] = None,
        skill_id: Optional[str] = None,
    ) -> str:
        """执行 prompt_skill 工具：按 skill_id（优先）或 skill_name 查找技能并调用 SkillEngine"""
        try:
            async with async_session_factory() as db:
                if skill_id:
                    try:
                        q = select(Skill).where(
                            Skill.id == uuid.UUID(str(skill_id)),
                            Skill.status == "published",
                        )
                    except (ValueError, TypeError):
                        q = select(Skill).where(
                            Skill.skill_name == skill_name,
                            Skill.status == "published",
                        )
                else:
                    q = select(Skill).where(
                        Skill.skill_name == skill_name,
                        Skill.status == "published",
                    )
                result = await db.execute(q)
                skill = result.scalar_one_or_none()

                # 兜底：未发布技能实例时，回退到系统技能模板（skill_templates）并按模板实例化可执行技能
                if not skill:
                    tpl_q = select(SkillTemplate).where(
                        SkillTemplate.name == skill_name,
                        SkillTemplate.status == "published",
                    )
                    tpl = (await db.execute(tpl_q)).scalar_one_or_none()
                    if tpl:
                        skill = Skill(
                            skill_name=tpl.name,
                            display_name=tpl.display_name,
                            description=tpl.description,
                            icon=tpl.icon,
                            category=tpl.category,
                            prompt_template=tpl.prompt_template,
                            prompt_config=tpl.prompt_config,
                            parameter_schema=tpl.parameter_schema,
                            kb_ids=[],
                            data_source_ids=[],
                            enable_rag=tpl.enable_rag,
                            enable_attachment=tpl.enable_attachment,
                            llm_config=tpl.llm_config,
                            output_format=tpl.output_format,
                        )

            skill_desc = skill.skill_name if skill else (skill_id or skill_name)
            if not skill:
                raise ValueError(f"技能 {skill_desc} 不存在或未发布")

            # 构建增强输入：RAG 上下文 + 用户输入
            enhanced_input = input_text
            if rag_context:
                enhanced_input = f"参考上下文：\n{rag_context}\n\n用户问题：{input_text}"

            exec_result = await skill_engine.execute(
                skill=skill,
                input_text=enhanced_input,
                user_context=user_context,
                stream=False,
                knowledge_texts=knowledge_texts,
                attachment_texts=attachment_texts,
            )
            return exec_result.get("output_text", "")
        except Exception as e:
            logger.warning(f"Agent 技能 {skill_name} 执行失败: {e}")
            return f"[技能 {skill_name} 执行失败: {e}]"

    @staticmethod
    async def _execute_function(
        function_name: str, input_text: str, params: dict, working_memory: dict
    ) -> str:
        """执行纯函数工具"""
        if function_name == "merge_summaries":
            # 合并多个步骤结果
            strategy = params.get("strategy", "simple")
            parts = []
            for step_idx, result in sorted(working_memory.items()):
                parts.append(str(result))
            return "\n\n---\n\n".join(parts)
        return input_text

    @staticmethod
    def _user_can_use_resource(
        resource_id: str,
        template_allowed: list,
        template: AgentTemplate,
        user_context: dict,
    ) -> bool:
        """校验数据源/docx 模板是否可被当前 Agent 执行使用

        放行条件：资源 ID 在模板允许列表内，或当前用户为该 Agent 的 owner/全局管理员。
        """
        if resource_id in [str(x) for x in (template_allowed or [])]:
            return True
        role = (user_context or {}).get("role")
        if role in ("super_admin", "admin"):
            return True
        if template.owner_id and str(template.owner_id) == str((user_context or {}).get("user_id")):
            return True
        return False

    @classmethod
    async def _execute_data_source(
        cls,
        ds_id: str,
        runtime_ctx: dict,
        template: AgentTemplate,
        user_context: dict,
    ) -> str:
        """执行数据源查询，返回 JSON 字符串（存入 working_memory）"""
        try:
            from app.models.agent import AgentDataSource
            from app.rag.data_source_engine import data_source_engine
            async with async_session_factory() as db:
                ds = await db.get(AgentDataSource, uuid.UUID(ds_id))
            if not ds or ds.status != "active":
                return f"[数据源 {ds_id} 不存在或已禁用]"
            if not cls._user_can_use_resource(ds_id, template.data_source_ids, template, user_context):
                return "[数据源未授权：该 Agent 未允许使用此数据源]"
            result = await data_source_engine.execute(ds, runtime_ctx)
            if "error" in result:
                return f"[数据源执行失败: {result['error']}]"
            return json.dumps(result, ensure_ascii=False, default=str)
        except Exception as e:
            logger.warning(f"Agent 数据源执行失败: {e}")
            return f"[数据源执行失败: {e}]"

    @classmethod
    async def _execute_docx_render(
        cls,
        params: dict,
        working_memory: dict,
        user_context: dict,
        template: AgentTemplate,
        session_id: Optional[str],
        depends_on: Optional[List[int]] = None,
    ) -> str:
        """执行 docx 渲染：读取模板 + 引用数据 → 生成报告 → 返回下载提示"""
        try:
            from app.models.agent import AgentDocxTemplate
            from app.rag.docx_renderer import docx_renderer

            tpl_id = params.get("template_id")
            if not tpl_id or tpl_id == "__template_configured__":
                tpl_ids = template.docx_template_ids or []
                tpl_id = tpl_ids[0] if tpl_ids else None
            if not tpl_id:
                return "[Agent 未配置 docx 模板]"
            if not cls._user_can_use_resource(str(tpl_id), template.docx_template_ids, template, user_context):
                return "[docx 模板未授权：该 Agent 未允许使用此模板]"

            async with async_session_factory() as db:
                tpl = await db.get(AgentDocxTemplate, uuid.UUID(str(tpl_id)))
            if not tpl or tpl.status != "active":
                return "[docx 模板不存在或已禁用]"

            # 数据引用：data_ref 形如 step_0 / 0；缺省取依赖的上一步
            raw = ""
            data_ref = params.get("data_ref")
            if data_ref:
                key = str(data_ref).replace("step_", "").strip()
                try:
                    raw = working_memory.get(int(key), "")
                except ValueError:
                    raw = working_memory.get(data_ref, "")
            else:
                dep_idx = (depends_on[-1] if depends_on else 0)
                raw = working_memory.get(dep_idx, "")
            try:
                data = json.loads(raw) if raw else {}
            except (TypeError, ValueError):
                data = {"text": raw}

            # 文件名：支持 {{display_name}} / {{date}} 占位
            filename = str(params.get("filename") or f"报告_{session_id}.docx")
            filename = (
                filename
                .replace("{{display_name}}", template.display_name or template.name or "报告")
                .replace("{{date}}", datetime.now().strftime("%Y%m%d"))
            )
            if not filename.lower().endswith(".docx"):
                filename += ".docx"

            user_id = (user_context or {}).get("user_id")
            author = (user_context or {}).get("username") or (user_context or {}).get("display_name") or ""
            result = await docx_renderer.render(
                tpl, data, session_id, filename,
                user_id=str(user_id) if user_id else None,
                author_name=author,
            )
            if "error" in result:
                return f"[{result['error']}]"
            return (
                f"📄 报告已生成：{result['filename']}\n"
                f"下载地址：/api/v1/agent/sessions/{session_id}/report"
            )
        except Exception as e:
            logger.warning(f"Agent docx 渲染失败: {e}")
            return f"[docx 渲染失败: {e}]"

    @classmethod
    async def execute_step(
        cls,
        step: dict,
        input_text: str,
        user_context: dict,
        working_memory: dict,
        template: AgentTemplate,
        knowledge_texts: Optional[List[str]] = None,
        attachment_texts: Optional[List[str]] = None,
        session_id: Optional[str] = None,
    ) -> str:
        """执行单个步骤"""
        tool_type = step.get("tool_type", "rag_search")
        params = step.get("params", {})

        # 替换参数中的工作记忆引用
        resolved_params = {}
        for k, v in params.items():
            if isinstance(v, str) and "{{step_" in v:
                for mem_k, mem_v in working_memory.items():
                    v = v.replace(f"{{{{step_{mem_k}_output}}}}", str(mem_v))
            resolved_params[k] = v

        if tool_type == "rag_search":
            return await cls._execute_rag_search(input_text, user_context, resolved_params)
        elif tool_type == "prompt_skill":
            skill_name = resolved_params.get("skill_name", "")
            skill_id = resolved_params.get("skill_id") or step.get("skill_id")
            if not skill_name and not skill_id:
                # 无显式技能时兜底默认技能
                skill_name = "document_summary"
            # 使用工作记忆中上一步的 RAG 结果作为上下文
            rag_ctx = ""
            for mem_k, mem_v in working_memory.items():
                if isinstance(mem_v, str):
                    rag_ctx = mem_v
                    break
            return await cls._execute_prompt_skill(
                input_text, skill_name, user_context, rag_ctx,
                knowledge_texts=knowledge_texts,
                attachment_texts=attachment_texts,
                skill_id=skill_id,
            )
        elif tool_type == "function":
            return await cls._execute_function(
                resolved_params.get("function", ""),
                input_text,
                resolved_params,
                working_memory,
            )
        elif tool_type == "data_source":
            ds_id = resolved_params.get("data_source_id") or resolved_params.get("data_source")
            if not ds_id or ds_id == "__template_configured__":
                ds_ids = template.data_source_ids or []
                ds_id = str(ds_ids[0]) if ds_ids else None
            if not ds_id:
                return "[Agent 未配置数据源]"
            runtime_ctx = {"user": user_context or {}, "session": {}}
            return await cls._execute_data_source(str(ds_id), runtime_ctx, template, user_context)
        elif tool_type == "docx_render":
            return await cls._execute_docx_render(
                resolved_params, working_memory, user_context, template, session_id,
                depends_on=step.get("depends_on") or [],
            )
        return ""


# ===== Agent Orchestrator =====

class AgentOrchestrator:
    """Agent 顶层编排器"""

    @staticmethod
    def _resolve_step_input(step: dict, working_memory: dict, input_text: str) -> str:
        """解析步骤输入：替换工作记忆引用"""
        step_input = step.get("input_text") or input_text
        if isinstance(step_input, str):
            for mem_k, mem_v in working_memory.items():
                step_input = step_input.replace(
                    f"{{{{step_{mem_k}_output}}}}", str(mem_v)
                )
        return step_input

    @classmethod
    async def _classify_task(cls, user_input: str, template: AgentTemplate) -> str:
        """分类任务类型"""
        # 优先使用模板指定的 task_type
        if template.task_type and template.task_type != "free_qa":
            return template.task_type
        return await Planner.classify_task_type(user_input)

    @classmethod
    async def execute(
        cls,
        template: AgentTemplate,
        user_input: str,
        chat_session_id: Optional[str],
        user_context: dict,
        knowledge_texts: Optional[List[str]] = None,
        attachment_texts: Optional[List[str]] = None,
    ) -> AsyncGenerator[Union[str, AgentProgressEvent], None]:
        """Agent 流式执行主流程"""
        from app.metrics import inc_service
        inc_service("Agent调度")
        start_time = time.time()

        # 1. 创建 Agent 会话
        session = await cls._create_session(
            template, user_input, chat_session_id, user_context
        )
        yield AgentProgressEvent(
            step_index=0, step_name="初始化", status="running",
            total_steps=0, message="Agent 会话已创建",
        )

        # 2. 规划
        task_type = await cls._classify_task(user_input, template)
        plan = Planner.build_plan(task_type, template.plan_template)
        await cls._update_session(session.id, status="planning", task_type=task_type, plan=plan)

        steps = plan.get("steps", [])
        total_steps = len(steps)
        yield AgentProgressEvent(
            step_index=0, step_name="规划", status="success",
            total_steps=total_steps, message=f"任务类型: {task_type}, 共 {total_steps} 步",
        )

        # 3. 读取 L2 短期记忆
        if template.enable_memory:
            short_mem = await MemoryManager.read_short_term(str(session.id))
        else:
            short_mem = {}

        # 4. 执行计划
        await cls._update_session(session.id, status="executing")
        working_memory: Dict[int, str] = {}

        for step in steps:
            step_index = step.get("step_index", 0)
            step_name = step.get("step_name", f"步骤 {step_index}")

            # 检查依赖
            deps = step.get("depends_on", [])
            if deps:
                dep_ready = all(d in working_memory for d in deps)
                if not dep_ready:
                    logger.warning(f"步骤 {step_index} 依赖未就绪，跳过")
                    continue

            # 创建步骤记录
            step_record = await cls._create_step_record(
                session.id, step_index, step_name, step.get("tool_type", ""),
                step, user_input,
            )

            yield AgentProgressEvent(
                step_index=step_index, step_name=step_name, status="running",
                total_steps=total_steps, message=f"正在执行: {step_name}",
            )

            # 执行工具
            step_start = time.time()
            try:
                step_input = cls._resolve_step_input(step, working_memory, user_input)
                result = await ToolOrchestrator.execute_step(
                    step, step_input, user_context, working_memory, template,
                    knowledge_texts=knowledge_texts,
                    attachment_texts=attachment_texts,
                    session_id=str(session.id) if session.id else None,
                )
                working_memory[step_index] = result
                step_duration = int((time.time() - step_start) * 1000)

                await cls._update_step_record(
                    step_record, status="success", output_text=result,
                    duration_ms=step_duration, tokens_used=len(result),
                )

                yield AgentProgressEvent(
                    step_index=step_index, step_name=step_name, status="success",
                    total_steps=total_steps, message=f"完成: {step_name}",
                )

                # 写入 L2 短期记忆
                if template.enable_memory:
                    await MemoryManager.write_short_term(
                        str(session.id), f"step_{step_index}", result
                    )

            except Exception as e:
                step_duration = int((time.time() - step_start) * 1000)
                await cls._update_step_record(
                    step_record, status="failed", error_message=str(e),
                    duration_ms=step_duration,
                )
                yield AgentProgressEvent(
                    step_index=step_index, step_name=step_name, status="failed",
                    total_steps=total_steps, message=f"失败: {e}",
                )

        # 5. 结果整合
        aggregation = plan.get("aggregation_strategy", "last_step")
        if aggregation == "last_step" and working_memory:
            final_output = working_memory.get(
                max(working_memory.keys()), ""
            )
        else:
            final_output = "\n\n".join(
                str(v) for _, v in sorted(working_memory.items())
            )

        total_duration = int((time.time() - start_time) * 1000)
        await cls._update_session(
            session.id,
            status="completed",
            final_output=final_output,
            total_duration_ms=total_duration,
            tool_call_count=len(steps),
        )

        yield AgentProgressEvent(
            step_index=total_steps, step_name="完成", status="success",
            total_steps=total_steps, message="Agent 执行完成",
        )

        # 输出最终结果
        yield final_output

    # ===== Session & Step 持久化 =====

    @staticmethod
    async def _create_session(
        template: AgentTemplate,
        user_input: str,
        chat_session_id: Optional[str],
        user_context: dict,
    ) -> AgentSession:
        async with async_session_factory() as db:
            session = AgentSession(
                chat_session_id=uuid.UUID(chat_session_id) if chat_session_id else None,
                user_id=uuid.UUID(user_context["user_id"]),
                tenant_id=user_context.get("tenant_id"),
                agent_template_id=template.id,
                name=template.display_name,
                description=template.description,
                input_text=user_input,
                status="pending",
                trigger="手动",
            )
            db.add(session)
            await db.commit()
            await db.refresh(session)
            return session

    @staticmethod
    async def _update_session(
        session_id: uuid.UUID,
        status: Optional[str] = None,
        task_type: Optional[str] = None,
        plan: Optional[dict] = None,
        final_output: Optional[str] = None,
        total_duration_ms: Optional[int] = None,
        tool_call_count: Optional[int] = None,
        error_message: Optional[str] = None,
    ):
        async with async_session_factory() as db:
            session = await db.get(AgentSession, session_id)
            if not session:
                return
            if status is not None:
                session.status = status
            if task_type is not None:
                session.task_type = task_type
            if plan is not None:
                session.plan = plan
            if final_output is not None:
                session.final_output = final_output
            if total_duration_ms is not None:
                session.total_duration_ms = total_duration_ms
            if tool_call_count is not None:
                session.tool_call_count = tool_call_count
            if error_message is not None:
                session.error_message = error_message
            if status == "completed":
                from datetime import datetime
                session.completed_at = datetime.utcnow()
            await db.commit()

    @staticmethod
    async def _create_step_record(
        session_id: uuid.UUID,
        step_index: int,
        step_name: str,
        tool_type: str,
        step: dict,
        input_text: str,
    ) -> uuid.UUID:
        async with async_session_factory() as db:
            record = AgentStep(
                agent_session_id=session_id,
                step_index=step_index,
                step_name=step_name,
                tool_type=tool_type,
                input_text=input_text,
                input_params=step.get("params", {}),
                depends_on=step.get("depends_on"),
                status="running",
            )
            db.add(record)
            await db.commit()
            return record.id

    @staticmethod
    async def _update_step_record(
        step_id: uuid.UUID,
        status: str,
        output_text: Optional[str] = None,
        duration_ms: Optional[int] = None,
        tokens_used: int = 0,
        error_message: Optional[str] = None,
    ):
        async with async_session_factory() as db:
            record = await db.get(AgentStep, step_id)
            if not record:
                return
            record.status = status
            if output_text is not None:
                record.output_text = output_text
            if duration_ms is not None:
                record.duration_ms = duration_ms
            record.tokens_used = tokens_used
            if error_message:
                record.error_message = error_message
            if status in ("success", "failed"):
                from datetime import datetime
                record.completed_at = datetime.utcnow()
            await db.commit()


# 单例
agent_orchestrator = AgentOrchestrator()