"""文档全生命周期治理服务（治理工作台 Task 1.5）

覆盖知识条目的生命周期阶段（stage）与复核状态（review_status）的推导、流转、
到期/逾期扫描、过期自动流转、`doc_lifecycle` 规则违规检测与统计。

阶段常量（英文存储值 + 中文标签，唯一权威值，与迁移 0072 列默认值一致）：
    admission(准入) → processing(加工) → published(发布) → reviewing(复核)
    → expired(过期) → retired(淘汰)
说明：权威值采用迁移 `0072_document_lifecycle_quality` 中 `knowledge_items.lifecycle_stage`
的列默认值/回填值（admission/reviewing/retired），服务层不再使用 onboarding/review/archived。
`normalize_stage` 仅保留历史别名（onboarding/review/archived）→ 权威值的只读兼容映射。

复核状态常量：ok(正常) / due(临近到期，review_remind_days 天内) / overdue(逾期)。

与 `workers/expiry_task.py` 的关系：该任务只写 extra_meta（needs_review/lifecycle_expired），
本模块新增写入 lifecycle_stage / review_status，并沿用其审计与通知写法，二者行为独立、互不破坏。
"""
import uuid
from datetime import datetime, timedelta

from app.core.logging import logger
from app.services.thresholds import get_thresholds_async, get_thresholds_sync

# ==================== 阶段 / 复核状态常量 ====================

STAGE_ADMISSION = "admission"
STAGE_PROCESSING = "processing"
STAGE_PUBLISHED = "published"
STAGE_REVIEWING = "reviewing"
STAGE_EXPIRED = "expired"
STAGE_RETIRED = "retired"

# 兼容旧符号名（历史实现曾用 onboarding/review/archived 表达同一语义，值已对齐权威值）
STAGE_ONBOARDING = STAGE_ADMISSION
STAGE_REVIEW = STAGE_REVIEWING
STAGE_ARCHIVED = STAGE_RETIRED

LIFECYCLE_STAGES: list[str] = [
    STAGE_ADMISSION,
    STAGE_PROCESSING,
    STAGE_PUBLISHED,
    STAGE_REVIEWING,
    STAGE_EXPIRED,
    STAGE_RETIRED,
]

STAGE_LABELS: dict[str, str] = {
    STAGE_ADMISSION: "准入",
    STAGE_PROCESSING: "加工",
    STAGE_PUBLISHED: "发布",
    STAGE_REVIEWING: "复核",
    STAGE_EXPIRED: "过期",
    STAGE_RETIRED: "淘汰",
}

REVIEW_OK = "ok"
REVIEW_DUE = "due"
REVIEW_OVERDUE = "overdue"
# 历史/迁移默认值：none(未评估，迁移 0072 列默认) / pending(待复核，迁移回填)
# 二者共同语义均为「当前无逾期风险」，展示/统计时归一为 ok，仅用于读取侧兼容。
REVIEW_NONE = "none"
REVIEW_PENDING = "pending"
REVIEW_STATUSES: list[str] = [REVIEW_OK, REVIEW_DUE, REVIEW_OVERDUE]

REVIEW_STATUS_LABELS: dict[str, str] = {
    REVIEW_OK: "正常",
    REVIEW_DUE: "临近到期",
    REVIEW_OVERDUE: "逾期",
    REVIEW_NONE: "未评估",
    REVIEW_PENDING: "待复核",
}

# 历史别名 → 权威值（只读兼容映射，不修改列默认值）
_STAGE_ALIASES: dict[str, str] = {
    "onboarding": STAGE_ADMISSION,
    "review": STAGE_REVIEWING,
    "archived": STAGE_RETIRED,
}

# 合法流转图（目标阶段集合）
_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    STAGE_ADMISSION: {STAGE_PROCESSING, STAGE_RETIRED},
    STAGE_PROCESSING: {STAGE_PUBLISHED, STAGE_EXPIRED, STAGE_RETIRED},
    STAGE_PUBLISHED: {STAGE_REVIEWING, STAGE_EXPIRED, STAGE_RETIRED},
    STAGE_REVIEWING: {STAGE_PUBLISHED, STAGE_EXPIRED, STAGE_RETIRED},
    STAGE_EXPIRED: {STAGE_PUBLISHED, STAGE_RETIRED},  # 恢复效期可回发布
    STAGE_RETIRED: set(),  # 终态
}

# 条目 status → 阶段
_STATUS_STAGE_MAP: dict[str, str] = {
    "draft": STAGE_ADMISSION,
    "pending": STAGE_ADMISSION,
    "uploaded": STAGE_ADMISSION,
    "new": STAGE_ADMISSION,
    "parsed": STAGE_PROCESSING,
    "processing": STAGE_PROCESSING,
    "cleaning": STAGE_PROCESSING,
    "chunked": STAGE_PROCESSING,
    "embedding": STAGE_PROCESSING,
    "approved": STAGE_PUBLISHED,
    "indexed": STAGE_PUBLISHED,
    "published": STAGE_PUBLISHED,
    "active": STAGE_PUBLISHED,
    "reviewing": STAGE_REVIEWING,
    "review": STAGE_REVIEWING,
    "expired": STAGE_EXPIRED,
    "archived": STAGE_RETIRED,
    "retired": STAGE_RETIRED,
}


class InvalidStageTransition(Exception):
    """非法生命周期流转（领域异常）"""


# 别名，便于调用方按语义命名
LifecycleTransitionError = InvalidStageTransition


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
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def is_vectorized(item) -> bool:
    """条目级「向量化完成」判定（统一入口，供 embed 短路 / 质量可检索性复用）

    判定：`item.vector_hash` 已存在且等于 `item.content_hash`，且条目状态已进入
    发布态（indexed/approved）——内容不变时不会因「已向量化」被重复向量化。

    相比按 `DocumentChunk.embedding_id` 判空逐切片统计，「条目级」判定不依赖
    embedding_id 的写入时机，避免消除 embedding_id 判空误报。仅读对象字段，
    无 DB 依赖，不产生循环 import。
    """
    vector_hash = _attr(item, "vector_hash")
    content_hash = _attr(item, "content_hash")
    status = str(_attr(item, "status") or "").strip().lower()
    return bool(
        vector_hash
        and vector_hash == content_hash
        and status in ("indexed", "approved")
    )


def stage_label(stage: str) -> str:
    """阶段中文标签（未知值原样返回）"""
    return STAGE_LABELS.get(normalize_stage(stage), str(stage))


def review_status_label(status: str) -> str:
    return REVIEW_STATUS_LABELS.get(status, str(status))


def normalize_review_status(raw: str | None) -> str:
    """复核状态归一（展示/统计用）：把历史/默认值收敛到三态语义

    - due / overdue 原样返回；
    - none / pending / ok / 空值 / 未知值 → ok（共同语义为「当前无逾期风险」）。
    注意：仅用于读取侧的展示与统计，不回写数据库；回写由 sweep_review_due 负责。
    """
    v = str(raw).strip() if raw is not None else ""
    if v == REVIEW_DUE:
        return REVIEW_DUE
    if v == REVIEW_OVERDUE:
        return REVIEW_OVERDUE
    return REVIEW_OK


def review_status_filter_values(value: str) -> list[str]:
    """过滤用复核取值：前端三态值 → 数据库需匹配的原始值集合（查询过滤用）

    ok 需同时命中历史值 none/pending；due/overdue 精确匹配；其它值原样返回。
    """
    v = str(value).strip() if value is not None else ""
    if v == REVIEW_OK:
        return [REVIEW_OK, REVIEW_NONE, REVIEW_PENDING]
    if v == REVIEW_DUE:
        return [REVIEW_DUE]
    if v == REVIEW_OVERDUE:
        return [REVIEW_OVERDUE]
    return [value]


def normalize_stage(value) -> str:
    """阶段归一化：空值 → admission；兼容历史别名 onboarding/review/archived"""
    if value is None or str(value).strip() == "":
        return STAGE_ONBOARDING
    v = str(value).strip()
    return _STAGE_ALIASES.get(v, v)


def stage_filter_values(value) -> list[str]:
    """过滤用阶段取值：输入（含历史别名）→ 权威值 + 全部历史别名，保证新旧数据一致命中"""
    canonical = normalize_stage(value)
    return [canonical] + [k for k, v in _STAGE_ALIASES.items() if v == canonical]


def _stage_from_status(status) -> str:
    if not status:
        return STAGE_ONBOARDING
    return _STATUS_STAGE_MAP.get(str(status).strip().lower(), STAGE_ONBOARDING)


# ==================== 阶段/复核状态推导 ====================

def compute_lifecycle(item, thresholds: dict | None = None) -> tuple[str, str]:
    """按条目现有字段推导 (lifecycle_stage, review_status)

    推导规则（自上而下，先命中先返回）：
    1. 已淘汰（archived）→ 终态；
    2. expire_at 已过（含边界）→ expired；
    3. 其余由 status 映射基础阶段；若基础阶段为发布态且复核 due/overdue → 升入 review；
       若 status 无法判定且显式阶段更靠后，保留显式阶段。
    复核状态：next_review_at 为空 → ok；已过 → overdue；review_remind_days 天内 → due；否则 ok。

    Args:
        item: KnowledgeItem 或等价对象/dict
        thresholds: 治理阈值（默认取代码默认值），取 review_remind_days
    """
    th = thresholds or get_thresholds_sync()
    try:
        remind_days = int(th.get("review_remind_days", 7))
    except (TypeError, ValueError):
        remind_days = 7
    now = datetime.utcnow()

    current = normalize_stage(_attr(item, "lifecycle_stage"))
    expire_at = _attr(item, "expire_at")
    next_review_at = _attr(item, "next_review_at")

    # 复核状态
    if next_review_at is None:
        review_status = REVIEW_OK
    elif next_review_at < now:
        review_status = REVIEW_OVERDUE
    elif next_review_at <= now + timedelta(days=remind_days):
        review_status = REVIEW_DUE
    else:
        review_status = REVIEW_OK

    if current == STAGE_ARCHIVED:
        return STAGE_ARCHIVED, review_status
    if expire_at is not None and expire_at <= now:
        return STAGE_EXPIRED, review_status

    stage = _stage_from_status(_attr(item, "status"))
    if stage == STAGE_ONBOARDING and current in (
        STAGE_PROCESSING, STAGE_PUBLISHED, STAGE_REVIEW
    ):
        # status 未知但显式阶段已推进，保留显式阶段
        stage = current
    if stage == STAGE_PUBLISHED and review_status in (REVIEW_DUE, REVIEW_OVERDUE):
        stage = STAGE_REVIEW
    return stage, review_status


# ==================== 阶段流转 ====================

def transition_stage(item, target_stage, actor_id=None, db=None) -> dict:
    """带合法性校验的阶段流转 + 审计留痕

    Args:
        item: KnowledgeItem（本函数只做属性赋值，由调用方负责 flush/commit）
        target_stage: 目标阶段（canonical 或历史别名）
        actor_id: 操作人
        db: 可选会话（同步 Session 或 AsyncSession，均为同步 add）；None 时用独立同步会话写审计

    Raises:
        InvalidStageTransition: 未知阶段或非法流转
    """
    current = normalize_stage(_attr(item, "lifecycle_stage"))
    target = normalize_stage(target_stage)
    if target not in LIFECYCLE_STAGES:
        raise InvalidStageTransition(f"未知生命周期阶段: {target_stage}")
    kid = _attr(item, "id")
    if target == current:
        return {"knowledge_id": str(kid) if kid else None, "before": current,
                "after": target, "transitioned": False}
    if target not in _ALLOWED_TRANSITIONS.get(current, set()):
        raise InvalidStageTransition(f"非法生命周期流转: {current} → {target}")
    item.lifecycle_stage = target
    _write_lifecycle_audit(item, current, target, actor_id, db)
    return {"knowledge_id": str(kid) if kid else None, "before": current,
            "after": target, "transitioned": True}


def advance_lifecycle_to(item, target_stage, actor_id=None, db=None):
    """沿合法流转图多跳推进到目标阶段（admission→processing→published 等）

    与 transition_stage 单跳不同：本函数从当前阶段沿 _ALLOWED_TRANSITIONS
    一步或多步推进到 target。未知阶段/非法流转不抛出，仅记录 warning。
    """
    current = normalize_stage(_attr(item, "lifecycle_stage"))
    target = normalize_stage(target_stage)
    if target not in LIFECYCLE_STAGES:
        logger.warning(f"[lifecycle] advance_lifecycle_to 目标阶段未知，跳过: {target_stage}")
        return {"knowledge_id": str(_attr(item, "id")) if _attr(item, "id") else None,
                "before": current, "after": current, "transitioned": False}
    if target == current:
        return {"knowledge_id": str(_attr(item, "id")) if _attr(item, "id") else None,
                "before": current, "after": current, "transitioned": False}
    # BFS 求最短合法路径：current → ... → target
    from collections import deque
    prev = {current: None}
    q = deque([current])
    path = None
    while q:
        node = q.popleft()
        if node == target:
            path = []
            while node is not None:
                path.append(node)
                node = prev[node]
            path.reverse()
            break
        for nxt in _ALLOWED_TRANSITIONS.get(node, set()):
            if nxt in prev:
                continue
            prev[nxt] = node
            q.append(nxt)
    if not path:
        logger.warning(f"[lifecycle] 非法/无路径流转，跳过: {current} → {target}")
        return {"knowledge_id": str(_attr(item, "id")) if _attr(item, "id") else None,
                "before": current, "after": current, "transitioned": False}
    steps = list(path)
    last = current
    for s in steps[1:]:
        try:
            transition_stage(item, s, actor_id=actor_id, db=db)
            last = s
        except InvalidStageTransition as e:
            logger.warning(f"[lifecycle] 多跳推进中途失败（保留已推进阶段）: {e}")
            break
    return {"knowledge_id": str(_attr(item, "id")) if _attr(item, "id") else None,
            "before": current, "after": last, "transitioned": last != current}


def _write_lifecycle_audit(item, before: str, after: str, actor_id, db=None) -> None:
    """写阶段流转审计（失败静默，不阻断业务）"""
    try:
        from app.models.analytics import AuditLog
        log = AuditLog(
            user_id=_to_uuid(actor_id),
            tenant_id=_to_uuid(_attr(item, "tenant_id")),
            action="lifecycle_transition",
            resource_type="knowledge_item",
            resource_id=_to_uuid(_attr(item, "id")),
            detail={"lifecycle_stage": after, "from": before, "to": after},
            before_value={"lifecycle_stage": before},
            after_value={"lifecycle_stage": after},
        )
        if db is not None:
            db.add(log)
            return
        from app.workers.db import sync_session_scope
        with sync_session_scope() as s:
            s.add(log)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] 阶段流转审计写入失败（静默）: {e}")


# ==================== 扫描：复核到期 / 过期 ====================

def _delete_vectors(chunk_ids: list[str], classification: str | None) -> None:
    """按密级路由删除切片向量（复用 expiry_task 的密级路由）；可被测试 monkeypatch"""
    if not chunk_ids:
        return
    from app.rag.es_client import delete_chunks_from_es
    from app.rag.milvus_client import delete_chunks_from_milvus
    from app.workers.expiry_task import _secret_index_route
    secret_collection, secret_index = _secret_index_route(classification or "internal")
    delete_chunks_from_milvus(chunk_ids, collection=secret_collection)
    delete_chunks_from_es(chunk_ids, index=secret_index)


async def sweep_review_due(db, tenant_id=None) -> dict:
    """扫描 next_review_at，写 review_status（due/overdue/ok）并在提醒窗口内推送提醒

    - due：now ≤ next_review_at ≤ now + review_remind_days
    - overdue：next_review_at < now
    - 审计 action=item_review_due（沿用 expiry_task 的 audit/notify 写法）
    """
    from sqlalchemy import select

    from app.models.knowledge import KnowledgeBase, KnowledgeItem

    thresholds = await get_thresholds_async(db, tenant_id)
    try:
        remind_days = int(thresholds.get("review_remind_days", 7))
    except (TypeError, ValueError):
        remind_days = 7
    now = datetime.utcnow()

    q = select(KnowledgeItem).where(KnowledgeItem.next_review_at.isnot(None))
    if tenant_id is not None:
        q = q.join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(
            KnowledgeBase.tenant_id == _to_uuid(tenant_id)
        )
    items = (await db.execute(q)).scalars().all()

    due = overdue = 0
    for item in items:
        nra = item.next_review_at
        if nra is None:
            continue
        if nra < now:
            status = REVIEW_OVERDUE
        elif nra <= now + timedelta(days=remind_days):
            status = REVIEW_DUE
        else:
            status = REVIEW_OK
        if item.review_status == status:
            continue
        item.review_status = status
        if status == REVIEW_DUE:
            due += 1
        elif status == REVIEW_OVERDUE:
            overdue += 1
        await _audit_review_due(db, item, status, now, remind_days)
        if status in (REVIEW_DUE, REVIEW_OVERDUE):
            await _push_review_reminder(db, item, status, nra, now)

    await db.flush()
    result = {"scanned": len(items), "due": due, "overdue": overdue}
    logger.info(f"[lifecycle] 复核扫描完成: {result}")
    return result


async def _audit_review_due(db, item, status: str, now: datetime, remind_days: int) -> None:
    try:
        from app.services.audit_classification import audit_classification_event
        await audit_classification_event(
            action="item_review_due",
            user_id=None,
            tenant_id=None,
            resource_type="knowledge_item",
            resource_id=item.id,
            detail={
                "kb_id": str(item.kb_id) if item.kb_id else None,
                "item_id": str(item.id),
                "review_status": status,
                "next_review_at": item.next_review_at.isoformat() if item.next_review_at else None,
                "checked_at": now.isoformat(),
                "review_remind_days": remind_days,
            },
            session=db,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] 复核审计写入失败（静默）item={item.id}: {e}")


async def _push_review_reminder(db, item, status: str, next_review_at, now: datetime) -> int:
    """复核到期提醒：向 owner_group 成员逐人推送，失败静默不阻断主流程"""
    if not item.owner_group_id:
        return 0
    try:
        from sqlalchemy import select

        from app.core.notify import push_audit_alert
        from app.models.knowledge import KnowledgeGroupMember

        rows = (await db.execute(
            select(KnowledgeGroupMember.user_id).where(
                KnowledgeGroupMember.group_id == item.owner_group_id
            )
        )).all()
        due_at = next_review_at.isoformat() if next_review_at else str(now)
        label = review_status_label(status)
        notified = 0
        for (uid,) in rows:
            await push_audit_alert(
                rule_name="item_review_due",
                severity="warning",
                title=f"知识条目复核{label}: {item.title}",
                description=(
                    f"条目「{item.title}」复核状态为{label}（下次复核时间 {due_at}），"
                    f"请责任岗成员及时处理。条目 ID: {item.id}"
                ),
                context={
                    "item_id": str(item.id),
                    "kb_id": str(item.kb_id) if item.kb_id else None,
                    "review_status": status,
                    "next_review_at": due_at,
                },
            )
            notified += 1
        return notified
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] 复核提醒推送失败（静默）item={item.id}: {e}")
        return 0


async def sweep_expired(db, tenant_id=None) -> dict:
    """把已过 expire_at 的文档阶段置 expired，清向量并写审计

    沿用 `expiry_task.expire_knowledge_items` 的清向量做法（按密级路由删除
    Milvus/ES 向量 + 清空 vector_hash），追加写入 lifecycle_stage=expired。
    幂等：已是 expired 的条目跳过。
    """
    from sqlalchemy import select

    from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem

    now = datetime.utcnow()
    q = select(KnowledgeItem).where(
        KnowledgeItem.expire_at.isnot(None),
        KnowledgeItem.expire_at <= now,
        KnowledgeItem.lifecycle_stage != STAGE_EXPIRED,
        KnowledgeItem.lifecycle_stage != STAGE_ARCHIVED,
    )
    if tenant_id is not None:
        q = q.join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(
            KnowledgeBase.tenant_id == _to_uuid(tenant_id)
        )
    items = (await db.execute(q)).scalars().all()

    expired = 0
    for item in items:
        try:
            chunk_rows = (await db.execute(
                select(DocumentChunk.id).where(DocumentChunk.knowledge_id == item.id)
            )).all()
            chunk_ids = [str(r[0]) for r in chunk_rows]
            try:
                _delete_vectors(chunk_ids, item.classification)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"[lifecycle] 过期清向量失败（继续）item={item.id}: {e}")

            item.lifecycle_stage = STAGE_EXPIRED
            item.vector_hash = None
            meta = dict(item.extra_meta or {})
            meta["lifecycle_expired"] = True
            meta["lifecycle_expired_at"] = now.isoformat()
            item.extra_meta = meta
            await _audit_expired(db, item, now, len(chunk_ids))
            expired += 1
            logger.info(f"[lifecycle] 已置过期: item={item.id}, chunks={len(chunk_ids)}")
        except Exception as e:  # noqa: BLE001
            logger.error(f"[lifecycle] 过期流转失败 item={item.id}: {e}")

    await db.flush()
    result = {"scanned": len(items), "expired": expired}
    logger.info(f"[lifecycle] 过期扫描完成: {result}")
    return result


async def _audit_expired(db, item, now: datetime, chunk_count: int) -> None:
    try:
        from app.services.audit_classification import audit_classification_event
        await audit_classification_event(
            action="lifecycle_expired",
            user_id=None,
            tenant_id=None,
            resource_type="knowledge_item",
            resource_id=item.id,
            detail={
                "reason": "expire_at_passed",
                "expired_at": now.isoformat(),
                "chunk_count": chunk_count,
                "kb_id": str(item.kb_id) if item.kb_id else None,
            },
            session=db,
        )
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] 过期审计写入失败（静默）item={item.id}: {e}")


# ==================== doc_lifecycle 规则违规检测 ====================

def _normalize_rule(rule) -> dict:
    """规则归一化：支持 {name, config} dict 或 GovernanceRule 对象"""
    if isinstance(rule, dict):
        return {"name": rule.get("name") or "doc_lifecycle", "config": rule.get("config") or {}}
    return {
        "name": getattr(rule, "name", None) or "doc_lifecycle",
        "config": getattr(rule, "config_json", None) or {},
    }


def _match_category(item, category: str) -> bool:
    """规则分类匹配：content_type 相等 / tags 包含 / title 包含"""
    ct = _attr(item, "content_type")
    if ct and str(ct) == category:
        return True
    tags = _attr(item, "tags") or []
    if isinstance(tags, (list, tuple)) and category in [str(t) for t in tags]:
        return True
    title = _attr(item, "title")
    return bool(title and category in str(title))


def _valid_days(item) -> int | None:
    eff = _attr(item, "effective_at")
    exp = _attr(item, "expire_at")
    if eff is None or exp is None:
        return None
    try:
        return (exp - eff).days
    except Exception:
        return None


def check_lifecycle_rule_violations(items, rules) -> list[dict]:
    """接入 doc_lifecycle 规则，返回违规项（含 rule 名称与违规原因），供列表页标红

    支持的规则配置（config_json）：
    - category: 适用分类（可选，命中 content_type/tags/title）
    - max_review_interval_days: 复核周期上限（天）
    - require_review_interval: 未配置复核周期是否算违规（配合上限）
    - max_valid_days: 有效期限（生效→失效）上限（天）
    """
    normalized = [_normalize_rule(r) for r in (rules or [])]
    violations: list[dict] = []
    for item in items or []:
        kid = _attr(item, "id")
        title = _attr(item, "title")
        for r in normalized:
            cfg = r["config"]
            name = r["name"]
            category = cfg.get("category")
            if category and not _match_category(item, category):
                continue

            max_ri = cfg.get("max_review_interval_days")
            if max_ri is not None:
                try:
                    max_ri = int(max_ri)
                except (TypeError, ValueError):
                    max_ri = None
            if max_ri is not None:
                ri = _attr(item, "review_interval_days")
                if ri is None and cfg.get("require_review_interval"):
                    violations.append({
                        "knowledge_id": str(kid) if kid else None,
                        "title": title, "rule": name,
                        "reason": f"未配置复核周期（规则要求不超过 {max_ri} 天）",
                    })
                elif ri is not None:
                    try:
                        ri_val = int(ri)
                    except (TypeError, ValueError):
                        ri_val = None
                    if ri_val is not None and ri_val > max_ri:
                        violations.append({
                            "knowledge_id": str(kid) if kid else None,
                            "title": title, "rule": name,
                            "reason": f"复核周期 {ri_val} 天超过上限 {max_ri} 天",
                        })

            max_valid = cfg.get("max_valid_days")
            if max_valid is not None:
                try:
                    max_valid = int(max_valid)
                except (TypeError, ValueError):
                    max_valid = None
            if max_valid is not None:
                span = _valid_days(item)
                if span is not None and span > max_valid:
                    violations.append({
                        "knowledge_id": str(kid) if kid else None,
                        "title": title, "rule": name,
                        "reason": f"有效期限 {span} 天超过上限 {max_valid} 天",
                    })
    return violations


# ==================== QA 生命周期（Task 9 / Task 10） ====================

# QA 对 status → 生命周期阶段（权威值，与 _STATUS_STAGE_MAP 语义对齐）
_QA_STATUS_STAGE_MAP: dict[str, str] = {
    "pending_review": STAGE_PROCESSING,
    "approved": STAGE_PUBLISHED,
    "published": STAGE_PUBLISHED,
    "rejected": STAGE_RETIRED,
}

# QA 合法流转图（归档/下线 = retired；复核 reviewing → retired 归档成立）
_QA_ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    STAGE_ADMISSION: {STAGE_PROCESSING, STAGE_RETIRED},
    STAGE_PROCESSING: {STAGE_PUBLISHED, STAGE_RETIRED},
    STAGE_PUBLISHED: {STAGE_REVIEWING, STAGE_RETIRED},
    STAGE_REVIEWING: {STAGE_PUBLISHED, STAGE_RETIRED},  # 复核 → 归档(retired)
    STAGE_EXPIRED: {STAGE_PUBLISHED, STAGE_RETIRED},
    STAGE_RETIRED: set(),  # 终态
}


def qa_stage_from_status(status) -> str:
    """QA 对现有 status → 生命周期阶段（未知值回退 admission）"""
    if not status:
        return STAGE_ONBOARDING
    return _QA_STATUS_STAGE_MAP.get(str(status).strip().lower(), STAGE_ONBOARDING)


def qa_transition_stage(qa, target_stage, actor_id=None, db=None) -> dict:
    """QA 对阶段流转（含合法性校验 + 审计，最小实现）

    Args:
        qa: QAPair（本函数只做属性赋值，由调用方 flush/commit）
        target_stage: 目标阶段（canonical 或历史别名 archived→retired）
        actor_id: 操作人
        db: 可选会话；None 时用独立同步会话写审计
    """
    current = normalize_stage(getattr(qa, "lifecycle_stage", None))
    target = normalize_stage(target_stage)
    if target not in LIFECYCLE_STAGES:
        raise InvalidStageTransition(f"未知生命周期阶段: {target_stage}")
    qaid = getattr(qa, "id", None)
    if target == current:
        return {"qa_id": str(qaid) if qaid else None, "before": current,
                "after": target, "transitioned": False}
    if target not in _QA_ALLOWED_TRANSITIONS.get(current, set()):
        raise InvalidStageTransition(f"非法 QA 生命周期流转: {current} → {target}")
    qa.lifecycle_stage = target
    _write_qa_lifecycle_audit(qa, current, target, actor_id, db)
    return {"qa_id": str(qaid) if qaid else None, "before": current,
            "after": target, "transitioned": True}


def _write_qa_lifecycle_audit(qa, before: str, after: str, actor_id, db=None) -> None:
    """写 QA 阶段流转审计（失败静默，不阻断业务）"""
    try:
        from app.models.analytics import AuditLog
        log = AuditLog(
            user_id=_to_uuid(actor_id),
            tenant_id=None,
            action="lifecycle_transition",
            resource_type="qa_pair",
            resource_id=_to_uuid(getattr(qa, "id", None)),
            detail={"lifecycle_stage": after, "from": before, "to": after},
            before_value={"lifecycle_stage": before},
            after_value={"lifecycle_stage": after},
        )
        if db is not None:
            db.add(log)
            return
        from app.workers.db import sync_session_scope
        with sync_session_scope() as s:
            s.add(log)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] QA 阶段流转审计写入失败（静默）qa={getattr(qa, 'id', None)}: {e}")


# ==================== 统计 ====================

async def document_lifecycle_stats(db, tenant_id=None) -> dict:
    """文档生命周期统计：阶段分布 + 质量分布（high/medium/low/pending）+ 逾期/过期数"""
    from sqlalchemy import func, select

    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeBase, KnowledgeItem

    tid = _to_uuid(tenant_id)

    def _base(q):
        if tid is not None:
            q = q.join(KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id).where(
                KnowledgeBase.tenant_id == tid
            )
        return q

    # 阶段分布
    stage_q = _base(select(KnowledgeItem.lifecycle_stage, func.count()).select_from(KnowledgeItem))
    stage_q = stage_q.group_by(KnowledgeItem.lifecycle_stage)
    stage_rows = (await db.execute(stage_q)).all()
    stage_distribution = {normalize_stage(s): int(c) for s, c in stage_rows}
    for s in LIFECYCLE_STAGES:
        stage_distribution.setdefault(s, 0)

    # 复核状态分布：先按 normalize_review_status 归一（none/pending 等历史值并入 ok）再计数，
    # 保证 ok/due/overdue 三分桶之和等于总数，不因历史值独立成桶而漏计。
    review_q = _base(select(KnowledgeItem.review_status, func.count()).select_from(KnowledgeItem))
    review_q = review_q.group_by(KnowledgeItem.review_status)
    review_rows = (await db.execute(review_q)).all()
    review_distribution = {REVIEW_OK: 0, REVIEW_DUE: 0, REVIEW_OVERDUE: 0}
    for s, c in review_rows:
        key = normalize_review_status(s)
        review_distribution[key] = review_distribution.get(key, 0) + int(c)

    # 质量分布（join DocumentQuality）
    quality_distribution = {"high": 0, "medium": 0, "low": 0, "pending": 0}
    dq_q = select(DocumentQuality.grade, func.count())
    if tid is not None:
        dq_q = dq_q.join(KnowledgeItem, DocumentQuality.knowledge_id == KnowledgeItem.id).join(
            KnowledgeBase, KnowledgeItem.kb_id == KnowledgeBase.id
        ).where(KnowledgeBase.tenant_id == tid)
    dq_q = dq_q.group_by(DocumentQuality.grade)
    for grade, cnt in (await db.execute(dq_q)).all():
        quality_distribution[str(grade or "pending")] = int(cnt)

    total = sum(stage_distribution.values())
    expired = stage_distribution.get(STAGE_EXPIRED, 0)
    archived = stage_distribution.get(STAGE_ARCHIVED, 0)
    return {
        "total": total,
        "stage_distribution": stage_distribution,
        "review_distribution": review_distribution,
        "quality_distribution": quality_distribution,
        "review_due": review_distribution.get(REVIEW_DUE, 0),
        "review_overdue": review_distribution.get(REVIEW_OVERDUE, 0),
        "expired": expired,
        "archived": archived,
    }


# ==================== 规则加载（沿用 governance 模式） ====================

def load_doc_lifecycle_rules(db=None, tenant_id=None) -> list[dict]:
    """从 governance_rules 加载启用的 doc_lifecycle 规则（DB 不可用静默降级空列表）"""
    from app.models.governance import GovernanceRule

    def _run(session):
        q = session.query(GovernanceRule).filter(
            GovernanceRule.enabled.is_(True),
            GovernanceRule.rule_type == "doc_lifecycle",
        )
        if tenant_id is not None:
            q = q.filter(
                (GovernanceRule.tenant_id.is_(None))
                | (GovernanceRule.tenant_id == _to_uuid(tenant_id))
            )
        return [
            {"name": r.name, "config": r.config_json or {}}
            for r in q.order_by(GovernanceRule.version.desc()).all()
        ]

    try:
        if db is not None:
            return _run(db)
        from app.workers.db import sync_session_scope
        with sync_session_scope() as s:
            return _run(s)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[lifecycle] 加载 doc_lifecycle 规则失败，降级空列表: {e}")
        return []
