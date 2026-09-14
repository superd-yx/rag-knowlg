"""统一连接器注册表（P1 / P3）

跨三套连接载体（agent_data_sources / governance_connectors / integrations）
按 能力(capability) 归并同一连接物，标注 kind/capabilities/status，
供"数据源管理(query) / 数据接入(ingest) / 第三方集成(event|auth)"三入口按能力过滤。

设计要点：
- 不物理合并表：仅做逻辑统一抽象层。
- 一个连接物可声明多种 capabilities，按能力过滤时在同一/多个视图出现（不重复配置）。
- 同一凭证（credential_ref）只注册一次（跨载体去重，避免二套凭证）。
"""
import uuid
from typing import Iterable

from app.core.logging import logger

# 能力全集
CAPABILITIES = ("query", "ingest", "event", "auth")

# Integration.type → capabilities 映射（auth/event 类）
_INTEGRATION_CAP = {
    "wecom": ["event"],
    "dingtalk": ["event"],
    "sso": ["auth"],
    "mail": ["event", "auth"],
    "object_storage": ["event"],
    "vector_db": ["event"],
}

# 治理连接器中，具备查询能力的类型（自动并入 query 能力）
_QUERY_CAPABLE_CONNECTOR_TYPES = {
    "postgres", "mysql", "http_api", "object_storage", "vector_db", "dw_http",
}


def capabilities_of(kind: str, entity) -> list[str]:
    """按载体 kind 与实体推导能力标签。"""
    if kind == "data_source":
        return ["query"]
    if kind == "connector":
        stored = getattr(entity, "capabilities", None) or []
        if stored:
            caps = list(stored)
        else:
            caps = ["ingest"]
            if getattr(entity, "connector_type", None) in _QUERY_CAPABLE_CONNECTOR_TYPES:
                caps = ["ingest", "query"]
        return caps
    if kind == "integration":
        return list(_INTEGRATION_CAP.get(getattr(entity, "type", ""), ["event"]))
    return []


def status_of(kind: str, entity) -> str:
    """归一化连接状态：connected | disconnected | error | disabled。"""
    if kind == "connector":
        if getattr(entity, "enabled", True) is False:
            return "disabled"
        return getattr(entity, "last_test_status", None) or ("connected" if getattr(entity, "last_test_at", None) else "disconnected")
    raw = getattr(entity, "status", "") or ""
    if raw == "disabled":
        return "disabled"
    if raw in ("active", "connected"):
        return "connected"
    if raw in ("failed", "error"):
        return "error"
    return "disconnected"


def _cred_key(entity) -> str | None:
    """原始凭证引用（**内部归并用**，不对外暴露完整值）。"""
    ref = getattr(entity, "credential_ref", None)
    if ref:
        return str(ref)
    return None


def _mask_cred_ref(ref: str | None) -> str | None:
    """credential_ref 掩码（M3）：复用 vault.mask_value 展示口径，不暴露完整 UUID。"""
    if not ref:
        return None
    from app.services.vault import mask_value
    return str(mask_value(ref))


def normalize_item(kind: str, entity) -> dict:
    """实体 → 统一连接元信息 dict（credential_ref 已掩码，M3）。"""
    eid = getattr(entity, "id", None)
    name = getattr(entity, "name", "") or getattr(entity, "type", "") or ""
    return {
        "connector_id": str(eid) if eid else "",
        "name": name,
        "kind": kind,
        "capabilities": capabilities_of(kind, entity),
        "connector_type": getattr(entity, "connector_type", None) or getattr(entity, "source_type", None) or getattr(entity, "type", None),
        "status": status_of(kind, entity),
        "credential_ref": _mask_cred_ref(_cred_key(entity)),
        "owner_id": str(getattr(entity, "owner_id", "") or "") or None,
        "tenant_id": str(getattr(entity, "tenant_id", "") or "") or None,
        "last_test_at": getattr(entity, "last_test_at", None),
        "last_sync_at": getattr(entity, "last_sync_at", None),
    }


def registry_items(items: Iterable[tuple[str, object]]) -> list[dict]:
    """跨载体归并：同一凭证只保留一条（后到者合并能力，标记出现在哪些视图）。

    注意（M3）：归并 key 使用**未掩码**的原始 credential_ref（_cred_key）而非 normalize_item
    返回的掩码值——否则不同凭证掩码后可能碰撞，导致不同凭证被误合并。
    返回统一连接元信息列表（其中 credential_ref 为掩码形态）。
    """
    merged: dict[str, dict] = {}
    order: list[dict] = []
    for kind, entity in items:
        item = normalize_item(kind, entity)
        key = _cred_key(entity) or item["connector_id"]
        if key in merged:
            prev = merged[key]
            prev["capabilities"] = list(dict.fromkeys(prev["capabilities"] + item["capabilities"]))
            continue
        item["kind"] = kind
        merged[key] = item
        order.append(item)
    return order


def _apply_tenant_scope(q, col, tenant_id):
    """租户隔离过滤：全局行(tenant_id IS NULL) + 本租户行；super_admin(tenant_id=None) 全量。

    `col` 传入的是 SQLAlchemy 模型类，`getattr(col, "tenant_id", None)` 取到的是
    InstrumentedAttribute（列对象）。当载体没有 tenant_id 列时安全跳过过滤：
    Integration 为系统级全局配置（type 全局唯一），无租户归属，因此对所有租户可见；
    未来若该表引入 tenant_id 列，此处会自动开始按租户过滤。
    """
    if tenant_id is None:
        return q
    col_id = getattr(col, "tenant_id", None)
    if col_id is None:
        # 该载体无租户归属（如 Integration = 系统级全局配置），视为全局可见
        return q
    from sqlalchemy import or_
    return q.filter(or_(col_id.is_(None), col_id == tenant_id))


async def query_registry(db, capabilities: Iterable[str] | None = None, tenant_id=None) -> list[dict]:
    """异步统一视图查询（API 用）。capabilities 为空则返回全部，且按能力去重归并。"""
    from app.models.agent import AgentDataSource
    from app.models.governance import DataSourceConnector
    from sqlalchemy import select

    def _apply_scope(q, col):
        return _apply_tenant_scope(q, col, tenant_id)

    items: list[tuple[str, object]] = []
    items.extend(("data_source", e) for e in (await db.execute(_apply_scope(select(AgentDataSource), AgentDataSource))).scalars().all())
    items.extend(("connector", e) for e in (await db.execute(_apply_scope(select(DataSourceConnector), DataSourceConnector))).scalars().all())

    from app.models.integration import Integration
    items.extend(("integration", e) for e in (await db.execute(_apply_scope(select(Integration), Integration))).scalars().all())

    result = registry_items(items)
    if capabilities:
        caps = set(capabilities)
        result = [r for r in result if caps & set(r["capabilities"])]
    return result


def query_registry_sync(capabilities: Iterable[str] | None = None, tenant_id=None) -> list[dict]:
    """同步统一视图查询（worker/调度用）。失败返回空列表，不抛异常。"""
    try:
        from app.workers.db import sync_session_scope
        with sync_session_scope() as db:
            return query_registry_sync_in(db, capabilities, tenant_id)
    except Exception as e:  # noqa: BLE001
        logger.warning(f"[registry] 同步统一视图查询失败: {e}")
        return []


def query_registry_sync_in(db, capabilities=None, tenant_id=None) -> list[dict]:
    """同步统一视图查询（传入已开启的同步 session）。"""
    from app.models.agent import AgentDataSource
    from app.models.governance import DataSourceConnector

    def _apply(q, col):
        return _apply_tenant_scope(q, col, tenant_id)

    items: list[tuple[str, object]] = []
    items.extend(("data_source", e) for e in _apply(db.query(AgentDataSource), AgentDataSource).all())
    items.extend(("connector", e) for e in _apply(db.query(DataSourceConnector), DataSourceConnector).all())
    from app.models.integration import Integration
    items.extend(("integration", e) for e in _apply(db.query(Integration), Integration).all())

    result = registry_items(items)
    if capabilities:
        caps = set(capabilities)
        result = [r for r in result if caps & set(r["capabilities"])]
    return result