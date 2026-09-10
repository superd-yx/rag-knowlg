"""
质量校验：唯一性 / 完整性 / 规则校验 + 质量打分

设计要点：
1. 唯一性：content_hash 重复率（0-1，越高越唯一）
2. 完整性：非空 / 长度达标比例
3. 规则校验：禁用占位符、水印残留、未统一单位等
4. 综合得分 total = 0.4*uniqueness + 0.4*completeness + 0.2*rule_pass，
   passed = total >= 0.6（阈值可在 rules 中覆盖）
"""
import hashlib
import re
from typing import Any

from app.rag.pipeline.types import CleanItem, ParsedDoc, QualityScore

DEFAULT_VALIDATE_RULES: dict[str, Any] = {
    "min_item_len": 10,
    "pass_threshold": 0.6,
    "forbidden_patterns": [
        r"待补充", r"待完善", r"TODO", r"占位", r"lorem ipsum",
        r"此处插入", r"内容待定",
    ],
    "watermark_residue_patterns": [
        r"^\s*第\s*\d+\s*页\s*$",
        r"^\s*-+\s*\d+\s*-+\s*$",
    ],
}


def _to_texts(items: list) -> list[str]:
    """归一化为文本列表"""
    texts: list[str] = []
    for it in items:
        if isinstance(it, CleanItem):
            texts.append(it.text)
        elif isinstance(it, ParsedDoc):
            texts.append(it.content or "\n".join(it.chunks or []))
        elif isinstance(it, str):
            texts.append(it)
    return texts


def validate(items: list, rules: dict | None = None) -> QualityScore:
    """校验并打分

    Args:
        items: CleanItem / ParsedDoc / str 的列表
        rules: 校验规则（默认 DEFAULT_VALIDATE_RULES）

    Returns:
        QualityScore
    """
    rules = rules or DEFAULT_VALIDATE_RULES
    texts = [t for t in _to_texts(items) if t]
    total_n = len(texts)
    if total_n == 0:
        return QualityScore(
            total=0.0, uniqueness=0.0, completeness=0.0,
            rule_violations=["无有效内容"],
            details={"item_count": 0},
        )

    # 1. 唯一性
    hashes = [hashlib.sha256(t.strip().encode("utf-8")).hexdigest() for t in texts]
    unique_n = len(set(hashes))
    uniqueness = round(unique_n / total_n, 4)

    # 2. 完整性
    min_len = rules.get("min_item_len", 10)
    complete_n = sum(1 for t in texts if len(t.strip()) >= min_len)
    completeness = round(complete_n / total_n, 4)

    # 3. 规则校验
    violations: list[str] = []
    forbidden = [re.compile(p, re.IGNORECASE) for p in rules.get("forbidden_patterns", [])]
    residue = [re.compile(p) for p in rules.get("watermark_residue_patterns", [])]
    for i, t in enumerate(texts):
        for pat in forbidden:
            if pat.search(t):
                violations.append(f"item[{i}] 含占位/待完善内容: {pat.pattern}")
        for pat in residue:
            if any(pat.match(line.strip()) for line in t.split("\n")):
                violations.append(f"item[{i}] 残留页眉页脚: {pat.pattern}")
                break
    rule_pass = round(1.0 - min(len(violations) / total_n, 1.0), 4)

    total = round(0.4 * uniqueness + 0.4 * completeness + 0.2 * rule_pass, 4)
    return QualityScore(
        total=total,
        uniqueness=uniqueness,
        completeness=completeness,
        rule_violations=violations[:20],
        details={
            "item_count": total_n,
            "unique_count": unique_n,
            "complete_count": complete_n,
            "rule_pass": rule_pass,
        },
    )
