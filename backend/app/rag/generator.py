"""
生成器模块：LLM 回复生成

设计要点（Phase A 优化）：
1. 单例 LLM：__init__ 中创建 ChatOpenAI 实例并复用，避免每条消息重建客户端
2. 真流式：generate_stream() 用 astream() 逐 chunk yield，支持首 token 快速返回
3. 一致性：temperature=0 + seed=42 保证同一问题回答一致
4. 顶层 import：避免每条消息重复 import 开销
5. [P1] 动态 top_k + 内容去重：高相关度少取、低相关度多取，相似 chunk 去重
6. [P1] 幻觉检测：答案关键信息是否在 context 中有支撑
"""
import hashlib
import re
from collections.abc import AsyncGenerator
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.services.output_protection import annotate_context_with_classification

# 顶层 import：避免每条消息重复 import 开销
try:
    from langchain_core.messages import HumanMessage
    from langchain_openai import ChatOpenAI
    _LANGCHAIN_AVAILABLE = True
except ImportError:
    _LANGCHAIN_AVAILABLE = False
    ChatOpenAI = None
    HumanMessage = None


class ResponseGenerator:
    """LLM 回复生成器（单例 LLM 客户端）"""

    def __init__(self):
        self.provider = settings.LLM_PROVIDER
        self.model = settings.LLM_MODEL
        self.api_key = settings.LLM_API_KEY
        self.base_url = settings.LLM_BASE_URL
        self._llm: ChatOpenAI | None = None
        self._init_llm()

    def _init_llm(self):
        """初始化单例 LLM 客户端（按 main 任务路由，未配置回退全局默认）"""
        if not _LANGCHAIN_AVAILABLE:
            return
        try:
            from app.rag.llm_router import TASK_MAIN, get_llm_for
            self._llm = get_llm_for(TASK_MAIN)
            if self._llm is not None:
                logger.info(f"LLM 客户端初始化: model={self.model}, base_url={self.base_url}, temp={settings.LLM_TEMPERATURE}")
        except Exception as e:
            logger.warning(f"LLM 客户端初始化失败: {e}")
            self._llm = None

    def _dynamic_top_k(self, results: list[dict[str, Any]]) -> int:
        """[P1] 动态 top_k：高相关度少取，低相关度多取（扩大召回）"""
        if not results:
            return 3
        top_score = results[0].get("relevance_score", 0)
        try:
            top_score = float(top_score)
        except (TypeError, ValueError):
            top_score = 0
        if top_score > 0.85:
            return 3
        elif top_score > 0.7:
            return 5
        else:
            return 7

    def _dedup_context(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """[P1] 基于内容相似度去重（前 150 字符 hash）"""
        seen_hashes = set()
        unique = []
        for r in results:
            content = r.get("content", "")
            h = hashlib.md5(content[:150].encode()).hexdigest()
            if h not in seen_hashes:
                seen_hashes.add(h)
                unique.append(r)
        return unique

    @staticmethod
    def detect_hallucination(answer: str, context: list[dict[str, Any]]) -> dict[str, Any]:
        """[P1] 检测答案中的关键信息是否在 context 中有支撑

        Returns:
            {
                "hallucination_risk": float,  # 0-1，越高越可能幻觉
                "unsupported_facts": [str],   # 未被原文支撑的关键事实
                "supported_facts": [str],     # 被原文支撑的关键事实
            }
        """
        if not answer or not context:
            return {"hallucination_risk": 0.0, "unsupported_facts": [], "supported_facts": []}

        full_context = "\n".join(doc.get("content", "") for doc in context)

        number_pattern = re.compile(
            r'\d+\.?\d*\s*(?:mm|cm|m|kg|g|℃|°C|MPa|kPa|V|A|W|kW|Hz|%|±|度|倍|次|小时|分钟|秒|天|周|月|年|±\d+)?'
        )
        numbers_in_answer = set(number_pattern.findall(answer))

        supported = []
        unsupported = []
        for num in numbers_in_answer:
            if num in full_context:
                supported.append(num)
            else:
                unsupported.append(num)

        total_facts = len(numbers_in_answer)
        if total_facts == 0:
            return {"hallucination_risk": 0.0, "unsupported_facts": [], "supported_facts": []}

        hallucination_risk = len(unsupported) / total_facts
        return {
            "hallucination_risk": round(hallucination_risk, 3),
            "unsupported_facts": unsupported,
            "supported_facts": supported,
        }

    async def generate(
        self,
        query: str,
        context: list[dict[str, Any]],
        history: list[dict[str, Any]] = None,
        stream: bool = False,
        intent: str = "knowledge_qa",
    ) -> str:
        """基于检索上下文生成完整回复（非流式，用于离线 QA 对生成等场景）"""
        from app.metrics import classify_error, inc_error, inc_service
        inc_service("对话引擎")
        prompt = await self._build_prompt(query, context, history, intent=intent)

        if self.api_key and self._llm is not None:
            try:
                response = await self._llm.ainvoke([HumanMessage(content=prompt)])
                return response.content
            except Exception as e:
                logger.warning(f"LLM 调用失败: {e}")
                inc_error(classify_error(e))

        return self._fallback_response(query, context)

    async def generate_stream(
        self,
        query: str,
        context: list[dict[str, Any]],
        history: list[dict[str, Any]] = None,
        attachments: list[str] = None,
        intent: str = "knowledge_qa",
    ) -> AsyncGenerator[str, None]:
        """流式生成回复：逐 chunk yield，支持首 token 快速返回

        用法：
            async for chunk in generator.generate_stream(query, context, history, attachments):
                yield chunk

        attachments: 用户上传附件的解析文本列表，作为独立"用户上传附件"上下文段
        （与 RAG 参考文档段分开），让 LLM 基于附件内容回答。
        intent: 意图分类结果，用于定制指令（data_query/calculation 等）
        """
        prompt = await self._build_prompt(query, context, history, attachments, intent=intent)

        if not self.api_key or self._llm is None:
            # 降级：一次性返回 fallback 文本
            yield self._fallback_response(query, context)
            return

        try:
            async for chunk in self._llm.astream([HumanMessage(content=prompt)]):
                content = getattr(chunk, "content", None)
                if content:
                    yield content
        except Exception as e:
            logger.warning(f"LLM 流式生成失败: {e}")
            yield self._fallback_response(query, context)

    async def generate_chitchat_stream(
        self,
        query: str,
        history: list[dict[str, Any]] = None,
    ) -> AsyncGenerator[str, None]:
        """闲聊流式生成：使用专门的闲聊 prompt，不走 RAG context

        用法：
            async for chunk in generator.generate_chitchat_stream(query, history):
                yield chunk

        设计要点：
        - 先直接回应用户闲聊（无法回答的坦诚说明，如天气/时间）
        - 简要介绍系统能力（企业知识库问答）
        - 简短回复（max_tokens 限制）
        """
        prompt = await self._build_chitchat_prompt(query, history)

        if not self.api_key or self._llm is None:
            # 降级：一次性返回闲聊兜底文本
            yield self._chitchat_fallback(query)
            return

        try:
            # 闲聊使用更小的 max_tokens，避免冗长回复
            from langchain_core.messages import HumanMessage as _HM
            chitchat_llm = self._llm.model_copy(update={"max_tokens": 256})
            async for chunk in chitchat_llm.astream([_HM(content=prompt)]):
                content = getattr(chunk, "content", None)
                if content:
                    yield content
        except Exception as e:
            logger.warning(f"LLM 闲聊流式生成失败: {e}")
            yield self._chitchat_fallback(query)

    async def _build_chitchat_prompt(
        self,
        query: str,
        history: list[dict[str, Any]] = None,
    ) -> str:
        """构建闲聊 prompt（不走 RAG context）

        回复策略：
        1. 先直接回应用户闲聊（如无法回答天气/时间，坦诚说明）
        2. 简要介绍系统能力（企业知识库问答、文档检索等）
        3. 简短友好（不超过 150 字）
        """
        history_text = ""
        if history:
            recent = history[-3:]
            for msg in recent:
                role = "用户" if msg.get("role") == "user" else "助手"
                history_text += f"{role}: {msg.get('content', '')[:120]}\n"

        from app.core.prompt_manager import prompt_manager
        return await prompt_manager.render_prompt("chitchat", {
            "query": query,
            "history_text": history_text,
        })

    def _chitchat_fallback(self, query: str) -> str:
        """闲聊降级回复（LLM 不可用时）"""
        return ("您好，我是企业知识库助手，无法查询天气/时间等实时信息。"
                "我可以为您解答制造业相关知识，如设备维护、工艺流程、操作规程等。"
                "请问有什么知识库相关的问题想了解吗？")

    async def _build_prompt(
        self,
        query: str,
        context: list[dict[str, Any]],
        history: list[dict[str, Any]] = None,
        attachments: list[str] = None,
        intent: str = "knowledge_qa",
    ) -> str:
        """构建提示词

        - [P1] 动态 top_k + 内容去重：高相关度少取，低相关度多取，相似 chunk 去重
        - 在每个文档引用块标注相关度百分比
        - 附件内容作为独立"用户上传附件"段，优先级高于 RAG 参考文档
        - 有历史对话时明确强调"回答新问题，不要复述历史答案"
        - [P3] intent 定制指令：data_query 强调结构化数据呈现，calculation 强调计算步骤
        """
        # [P1] 动态 top_k + 内容去重
        context = self._dedup_context(context)
        top_k = self._dynamic_top_k(context)

        # [P2] 实体感知上下文标注：标记存在实体不匹配的 chunk，LLM 可据此判断相关性
        entity_mismatch_warning = ""
        for doc in context[:top_k]:
            if doc.get("_entity_mismatch"):
                entity_mismatch_warning = (
                    "\n⚠️ 注意：部分参考文档可能与您询问的具体设备/工艺不完全匹配，"
                    "请仅基于明确相关的文档回答，不相关的内容请忽略。\n"
                )
                break

        context_text = annotate_context_with_classification(
            context, top_k, settings.RAG_CONTEXT_CHAR_LIMIT
        )

        # 附件上下文段：独立于 RAG 参考文档，每个附件截断到 8000 字符
        # 附件优先级高于 RAG 文档（用户主动上传，意图更明确）
        attachment_section = ""
        if attachments:
            attachment_text = ""
            for i, att in enumerate(attachments):
                attachment_text += f"\n[用户上传附件 {i+1}]:\n{att[:8000]}\n"
            attachment_section = f"""
【用户上传附件（主要参考来源，请优先基于此回答）】：
{attachment_text}
"""

        history_text = ""
        if history:
            recent = history[-3:]
            for msg in recent:
                role = "用户" if msg.get("role") == "user" else "助手"
                history_text += f"{role}: {msg.get('content', '')[:120]}\n"

        # 历史对话段：仅有历史时才显示，标题含"不要复述"提示
        has_history = bool(history_text.strip())
        if has_history:
            history_section = f"""
历史对话（仅供参考，不要复述其中答案）：
{history_text}
"""
        else:
            history_section = ""

        # 附件场景下强调基于附件回答；有历史对话时强调回答新问题、禁止复述历史答案
        # 针对 Qwen2.5-1.5B 小模型优化：精简指令 + 强化"必须基于 context 回答"
        # 避免小模型过度执行"如果没有请说明"导致回答"未找到"
        # 引用来源由前端参考来源功能展示，不在回答文本中添加 [参考文档 N] 标记
        has_attachments = bool(attachments)
        instruction_parts = ["请严格基于以上参考文档回答用户问题"]
        if has_attachments:
            instruction_parts.append("优先从【用户上传附件】中提取与问题相关的内容作答")
        instruction_parts.append("参考文档中包含相关信息时必须引用，不得回答未找到")
        instruction_parts.append("如果参考文档中确实没有任何相关信息，请明确回答'知识库中未找到相关内容'")
        if has_history:
            instruction_parts.append("【重要】用户现在提出了新问题，请针对新问题作答，不要复述历史对话中的答案")

        # M5: 参考文档含 secret 片段时追加输出侧约束——不得复述 secret 原文，仅可概括
        if any(
            (doc.get("classification") or "") == "secret"
            for doc in context[:top_k]
        ):
            instruction_parts.append(
                "参考文档中标记为 [密级:secret] 的片段为绝密内容，"
                "不得复述其片段原文，仅可概括说明相关事实"
            )

        # [P3] intent 定制指令
        if intent == "data_query":
            instruction_parts.append("【数据查询】请以结构化方式呈现数据（表格或列表），标注统计口径和数据来源")
        elif intent == "calculation":
            instruction_parts.append("【计算推理】请展示计算步骤和公式，明确标注每个数值的来源和计算过程")

        instruction = "，".join(instruction_parts) + "。"

        from app.core.prompt_manager import prompt_manager
        return await prompt_manager.render_prompt("rag_main", {
            "query": query,
            "context_text": context_text,
            "instruction": instruction,
            "attachment_section": attachment_section,
            "history_section": history_section,
            "entity_mismatch_warning": entity_mismatch_warning,
        })

    def _fallback_response(self, query: str, context: list[dict]) -> str:
        """降级回复"""
        if not context:
            return "抱歉，我暂时没有找到与您问题相关的知识。请尝试换个方式提问，或者联系管理员补充相关知识。"

        top_doc = context[0]
        return f"根据知识库中的相关内容，关于您提到的“{query[:30]}”，我找到了以下信息：\n\n{top_doc.get('content', '')[:300]}\n\n这来自于知识库中的相关文档。如需更详细的信息，请告诉我具体想了解哪方面。"


generator = ResponseGenerator()
