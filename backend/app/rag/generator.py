"""
生成器模块：LLM 回复生成
"""
from typing import List, Dict, Any
from app.core.config import settings
from app.core.logging import logger


class ResponseGenerator:
    """LLM 回复生成器"""

    def __init__(self):
        self.provider = settings.LLM_PROVIDER
        self.model = settings.LLM_MODEL
        self.api_key = settings.LLM_API_KEY
        self.base_url = settings.LLM_BASE_URL
        self._llm = None

    async def generate(
        self,
        query: str,
        context: List[Dict[str, Any]],
        history: List[Dict[str, Any]] = None,
        stream: bool = False,
    ) -> str:
        """
        基于检索上下文生成回复
        """
        # 构建 Prompt
        prompt = self._build_prompt(query, context, history)

        # 调用 LLM
        if self.api_key:
            try:
                return await self._call_llm(prompt, stream)
            except Exception as e:
                logger.warning(f"LLM 调用失败: {e}")

        # 降级回复
        return self._fallback_response(query, context)

    def _build_prompt(
        self,
        query: str,
        context: List[Dict[str, Any]],
        history: List[Dict[str, Any]] = None,
    ) -> str:
        """构建提示词"""
        context_text = ""
        for i, doc in enumerate(context[:5]):
            context_text += f"\n[参考文档 {i+1}]: {doc.get('content', '')[:500]}\n"

        history_text = ""
        if history:
            recent = history[-6:]
            for msg in recent:
                role = "用户" if msg.get("role") == "user" else "助手"
                history_text += f"{role}: {msg.get('content', '')[:200]}\n"

        prompt = f"""你是制造业知识库助手，请基于以下参考文档回答用户问题。

参考文档：
{context_text}

历史对话：
{history_text}

用户问题：{query}

请基于参考文档给出准确、专业的回答。如果参考文档中没有相关信息，请如实说明。回答中请标注引用来源。"""

        return prompt

    async def _call_llm(self, prompt: str, stream: bool = False) -> str:
        """调用 LLM 接口（LangChain ChatOpenAI，兼容 OpenAI / Ollama 等 OpenAI 兼容服务）"""
        from langchain_openai import ChatOpenAI
        from langchain_core.messages import HumanMessage

        # base_url 缺省指向本地 Ollama 的 OpenAI 兼容端点
        base_url = self.base_url or "http://localhost:11434/v1"
        llm = ChatOpenAI(
            model=self.model,
            api_key=self.api_key,
            base_url=base_url,
            temperature=0.7,
            streaming=stream,
        )
        response = await llm.ainvoke([HumanMessage(content=prompt)])
        return response.content

    def _fallback_response(self, query: str, context: List[Dict]) -> str:
        """降级回复"""
        if not context:
            return "抱歉，我暂时没有找到与您问题相关的知识。请尝试换个方式提问，或者联系管理员补充相关知识。"

        top_doc = context[0]
        return f"根据知识库中的相关内容，关于您提到的“{query[:30]}”，我找到了以下信息：\n\n{top_doc.get('content', '')[:300]}\n\n这来自于知识库中的相关文档。如需更详细的信息，请告诉我具体想了解哪方面。"


generator = ResponseGenerator()