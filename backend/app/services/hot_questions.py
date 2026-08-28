"""热门问题配置服务

提供 manual / auto 两种策略的统一访问入口：
- manual（默认）：管理员手动维护 is_auto=False 的 6 条记录
- auto：基于 chat_messages 近 7 天统计 Top 6，写入 is_auto=True 记录

策略选择存 Redis（key: chat:hot_questions:strategy:{tenant_id}）
热门问题结果缓存 Redis（key: chat:hot_questions:{tenant_id}, TTL=600s）

缓存失效：管理员修改配置时主动 DEL；Celery 任务执行后主动 DEL
"""
import json
import uuid
from typing import Optional, List
from datetime import datetime, timedelta

from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import get_redis
from app.core.logging import logger
from app.models.chat import HotQuestion, ChatMessage, ChatSession


CACHE_TTL = 600  # 10 分钟
STRATEGY_KEY_TTL = 7 * 24 * 3600  # 7 天（策略很少切换）
DEFAULT_STRATEGY = "manual"  # manual | auto
DEFAULT_COUNT = 6  # 自动模式默认展示条数


def _tenant_label(tenant_id: Optional[uuid.UUID]) -> str:
    return str(tenant_id) if tenant_id else "global"


def _cache_key(tenant_id: Optional[uuid.UUID]) -> str:
    return f"chat:hot_questions:{_tenant_label(tenant_id)}"


def _strategy_key(tenant_id: Optional[uuid.UUID]) -> str:
    return f"chat:hot_questions:strategy:{_tenant_label(tenant_id)}"


def _count_key(tenant_id: Optional[uuid.UUID]) -> str:
    return f"chat:hot_questions:count:{_tenant_label(tenant_id)}"


async def get_count(tenant_id: Optional[uuid.UUID]) -> int:
    """获取自动模式展示条数，未配置时返回默认 6"""
    try:
        redis = await get_redis()
        v = await redis.get(_count_key(tenant_id))
        if v:
            c = int(v)
            if c > 0:
                return c
    except Exception as e:
        logger.warning(f"读取热门问题数量失败（降级到默认）: {e}")
    return DEFAULT_COUNT


async def set_count(tenant_id: Optional[uuid.UUID], count: int) -> None:
    """设置自动模式展示条数并清空结果缓存"""
    try:
        redis = await get_redis()
        await redis.set(_count_key(tenant_id), str(int(count)))
        # 数量变化影响结果集，需清空缓存让首页重新加载
        await redis.delete(_cache_key(tenant_id))
    except Exception as e:
        logger.warning(f"写入热门问题数量失败: {e}")


async def get_strategy(tenant_id: Optional[uuid.UUID]) -> str:
    """获取策略选择，未配置时返回 DEFAULT_STRATEGY"""
    try:
        redis = await get_redis()
        v = await redis.get(_strategy_key(tenant_id))
        if v in ("manual", "auto"):
            return v
    except Exception as e:
        logger.warning(f"读取热门问题策略失败（降级到默认）: {e}")
    return DEFAULT_STRATEGY


async def set_strategy(tenant_id: Optional[uuid.UUID], strategy: str) -> None:
    """设置策略并清空热门问题缓存（不清空策略缓存）"""
    if strategy not in ("manual", "auto"):
        raise ValueError(f"无效策略: {strategy}")
    try:
        redis = await get_redis()
        await redis.set(_strategy_key(tenant_id), strategy, ex=STRATEGY_KEY_TTL)
        # 切换策略后清空结果缓存，让下次请求按新策略重新加载
        await redis.delete(_cache_key(tenant_id))
    except Exception as e:
        logger.warning(f"写入热门问题策略失败: {e}")


async def invalidate_cache(tenant_id: Optional[uuid.UUID]) -> None:
    """清空热门问题结果缓存"""
    try:
        redis = await get_redis()
        await redis.delete(_cache_key(tenant_id))
    except Exception as e:
        logger.warning(f"清空热门问题缓存失败: {e}")


def _filter_by_role(questions: List[HotQuestion], user_role: str) -> List[HotQuestion]:
    """按角色可见性过滤"""
    filtered = []
    for q in questions:
        if not q.role_scope or user_role in q.role_scope:
            filtered.append(q)
    return filtered


def _serialize(q: HotQuestion) -> dict:
    return {
        "id": str(q.id),
        "question": q.question,
        "category": q.category,
        "sort_order": q.sort_order,
        "is_auto": q.is_auto,
        "ask_count": q.ask_count,
        "status": q.status,
        "updated_at": q.updated_at.isoformat() + "+00:00" if q.updated_at else None,
    }


async def _query_manual(db: AsyncSession, tenant_id: Optional[uuid.UUID]) -> List[HotQuestion]:
    """查询手动维护的 active 热门问题，按 sort_order 排序"""
    q = select(HotQuestion).where(
        HotQuestion.status == "active",
        HotQuestion.is_auto.is_(False),
    )
    if tenant_id is not None:
        q = q.where(HotQuestion.tenant_id == tenant_id)
    else:
        q = q.where(HotQuestion.tenant_id.is_(None))
    q = q.order_by(HotQuestion.sort_order).limit(6)
    result = await db.execute(q)
    return list(result.scalars().all())


async def _query_auto(db: AsyncSession, tenant_id: Optional[uuid.UUID], limit: int = DEFAULT_COUNT) -> List[HotQuestion]:
    """查询自动统计的 active 热门问题，按 ask_count 降序排序（数量以配置为准）"""
    q = select(HotQuestion).where(
        HotQuestion.status == "active",
        HotQuestion.is_auto.is_(True),
    )
    if tenant_id is not None:
        q = q.where(HotQuestion.tenant_id == tenant_id)
    else:
        q = q.where(HotQuestion.tenant_id.is_(None))
    q = q.order_by(HotQuestion.ask_count.desc(), HotQuestion.sort_order).limit(limit)
    result = await db.execute(q)
    return list(result.scalars().all())


async def load_hot_questions(
    db: AsyncSession,
    tenant_id: Optional[uuid.UUID],
    user_role: str,
) -> List[dict]:
    """加载热门问题（带 Redis 缓存 + 角色过滤）

    流程：
    1. 查 Redis 结果缓存，命中则直接返回
    2. 未命中：读策略 → 按策略查 DB → 写回缓存
    3. 按角色可见性过滤
    4. 缓存或 DB 都无数据时，返回硬编码默认 6 条
    """
    cache_k = _cache_key(tenant_id)

    # 1. 查 Redis 缓存
    try:
        redis = await get_redis()
        cached = await redis.get(cache_k)
        if cached:
            try:
                items = json.loads(cached)
                # 角色过滤仍需在缓存命中后执行（缓存的是全角色数据）
                filtered = [it for it in items if not it.get("role_scope") or user_role in it.get("role_scope", [])]
                if filtered:
                    return filtered
            except Exception:
                logger.warning("热门问题缓存反序列化失败，降级到 DB")
    except Exception as e:
        logger.warning(f"读取热门问题缓存失败（降级到 DB）: {e}")

    # 2. 查 DB
    strategy = await get_strategy(tenant_id)
    if strategy == "auto":
        # 自动模式数量以管理员配置为准（默认 6）
        count = await get_count(tenant_id)
        questions = await _query_auto(db, tenant_id, limit=count)
        # auto 策略无数据时降级到 manual
        if not questions:
            logger.info(f"auto 策略暂无数据，降级到 manual: tenant={tenant_id}")
            questions = await _query_manual(db, tenant_id)
    else:
        questions = await _query_manual(db, tenant_id)

    # 3. 写回缓存（缓存含 role_scope，供不同角色请求复用）
    if questions:
        cache_items = []
        for q in questions:
            it = _serialize(q)
            it["role_scope"] = list(q.role_scope or [])
            cache_items.append(it)
        try:
            redis = await get_redis()
            await redis.set(cache_k, json.dumps(cache_items, ensure_ascii=False), ex=CACHE_TTL)
        except Exception as e:
            logger.warning(f"写入热门问题缓存失败: {e}")

    # 4. 角色过滤
    filtered_qs = _filter_by_role(questions, user_role)
    return [_serialize(q) for q in filtered_qs]


async def list_admin_config(db: AsyncSession, tenant_id: Optional[uuid.UUID]) -> dict:
    """管理员配置接口：返回策略 + 手动配置列表 + 自动统计列表（供对比展示）"""
    strategy = await get_strategy(tenant_id)
    manual_qs = await _query_manual(db, tenant_id)
    auto_qs = await _query_auto(db, tenant_id)

    # 兜底：manual 列表为空时返回硬编码默认
    if not manual_qs:
        defaults = [
            "CNC数控机床日常维护要点有哪些？",
            "SMT贴片机常见故障如何排查？",
            "注塑成型工艺参数如何设置？",
            "设备故障诊断的标准流程是什么？",
            "制造业安全生产规范有哪些要求？",
            "如何提高生产线效率？",
        ]
        manual_items = [
            {"id": f"default-{i}", "question": q, "category": "制造业通用", "sort_order": i,
             "is_auto": False, "ask_count": 0, "status": "default", "updated_at": None}
            for i, q in enumerate(defaults)
        ]
    else:
        manual_items = [_serialize(q) for q in manual_qs]

    return {
        "strategy": strategy,
        "manual": manual_items,
        "auto": [_serialize(q) for q in auto_qs],
        "default_strategy": DEFAULT_STRATEGY,
    }


async def replace_manual_config(
    db: AsyncSession,
    tenant_id: Optional[uuid.UUID],
    questions: List[dict],
    updated_by: Optional[uuid.UUID],
) -> List[dict]:
    """管理员手动配置热门问题

    实现：
    1. 删除该租户下所有 is_auto=False 的记录
    2. 写入新传入的 questions（最多 6 条，按列表顺序填 sort_order）
    3. 清空 Redis 结果缓存
    4. 策略保持原样（管理员可在另一个接口切换）
    """
    # 校验 + 截断到 6 条
    cleaned = []
    for idx, q in enumerate(questions[:6]):
        question_text = (q.get("question") or "").strip()
        if not question_text:
            continue
        cleaned.append({
            "question": question_text[:500],
            "category": (q.get("category") or "管理员配置").strip()[:100] or "管理员配置",
            "role_scope": list(q.get("role_scope") or []),
        })

    if not cleaned:
        raise ValueError("至少需要 1 条热门问题")

    # 1. 删除旧的 is_auto=False 记录
    del_stmt = delete(HotQuestion).where(HotQuestion.is_auto.is_(False))
    if tenant_id is not None:
        del_stmt = del_stmt.where(HotQuestion.tenant_id == tenant_id)
    else:
        del_stmt = del_stmt.where(HotQuestion.tenant_id.is_(None))
    await db.execute(del_stmt)

    # 2. 写入新记录
    new_records = []
    for idx, item in enumerate(cleaned):
        hq = HotQuestion(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            question=item["question"],
            category=item["category"],
            sort_order=idx,
            role_scope=item["role_scope"],
            status="active",
            is_auto=False,
            ask_count=0,
        )
        db.add(hq)
        new_records.append(hq)

    await db.flush()

    # 3. 清空缓存
    await invalidate_cache(tenant_id)

    return [_serialize(q) for q in new_records]


async def trigger_auto_refresh(tenant_id: Optional[uuid.UUID]) -> str:
    """异步触发自动排名刷新任务"""
    try:
        from app.workers.hot_questions_task import refresh_hot_questions_task
        tid = str(tenant_id) if tenant_id else None
        task = refresh_hot_questions_task.delay(tid)
        return task.id
    except Exception as e:
        logger.warning(f"触发自动排名刷新失败（不阻塞）: {e}")
        return ""
