"""文档级质量评估服务（治理工作台 Task 1.4）

与段落级 `app/rag/pipeline/validate.py` 分层：
- 段落级：QualityScore = 0.4*uniqueness + 0.4*completeness + 0.2*rule_pass，作用于切片/段落；
- 文档级（本模块）：五个维度加权（见 DIMENSION_WEIGHTS），面向整篇文档的治理质量，
  结果落 `DocumentQuality`（knowledge_id 唯一），不改写段落级口径。

五维度（每维 0~1，按权重合成为 total_score）：
- completeness   完整性   0.25  正文字数/切片数过低、关键字段缺失
- standardness   规范性   0.20  缺少生效/失效日期、密级未标注、必填元数据缺失
- timeliness     时效性   0.20  复核周期超 doc_lifecycle 规则上限、已过 expire_at、复核逾期
- consistency    一致性   0.15  术语与全库统一术语不一致（复用 cleaner.term_rules）
- retrievability 可检索性 0.20  无切片、切片未向量化（embedding_id 空）、切片过短

问题项 JSON 结构（对齐 `services.review_queue` 读取逻辑，未处置项不带 status）：
    dimensions[dim] = {"score": 0.8, "weight": 0.25, "label": "完整性",
                       "issues": [{
                           "dimension": "completeness", "idx": 0,
                           "severity": "high|medium|low", "description": "…",
                           "deduction": 0.4, "location": "整篇|第 N 段|规则名",
                           "paragraph_index": 2, "excerpt": "…", "rule": "rule_name"
                       }]}
`review_queue._unresolved_issues` 依赖：dim.issues 为 list；未处置问题项 `status` 缺省/为空；
队列项定位使用 dim 键与 issues 下标 idx（idx 即列表位置，务必保持顺序稳定）。

分档：quality_grade（high/medium/low 由阈值决定，边界取自 GovernanceThreshold）；
`total_score >= doc_quality_pass_threshold` 视为合格。
未解析出正文（无可读正文）→ grade=pending、total_score=NULL，不计入合格率分母。

该函数会被加工流水线在 validate 之后以「防御性 try/except」调用，任何内部异常均
不应向上抛出：统一记录 warning 并返回可判别结果（status=error）。
"""
import uuid
from copy import deepcopy
from datetime import datetime, timedelta
from typing import Any

from app.core.logging import logger
from app.services.thresholds import get_thresholds_async, get_thresholds_sync, quality_grade

# ==================== 维度定义 ====================

DIMENSIONS: list[str] = [
    "completeness",
    "standardness",
    "timeliness",
    "consistency",
    "retrievability",
]

DIMENSION_LABELS: dict[str, str] = {
    "completeness": "完整性",
    "standardness": "规范性",
    "timeliness": "时效性",
    "consistency": "一致性",
    "retrievability": "可检索性",
}

# 默认权重（合计 1.0）；可由 doc_quality 规则 config_json.weights 覆盖
DIMENSION_WEIGHTS: dict[str, float] = {
    "completeness": 0.25,
    "standardness": 0.20,
    "timeliness": 0.20,
    "consistency": 0.15,
    "retrievability": 0.20,
}

# doc_quality 规则默认配置（与 DB 规则深合并）
DEFAULT_DOC_QUALITY_RULES: dict[str, Any] = {
    "weights": dict(DIMENSION_WEIGHTS),
    "min_content_chars": 100,        # 正文总字数下限
    "min_chunk_count": 1,            # 切片数下限
    "min_chunk_chars": 20,           # 单切片字数下限（过短视为可检索性差）
    "key_fields": ["title"],         # 完整性关键字段
    "required_meta_fields": ["content_type"],  # 规范性必填元数据
    "require_classification": True,  # 规范性：密级必填
    "require_effective_at": True,    # 规范性：生效日期必填
    "require_expire_at": True,       # 规范性：失效日期必填
    "term_unify": True,              # 一致性：术语统一校验
}

# doc_lifecycle 规则默认配置（时效性读取 max_review_interval_days）
DEFAULT_DOC_LIFECYCLE_RULES: dict[str, Any] = {
    "max_review_interval_days": None,  # None=不限制
}

# 严重级 → 默认扣分（问题项未显式给 deduction 时使用）
_SEVERITY_DEDUCTION: dict[str, float] = {"high": 0.5, "medium": 0.3, "low": 0.15}
# 问题项严重级 → 队列置信度映射（与 review_queue 保持一致，供一致性参考）
SEVERITY_CONFIDENCE: dict[str, float] = {"high": 0.4, "medium": 0.6, "low": 0.8}


def _to_uuid(value):
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


def _attr(obj, name: str, default=None):
    """兼容 ORM 对象 / dict / SimpleNamespace 的字段读取"""
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def _make_issue(
    dimension: str,
    idx: int,
    severity: str,
    description: str,
    *,
    deduction: float | None = None,
    location: str | None = None,
    paragraph_index: int | None = None,
    excerpt: str = "",
    rule: str | None = None,
) -> dict:
    """构造问题项（不带 status → review_queue 视为未处置）"""
    return {
        "dimension": dimension,
        "idx": idx,
        "severity": severity,
        "description": description,
        "deduction": round(
            float(deduction) if deduction is not None else _SEVERITY_DEDUCTION.get(severity, 0.2), 4
        ),
        "location": location or "整篇",
        "paragraph_index": paragraph_index,
        "excerpt": excerpt or "",
        "rule": rule,
    }


def _dim_score(issues: list[dict]) -> float:
    """维度得分 = max(0, 1 - 扣分合计)，扣分合计上限 1.0"""
    if not issues:
        return 1.0
    total = sum(float(i.get("deduction") or 0.0) for i in issues)
    return round(max(0.0, 1.0 - min(total, 1.0)), 4)


def _normalize_weights(raw: dict | None) -> dict[str, float]:
    """权重归一化：缺失维度补默认，总和归一（避免自定义权重不合法导致总分越界）"""
    weights: dict[str, float] = {}
    for dim in DIMENSIONS:
        try:
            weights[dim] = float((raw or {}).get(dim, DIMENSION_WEIGHTS[dim]))
        except (TypeError, ValueError):
            weights[dim] = DIMENSION_WEIGHTS[dim]
        if weights[dim] < 0:
            weights[dim] = 0.0
    total = sum(weights.values())
    if total <= 0:
        return dict(DIMENSION_WEIGHTS)
    return {k: round(v / total, 6) for k, v in weights.items()}


# ==================== 规则加载（沿用 governance.load_rules_from_db 模式） ====================

def _deep_merge(base: dict, patch: dict) -> None:
    for k, v in patch.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_merge(base[k], v)
        else:
            base[k] = v


def _load_doc_quality_rules_sync(db=None, tenant_id=None) -> dict:
    """加载 doc_quality 规则并与默认深合并（DB 不可用静默降级默认）"""
    rules = deepcopy(DEFAULT_DOC_QUALITY_RULES)
    rows = _query_rules_sync(db, ("doc_quality",), tenant_id)
    for r in rows:
        try:
            _deep_merge(rules, r.config_json or {})
        except Exception:
            continue
    return rules


def _load_doc_lifecycle_rules_sync(db=None, tenant_id=None) -> dict:
    rules = deepcopy(DEFAULT_DOC_LIFECYCLE_RULES)
    rows = _query_rules_sync(db, ("doc_lifecycle",), tenant_id)
    for r in rows:
        cfg = r.config_json or {}
        if cfg.get("max_review_interval_days") is not None:
            try:
                v = int(cfg["max_review_interval_days"])
                cur = rules.get("max_review_interval_days")
                rules["max_review_interval_days"] = v if cur is None else min(cur, v)
            except (TypeError, ValueError):
                continue
    return rules


async def _load_doc_quality_rules_async(db, tenant_id=None) -> dict:
    rules = deepcopy(DEFAULT_DOC_QUALITY_RULES)
    rows = await _query_rules_async(db, ("doc_quality",), tenant_id)
    for r in rows:
        try:
            _deep_merge(rules, r.config_json or {})
        except Exception:
            continue
    return rules


async def _load_doc_lifecycle_rules_async(db, tenant_id=None) -> dict:
    rules = deepcopy(DEFAULT_DOC_LIFECYCLE_RULES)
    rows = await _query_rules_async(db, ("doc_lifecycle",), tenant_id)
    for r in rows:
        cfg = r.config_json or {}
        if cfg.get("max_review_interval_days") is not None:
            try:
                v = int(cfg["max_review_interval_days"])
                cur = rules.get("max_review_interval_days")
                rules["max_review_interval_days"] = v if cur is None else min(cur, v)
            except (TypeError, ValueError):
                continue
    return rules


def _query_rules_sync(db, rule_types: tuple, tenant_id=None):
    """同步查询启用的治理规则（含租户隔离 + version desc）；db=None 时新建会话"""
    from app.models.governance import GovernanceRule

    def _run(session):
        q = session.query(GovernanceRule).filter(
            GovernanceRule.enabled.is_(True),
            GovernanceRule.rule_type.in_(rule_types),
        )
        if tenant_id is not None:
            q = q.filter(
                (GovernanceRule.tenant_id.is_(None))
                | (GovernanceRule.tenant_id == _to_uuid(tenant_id))
            )
        return q.order_by(GovernanceRule.version.desc()).all()

    try:
        if db is not None:
            return _run(db)
        from app.workers.db import sync_session_scope
        with sync_session_scope() as s:
            return _run(s)
    except Exception as e:
        logger.warning(f"[doc_quality] 加载治理规则失败，降级默认: {e}")
        return []


async def _query_rules_async(db, rule_types: tuple, tenant_id=None):
    from sqlalchemy import select

    from app.models.governance import GovernanceRule

    try:
        q = select(GovernanceRule).where(
            GovernanceRule.enabled.is_(True),
            GovernanceRule.rule_type.in_(rule_types),
        )
        if tenant_id is not None:
            q = q.where(
                (GovernanceRule.tenant_id.is_(None))
                | (GovernanceRule.tenant_id == _to_uuid(tenant_id))
            )
        rows = (await db.execute(q.order_by(GovernanceRule.version.desc()))).scalars().all()
        return list(rows)
    except Exception as e:
        logger.warning(f"[doc_quality] 加载治理规则失败，降级默认: {e}")
        return []


def _lifecycle_max_review_interval_days(lifecycle_rules) -> int | None:
    """从 doc_lifecycle 规则（merged dict 或 list[{name, config}]）取复核周期上限"""
    if lifecycle_rules is None:
        return None
    if isinstance(lifecycle_rules, dict):
        v = lifecycle_rules.get("max_review_interval_days")
        return int(v) if v is not None else None
    best: int | None = None
    for r in lifecycle_rules:
        cfg = (r or {}).get("config") if isinstance(r, dict) else None
        if not isinstance(cfg, dict):
            continue
        v = cfg.get("max_review_interval_days")
        if v is None:
            continue
        try:
            v = int(v)
        except (TypeError, ValueError):
            continue
        best = v if best is None else min(best, v)
    return best


# ==================== 核心计算（纯函数，便于单测） ====================

def compute_document_quality(
    item,
    chunks=None,
    *,
    thresholds: dict | None = None,
    quality_rules: dict | None = None,
    lifecycle_rules=None,
    term_rules: list[dict] | None = None,
    now: datetime | None = None,
) -> dict:
    """计算文档级质量（纯函数）

    Args:
        item: KnowledgeItem 或等价对象/dict（需含 classification/effective_at/expire_at/
              next_review_at/review_interval_days/content_type/title/content 等字段）
        chunks: DocumentChunk 列表（或 dict 列表），含 content / chunk_index / embedding_id
        thresholds: 治理阈值（默认取代码默认值）
        quality_rules: doc_quality 规则（默认合并默认规则）
        lifecycle_rules: doc_lifecycle 规则（merged dict 或 [{name, config}]），用于时效性上限
        term_rules: 术语统一规则（默认复用 cleaner.DEFAULT_RULES.term_rules）
        now: 计算基准时间（默认 utcnow）

    Returns:
        {"total_score": float|None, "grade": str, "issue_count": int,
         "dimensions": dict, "pending": bool}
    """
    th = thresholds or get_thresholds_sync()
    rules = dict(DEFAULT_DOC_QUALITY_RULES)
    _deep_merge(rules, quality_rules or {})
    now = now or datetime.utcnow()

    chunk_list = list(chunks or [])
    chunk_texts = [str(_attr(c, "content", "") or "") for c in chunk_list]
    content = "\n".join(t for t in chunk_texts if t.strip()).strip()
    if not content:
        content = str(_attr(item, "content", "") or "").strip()

    # 未解析出正文：pending，不计入合格率分母
    if not content:
        return {
            "total_score": None,
            "grade": "pending",
            "issue_count": 0,
            "dimensions": {},
            "pending": True,
        }

    issues_by_dim: dict[str, list[dict]] = {d: [] for d in DIMENSIONS}

    def _add(dim: str, severity: str, desc: str, deduction: float | None = None, **kw):
        idx = len(issues_by_dim[dim])
        issues_by_dim[dim].append(
            _make_issue(dim, idx, severity, desc, deduction=deduction, **kw)
        )

    weights = _normalize_weights(rules.get("weights"))

    # ---- 完整性 ----
    min_chars = int(rules.get("min_content_chars", 100))
    if len(content) < min_chars:
        _add(
            "completeness", "medium",
            f"正文字数过低（{len(content)} < {min_chars}）",
            0.4, location=f"正文字数={len(content)}", rule="min_content_chars",
        )
    min_chunks = int(rules.get("min_chunk_count", 1))
    if len(chunk_list) < min_chunks:
        _add(
            "completeness", "medium",
            f"切片数过低（{len(chunk_list)} < {min_chunks}）",
            0.3, location=f"切片数={len(chunk_list)}", rule="min_chunk_count",
        )
    for field in rules.get("key_fields", []) or []:
        if not _attr(item, field):
            _add("completeness", "low", f"关键字段缺失: {field}", 0.2,
                 location=field, rule="key_fields")

    # ---- 规范性 ----
    classification = _attr(item, "classification")
    if rules.get("require_classification", True) and (
        not classification or str(classification) in ("", "none", "unlabeled")
    ):
        _add("standardness", "high", "密级未标注", 0.5,
             location="条目密级", rule="require_classification")
    if rules.get("require_effective_at", True) and _attr(item, "effective_at") is None:
        _add("standardness", "medium", "缺少生效日期", 0.3,
             location="effective_at", rule="require_effective_at")
    if rules.get("require_expire_at", True) and _attr(item, "expire_at") is None:
        _add("standardness", "medium", "缺少失效日期", 0.3,
             location="expire_at", rule="require_expire_at")
    for field in rules.get("required_meta_fields", []) or []:
        if not _attr(item, field):
            _add("standardness", "low", f"必填元数据缺失: {field}", 0.2,
                 location=field, rule="required_meta_fields")

    # ---- 时效性 ----
    expire_at = _attr(item, "expire_at")
    next_review_at = _attr(item, "next_review_at")
    if expire_at is not None and expire_at <= now:
        _add("timeliness", "high", "已过失效日期", 1.0,
             location=f"expire_at={expire_at.isoformat()}", rule="expire_at")
    if next_review_at is not None and next_review_at < now:
        _add("timeliness", "high", "复核已逾期（next_review_at 已过期）", 0.5,
             location=f"next_review_at={next_review_at.isoformat()}", rule="next_review_at")
    max_ri = _lifecycle_max_review_interval_days(lifecycle_rules)
    ri = _attr(item, "review_interval_days")
    if max_ri is not None and ri is not None:
        try:
            ri_val = int(ri)
        except (TypeError, ValueError):
            ri_val = None
        if ri_val is not None and ri_val > max_ri:
            _add(
                "timeliness", "medium",
                f"复核周期 {ri_val} 天超过上限 {max_ri} 天",
                0.4, location=f"review_interval_days={ri_val}",
                rule="doc_lifecycle.max_review_interval_days",
            )

    # ---- 一致性（复用 cleaner 术语规则）----
    if rules.get("term_unify", True):
        rules_term = term_rules
        if rules_term is None:
            try:
                from app.rag.pipeline.cleaner import DEFAULT_RULES
                rules_term = list(DEFAULT_RULES.get("term_rules", []))
            except Exception:
                rules_term = []
        for tr in rules_term or []:
            pat = tr.get("pattern")
            if not pat:
                continue
            hit_idx = _find_term_paragraph(chunk_texts, content, tr)
            if hit_idx is None:
                continue
            rep = tr.get("replacement", "")
            note = tr.get("note") or "术语统一"
            _add(
                "consistency", "low",
                f"术语未统一：{pat} 应统一为 {rep}（{note}）",
                0.2, location=note, paragraph_index=hit_idx if hit_idx >= 0 else None,
                excerpt=str(pat)[:60], rule="term_unify",
            )

    # ---- 可检索性 ----
    if not chunk_list:
        _add("retrievability", "high", "无切片（未生成 DocumentChunk）", 1.0,
             location="document_chunks", rule="chunk_count")
    else:
        no_emb = [
            i for i, c in enumerate(chunk_list)
            if not str(_attr(c, "embedding_id", "") or "").strip()
        ]
        if no_emb:
            _add(
                "retrievability", "medium",
                f"{len(no_emb)} 个切片未向量化（embedding_id 为空）",
                0.5, location="embedding_id", paragraph_index=no_emb[0],
                rule="embedding_id",
            )
        min_chunk_chars = int(rules.get("min_chunk_chars", 20))
        short = [
            i for i, t in enumerate(chunk_texts)
            if len(t.strip()) < min_chunk_chars
        ]
        if short:
            _add(
                "retrievability", "low",
                f"{len(short)} 个切片过短（< {min_chunk_chars} 字）",
                0.2, location=f"min_chunk_chars={min_chunk_chars}",
                paragraph_index=short[0], rule="min_chunk_chars",
            )

    dimensions: dict[str, Any] = {}
    total = 0.0
    issue_count = 0
    for dim in DIMENSIONS:
        dim_issues = issues_by_dim[dim]
        score = _dim_score(dim_issues)
        dimensions[dim] = {
            "score": score,
            "weight": weights[dim],
            "label": DIMENSION_LABELS[dim],
            "issues": dim_issues,
        }
        total += weights[dim] * score
        issue_count += len(dim_issues)

    total_score = round(total, 4)
    return {
        "total_score": total_score,
        "grade": quality_grade(total_score, th),
        "issue_count": issue_count,
        "dimensions": dimensions,
        "pending": False,
    }


def _find_term_paragraph(chunk_texts: list[str], content: str, rule: dict) -> int | None:
    """定位术语规则命中的首个段落下标（未命中返回 None；无切片时返回 -1）"""
    import re

    pat = rule.get("pattern", "")
    if not pat:
        return None
    if rule.get("mode") == "regex":
        try:
            rx = re.compile(pat)
        except re.error:
            return None

        def _hit(s: str) -> bool:
            return rx.search(s) is not None
    else:
        def _hit(s: str) -> bool:
            return pat in s
    for i, text in enumerate(chunk_texts):
        if _hit(text):
            return i
    if chunk_texts:
        return None
    return -1 if _hit(content) else None


# ==================== 落库（upsert by knowledge_id） ====================

def _apply_quality_row(dq, result: dict, run_id: str | None, tenant_id) -> None:
    """把计算结果写回 DocumentQuality 行（保持 review_queue 兼容的 dimensions 结构）"""
    dq.total_score = result.get("total_score")
    dq.dimensions = result.get("dimensions") or {}
    dq.grade = result.get("grade") or "pending"
    dq.issue_count = int(result.get("issue_count") or 0)
    if run_id:
        dq.run_id = run_id
    dq.evaluated_at = datetime.utcnow()
    dq.tenant_id = _to_uuid(tenant_id)


def _result_payload(result: dict, knowledge_id, run_id: str | None) -> dict:
    return {
        "status": "success",
        "knowledge_id": str(knowledge_id),
        "total_score": result.get("total_score"),
        "grade": result.get("grade"),
        "issue_count": int(result.get("issue_count") or 0),
        "dimensions": result.get("dimensions") or {},
        "run_id": run_id,
    }


def _evaluate_sync_in_session(db, kid, run_id: str | None) -> dict:
    from app.models.governance import DocumentQuality
    from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem

    item = db.get(KnowledgeItem, kid)
    if item is None:
        return {"status": "not_found", "knowledge_id": str(kid), "total_score": None,
                "grade": "pending", "issue_count": 0, "dimensions": {}}

    kb = db.get(KnowledgeBase, item.kb_id) if item.kb_id else None
    tenant_id = kb.tenant_id if kb is not None else None
    chunks = db.query(DocumentChunk).filter(
        DocumentChunk.knowledge_id == kid
    ).order_by(DocumentChunk.chunk_index).all()

    thresholds = get_thresholds_sync(tenant_id)
    quality_rules = _load_doc_quality_rules_sync(db, tenant_id)
    lifecycle_rules = _load_doc_lifecycle_rules_sync(db, tenant_id)

    result = compute_document_quality(
        item, list(chunks),
        thresholds=thresholds, quality_rules=quality_rules, lifecycle_rules=lifecycle_rules,
    )

    dq = db.query(DocumentQuality).filter(DocumentQuality.knowledge_id == kid).first()
    if dq is None:
        dq = DocumentQuality(knowledge_id=kid)
        db.add(dq)
    _apply_quality_row(dq, result, run_id, tenant_id)
    try:
        db.flush()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[doc_quality] flush 失败（不影响返回） knowledge_id={kid}: {e}")
    return _result_payload(result, kid, run_id)


def evaluate_document_quality_sync(knowledge_id, run_id: str | None = None, db=None) -> dict:
    """同步评估文档质量并 upsert DocumentQuality（按 knowledge_id 唯一）

    Celery / 流水线同步上下文使用；db 为同步 Session（None 时自建独立会话并提交）。
    任何内部异常均不向上抛出：记录 warning 并返回 status=error。
    """
    kid = _to_uuid(knowledge_id)
    if kid is None:
        return {"status": "invalid", "knowledge_id": str(knowledge_id), "error": "无效的知识条目 ID"}
    try:
        if db is not None:
            return _evaluate_sync_in_session(db, kid, run_id)
        from app.workers.db import sync_session_scope
        with sync_session_scope() as s:
            return _evaluate_sync_in_session(s, kid, run_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[doc_quality] 文档质量评估失败 knowledge_id={kid}: {e}")
        return {"status": "error", "knowledge_id": str(kid), "error": str(e)}


async def _evaluate_async_in_session(db, kid, run_id: str | None) -> dict:
    from sqlalchemy import select

    from app.models.governance import DocumentQuality
    from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem

    item = (await db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == kid)
    )).scalar_one_or_none()
    if item is None:
        return {"status": "not_found", "knowledge_id": str(kid), "total_score": None,
                "grade": "pending", "issue_count": 0, "dimensions": {}}

    kb = None
    if item.kb_id:
        kb = (await db.execute(
            select(KnowledgeBase).where(KnowledgeBase.id == item.kb_id)
        )).scalar_one_or_none()
    tenant_id = kb.tenant_id if kb is not None else None

    chunks = (await db.execute(
        select(DocumentChunk)
        .where(DocumentChunk.knowledge_id == kid)
        .order_by(DocumentChunk.chunk_index)
    )).scalars().all()

    thresholds = await get_thresholds_async(db, tenant_id)
    quality_rules = await _load_doc_quality_rules_async(db, tenant_id)
    lifecycle_rules = await _load_doc_lifecycle_rules_async(db, tenant_id)

    result = compute_document_quality(
        item, list(chunks),
        thresholds=thresholds, quality_rules=quality_rules, lifecycle_rules=lifecycle_rules,
    )

    dq = (await db.execute(
        select(DocumentQuality).where(DocumentQuality.knowledge_id == kid)
    )).scalar_one_or_none()
    if dq is None:
        dq = DocumentQuality(knowledge_id=kid)
        db.add(dq)
    _apply_quality_row(dq, result, run_id, tenant_id)
    try:
        await db.flush()
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[doc_quality] flush 失败（不影响返回） knowledge_id={kid}: {e}")
    return _result_payload(result, kid, run_id)


async def evaluate_document_quality_async(knowledge_id, run_id: str | None = None, db=None) -> dict:
    """异步评估文档质量并 upsert DocumentQuality（API 上下文使用）

    db 为 AsyncSession（None 时自建独立会话并提交）。异常不向上抛出。
    """
    kid = _to_uuid(knowledge_id)
    if kid is None:
        return {"status": "invalid", "knowledge_id": str(knowledge_id), "error": "无效的知识条目 ID"}
    try:
        if db is not None:
            return await _evaluate_async_in_session(db, kid, run_id)
        from app.core.database import async_session_factory
        async with async_session_factory() as s:
            res = await _evaluate_async_in_session(s, kid, run_id)
            await s.commit()
            return res
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[doc_quality] 文档质量评估失败 knowledge_id={kid}: {e}")
        return {"status": "error", "knowledge_id": str(kid), "error": str(e)}


# ==================== 合格率（分母排除 pending） ====================

def _row_score(row):
    if isinstance(row, dict):
        return row.get("total_score")
    return getattr(row, "total_score", None)


def document_quality_pass_rate(rows, thresholds: dict | None = None) -> dict:
    """文档质量合格率：分母排除 pending（total_score 为空）文档

    Args:
        rows: DocumentQuality 行列表（对象或 dict，需含 total_score）
        thresholds: 治理阈值（默认取代码默认值）

    Returns:
        {"total","evaluated","passed","pending","pass_rate","pass_threshold"}
        pass_rate 为 None 表示无已评估文档（分母为 0）。
    """
    th = thresholds or get_thresholds_sync()
    pass_th = float(th["doc_quality_pass_threshold"])
    rows = list(rows or [])
    evaluated = [r for r in rows if _row_score(r) is not None]
    passed = [r for r in evaluated if float(_row_score(r)) >= pass_th]
    return {
        "total": len(rows),
        "evaluated": len(evaluated),
        "passed": len(passed),
        "pending": len(rows) - len(evaluated),
        "pass_rate": round(len(passed) / len(evaluated), 4) if evaluated else None,
        "pass_threshold": pass_th,
    }


def document_quality_pass_rate_sync(db=None, tenant_id=None, thresholds: dict | None = None) -> dict:
    """从 DB 读取 DocumentQuality（可按 tenant_id 过滤）并计算合格率（同步上下文）"""
    from app.models.governance import DocumentQuality

    def _run(session):
        q = session.query(DocumentQuality)
        if tenant_id is not None:
            q = q.filter(DocumentQuality.tenant_id == _to_uuid(tenant_id))
        return q.all()

    try:
        if db is not None:
            rows = _run(db)
        else:
            from app.workers.db import sync_session_scope
            with sync_session_scope() as s:
                rows = _run(s)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[doc_quality] 读取文档质量合格率失败: {e}")
        rows = []
    return document_quality_pass_rate(rows, thresholds)
