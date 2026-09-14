"""置信度维度拆解（可解释打分）

与 qa_generator._score_enhanced 同口径，逐项拆出：
- 数值可溯源（faithfulness）：答案数字在原文中的覆盖率（满分 0.25 = 覆盖 0.2 + 无数值基础 0.05）
- 问题质量（满分 0.20）：疑问词 0.1 + 问号 0.05 + 长度合理 0.05
- 答案完整性（满分 0.15）：长度合理 0.1 + 长度充实 0.05
- 信息密度（满分 0.05）：数值/术语密度合理 0.05
- 来源加权（满分 0.15）：LLM 来源 0.1 + 类型奖励 0.05
- 基础分 0.5

总分 = min(基础分 + 各项之和, 1.0)，与 _score_enhanced 完全一致，
使用户能看出「机器为何不确定」而非只看到总分。
"""
import re

BASE_SCORE = 0.5

# 维度定义：(key, 展示名, 满分)
DIMENSIONS: list[tuple[str, str, float]] = [
    ("traceability", "数值可溯源", 0.25),
    ("question_quality", "问题质量", 0.20),
    ("answer_completeness", "答案完整性", 0.15),
    ("info_density", "信息密度", 0.05),
    ("source_weight", "来源加权", 0.15),
]

_TYPE_BONUS = {"procedural": 0.05, "reasoning": 0.05, "factual": 0.03}


def confidence_breakdown(question: str, answer: str, source_chunk: str = "",
                         source: str = "rule", qa_type: str = "factual") -> dict:
    """计算置信度维度拆解

    Args:
        question/answer: QA 文本
        source_chunk: 原文片段（无可溯源对比时 faithfulness 走无数值基础分）
        source: 生成来源 rule / llm / auto
        qa_type: factual / procedural / reasoning / auto / graph_confirm

    Returns:
        {"total": 0.72, "base": 0.5, "dimensions": [{"key","label","score","max"}, ...]}
    """
    q = question or ""
    a = answer or ""
    chunk = source_chunk or ""

    # 1. 数值可溯源
    numbers_in_answer = set(re.findall(r"\d+\.?\d*", a))
    if numbers_in_answer:
        numbers_in_chunk = set(re.findall(r"\d+\.?\d*", chunk))
        coverage = len(numbers_in_answer & numbers_in_chunk) / len(numbers_in_answer)
        traceability = coverage * 0.2 + 0.05
    else:
        traceability = 0.05

    # 2. 问题质量
    q_quality = 0.0
    if any(kw in q for kw in ["什么", "如何", "为什么", "哪些", "哪个", "多少", "怎样", "是否"]):
        q_quality += 0.1
    if "?" in q or "？" in q:
        q_quality += 0.05
    if 10 <= len(q) <= 50:
        q_quality += 0.05

    # 3. 答案完整性
    a_complete = 0.0
    if 30 <= len(a) <= 300:
        a_complete += 0.1
    if len(a) > 100:
        a_complete += 0.05

    # 4. 信息密度
    density = 0.0
    term_density = len(re.findall(r"\d+\.?\d*[a-zA-Z%℃°]*", a)) / max(len(a), 1)
    if 0.02 < term_density < 0.15:
        density += 0.05

    # 5. 来源加权
    source_pts = (0.1 if source == "llm" else 0.0) + _TYPE_BONUS.get(qa_type, 0)

    raw_total = BASE_SCORE + traceability + q_quality + a_complete + density + source_pts
    scores = {
        "traceability": traceability,
        "question_quality": q_quality,
        "answer_completeness": a_complete,
        "info_density": density,
        "source_weight": source_pts,
    }
    return {
        "total": round(min(raw_total, 1.0), 4),
        "base": BASE_SCORE,
        "dimensions": [
            {
                "key": key,
                "label": label,
                "score": round(scores[key], 4),
                "max": mx,
            }
            for key, label, mx in DIMENSIONS
        ],
    }
