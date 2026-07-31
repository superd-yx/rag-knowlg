"""
查询改写模块

设计要点：
1. 仅多轮触发：首轮无上下文直接返回原 query（标记 skipped）
2. LLM 改写：Qwen2.5-1.5B 做指代消解 + 省略补全（GPU 推理 ~330ms）
3. 与 embedding 并行：chat.py 用 asyncio.gather 并发执行，不串行增加 TTFT
4. Redis 缓存：改写结果缓存 5 分钟（key 含 history hash + query）

符合 memory 硬约束：RAG 引擎架构中"查询重写"节点的实现。
"""
import time
import hashlib
import json
from typing import List, Dict, Optional, Any
from dataclasses import dataclass, field

from app.core.config import settings
from app.core.logging import logger
from app.core.security import get_redis


@dataclass
class RewriteResult:
    """查询改写结果"""
    original_query: str
    rewritten_query: str
    changed: bool
    source: str  # llm / skipped / cached
    cached: bool
    duration_ms: int
    metadata: Dict[str, Any] = field(default_factory=dict)


class QueryRewriter:
    """查询改写器（仅多轮触发 + LLM 改写 + Redis 缓存）"""

    def __init__(self):
        self._llm_available = bool(settings.LLM_API_KEY and settings.LLM_BASE_URL)

    async def rewrite(self, query: str, history: List[dict]) -> RewriteResult:
        """改写查询（仅多轮触发）

        Args:
            query: 用户最新提问
            history: 对话历史（非空时触发改写）

        Returns:
            RewriteResult
        """
        start = time.time()
        query = (query or "").strip()

        # 1. 首轮或空 history → 跳过改写
        if not history or not query:
            return RewriteResult(
                original_query=query,
                rewritten_query=query,
                changed=False,
                source="skipped",
                cached=False,
                duration_ms=int((time.time() - start) * 1000),
                metadata={"reason": "first_turn_or_empty"},
            )

        # 2. 未启用改写功能
        if not settings.QUERY_REWRITE_ENABLED or not self._llm_available:
            return RewriteResult(
                original_query=query,
                rewritten_query=query,
                changed=False,
                source="skipped",
                cached=False,
                duration_ms=int((time.time() - start) * 1000),
                metadata={"reason": "disabled_or_no_llm"},
            )

        # 3. 先查 Redis 缓存
        cache_key = self._cache_key(query, history)
        try:
            redis = await get_redis()
            cached = await redis.get(cache_key)
            if cached:
                data = json.loads(cached)
                return RewriteResult(
                    original_query=query,
                    rewritten_query=data["rewritten"],
                    changed=data["rewritten"] != query,
                    source="cached",
                    cached=True,
                    duration_ms=int((time.time() - start) * 1000),
                    metadata={"cache_key": cache_key},
                )
        except Exception as e:
            logger.warning(f"读取改写缓存失败: {e}")

        # 4. 调 LLM 改写
        try:
            rewritten = await self._call_llm(query, history)
            changed = rewritten != query

            # 5. 写入 Redis 缓存
            try:
                redis = await get_redis()
                await redis.set(
                    cache_key,
                    json.dumps({"rewritten": rewritten}),
                    ex=settings.QUERY_REWRITE_CACHE_TTL,
                )
            except Exception as e:
                logger.warning(f"写入改写缓存失败: {e}")

            return RewriteResult(
                original_query=query,
                rewritten_query=rewritten,
                changed=changed,
                source="llm",
                cached=False,
                duration_ms=int((time.time() - start) * 1000),
                metadata={"llm_response": rewritten},
            )
        except Exception as e:
            logger.warning(f"LLM 查询改写失败，使用原 query: {e}")
            return RewriteResult(
                original_query=query,
                rewritten_query=query,
                changed=False,
                source="skipped",
                cached=False,
                duration_ms=int((time.time() - start) * 1000),
                metadata={"reason": "llm_error", "error": str(e)},
            )

    async def _call_llm(self, query: str, history: List[dict]) -> str:
        """调用本地 LLM 改写查询（模型配置经 llm_router 路由，未配置回退全局默认）"""
        import httpx
        from app.rag.llm_router import get_task_llm_config, TASK_REWRITE
        prompt = await self._build_rewrite_prompt(query, history)
        cfg = get_task_llm_config(TASK_REWRITE)
        base_url = cfg["base_url"]
        api_key = cfg["api_key"]
        model = cfg["model"]

        async with httpx.AsyncClient(timeout=settings.QUERY_REWRITE_LLM_TIMEOUT) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是查询改写助手。根据对话历史将用户最新问题改写为完整、独立、可检索的查询。仅输出改写后的查询，不要解释。如果原问题已完整，原样输出。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": settings.QUERY_REWRITE_MAX_TOKENS,
                    "stream": False,
                },
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip()

        # 简单清洗：去掉可能的引号、前缀
        content = content.strip("\"'""''")
        # 取第一行（避免 LLM 输出多行解释）
        if "\n" in content:
            content = content.split("\n")[0].strip()
        return content

    async def _build_rewrite_prompt(self, query: str, history: List[dict]) -> str:
        """构造改写 prompt"""
        history_text = ""
        # 取最近 3 轮（6 条消息）
        recent = history[-6:] if len(history) > 6 else history
        for msg in recent:
            role = msg.get("role", "")
            content = (msg.get("content") or "")[:200]
            if role == "user":
                history_text += f"User: {content}\n"
            elif role == "assistant":
                history_text += f"Assistant: {content}\n"

        from app.core.prompt_manager import prompt_manager
        return await prompt_manager.render_prompt("query_rewrite", {
            "query": query,
            "history_text": history_text,
        })

    def _cache_key(self, query: str, history: List[dict]) -> str:
        """构造 Redis 缓存 key（含 history hash + query）"""
        # 取最近 4 条消息做 hash（避免历史过长导致 key 膨胀）
        recent = history[-4:] if len(history) > 4 else history
        history_str = "|".join([
            f"{m.get('role','')}:{(m.get('content') or '')[:100]}"
            for m in recent
        ])
        combined = f"{history_str}||{query}"
        digest = hashlib.sha256(combined.encode("utf-8")).hexdigest()[:32]
        return f"chat:rewrite:{digest}"


# 模块级单例
query_rewriter = QueryRewriter()
