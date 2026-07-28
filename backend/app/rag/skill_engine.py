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
from typing import Dict, Any, Optional, AsyncGenerator, List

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

        - 附件段标注 [附件 N]
        - 知识条目段标注 [知识条目 N]
        - 空文本跳过，非空才拼接
        """
        context = rag_context or ""

        if attachment_texts:
            attachment_section = "\n\n".join(
                f"[附件 {i+1}]\n{text}" for i, text in enumerate(attachment_texts) if text
            )
            if attachment_section:
                context = (context + "\n\n" if context else "") + attachment_section

        if knowledge_texts:
            knowledge_section = "\n\n".join(
                f"[知识条目 {i+1}]\n{text}" for i, text in enumerate(knowledge_texts) if text
            )
            if knowledge_section:
                context = (context + "\n\n" if context else "") + knowledge_section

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
    ) -> Dict[str, Any]:
        """非流式执行技能（API 直接调用）

        返回 dict: {output_text, duration_ms, tokens_used, execution_id}
        """
        start_time = time.time()
        params = input_params or {}

        # 1. RAG 检索
        rag_context = await self._retrieve_rag_context(skill, input_text, user_context or {})
        # 1.1 追加附件 + 知识条目上下文
        rag_context = self._augment_context(rag_context, attachment_texts, knowledge_texts)

        # 2. 渲染 prompt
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

        # 4. LLM 生成
        output_text = ""
        try:
            llm, HumanMessage = self._build_llm(skill)
            if llm is None:
                output_text = "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。"
            else:
                from langchain_core.messages import HumanMessage as _HM
                response = await llm.ainvoke([_HM(content=rendered_prompt)])
                output_text = getattr(response, "content", "") or ""

            duration_ms = int((time.time() - start_time) * 1000)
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
        except Exception as e:
            duration_ms = int((time.time() - start_time) * 1000)
            await self._update_execution_record(
                execution_id, status="failed", error_message=str(e),
                duration_ms=duration_ms,
            )
            raise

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
    ) -> AsyncGenerator[str, None]:
        """流式执行技能（对话内 /skill_name 命令调用）

        yield 逐 chunk 的 LLM 输出文本。
        执行记录在流结束后持久化。
        """
        start_time = time.time()
        params = input_params or {}

        # 1. RAG 检索
        rag_context = await self._retrieve_rag_context(skill, input_text, user_context or {})
        # 1.1 追加附件 + 知识条目上下文
        rag_context = self._augment_context(rag_context, attachment_texts, knowledge_texts)

        # 2. 渲染 prompt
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

        # 4. LLM 流式生成
        full_response = ""
        try:
            llm, HumanMessage = self._build_llm(skill)
            if llm is None:
                full_response = "LLM 未配置，无法执行技能。请联系管理员检查 LLM 配置。"
                yield full_response
            else:
                from langchain_core.messages import HumanMessage as _HM
                async for chunk in llm.astream([_HM(content=rendered_prompt)]):
                    content = getattr(chunk, "content", None)
                    if content:
                        full_response += content
                        yield content

            duration_ms = int((time.time() - start_time) * 1000)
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
