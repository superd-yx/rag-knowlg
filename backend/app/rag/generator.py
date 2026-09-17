"""
生成器模块：LLM 回复生成

设计要点（Phase A 优化）：
1. 单例 LLM：__init__ 中创建 ChatOpenAI 实例并复用，避免每条消息重建客户端
2. 真流式：generate_stream() 用 astream() 逐 chunk yield，支持首 token 快速返回
3. 一致性：temperature=0 + seed=42 保证同一问题回答一致
4. 顶层 import：避免每条消息重复 import 开销
5. [P1] 内容去重：相似 chunk 去重
6. [Task 6] 表格结构化压缩：去 markdown 装饰（[表格] 标记 / | 分隔 / |---| 分隔行），降 token
7. [Task 7] token 预算裁剪：按 LLM 上下文窗口预算注入 context，替代固定 3/5/7 条
8. [P1] 幻觉检测：答案关键信息是否在 context 中有支撑
"""
import hashlib
import math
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


# ==================== Task 6: 表格内容结构化压缩 ====================

# 匹配 [表格] … [/表格] 区块（含换行，非贪婪）
_TABLE_BLOCK_RE = re.compile(r'\[表格\](.*?)\[/表格\]', re.DOTALL)
# markdown 表格分隔行单元格（---、---:、:---、:---:）
_TABLE_SEPARATOR_CELL_RE = re.compile(r'^:?-{2,}:?$')


def _compact_table_block(block_body: str) -> str | None:
    """压缩单个表格块体（``[表格]`` / ``[/表格]`` 之间的内容）

    规则：每行按 ``|`` 切分 → 去空白 → 丢弃空白单元格与 markdown 分隔行，
    以「首列为参数项名称，其余非空列用空格连接为值」拼成 ``参数项=值``，
    行间用全角竖线 ``｜`` 连接。

    安全降级：解析后有效行不足 2 行（仅表头行 / 无数据行）时返回 None，
    由调用方保留原文。
    """
    rows: list[list[str]] = []
    for raw_line in block_body.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        cells = [c.strip() for c in line.split("|")]
        non_empty = [c for c in cells if c]
        if not non_empty:
            continue
        # 丢弃 markdown 分隔行（如 |---|---| / :---:）
        if all(_TABLE_SEPARATOR_CELL_RE.match(c) for c in non_empty):
            continue
        rows.append(non_empty)

    # 安全降级：无数据行 / 解析后行数不足
    if len(rows) < 2:
        return None

    entries: list[str] = []
    for cells in rows:
        if len(cells) > 1:
            entries.append(f"{cells[0]}={' '.join(cells[1:])}")
        else:
            entries.append(cells[0])
    return "｜".join(entries)


def compact_table_content(content: str) -> str:
    """[Task 6] 表格内容结构化压缩：``[表格]…[/表格]`` → ``参数项=数值 单位｜…``

    压缩规则：
    - 仅处理被 ``[表格]`` / ``[/表格]`` 包裹的区块，区块外文本原样保留
    - 每行按 ``|`` 切分，丢弃空白单元格与 markdown 分隔行（``|---|`` 之类）
    - 首列作为参数项名称，其余非空列用空格连接为该项的值（``转速=3000 r/min``）
    - 行间用全角竖线 ``｜`` 连接，并去掉 ``[表格]`` / ``[/表格]`` 标记

    降级策略（任一命中即原样返回，不抛异常、不修改输入）：
    - 内容为空、无 ``[表格]`` 标记、``[表格]`` 未闭合
    - 单个表格块解析后行数不足 2 行（仅表头行 / 无数据行）
    - 所有表格块都无法安全压缩，或压缩后总字符数未减少

    保证：所有数值 / 单位 / 参数项名称均被保留（仅分隔符变化）；
    成功压缩时输出字符数严格小于原文。
    """
    if not content or "[表格]" not in content or "[/表格]" not in content:
        return content

    parts: list[str] = []
    last = 0
    replaced_any = False
    for m in _TABLE_BLOCK_RE.finditer(content):
        parts.append(content[last:m.start()])
        compacted = _compact_table_block(m.group(1))
        if compacted is None:
            # 该块结构异常：保留原文
            parts.append(m.group(0))
        else:
            replaced_any = True
            parts.append(compacted)
        last = m.end()
    parts.append(content[last:])

    if not replaced_any:
        return content
    result = "".join(parts)
    # 硬要求：输出必须严格小于原文，否则放弃压缩
    return result if len(result) < len(content) else content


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

    @staticmethod
    def _estimate_tokens(text: str) -> int:
        """[Task 7] 估算文本 token 数（中文约 1.5 字符/token）

        注意：这是**估算而非真实分词**——不引入 tiktoken 等依赖，仅按字符数粗略
        折算（``ceil(len(text) / 1.5)``）。误差可接受：预算已按上下文窗口的 70%
        留出余量，用于把 context 控制在 LLM 上下文窗口内。
        """
        if not text:
            return 0
        return int(math.ceil(len(text) / 1.5))

    def _compact_table_chunks(self, context: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """[Task 6] 对 source_type=='table' 的 chunk 做表格结构化压缩

        source_type 可能在 ``doc["source_type"]`` 或 ``doc["chunk_meta"]["source_type"]``，
        两种位置均兼容。返回**新的列表**（表格 chunk 生成 content 副本），
        不原地修改入参 dict，避免影响调用方持有的 sources。
        """
        compacted: list[dict[str, Any]] = []
        for doc in context:
            if not isinstance(doc, dict):
                compacted.append(doc)
                continue
            meta = doc.get("chunk_meta")
            source_type = doc.get("source_type")
            if not source_type and isinstance(meta, dict):
                source_type = meta.get("source_type")
            if source_type != "table":
                compacted.append(doc)
                continue
            original = doc.get("content") or ""
            new_content = compact_table_content(original)
            if new_content == original:
                compacted.append(doc)
            else:
                copy_doc = dict(doc)
                copy_doc["content"] = new_content
                compacted.append(copy_doc)
        return compacted

    def _select_context_within_budget(
        self, context: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int, int]:
        """[Task 7] 按 LLM 上下文 token 预算挑选注入的 chunk（保持相关性降序顺序）

        - 逐条累加 content 的估算 token，超出 ``settings.RAG_CONTEXT_TOKEN_BUDGET``
          的低相关 chunk 不注入
        - 至少保留 1 条（避免 context 被全部裁光）

        Returns:
            (注入的 chunk 列表, 被裁剪数, 注入内容的估算 token 总数)
        """
        budget = settings.RAG_CONTEXT_TOKEN_BUDGET
        injected: list[dict[str, Any]] = []
        used = 0
        dropped = 0
        for doc in context:
            if not isinstance(doc, dict):
                injected.append(doc)
                continue
            cost = self._estimate_tokens(doc.get("content") or "")
            if injected and used + cost > budget:
                dropped += 1
                continue
            injected.append(doc)
            used += cost
        return injected, dropped, used

    @staticmethod
    def _classify_source_attribute(doc: dict[str, Any]) -> str | None:
        """[串答修复] 判定切片的来源内容属性（``device_spec`` / ``process_param`` / ``None``）

        信号来源依次为（均为强信号）：
        - ``title``（文种标题）：如「XX 设备参数表」/「XX 工艺卡」
        - ``section_path``（章节路径）：工艺文档通常含「工艺卡/工艺规程/切削」等，取自
          顶层字段或 ``chunk_meta``（chat.py 已把 ``chunk_meta`` 属性扁平到顶层，这里两处兼容）
        - ``content`` 前缀（前 300 字符）：仅在标题+章节均无明确属性时兜底

        复用 ``attr_normalizer.normalize_attribute`` 的"最长优先 + 区间独占"匹配，
        保证「工艺参数表」里的「参数」不会被误判为设备规格。

        规则：仅当 ``normalize_attribute`` 明确输出单一属性时才返回该属性；
        返回 ``None`` 表示无明确属性信号，调用方据此"保留切片"，避免误伤正确切片。
        """
        from app.rag.attr_normalizer import normalize_attribute

        title = doc.get("title") or doc.get("item_title") or ""
        meta = doc.get("chunk_meta") if isinstance(doc.get("chunk_meta"), dict) else {}
        section = doc.get("section_path") or meta.get("section_path") or ""
        strong = f"{title} {section}".strip()
        if strong:
            attr = normalize_attribute(strong).get("attribute")
            if attr:
                return attr
        content = doc.get("content") or ""
        if content:
            attr = normalize_attribute(content[:300]).get("attribute")
            if attr:
                return attr
        return None

    @staticmethod
    def _filter_attr_conflicts(
        query: str, context: list[dict[str, Any]]
    ) -> tuple[list[dict[str, Any]], int]:
        """[串答修复] 生成前属性冲突剔除：剔除与问题属性明确冲突的切片

        仅当「问题属性」与「切片来源属性」**均已被明确识别且相互冲突**时，
        才从注入 prompt 的 context 中剔除该切片（仍保留在 ``sources`` 展示，
        但不再进 prompt），避免 LLM 套用其他设备规格/工艺章节的数值（串答残留）。

        保守原则（绝不误伤正确切片）：
        - 问题属性识别不明确（``None``）→ 全部保留
        - 切片来源属性不明确（``None``）→ 该切片保留
        - 属性相同/无关 → 保留

        Returns:
            (剔除后用于生成的 context 列表, 被剔除数)
        """
        from app.rag.attr_normalizer import normalize_attribute

        if not settings.RAG_ATTR_CONFLICT_FILTER_ENABLED:
            return context, 0
        q_attr = normalize_attribute(query).get("attribute")
        if q_attr is None:
            return context, 0

        kept: list[dict[str, Any]] = []
        dropped = 0
        for doc in context:
            if not isinstance(doc, dict):
                kept.append(doc)
                continue
            src_attr = ResponseGenerator._classify_source_attribute(doc)
            if src_attr is not None and src_attr != q_attr:
                dropped += 1
                logger.info(
                    f"[串答修复] 剔除非注入属性冲突切片: 问题属性={q_attr}, 切片属性={src_attr}, "
                    f"title={(doc.get('title') or '')[:50]!r}"
                )
                continue
            kept.append(doc)
        return kept, dropped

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

    @staticmethod
    def check_answer_grounding(
        answer: str, query: str, context: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """[运行时] 答案来源一致性校验：数值是否可追溯到"与问题实体一致的切片"

        与 detect_hallucination 的区别：
        - detect_hallucination：**全局比对**，只检查答案中的数值是否在整个 context 中出现过，
          目前仅被离线评测调用。缺陷：当检索命中"同一设备但错误章节"时（例如问"设备参数基准"
          却召回"工艺卡切削用量"），错误数值确实在 context 中，会被判 risk=0，抓不到问题。
        - check_answer_grounding：**实体约束比对**，数值不仅要在 context 中，还必须出现在
          "包含问题实体的那条切片"里，否则视为无支撑。用于运行时 SSE done 事件透出校验结果，
          可抓"来源张冠李戴"类错误。

        Args:
            answer: LLM 生成的完整答案文本
            query: 实际用于检索的查询（用于抽取问题实体）
            context: 实际送入生成的来源切片列表（每项含 content/title/chunk_id）

        Returns:
            {
                "grounded": bool,                  # 无未支撑数值即 True
                "unsupported_numbers": list[str],  # 未能在实体匹配切片中找到的数值
                "supported_numbers": list[str],    # 能被实体匹配切片支撑的数值
                "matched_chunk_ids": list[str],    # 参与校验的切片 ID
                                                   # （实体匹配成功=实体匹配切片；兜底=全部 context）
                "entity_matched": bool,            # 是否成功定位到实体匹配切片
            }
        """
        empty_result = {
            "grounded": True,
            "unsupported_numbers": [],
            "supported_numbers": [],
            "matched_chunk_ids": [],
            "entity_matched": False,
        }
        # 空答案或空 context：直接返回空的 grounded 结果，不报错
        if not answer or not context:
            return empty_result

        # 1. 抽取答案中的数值：复用 detect_hallucination 的数值正则，保持口径一致
        # （该正则尾部的 \s* 在"数值 + 非白名单单位"（如 "8000 rpm"）时会带上尾随空格，
        #   此处仅对抽取结果做 strip 归一化，正则本身与 detect_hallucination 完全一致）
        number_pattern = re.compile(
            r'\d+\.?\d*\s*(?:mm|cm|m|kg|g|℃|°C|MPa|kPa|V|A|W|kW|Hz|%|±|度|倍|次|小时|分钟|秒|天|周|月|年|±\d+)?'
        )
        numbers_in_answer = [n for n in dict.fromkeys(m.strip() for m in number_pattern.findall(answer)) if n]
        if not numbers_in_answer:
            return empty_result

        # 2. 定位实体匹配切片：复用 retriever 的实体抽取（局部 import，规避潜在循环依赖）
        try:
            from app.rag.retriever import HybridRetriever
            query_entities = HybridRetriever._extract_query_entities(query)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[grounding] 问题实体抽取失败，退回全量 context 校验: {e}")
            query_entities = set()

        matched_chunks: list[dict[str, Any]] = []
        if query_entities:
            for doc in context:
                content = (doc.get("content") or "").lower()
                title = (doc.get("title") or doc.get("item_title") or "").lower()
                if any(e in content or e in title for e in query_entities):
                    matched_chunks.append(doc)

        entity_matched = bool(matched_chunks)
        # 4. 兜底（避免误报）：未能定位实体匹配切片时，退回全部 context 做校验
        if not entity_matched:
            matched_chunks = list(context)

        # 3. 校验：数值是否出现在"参与校验切片的文本拼接"中
        grounding_context = "\n".join(doc.get("content", "") for doc in matched_chunks)
        supported: list[str] = []
        unsupported: list[str] = []
        for num in numbers_in_answer:
            if num in grounding_context:
                supported.append(num)
            else:
                unsupported.append(num)

        matched_chunk_ids = [
            str(doc.get("chunk_id") or doc.get("id") or "")
            for doc in matched_chunks
            if doc.get("chunk_id") or doc.get("id")
        ]

        return {
            "grounded": len(unsupported) == 0,
            "unsupported_numbers": unsupported,
            "supported_numbers": supported,
            "matched_chunk_ids": matched_chunk_ids,
            "entity_matched": entity_matched,
        }

    async def generate(
        self,
        query: str,
        context: list[dict[str, Any]],
        history: list[dict[str, Any]] = None,
        stream: bool = False,
        intent: str = "knowledge_qa",
        stats: dict | None = None,
    ) -> str:
        """基于检索上下文生成完整回复（非流式，用于离线 QA 对生成等场景）

        stats: 可选，透传给 _build_prompt 收集 context 统计（由调用方传入局部 dict，
               保证单例并发安全）
        """
        from app.metrics import classify_error, inc_error, inc_service
        inc_service("对话引擎")
        prompt = await self._build_prompt(query, context, history, intent=intent, stats=stats)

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
        stats: dict | None = None,
    ) -> AsyncGenerator[str, None]:
        """流式生成回复：逐 chunk yield，支持首 token 快速返回

        用法：
            async for chunk in generator.generate_stream(query, context, history, attachments):
                yield chunk

        attachments: 用户上传附件的解析文本列表，作为独立"用户上传附件"上下文段
        （与 RAG 参考文档段分开），让 LLM 基于附件内容回答。
        intent: 意图分类结果，用于定制指令（data_query/calculation 等）
        stats: 可选，透传给 _build_prompt 收集 context 统计（由调用方传入局部 dict，
               保证单例并发安全；generate_stream 只透传，不持有任何实例状态）
        """
        prompt = await self._build_prompt(query, context, history, attachments, intent=intent, stats=stats)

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
        stats: dict | None = None,
    ) -> str:
        """构建提示词

        - [P1] 内容去重：相似 chunk 去重
        - [Task 6] 表格 chunk 结构化压缩（去 [表格] 标记 / | 分隔 / |---| 分隔行）
        - [Task 7] 用 LLM 上下文 token 预算替代固定 3/5/7 条 + 固定字符数截断
        - 在每个文档引用块标注相关度百分比
        - 附件内容作为独立"用户上传附件"段，优先级高于 RAG 参考文档
        - 有历史对话时明确强调"回答新问题，不要复述历史答案"
        - [P3] intent 定制指令：data_query 强调结构化数据呈现，calculation 强调计算步骤

        stats: 可选 dict，写入本次 context 统计
               {"context_injected": int, "context_dropped": int,
                "context_estimated_tokens": int}。
               **由调用方传入局部 dict**（不写 self 属性），避免单例并发竞态。
        """
        # [串答修复] 生成前属性冲突剔除：仅剔除"问题属性与切片来源属性明确冲突"的切片。
        # 被剔除切片仍保留在调用方 sources 中展示，但不再进 prompt，从源头规避"套用其他章节数值"
        # 的串答残留。属性识别不确定一律保留，绝不误伤正确切片。
        # 在去重/压缩/预算裁剪之前执行，保证后续环节只作用于已过滤的注入候选。
        context, attr_dropped = self._filter_attr_conflicts(query, context)
        if attr_dropped:
            logger.info(f"[串答修复] 属性冲突剔除 {attr_dropped} 条切片（仅影响 prompt 注入，不影响 sources 展示与 grounding）")

        # [P1] 内容去重 + [Task 6] 表格结构化压缩（生成新副本，不修改入参 dict）
        context = self._compact_table_chunks(self._dedup_context(context))

        # [Task 7] token 预算裁剪：按相关度降序累加估算 token，超预算的低相关 chunk 不注入
        context, context_dropped, context_estimated_tokens = self._select_context_within_budget(context)
        top_k = len(context)
        if stats is not None:
            stats["context_injected"] = len(context)
            stats["context_dropped"] = context_dropped
            stats["context_estimated_tokens"] = context_estimated_tokens
        if context_dropped:
            logger.info(
                f"[Task 7] context token 预算裁剪: 注入={len(context)} 条, "
                f"裁剪={context_dropped} 条, 估算 tokens={context_estimated_tokens}, "
                f"预算={settings.RAG_CONTEXT_TOKEN_BUDGET}"
            )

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
        # 以来源一致性为作答前置条件，避免弱证据下硬答
        # 引用来源由前端参考来源功能展示，不在回答文本中添加 [参考文档 N] 标记
        has_attachments = bool(attachments)
        instruction_parts = ["请严格基于以上参考文档回答用户问题"]
        if has_attachments:
            instruction_parts.append("优先从【用户上传附件】中提取与问题相关的内容作答")
        instruction_parts.append("仅当参考文档中出现与问题中设备型号/编号/文档主题一致的信息时才作答；不一致时必须明确说明不一致，不得直接套用其他设备或其他章节的内容")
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
