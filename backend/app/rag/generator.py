"""
生成器模块：LLM 回复生成

设计要点（Phase A 优化）：
1. 单例 LLM：__init__ 中创建 ChatOpenAI 实例并复用，避免每条消息重建客户端
2. 真流式：generate_stream() 用 astream() 逐 chunk yield，支持首 token 快速返回
3. 一致性：temperature=0 + seed=42 保证同一问题回答一致
4. 顶层 import：避免局部 import 重复开销
"""
from typing import List, Dict, Any, AsyncGenerator, Optional

from app.core.config import settings
from app.core.logging import logger

# 顶层 import：避免每条消息重复 import 开销
try:
    from langchain_openai import ChatOpenAI
    from langchain_core.messages import HumanMessage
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
        self._llm: Optional["ChatOpenAI"] = None
        self._init_llm()

    def _init_llm(self):
        """初始化单例 LLM 客户端（若 LangChain 可用且配置了 api_key）"""
        if not _LANGCHAIN_AVAILABLE or not self.api_key:
            return
        try:
            base_url = self.base_url or "http://localhost:11434/v1"
            # seed 必须作为顶层参数传入，不能放在 model_kwargs 里（LangChain 校验限制）
            init_kwargs: Dict[str, Any] = {
                "model": self.model,
                "api_key": self.api_key,
                "base_url": base_url,
                "temperature": settings.LLM_TEMPERATURE,
                "max_tokens": settings.LLM_MAX_TOKENS,
                "streaming": True,
                "timeout": settings.LLM_REQUEST_TIMEOUT,
            }
            if settings.LLM_SEED is not None:
                init_kwargs["seed"] = settings.LLM_SEED
            self._llm = ChatOpenAI(**init_kwargs)
            logger.info(f"LLM 客户端初始化: model={self.model}, base_url={base_url}, temp={settings.LLM_TEMPERATURE}")
        except Exception as e:
            logger.warning(f"LLM 客户端初始化失败: {e}")
            self._llm = None

    async def generate(
        self,
        query: str,
        context: List[Dict[str, Any]],
        history: List[Dict[str, Any]] = None,
        stream: bool = False,
    ) -> str:
        """基于检索上下文生成完整回复（非流式，用于离线 QA 对生成等场景）"""
        prompt = self._build_prompt(query, context, history)

        if self.api_key and self._llm is not None:
            try:
                response = await self._llm.ainvoke([HumanMessage(content=prompt)])
                return response.content
            except Exception as e:
                logger.warning(f"LLM 调用失败: {e}")

        return self._fallback_response(query, context)

    async def generate_stream(
        self,
        query: str,
        context: List[Dict[str, Any]],
        history: List[Dict[str, Any]] = None,
    ) -> AsyncGenerator[str, None]:
        """流式生成回复：逐 chunk yield，支持首 token 快速返回

        用法：
            async for chunk in generator.generate_stream(query, context, history):
                yield chunk
        """
        prompt = self._build_prompt(query, context, history)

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

    def _build_prompt(
        self,
        query: str,
        context: List[Dict[str, Any]],
        history: List[Dict[str, Any]] = None,
    ) -> str:
        """构建提示词

        - 限制参考文档数量为 RAG_FINAL_TOP_K（默认 3）
        - 在每个文档引用块标注相关度百分比
        """
        top_k = settings.RAG_FINAL_TOP_K
        context_text = ""
        for i, doc in enumerate(context[:top_k]):
            relevance = doc.get("relevance_score")
            if relevance is not None:
                try:
                    pct = int(float(relevance) * 100)
                except (TypeError, ValueError):
                    pct = 0
                label = f"[参考文档 {i+1} (相关度: {pct}%)]"
            else:
                label = f"[参考文档 {i+1}]"
            context_text += f"\n{label}: {doc.get('content', '')[:300]}\n"

        history_text = ""
        if history:
            recent = history[-3:]
            for msg in recent:
                role = "用户" if msg.get("role") == "user" else "助手"
                history_text += f"{role}: {msg.get('content', '')[:120]}\n"

        prompt = f"""你是制造业知识库助手，请基于以下参考文档回答用户问题。

参考文档：
{context_text}

历史对话：
{history_text}

用户问题：{query}

请基于参考文档给出准确、专业的回答。如果参考文档中没有相关信息，请如实说明。回答中请标注引用来源。"""

        return prompt

    def _fallback_response(self, query: str, context: List[Dict]) -> str:
        """降级回复"""
        if not context:
            return "抱歉，我暂时没有找到与您问题相关的知识。请尝试换个方式提问，或者联系管理员补充相关知识。"

        top_doc = context[0]
        return f"根据知识库中的相关内容，关于您提到的“{query[:30]}”，我找到了以下信息：\n\n{top_doc.get('content', '')[:300]}\n\n这来自于知识库中的相关文档。如需更详细的信息，请告诉我具体想了解哪方面。"


generator = ResponseGenerator()
