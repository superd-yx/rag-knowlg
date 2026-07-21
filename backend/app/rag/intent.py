"""
意图识别模块

设计要点：
1. 规则优先：关键词+正则模式匹配，<5ms 返回（source=rule）
2. LLM 兜底：规则未命中时调 Qwen2.5-1.5B 分类（GPU 推理 ~180ms），默认开启
3. Redis 缓存：LLM 结果缓存 10 分钟，相同 query 不重复分类
4. 5 类意图：knowledge_qa / chitchat / data_query / calculation / other

符合 memory 硬约束：意图分类器在 CPU 跑（规则路径）；
LLM 兜底复用 Ollama 已加载的 Qwen2.5-1.5B 权重（GPU 推理，无额外显存）。
"""
import re
import time
import hashlib
import json
from typing import List, Dict, Optional, Any
from dataclasses import dataclass, field

from app.core.config import settings
from app.core.logging import logger
from app.core.security import get_redis


# 5 类意图
INTENT_KNOWLEDGE_QA = "knowledge_qa"   # 知识问答（默认，走 RAG）
INTENT_CHITCHAT = "chitchat"           # 闲聊（跳过 RAG，直接 LLM 短回复）
INTENT_DATA_QUERY = "data_query"       # 数据查询（本轮占位走 RAG 兜底）
INTENT_CALCULATION = "calculation"     # 计算推理（本轮占位走 RAG 兜底）
INTENT_OTHER = "other"                 # 其他（默认走 RAG）


# 规则模式（按优先级排序，命中即返回）
INTENT_PATTERNS: List[tuple] = [
    # chitchat：问候/感谢/告别/天气/时间/闲聊
    (INTENT_CHITCHAT, [
        r'^(你好|您好|hi|hello|hey|嗨|哈喽|早上好|下午好|晚上好)',
        r'(谢谢|感谢|thanks|thx|多谢|辛苦了)',
        r'(再见|拜拜|bye|goodbye|回见|晚安)',
        r'^(你是谁|你叫什么|介绍.*自己|你能做什么)',
        # 天气/时间/日期类闲聊（与知识库无关，避免误走 RAG）
        r'(天气|下雨|下雪|刮风|气温|温度多少|天气预报|今天热|今天冷)',
        r'(几点|今天日期|今天星期|现在时间|现在几点|今天是几号)',
        # 纯闲聊/情感类（支持数量词变体：讲个/讲1个/讲一个/讲两个 笑话/故事）
        r'(讲.{0,3}个?.{0,3}(笑话|故事)|说.{0,3}个?.{0,3}(笑话|故事))',
        r'(你吃饭了吗|你喜欢什么|无聊|陪我聊天|你会做什么菜)',
        r'(你喜欢我吗|你有女朋友吗|你多大了|你累不累|你困不困)',
    ]),
    # data_query：统计/数量/汇总
    (INTENT_DATA_QUERY, [
        r'(统计|多少|数量|总数|计数|汇总|占比|比例)',
        r'(列出.*所有|查询.*记录|显示.*列表)',
        r'(排名|排序|TOP\s*\d|前\d+)',
    ]),
    # calculation：计算/公式/求值
    (INTENT_CALCULATION, [
        r'(计算|求|公式|等于|加减乘除|平均|总和|平方|开方)',
        r'(\d+\s*[+\-*/]\s*\d+)',
        r'(百分比|千分比|利率|汇率)',
    ]),
]

# 编译正则（启动时一次编译，运行时快速匹配）
_COMPILED_PATTERNS: List[tuple] = [
    (intent, [re.compile(p, re.IGNORECASE) for p in patterns])
    for intent, patterns in INTENT_PATTERNS
]


@dataclass
class IntentResult:
    """意图识别结果"""
    intent: str
    confidence: float
    source: str  # rule / llm / default
    duration_ms: int
    metadata: Dict[str, Any] = field(default_factory=dict)


class IntentClassifier:
    """意图分类器（规则优先 + LLM 兜底）"""

    def __init__(self):
        self._llm_available = bool(settings.LLM_API_KEY and settings.LLM_BASE_URL)

    async def classify(self, query: str, history: Optional[List[dict]] = None) -> IntentResult:
        """识别 query 的意图

        Args:
            query: 用户提问
            history: 对话历史（用于 LLM 兜底时理解上下文）

        Returns:
            IntentResult
        """
        start = time.time()
        query = (query or "").strip()
        if not query:
            return IntentResult(
                intent=INTENT_OTHER, confidence=0.0, source="default",
                duration_ms=0, metadata={"reason": "empty_query"}
            )

        # 1. 规则路径（<5ms）
        rule_result = self._classify_by_rule(query)
        if rule_result:
            rule_result.duration_ms = int((time.time() - start) * 1000)
            return rule_result

        # 2. LLM 兜底（默认开启，GPU 推理 ~180ms）
        if settings.INTENT_USE_LLM_FALLBACK and self._llm_available:
            llm_result = await self._classify_by_llm(query, history or [])
            if llm_result:
                llm_result.duration_ms = int((time.time() - start) * 1000)
                return llm_result

        # 3. 默认 knowledge_qa
        return IntentResult(
            intent=INTENT_KNOWLEDGE_QA, confidence=0.5, source="default",
            duration_ms=int((time.time() - start) * 1000),
            metadata={"reason": "no_rule_no_llm"}
        )

    def _classify_by_rule(self, query: str) -> Optional[IntentResult]:
        """规则匹配：关键词 + 正则模式"""
        for intent, patterns in _COMPILED_PATTERNS:
            for pat in patterns:
                if pat.search(query):
                    return IntentResult(
                        intent=intent,
                        confidence=0.9,  # 规则命中高置信度
                        source="rule",
                        duration_ms=0,
                        metadata={"matched_pattern": pat.pattern},
                    )
        return None

    async def _classify_by_llm(self, query: str, history: List[dict]) -> Optional[IntentResult]:
        """LLM 兜底分类（GPU 推理，Redis 缓存 10 分钟）"""
        # 1. 先查 Redis 缓存
        cache_key = self._cache_key(query)
        try:
            redis = await get_redis()
            cached = await redis.get(cache_key)
            if cached:
                data = json.loads(cached)
                return IntentResult(
                    intent=data["intent"],
                    confidence=data["confidence"],
                    source="llm",
                    duration_ms=0,
                    metadata={"cached": True},
                )
        except Exception as e:
            logger.warning(f"读取意图缓存失败: {e}")

        # 2. 调 LLM 分类
        try:
            intent, confidence = await self._call_llm(query, history)
            # 3. 写入 Redis 缓存
            try:
                redis = await get_redis()
                await redis.set(
                    cache_key,
                    json.dumps({"intent": intent, "confidence": confidence}),
                    ex=settings.INTENT_CACHE_TTL,
                )
            except Exception as e:
                logger.warning(f"写入意图缓存失败: {e}")

            return IntentResult(
                intent=intent,
                confidence=confidence,
                source="llm",
                duration_ms=0,
                metadata={"cached": False},
            )
        except Exception as e:
            logger.warning(f"LLM 意图分类失败，回退默认: {e}")
            return None

    async def _call_llm(self, query: str, history: List[dict]) -> tuple:
        """调用 Qwen2.5-1.5B 分类，返回 (intent, confidence)"""
        import httpx
        prompt = self._build_classify_prompt(query, history)
        base_url = settings.LLM_BASE_URL or "http://localhost:11434/v1"
        api_key = settings.LLM_API_KEY or "ollama"
        model = settings.LLM_MODEL or "qwen2.5:1.5b-instruct-q4_K_M"

        async with httpx.AsyncClient(timeout=settings.INTENT_LLM_TIMEOUT) as client:
            resp = await client.post(
                f"{base_url}/chat/completions",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": "你是意图分类器。仅输出意图标签，不要解释。"},
                        {"role": "user", "content": prompt},
                    ],
                    "temperature": 0.0,
                    "max_tokens": 10,
                    "stream": False,
                },
                headers={"Authorization": f"Bearer {api_key}"},
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"].strip().lower()

        # 解析 LLM 输出
        intent_map = {
            "knowledge_qa": INTENT_KNOWLEDGE_QA,
            "chitchat": INTENT_CHITCHAT,
            "data_query": INTENT_DATA_QUERY,
            "calculation": INTENT_CALCULATION,
            "other": INTENT_OTHER,
        }
        for key, val in intent_map.items():
            if key in content:
                return val, 0.8
        # 未识别则默认 chitchat（安全兜底）：
        # 宁可把知识问答误判为闲聊（返回兜底话术，用户可重新提问），
        # 也不能把闲聊误判为知识问答（走 RAG 返回不相关文档片段，体验差）
        return INTENT_CHITCHAT, 0.6

    def _build_classify_prompt(self, query: str, history: List[dict]) -> str:
        """构造分类 prompt

        优化要点：明确 chitchat 边界，避免闲聊话题被误判为 knowledge_qa。
        核心判定原则：只要不是询问制造业专业知识，都归为 chitchat。
        """
        history_text = ""
        if history:
            recent = history[-3:]  # 最近 3 轮
            for msg in recent:
                role = msg.get("role", "")
                content = (msg.get("content") or "")[:100]
                history_text += f"{role}: {content}\n"
        return f"""你是制造业知识库助手的意图分类器。请将用户查询分类为以下意图之一，仅输出标签：

- knowledge_qa: 知识问答（询问制造业专业知识，如设备维护、工艺流程、操作规程、故障诊断、安全生产等）
- chitchat: 闲聊（与制造业知识库无关的所有话题）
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
{history_text}

用户查询：{query}

意图标签："""

    def _cache_key(self, query: str) -> str:
        """构造 Redis 缓存 key"""
        digest = hashlib.sha256(query.encode("utf-8")).hexdigest()[:32]
        return f"chat:intent:{digest}"


# 模块级单例
intent_classifier = IntentClassifier()
