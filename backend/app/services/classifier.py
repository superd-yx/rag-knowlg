"""
M9: AI 辅助智能定级——规则优先、LLM/embedding 可选增强（密级隔离安全加固工程 Phase 4）

设计要点：
- 规则引擎（纯函数，可单测）：内置敏感关键词/行业实体/合规实体词典，命中加权
- 命中强度映射到四级密级（public/internal/confidential/secret）
- confidence ∈ [0,1]：低于 CLASSIFY_MIN_CONFIDENCE 标记 low_confidence，
  由调用方强制人工确认密级（避免低置信度自动定级导致泄露或误伤）
- embedding/LLM 增强为可选能力：不可用/失败时保持规则结果（降级）——
  embedding 增强由 async classify_with_enhancement 调用，规则结果优先
"""
import math
import re

from app.core.classification import CLASSIFICATION_ORDER
from app.core.config import settings
from app.core.logging import logger

# ==================== 内置默认词典（规则可配置：追加词条即可） ====================

# 强敏感关键词：命中直接建议 secret（合规实体/高敏业务内容）
CLASSIFY_STRONG_KEYWORDS: list[str] = [
    "绝密", "机密", "top secret",
    "密钥", "私钥", "证书私钥", "访问令牌", "api key",
    "身份证", "身份证号", "银行账号", "银行卡", "信用卡", "护照号",
    "工资条", "工资表", "薪酬", "绩效奖金",
    "产品配方", "配方表", "核心配方",
    "客户名单", "客户数据", "用户隐私", "个人敏感信息",
    "安全策略", "应急预案", "红队", "渗透测试报告", "漏洞利用",
    "源代码", "源码仓库", "数据库密码", "root密码", "admin密码",
]

# 敏感关键词：命中建议 confidential（内部敏感业务内容）
CLASSIFY_CONFIDENTIAL_KEYWORDS: list[str] = [
    "内部资料", "内部文件", "内部通知", "内部纪要",
    "技术参数", "技术规格", "工艺参数", "工艺规程", "作业指导书",
    "报价", "报价单", "合同", "采购协议", "供应商", "招标",
    "财务报表", "审计报告", "经营数据", "销售数据", "营收",
    "员工信息", "通讯录", "组织架构", "考勤", "绩效考核",
    "专利", "商标", "知识产权", "技术秘密",
]

# 行业实体/合规实体（参考 entity_extractor 词典，仅辅助判断"行业内容"方向，不单独提级）
CLASSIFY_INDUSTRY_KEYWORDS: list[str] = [
    "设备", "工艺", "机床", "CNC", "SMT", "PLC", "配方", "生产线",
    "质检", "ISO", "GB", "标准", "规范", "操作规程", "维护", "保养",
]

# ==================== 纯函数规则引擎 ====================


def classify_suggested(text: str | None, title: str | None = None) -> dict:
    """AI 辅助定级（规则优先，纯函数）

    - 命中强敏感词 → secret（置信度 0.6+）
    - 命中敏感词 → confidential（置信度 0.65）
    - 无敏感词命中 → internal（低置信度，需人工确认）

    返回值约定：{"classification", "confidence", "reasons", "low_confidence"}
    """
    content = " ".join(part for part in (title or "", text or "") if part)
    if not content.strip():
        return {
            "classification": "internal",
            "confidence": 0.0,
            "reasons": ["内容为空，无法自动定级"],
            "low_confidence": True,
        }

    strong_hits = [kw for kw in CLASSIFY_STRONG_KEYWORDS if kw in content]
    conf_hits = [kw for kw in CLASSIFY_CONFIDENTIAL_KEYWORDS if kw in content]

    if strong_hits:
        # 强敏感词命中：至少 0.6（超过 0.5 阈值），多个命中逐步提升至 0.9
        confidence = min(0.9, 0.6 + 0.1 * len(strong_hits))
        reasons = [f"命中强敏感关键词:{'、'.join(strong_hits[:5])}"]
        result = {
            "classification": "secret",
            "confidence": round(confidence, 2),
            "reasons": reasons,
        }
    elif conf_hits:
        # 敏感词命中：0.65 稳定高置信
        reasons = [f"命中敏感关键词:{'、'.join(conf_hits[:5])}"]
        result = {
            "classification": "confidential",
            "confidence": 0.65,
            "reasons": reasons,
        }
    else:
        # 无敏感命中：倾向 internal，但置信度低（阈值下），强制人工确认
        industry_hits = [kw for kw in CLASSIFY_INDUSTRY_KEYWORDS if kw in content]
        reasons = ["未命中敏感关键词，按内部公开处理"]
        if industry_hits:
            reasons.append(f"识别到行业实体:{'、'.join(industry_hits[:5])}")
        result = {
            "classification": "internal",
            "confidence": _base_confidence(content),
            "reasons": reasons,
        }

    # 可选增强（M9 embedding 增强）：异步路径调用 classify_with_enhancement 时，
    # 以规则结果为基础，对已标注密级样本做 embedding 向量化计算余弦相似度；
    # 最高相似度超过阈值（0.85）时按相似密级调整建议密级并追加 reason。
    # embedding/DB 不可用或失败时保持规则结果（降级），不影响本纯函数。
    # 同步调用方（classify_suggested）不受影响；增强由上层 async 路径负责。

    result["low_confidence"] = result["confidence"] < settings.CLASSIFY_MIN_CONFIDENCE
    return result


def _base_confidence(content: str) -> float:
    """无敏感命中时的基准置信度：内容越充实置信度略高，但始终低于阈值（需人工确认）"""
    length = len(content.strip())
    if length >= 50:
        return 0.4
    if length >= 10:
        return 0.3
    return 0.2


def is_valid_classification(value: str | None) -> bool:
    """校验密级取值是否为四级密级之一"""
    return value in CLASSIFICATION_ORDER


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """余弦相似度（向量为空或维度不一致返回 0.0）"""
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


async def _enhance_with_embedding(text: str, title: str | None, result: dict) -> dict:
    """M9: embedding 增强——按已标注密级样本质心相似度调整建议密级

    设计：
    1. 从样本库（classification in confidential/secret 且 content 非空的
       KnowledgeItem，前 50 条）批量 embed_texts，按密级分组平均得到质心
    2. embed_query(text) 与各密级质心计算余弦相似度
    3. 最高相似度 >= 0.85 时按相似密级调整 result["classification"]（上调/下调），
       将增强依据追加到 result["reasons"]，并同步提升 confidence（>= 0.65）
    4. embedding 模型不可用（_model is None）/ DB 不可用 / 任何异常 → 静默保持规则结果

    注意：本函数不抛异常，失败一律返回原 result（降级语义）。
    """
    try:
        from app.rag.embedding import embedding_manager

        await embedding_manager.load_model()
        if getattr(embedding_manager, "_model", None) is None:
            # 模型不可用（加载失败/模拟模式）→ 保持规则结果
            return result

        from sqlalchemy import select

        from app.core.database import async_session_factory
        from app.models.knowledge import KnowledgeItem

        async with async_session_factory() as db:
            rows = (
                await db.execute(
                    select(KnowledgeItem.content, KnowledgeItem.classification).where(
                        KnowledgeItem.classification.in_(["confidential", "secret"]),
                        KnowledgeItem.content.isnot(None),
                        KnowledgeItem.content != "",
                    ).limit(50)
                )
            ).all()
        if not rows:
            return result

        samples = [(r[1], r[0]) for r in rows]  # (classification, content)
        vectors = await embedding_manager.embed_texts([s[1] for s in samples])
        if not vectors:
            return result

        # 按密级分组取质心（平均向量）
        groups: dict[str, list[list[float]]] = {}
        for (cls_name, _), vec in zip(samples, vectors):
            groups.setdefault(cls_name, []).append(vec)

        query_vec = await embedding_manager.embed_query(text or title or "")
        if not query_vec:
            return result

        best_cls, best_sim = None, 0.0
        for cls_name, vecs in groups.items():
            if not vecs:
                continue
            dim = len(vecs[0])
            centroid = [sum(v[i] for v in vecs) / len(vecs) for i in range(dim)]
            sim = _cosine_similarity(query_vec, centroid)
            if sim > best_sim:
                best_cls, best_sim = cls_name, sim

        if best_cls is not None and best_sim >= 0.85:
            result = dict(result)
            result["reasons"] = list(result.get("reasons") or [])
            result["reasons"].append(
                f"embedding 样本质心增强: 与「{best_cls}」级样本相似度 {best_sim:.2f}"
            )
            result["classification"] = best_cls
            # 增强命中视为高置信证据：置信度至少提升到规则命中级别（0.65）
            result["confidence"] = round(max(float(result.get("confidence", 0.0)), 0.65), 2)
            result["low_confidence"] = result["confidence"] < settings.CLASSIFY_MIN_CONFIDENCE
        return result
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[M9] embedding 增强失败（保持规则结果）: {e}")
        return result


async def classify_with_enhancement(text: str | None, title: str | None = None) -> dict:
    """M9: AI 辅助定级（规则优先 + embedding 增强，异步）

    - 先取 classify_suggested 规则结果（纯函数）
    - 再尝试 embedding 增强（不可用/失败时保持规则结果，降级）
    返回值约定同 classify_suggested：{"classification", "confidence", "reasons", "low_confidence"}
    """
    result = classify_suggested(text, title)
    content = " ".join(part for part in (title or "", text or "") if part)
    if not content.strip():
        return result  # 空内容无需增强
    return await _enhance_with_embedding(content, title, result)
