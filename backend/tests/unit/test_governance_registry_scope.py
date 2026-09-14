"""统一能力视图（registry）租户过滤回归测试

背景
----
`Integration` 模型没有 `tenant_id` 列（系统级全局配置，type 全局唯一）。
`query_registry` / `query_registry_sync_in` 的租户过滤原先对模型类做
`getattr(col, "tenant_id")`（无默认值）→ 非 super_admin 角色（tenant_id 非空）
访问必然抛 `AttributeError` → HTTP 500，前端表现为「统一能力视图不可用」。

本测试锁定：
1. tenant_id=None（超管）→ 返回全部，不抛异常；
2. tenant_id=<uuid>（租户角色）→ 不再抛 AttributeError，Integration 类载体全局可见；
3. 租户隔离仍生效：他租户连接器/数据源不可见，tenant_id IS NULL 的全局行对本租户可见；
4. 同步版 `query_registry_sync_in` 与异步版行为一致；
5. Integration（无 tenant_id 列）经 `_apply_tenant_scope` 不抛异常。
"""
import uuid

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.governance.registry import (
    _apply_tenant_scope,
    query_registry,
    query_registry_sync_in,
)
from app.models.agent import AgentDataSource
from app.models.governance import DataSourceConnector
from app.models.integration import Integration

from tests.unit.test_governance_helpers import TENANT_ID

OTHER_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000200")


def _entities() -> list:
    """构造跨三套载体、覆盖 全局/本租户/他租户 的测试实体。"""
    return [
        # Integration：无 tenant_id 列，系统级全局配置（type 唯一）
        Integration(type="sso", name="SSO", status="connected"),
        Integration(type="wecom", name="企业微信", status="disconnected"),
        # 连接器：全局(tenant_id IS NULL) / 本租户 / 他租户
        DataSourceConnector(
            name="全局连接器", connector_type="http_api", tenant_id=None),
        DataSourceConnector(
            name="本租户连接器", connector_type="postgres", tenant_id=TENANT_ID),
        DataSourceConnector(
            name="他租户连接器", connector_type="mysql", tenant_id=OTHER_TENANT_ID),
        # Agent 数据源：本租户 / 他租户
        AgentDataSource(
            name="本租户数据源", display_name="本租户数据源",
            source_type="postgres", config={}, tenant_id=TENANT_ID),
        AgentDataSource(
            name="他租户数据源", display_name="他租户数据源",
            source_type="postgres", config={}, tenant_id=OTHER_TENANT_ID),
    ]


# ==================== 5. _apply_tenant_scope 模型级单元断言 ====================

def test_apply_tenant_scope_integration_without_tenant_column():
    """Integration 无 tenant_id 列 → 安全跳过过滤，不抛 AttributeError（修复前必抛）"""
    q = select(Integration)
    out = _apply_tenant_scope(q, Integration, uuid.uuid4())
    assert out is q  # 未加过滤条件，视为全局可见


def test_apply_tenant_scope_with_tenant_column_adds_filter():
    """有 tenant_id 列的载体 → 正常追加「全局 + 本租户」过滤"""
    q = select(DataSourceConnector)
    out = _apply_tenant_scope(q, DataSourceConnector, TENANT_ID)
    assert out is not q


def test_apply_tenant_scope_super_admin_noop():
    """tenant_id=None（超管）→ 原样返回，不加过滤"""
    q = select(DataSourceConnector)
    assert _apply_tenant_scope(q, DataSourceConnector, None) is q


# ==================== 1/2/3. 异步 query_registry ====================

async def test_registry_super_admin_returns_all(test_db):
    """tenant_id=None（超管）→ 返回全部，不抛异常"""
    test_db.add_all(_entities())
    await test_db.flush()

    items = await query_registry(test_db, tenant_id=None)
    names = {i["name"] for i in items}
    assert {
        "SSO", "企业微信",
        "全局连接器", "本租户连接器", "他租户连接器",
        "本租户数据源", "他租户数据源",
    } <= names


async def test_registry_tenant_role_no_attribute_error(test_db):
    """tenant_id=<uuid>（租户角色）→ 不再抛 AttributeError，Integration 全局可见"""
    test_db.add_all(_entities())
    await test_db.flush()

    items = await query_registry(test_db, tenant_id=TENANT_ID)  # 修复前此处抛 AttributeError
    names = {i["name"] for i in items}
    kinds = {i["kind"] for i in items}
    assert "integration" in kinds
    assert {"SSO", "企业微信"} <= names


async def test_registry_tenant_isolation_still_enforced(test_db):
    """隔离仍生效：他租户不可见；全局行(tenant_id IS NULL) + 本租户行可见"""
    test_db.add_all(_entities())
    await test_db.flush()

    items = await query_registry(test_db, tenant_id=TENANT_ID)
    names = {i["name"] for i in items}
    # 他租户 → 不可见
    assert "他租户连接器" not in names
    assert "他租户数据源" not in names
    # 全局行 + 本租户行 → 可见
    assert "全局连接器" in names
    assert "本租户连接器" in names
    assert "本租户数据源" in names


# ==================== 4. 同步版 query_registry_sync_in 行为一致 ====================

def test_registry_sync_in_scope_consistent():
    """同步版：超管全量；租户角色不抛异常、Integration 全局可见、隔离仍生效"""
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        db = sessionmaker(bind=engine)()
        try:
            db.add_all(_entities())
            db.commit()

            # 超管：全量，不抛异常
            all_names = {i["name"] for i in query_registry_sync_in(db, tenant_id=None)}
            assert {
                "SSO", "企业微信",
                "全局连接器", "本租户连接器", "他租户连接器",
                "本租户数据源", "他租户数据源",
            } <= all_names

            # 租户角色：不抛 AttributeError
            items = query_registry_sync_in(db, tenant_id=TENANT_ID)
            names = {i["name"] for i in items}
            kinds = {i["kind"] for i in items}

            assert "integration" in kinds          # Integration 全局可见
            assert {"SSO", "企业微信"} <= names
            assert "他租户连接器" not in names       # 他租户隔离
            assert "他租户数据源" not in names
            assert "全局连接器" in names             # 全局行可见
            assert "本租户连接器" in names
            assert "本租户数据源" in names
            # 与异步版同语义：租户可见集合 == 全量 - 他租户行
            assert {"SSO", "企业微信", "全局连接器", "本租户连接器", "本租户数据源"} <= names
        finally:
            db.close()
    finally:
        engine.dispose()
