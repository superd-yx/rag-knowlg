"""
清洗模块：去水印/页眉页脚 + 精确/语义去重 + 单位·术语统一

设计要点：
1. 规则来源可配置（内置默认 / JSON 文件 / DB 预留），rules 结构与内置 DEFAULT_RULES 对齐
2. 精确去重：content_hash（sha256）命中即剔除，记录 dedup_trace 供血缘追溯
3. 语义去重：embedding 余弦相似度 > 阈值（默认 0.92）视为近似重复；
   clean() 同步路径仅做规则清洗+精确去重，aclean() 异步路径额外做语义去重
4. 单位/术语统一：可配置规则表（"℃"→"度"、数量词 "台"→"套" 等），
   数量词使用正则边界避免误伤（如"台架"）
"""
import hashlib
import inspect
import json
import re
from copy import deepcopy
from typing import Any, Callable

from app.core.logging import logger
from app.rag.pipeline.types import CleanItem, CleanResult, DedupRecord, ParsedDoc

# 内置默认规则（规则来源可被 JSON 文件 / DB 覆盖）
DEFAULT_RULES: dict[str, Any] = {
    "enabled": {"watermark": True, "dedup": True, "term_unify": True},
    "semantic_dedup_threshold": 0.92,
    # 页眉页脚/水印行匹配：按行匹配，命中即移除
    "watermark_patterns": [
        r"^\s*第\s*\d+\s*页\s*(共\s*\d+\s*页)?\s*$",          # 第 X 页（共 Y 页）
        r"^\s*[-—–_]{2,}\s*\d+\s*[-—–_]{2,}\s*$",            # ---- 3 ----
        r"^\s*-+\s*\d+\s*-+\s*$",
        r"^\s*[-—–_=*]{3,}\s*$",                              # 纯分隔线（页眉/页脚装饰）
        r"^\s*\d+\s*/\s*\d+\s*$",                              # 2/10
        r"^\s*[Pp]age\s*\d+\s*(of\s*\d+)?\s*$",               # Page 1 of 5
        r"^\s*(机密|绝密|内部资料|内部文件|仅供内部使用|严禁外传|商业机密|Confidential|Secret)\s*$",
        r"^\s*[◎●■□★※✦✎✔✓]{1,3}\s*$",                        # 水印符号
        r"^\s*(www\.|http[s]?://)[^\s]+\s*$",                  # 页脚网址
    ],
    # 单位/术语统一规则：mode=replace 直接替换；mode=regex 正则替换（带边界）
    "term_rules": [
        {"mode": "replace", "pattern": "℃", "replacement": "度", "note": "温度单位统一"},
        {"mode": "regex", "pattern": r"(\d+)\s*台(?![架])", "replacement": r"\1 套", "note": "设备计量单位统一（示例规则）"},
        {"mode": "replace", "pattern": "耐压强度", "replacement": "抗压强度", "note": "术语统一"},
        {"mode": "replace", "pattern": "百分数", "replacement": "百分比", "note": "术语统一"},
    ],
    "min_item_chars": 5,          # 过短片段直接丢弃
    "max_item_chars": 4000,       # 超长片段截断（避免 embedding 超限）
}


def load_rules(source: str = "default") -> dict[str, Any]:
    """加载清洗规则

    source:
      - "default"：内置默认规则
      - JSON 文件路径：读取后与默认规则深合并
      - "db"：预留 DB 规则表（未建表时返回默认，不抛错）
    """
    rules = deepcopy(DEFAULT_RULES)
    if not source or source == "default":
        return rules
    if source == "db":
        # P1-13：从治理规则表（governance_rules）加载启用的清洗/去重/术语规则，
        # 与内置默认深合并；未建表/异常时静默降级默认规则
        try:
            from app.models.governance import GovernanceRule
            from app.workers.db import sync_session_scope
            rows = []
            with sync_session_scope() as _db:
                rows = (
                    _db.query(GovernanceRule)
                    .filter(
                        GovernanceRule.enabled.is_(True),
                        GovernanceRule.rule_type.in_(["clean", "dedup", "term"]),
                    )
                    .order_by(GovernanceRule.version.desc())
                    .all()
                )
            for row in rows:
                _deep_merge(rules, row.config_json or {})
            if rows:
                logger.info(f"[pipeline.cleaner] 从治理规则表加载清洗规则: {len(rows)} 条")
        except Exception as e:
            logger.warning(f"[pipeline.cleaner] 治理规则表加载失败，使用默认: {e}")
        return rules
    if source.endswith(".json") and _path_exists(source):
        try:
            with open(source, "r", encoding="utf-8") as f:
                custom = json.load(f)
            _deep_merge(rules, custom)
            logger.info(f"[pipeline.cleaner] 从 {source} 加载清洗规则")
        except Exception as e:
            logger.warning(f"[pipeline.cleaner] 加载规则文件失败，使用默认: {e}")
    return rules


def _path_exists(path: str) -> bool:
    try:
        import os
        return os.path.exists(path)
    except Exception:
        return False


def _deep_merge(base: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def content_hash(text: str) -> str:
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


def _cosine(a: list[float], b: list[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    import math
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0 or nb == 0:
        return 0.0
    return dot / (na * nb)


class PipelineCleaner:
    """清洗器（同步 clean + 异步 aclean，语义去重依赖 embed_fn）"""

    def __init__(self, embed_fn: Callable | None = None, rules: dict | None = None):
        self.embed_fn = embed_fn
        self.rules = rules or load_rules("default")

    # ==================== 规则清洗（同步） ====================

    def clean(self, doc: ParsedDoc, rules: dict | None = None) -> CleanResult:
        """同步清洗：去水印/页眉页脚 + 单位术语统一 + 精确去重

        若构造时提供了同步 embed_fn，则额外执行语义去重。
        异步 embed_fn 的语义去重请使用 aclean()。
        """
        rules = rules or self.rules
        enabled = rules.get("enabled", {})
        original_items = self._split_items(doc)

        result = CleanResult(original_count=len(original_items))

        # 1) 去水印/页眉页脚
        if enabled.get("watermark", True):
            patterns = [re.compile(p) for p in rules.get("watermark_patterns", [])]
            filtered = []
            for it in original_items:
                new_text, removed = _strip_matching_lines(it.text, patterns)
                if removed > 0:
                    result.removed_watermarks += removed
                it.text = new_text
                if it.text.strip():
                    filtered.append(it)
            original_items = filtered

        # 2) 单位/术语统一
        if enabled.get("term_unify", True):
            for it in original_items:
                new_text, count = _unify_terms(it.text, rules.get("term_rules", []))
                result.unified_terms += count
                it.text = new_text

        # 3) 去重（精确 + 可选语义）
        if enabled.get("dedup", True):
            keep = self._dedup_exact(original_items, result)
            if self.embed_fn is not None and not inspect.iscoroutinefunction(self.embed_fn):
                keep = self._dedup_semantic(keep, result, rules, self.embed_fn)
            original_items = keep

        # 4) 长度过滤 + 截断
        final_items = []
        for it in original_items:
            t = it.text.strip()
            if len(t) < rules.get("min_item_chars", 5):
                continue
            if len(t) > rules.get("max_item_chars", 4000):
                t = t[: rules.get("max_item_chars", 4000)]
            it.text = t
            it.content_hash = it.content_hash or content_hash(t)
            final_items.append(it)

        result.items = final_items
        result.final_count = len(final_items)
        return result

    async def aclean(self, doc: ParsedDoc, rules: dict | None = None) -> CleanResult:
        """异步清洗：规则清洗 + 语义去重（embed_fn 为异步可调用）"""
        rules = rules or self.rules
        result = self.clean(doc, rules)   # 先做同步规则清洗 + 精确去重
        if not rules.get("enabled", {}).get("dedup", True):
            return result
        if self.embed_fn is None:
            logger.info("[pipeline.cleaner] 未配置 embed_fn，语义去重跳过")
            return result
        if len(result.items) < 2:
            return result
        threshold = rules.get("semantic_dedup_threshold", 0.92)
        max_chars = rules.get("max_item_chars", 4000)
        texts = [it.text[:max_chars] for it in result.items]
        try:
            embeddings = await self.embed_fn(texts)
        except Exception as e:
            logger.warning(f"[pipeline.cleaner] 语义去重失败，跳过: {e}")
            return result
        if not embeddings or len(embeddings) != len(result.items):
            logger.warning("[pipeline.cleaner] embedding 数量不匹配，跳过语义去重")
            return result

        keep: list[CleanItem] = []
        keep_vecs: list[list[float]] = []
        for it, vec in zip(result.items, embeddings):
            dup = None
            dup_sim = 0.0
            for kept_vec, kept_item in zip(keep_vecs, keep):
                sim = _cosine(vec, kept_vec)
                if sim >= threshold and sim > dup_sim:
                    dup = kept_item
                    dup_sim = sim
            if dup is not None:
                it.is_duplicate = True
                result.dedup_trace.append(DedupRecord(
                    keep_hash=dup.content_hash,
                    keep_preview=dup.text[:40],
                    dup_of_hash=it.content_hash,
                    reason="semantic",
                    similarity=round(dup_sim, 4),
                ))
                continue
            keep.append(it)
            keep_vecs.append(vec)
        result.items = keep
        result.final_count = len(keep)
        return result

    # ==================== 内部实现 ====================

    def _split_items(self, doc: ParsedDoc) -> list[CleanItem]:
        """把文档切成清洗粒度条目（段落级）"""
        raw = doc.chunks if doc.chunks else []
        if not raw and doc.content:
            # 按空行/换行切分为段落
            raw = [p.strip() for p in re.split(r"\n\s*\n|\n", doc.content) if p.strip()]
        if not raw:
            raw = [doc.content]
        items = []
        for idx, para in enumerate(raw):
            if not para or not para.strip():
                continue
            items.append(CleanItem(
                text=para.strip(),
                section=doc.meta.get("section", "") if doc.meta else "",
                seq=idx,
                content_hash=content_hash(para),
            ))
        return items

    def _dedup_exact(self, items: list[CleanItem], result: CleanResult) -> list[CleanItem]:
        """精确去重：content_hash 唯一"""
        seen: set[str] = set()
        keep: list[CleanItem] = []
        for it in items:
            h = it.content_hash or content_hash(it.text)
            it.content_hash = h
            if h in seen:
                it.is_duplicate = True
                result.dedup_trace.append(DedupRecord(
                    keep_hash=h,
                    keep_preview=it.text[:40],
                    dup_of_hash=h,
                    reason="exact",
                    similarity=1.0,
                ))
                continue
            seen.add(h)
            keep.append(it)
        return keep

    def _dedup_semantic(
        self,
        items: list[CleanItem],
        result: CleanResult,
        rules: dict,
        embed_fn: Callable,
    ) -> list[CleanItem]:
        """语义去重（同步路径）：embedding 余弦相似度 > 阈值 判为近似重复（保留首条）"""
        if len(items) < 2:
            return items
        threshold = rules.get("semantic_dedup_threshold", 0.92)
        texts = [it.text[: rules.get("max_item_chars", 4000)] for it in items]
        try:
            embeddings = embed_fn(texts)
        except Exception as e:
            logger.warning(f"[pipeline.cleaner] 语义去重失败，跳过: {e}")
            return items
        if not embeddings or len(embeddings) != len(items):
            logger.warning("[pipeline.cleaner] embedding 数量不匹配，跳过语义去重")
            return items

        keep: list[CleanItem] = []
        keep_vecs: list[list[float]] = []
        for it, vec in zip(items, embeddings):
            dup = None
            dup_sim = 0.0
            for kept_vec, kept_item in zip(keep_vecs, keep):
                sim = _cosine(vec, kept_vec)
                if sim >= threshold and sim > dup_sim:
                    dup = kept_item
                    dup_sim = sim
            if dup is not None:
                it.is_duplicate = True
                result.dedup_trace.append(DedupRecord(
                    keep_hash=dup.content_hash,
                    keep_preview=dup.text[:40],
                    dup_of_hash=it.content_hash,
                    reason="semantic",
                    similarity=round(dup_sim, 4),
                ))
                continue
            keep.append(it)
            keep_vecs.append(vec)
        return keep


def _strip_matching_lines(text: str, patterns: list[re.Pattern]) -> tuple[str, int]:
    """按行去除命中水印/页眉页脚模式的行，返回 (新文本, 移除行数)"""
    removed = 0
    lines = text.split("\n")
    kept = []
    for line in lines:
        if any(p.match(line.strip()) for p in patterns):
            removed += 1
            continue
        kept.append(line)
    return "\n".join(kept).strip("\n"), removed


def _unify_terms(text: str, rules: list[dict]) -> tuple[str, int]:
    """应用单位/术语统一规则，返回 (新文本, 替换次数)"""
    count = 0
    for rule in rules or []:
        pat = rule.get("pattern", "")
        rep = rule.get("replacement", "")
        if not pat:
            continue
        if rule.get("mode") == "regex":
            new_text, n = re.subn(pat, rep, text)
        else:
            new_text, n = text.replace(pat, rep), text.count(pat)
        count += n
        text = new_text
    return text, count


# ==================== 模块级便捷函数 ====================

def clean(doc: ParsedDoc, rules: dict | None = None) -> CleanResult:
    """同步清洗入口（无语义去重，除非构造 PipelineCleaner 时注入同步 embed_fn）"""
    return PipelineCleaner().clean(doc, rules)


# 单例
pipeline_cleaner = PipelineCleaner()
