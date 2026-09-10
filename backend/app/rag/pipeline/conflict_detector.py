"""
跨文档冲突检测：同主题文档（共享实体）相似段落 + 结论差异标注

设计要点：
1. 共享实体：复用 app.rag.entity_extractor（规则，CPU），两两文档对共享实体 ≥1 进入候选
2. 相似段落：字符重叠率（SequenceMatcher）> 阈值（默认 0.55）视为同主题段落
3. 结论差异：规则判定（否定词冲突 / 数值冲突），可配置 LLM 做结论句标注（异步可选）
4. 产出 ConflictReport：item_a/b、段落、结论差异、置信度、严重级别
"""
import difflib
import re
from typing import Any, Callable

from app.core.logging import logger
from app.rag.pipeline.types import ConflictReport, ParsedDoc

# 结论句关键词
CONCLUSION_KEYWORDS = [
    "必须", "禁止", "不得", "严禁", "应", "应当", "不应", "不可", "不允许",
    "要求", "建议", "推荐", "允许", "需", "规定",
]
NEGATION_KEYWORDS = ["禁止", "不得", "严禁", "不应", "不可", "不允许", "不要", "勿"]


def _split_paragraphs(doc: ParsedDoc) -> list[str]:
    """文档切段落（跳过过短片段）"""
    text = doc.content or "\n".join(doc.chunks or [])
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if len(p.strip()) >= 20]
    if not paras and len(text.strip()) >= 20:
        paras = [text.strip()]
    return paras


def _paragraph_similarity(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def _conclusion_sentences(paragraph: str) -> list[str]:
    sents = [s.strip() for s in re.split(r"(?<=[。！？；])", paragraph) if s.strip()]
    return [s for s in sents if any(kw in s for kw in CONCLUSION_KEYWORDS)]


def _conclusion_diff(a_sents: list[str], b_sents: list[str]) -> str | None:
    """规则判定结论差异：否定词冲突 / 数值冲突"""
    for sa in a_sents:
        for sb in b_sents:
            neg_a = any(k in sa for k in NEGATION_KEYWORDS)
            neg_b = any(k in sb for k in NEGATION_KEYWORDS)
            if neg_a != neg_b:
                return (
                    f"否定词冲突：A『{sa[:40]}…』 vs B『{sb[:40]}…』"
                )
            nums_a = set(re.findall(r"\d+\.?\d*", sa))
            nums_b = set(re.findall(r"\d+\.?\d*", sb))
            if nums_a and nums_b and not (nums_a & nums_b):
                if len(nums_a) <= 3 and len(nums_b) <= 3:
                    return f"数值冲突：A={sorted(nums_a)} vs B={sorted(nums_b)}"
    return None


class ConflictDetector:
    """冲突检测器（同步 detect + 异步 adetect，LLM 可选）"""

    def __init__(
        self,
        embed_fn: Callable | None = None,
        llm: Any | None = None,
        threshold: float = 0.55,
    ):
        self.embed_fn = embed_fn
        self.llm = llm
        self.threshold = threshold

    def detect(self, items: list[ParsedDoc]) -> list[ConflictReport]:
        """同步冲突检测（规则判定结论差异）

        Args:
            items: 待检测文档列表（含新入库文档与既有同主题文档）

        Returns:
            list[ConflictReport]，按置信度降序
        """
        if len(items) < 2:
            return []
        from app.rag.entity_extractor import entity_extractor

        # 1. 实体抽取
        doc_entities: dict[str, set[str]] = {}
        for doc in items:
            text = f"{doc.title} {doc.content[:2000]}"
            ents = entity_extractor.extract(text, max_entities=15)
            doc_entities[doc.source_id] = {e.name for e in ents}

        reports: list[ConflictReport] = []
        seen_pairs: set[tuple[str, str]] = set()

        # 2. 两两文档对
        for i in range(len(items)):
            for j in range(i + 1, len(items)):
                a, b = items[i], items[j]
                pair = (a.source_id, b.source_id)
                if pair in seen_pairs:
                    continue
                seen_pairs.add(pair)
                shared = (doc_entities.get(a.source_id, set())
                          & doc_entities.get(b.source_id, set()))
                if not shared:
                    continue
                report = self._compare_docs(a, b, sorted(shared))
                if report is not None:
                    reports.append(report)

        reports.sort(key=lambda r: r.confidence, reverse=True)
        return reports

    def _compare_docs(self, a: ParsedDoc, b: ParsedDoc, shared: list[str]) -> ConflictReport | None:
        """单对文档比较：相似段落 + 结论差异"""
        paras_a = _split_paragraphs(a)
        paras_b = _split_paragraphs(b)
        if not paras_a or not paras_b:
            return None

        best_sim = 0.0
        best_pair = None
        for pa in paras_a:
            for pb in paras_b:
                sim = _paragraph_similarity(pa, pb)
                if sim > best_sim:
                    best_sim = sim
                    best_pair = (pa, pb)

        if best_pair is None or best_sim < self.threshold:
            return None

        pa, pb = best_pair
        concl_a = _conclusion_sentences(pa)
        concl_b = _conclusion_sentences(pb)
        diff = _conclusion_diff(concl_a, concl_b)

        confidence = 0.5 + best_sim * 0.3 + (0.2 if diff else 0.0)
        confidence = round(min(confidence, 0.98), 4)
        if diff:
            severity = "high" if best_sim >= 0.7 else "medium"
        else:
            severity = "low"

        return ConflictReport(
            item_a=a.source_id,
            item_b=b.source_id,
            paragraph_a=pa[:500],
            paragraph_b=pb[:500],
            topic=shared[0] if shared else "",
            conclusion_diff=diff or "无结论差异（仅存在相似段落）",
            confidence=confidence,
            shared_entities=shared,
            severity=severity,
        )

    async def adetect(
        self, items: list[ParsedDoc], llm: Any | None = None
    ) -> list[ConflictReport]:
        """异步冲突检测：规则判定 + 可选 LLM 结论差异标注

        未配置 LLM 时退化为 detect() 规则路径。
        """
        reports = self.detect(items)
        llm = llm or self.llm
        if not llm:
            return reports
        for r in reports:
            try:
                diff = await self._llm_conclusion_diff(r, llm)
                if diff:
                    r.conclusion_diff = diff
                    r.confidence = round(min(r.confidence + 0.1, 0.98), 4)
            except Exception as e:
                logger.warning(f"[pipeline.conflict] LLM 结论标注失败: {e}")
        return reports

    async def _llm_conclusion_diff(self, report: ConflictReport, llm) -> str | None:
        """LLM 判定结论差异（可选增强）"""
        try:
            from langchain_core.messages import HumanMessage
        except ImportError:
            return None
        prompt = (
            "判断以下两段文档内容是否在结论上存在冲突（数值/要求/规定不一致）。\n"
            f"段落A：{report.paragraph_a[:300]}\n"
            f"段落B：{report.paragraph_b[:300]}\n"
            "若存在冲突，用一句话说明冲突点；若无冲突输出『无冲突』。"
        )
        resp = await llm.ainvoke([HumanMessage(content=prompt)])
        text = str(getattr(resp, "content", resp)).strip()
        if "无冲突" in text:
            return None
        return text[:200] or None


# 模块级单例
conflict_detector = ConflictDetector()
