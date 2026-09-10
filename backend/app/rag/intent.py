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
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any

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
INTENT_PATTERNS: list[tuple] = [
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
    # data_query：统计/数量/汇总 + 台账/订单/工单等业务实体类问题（P1-08）
    (INTENT_DATA_QUERY, [
        r'(统计|多少|数量|总数|计数|汇总|占比|比例)',
        r'(列出.*所有|查询.*记录|显示.*列表)',
        r'(排名|排序|TOP\s*\d|前\d+)',
        # 业务台账/订单/工单实体类问题
        r'(台账|订单|工单|报表|账本)',
        r'(查|查询|看看|查一下|帮我查).{0,10}(台账|订单|工单|记录|数据|数量|金额|库存|名单|明细)',
        r'(多少|几)(条|个|笔|单|台|张|份|件)',
        r'(最近|本月|上月|本周|上周|全年|今年|近.{0,3}(天|周|月)).{0,8}(订单|工单|台账|记录)',
        r'(按.{0,6}(统计|汇总|分组).{0,10}(数量|金额|占比|比例))',
        r'(哪个|哪些|谁|什么类型).{0,8}(最多|最少|最高|最低|第一|数量最多)',
    ]),
    # calculation：计算/公式/求值
    (INTENT_CALCULATION, [
        r'(计算|求|公式|等于|加减乘除|平均|总和|平方|开方)',
        r'(\d+\s*[+\-*/]\s*\d+)',
        r'(百分比|千分比|利率|汇率)',
    ]),
]

# 编译正则（启动时一次编译，运行时快速匹配）
_COMPILED_PATTERNS: list[tuple] = [
    (intent, [re.compile(p, re.IGNORECASE) for p in patterns])
    for intent, patterns in INTENT_PATTERNS
]

# ===== P1-08: 数据类问题路由细分（data / doc / mixed）=====
# data_query 意图下进一步区分：
# - data   : 纯数据需求（走 Text-to-SQL 只读查询）
# - doc    : 文档语境（如"工单处理流程"，data_query 误命中，回退知识检索）
# - mixed  : 同时含文档语境与数据需求（检索 + 数据查询融合生成）
DATA_ENTITY_KEYWORDS = [
    "台账", "订单", "工单", "账本", "报表", "库存", "明细", "记录",
    "数量", "统计", "汇总", "总数", "计数", "占比", "比例", "排名", "排序",
    "金额", "单价", "笔数", "列表", "分布", "笔数",
    "count", "top",
]
DOC_CONTEXT_KEYWORDS = [
    "规程", "流程", "步骤", "说明", "操作", "维护", "保养", "工艺", "标准",
    "规范", "要求", "故障", "原因", "如何", "怎么", "为什么", "是什么",
    "介绍", "定义", "手册", "指南", "安全", "注意", "禁止", "处理",
]


def detect_data_route(query: str) -> str:
    """判断 data_query 类问题的具体路由：'data' | 'doc' | 'mixed'"""
    q = (query or "").lower()
    has_data = any(kw in q for kw in DATA_ENTITY_KEYWORDS)
    has_doc = any(kw in q for kw in DOC_CONTEXT_KEYWORDS)
    if has_data and has_doc:
        return "mixed"
    if has_data:
        return "data"
    return "doc"


@dataclass
class IntentResult:
    """意图识别结果"""
    intent: str
    confidence: float
    source: str  # rule / llm / default
    duration_ms: int
    metadata: dict[str, Any] = field(default_factory=dict)


class IntentClassifier:
    """意图分类器（规则优先 + LLM 兜底）"""

    def __init__(self):
        self._llm_available = bool(settings.LLM_API_KEY and settings.LLM_BASE_URL)

    async def classify(self, query: str, history: list[dict] | None = None) -> IntentResult:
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

    def _classify_by_rule(self, query: str) -> IntentResult | None:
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

    async def _classify_by_llm(self, query: str, history: list[dict]) -> IntentResult | None:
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

    async def _call_llm(self, query: str, history: list[dict]) -> tuple:
        """调用 LLM 分类，返回 (intent, confidence)"""
        import httpx

        from app.rag.llm_router import TASK_INTENT, get_task_llm_config
        prompt = await self._build_classify_prompt(query, history)
        cfg = get_task_llm_config(TASK_INTENT)
        base_url = cfg["base_url"]
        api_key = cfg["api_key"]
        model = cfg["model"]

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

    async def _build_classify_prompt(self, query: str, history: list[dict]) -> str:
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
        from app.core.prompt_manager import prompt_manager
        return await prompt_manager.render_prompt("intent_classify", {
            "query": query,
            "history_text": history_text,
        })

    def _cache_key(self, query: str) -> str:
        """构造 Redis 缓存 key"""
        digest = hashlib.sha256(query.encode("utf-8")).hexdigest()[:32]
        return f"chat:intent:{digest}"


# 模块级单例
intent_classifier = IntentClassifier()
