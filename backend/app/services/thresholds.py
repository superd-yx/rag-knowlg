"""治理阈值统一配置（租户级）

统一口径的唯一来源，替代前后端各处硬编码：
- 低置信阈值（默认 0.70）→ 替代前端 LOW_CONF_THRESHOLD=0.7 与低置信统计口径
- 图谱确认阈值（默认 0.80）→ 替代 graph_builder.CONFIDENCE_THRESHOLD
- 质量分档边界（高>=0.9 / 中 0.6-0.9 / 低<0.6）→ 替代 /governance/quality 固定分桶
- 文档质量合格阈值（默认 0.75）
- 复核提前提醒天数（默认 7）
- 人工确认节省工时基线（单条人工处理耗时分钟，默认 15）

解析顺序：租户行 > 全局行（tenant_id IS NULL）> DEFAULT_THRESHOLDS。
任何 DB 异常静默降级到代码默认值，不阻塞加工链路。

同步上下文（Celery / pipeline）用 get_thresholds_sync（带 30s 进程内缓存）；
异步上下文（API）用 get_thresholds_async 直查。
"""
import time
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import logger

DEFAULT_THRESHOLDS: dict = {
    "low_confidence_threshold": 0.70,
    "graph_confirm_threshold": 0.80,
    "quality_high_threshold": 0.90,
    "quality_medium_threshold": 0.60,
    "doc_quality_pass_threshold": 0.75,
    "review_remind_days": 7,
    "manual_review_minutes_per_item": 15,
}

# 字段元数据：类型 + 取值范围（API 校验与清洗共用）
THRESHOLD_META: dict = {
    "low_confidence_threshold": (float, 0.05, 0.99),
    "graph_confirm_threshold": (float, 0.05, 0.99),
    "quality_high_threshold": (float, 0.50, 1.00),
    "quality_medium_threshold": (float, 0.05, 0.90),
    "doc_quality_pass_threshold": (float, 0.05, 1.00),
    "review_remind_days": (int, 1, 365),
    "manual_review_minutes_per_item": (int, 1, 1440),
}

_CACHE_TTL_SECONDS = 30
_cache: dict = {"key": None, "value": None, "expires_at": 0.0}


def sanitize_thresholds(values: dict) -> dict:
    """输入清洗：仅保留合法字段；类型可转换且落在取值范围内才保留（异常输入静默丢弃）"""
    out: dict = {}
    for key, (typ, lo, hi) in THRESHOLD_META.items():
        if key not in values or values[key] is None:
            continue
        try:
            v = typ(values[key])
        except (TypeError, ValueError):
            continue
        if lo <= v <= hi:
            out[key] = v
    return out


def _merge_row(row) -> dict:
    """GovernanceThreshold 行 → 覆盖默认值（仅取已配置字段）"""
    merged = dict(DEFAULT_THRESHOLDS)
    for key in THRESHOLD_META:
        v = getattr(row, key, None)
        if v is not None:
            merged[key] = v
    return merged


def _to_uuid(value):
    import uuid as _uuid
    if value is None:
        return None
    if isinstance(value, _uuid.UUID):
        return value
    try:
        return _uuid.UUID(str(value))
    except Exception:
        return None


def _cache_key(tenant_id) -> str:
    return f"tenant:{tenant_id}"


async def get_thresholds_async(db: AsyncSession, tenant_id=None) -> dict:
    """异步读取阈值（API 层）：租户行 > 全局行 > 默认值"""
    from app.models.governance import GovernanceThreshold

    tid = _to_uuid(tenant_id)
    try:
        if tid is not None:
            row = (await db.execute(select(GovernanceThreshold).where(
                GovernanceThreshold.tenant_id == tid
            ))).scalar_one_or_none()
            if row is not None:
                return _merge_row(row)
        row = (await db.execute(select(GovernanceThreshold).where(
            GovernanceThreshold.tenant_id.is_(None)
        ))).scalar_one_or_none()
        if row is not None:
            return _merge_row(row)
    except Exception as e:
        logger.warning(f"[thresholds] 读取治理阈值失败，回退默认值: {e}")
    return dict(DEFAULT_THRESHOLDS)


def get_thresholds_sync(tenant_id=None, kb_id=None, use_cache: bool = True) -> dict:
    """同步读取阈值（Celery / pipeline 上下文）：失败静默降级到默认值

    Args:
        tenant_id: 租户 ID（优先生效）
        kb_id: 知识库 ID（tenant_id 为空时按 kb → tenant 反查）
        use_cache: 进程内 30s 缓存（流水线高频调用时减少 DB 压力）
    """
    tid = _to_uuid(tenant_id)
    if tid is None and kb_id is not None:
        tid = _tenant_id_from_kb(kb_id)
    key = _cache_key(tid)
    now = time.monotonic()
    if use_cache and _cache["key"] == key and _cache["expires_at"] > now:
        return dict(_cache["value"])
    value = _load_sync(tid)
    if use_cache:
        _cache.update(key=key, value=dict(value), expires_at=now + _CACHE_TTL_SECONDS)
    return value


def _tenant_id_from_kb(kb_id):
    """kb_id → tenant_id（失败返回 None，走全局/默认）"""
    try:
        from app.models.knowledge import KnowledgeBase
        from app.workers.db import sync_session_scope
        with sync_session_scope() as db:
            row = db.query(KnowledgeBase.id, KnowledgeBase.tenant_id).filter(
                KnowledgeBase.id == _to_uuid(kb_id)
            ).first()
            return row[1] if row else None
    except Exception as e:
        logger.debug(f"[thresholds] kb→tenant 反查失败: {e}")
        return None


def _load_sync(tenant_id) -> dict:
    from app.models.governance import GovernanceThreshold

    try:
        from app.workers.db import sync_session_scope
        with sync_session_scope() as db:
            q = db.query(GovernanceThreshold).filter(GovernanceThreshold.tenant_id.is_(None))
            if tenant_id is not None:
                from sqlalchemy import or_
                q = db.query(GovernanceThreshold).filter(
                    or_(
                        GovernanceThreshold.tenant_id.is_(None),
                        GovernanceThreshold.tenant_id == tenant_id,
                    )
                ).order_by(GovernanceThreshold.tenant_id.desc())
            row = q.first()
            return _merge_row(row) if row is not None else dict(DEFAULT_THRESHOLDS)
    except Exception as e:
        logger.warning(f"[thresholds] 同步读取治理阈值失败，回退默认值: {e}")
        return dict(DEFAULT_THRESHOLDS)


def invalidate_cache() -> None:
    """阈值更新后失效缓存（API PUT 后调用，保证同进程立即生效）"""
    _cache.update(key=None, value=None, expires_at=0.0)


# ==================== 便捷访问器（高频调用点） ====================

def get_low_confidence_threshold(tenant_id=None) -> float:
    return float(get_thresholds_sync(tenant_id)["low_confidence_threshold"])


def get_graph_confirm_threshold(tenant_id=None, kb_id=None) -> float:
    return float(get_thresholds_sync(tenant_id, kb_id=kb_id)["graph_confirm_threshold"])


def quality_grade(score: float | None, thresholds: dict | None = None) -> str:
    """质量分 → 分档（high/medium/low）；None → pending（待加工）"""
    if score is None:
        return "pending"
    th = thresholds or get_thresholds_sync()
    if score >= th["quality_high_threshold"]:
        return "high"
    if score >= th["quality_medium_threshold"]:
        return "medium"
    return "low"
