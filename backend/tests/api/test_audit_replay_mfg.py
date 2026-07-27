"""操作回放 diff 测试（Task 9）

覆盖制造业合规增强场景下 AuditMiddleware 的 before/after diff 全链路：
1. test_put_request_records_diff: PUT 修改 title → audit_logs.before_value/after_value 非空
2. test_post_request_no_diff: POST 创建资源 → before_value/after_value 为 null
3. test_get_request_not_audited: GET 请求不写入 audit_logs
4. test_replay_api_returns_diff: 回放 API 返回 before_value/after_value 字段
5. test_diff_failure_no_block: 路径无 UUID 时 diff 为 null 但响应正常

中间件默认使用 app.core.database.async_session_factory（绑定生产 engine），
测试中通过 patch_audit_session fixture 替换为 test_db session 才能断言审计日志。
"""
import uuid
from contextlib import asynccontextmanager

import pytest
from sqlalchemy import select, func

from app.core.config import settings
from app.core.security import get_current_user
from app.main import app
from app.models.analytics import AuditLog
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User


SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000400")
USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000401")


# ============================================================
# Fixtures (SubTask 9.2)
# ============================================================

@pytest.fixture
def admin_client(client):
    """注入 super_admin 上下文的 client（绕过 audit:view 权限校验）"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


@pytest.fixture
def patch_audit_session(monkeypatch, test_db):
    """让 AuditMiddleware 的 async_session_factory 使用 test_db，使审计写入对测试可见

    中间件 _read_before_snapshot 与 _write_audit_log 均通过 async_session_factory()
    开 session；测试中替换为 test_db（与 endpoint 共享同一 session），使：
    - before_snapshot 能读到测试种子数据
    - AuditLog 写入对测试断言可见
    """
    @asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr(
        "app.middleware.audit_middleware.async_session_factory", _fake_factory
    )
    # 关闭 Redis pubsub 推送，避免测试中连接 fake redis
    monkeypatch.setattr(settings, "AUDIT_REALTIME_PUSH_ENABLED", False)
    yield


async def _seed_tenant_user_kb(test_db) -> uuid.UUID:
    """种子 Tenant + User + KnowledgeBase，返回 kb_id"""
    test_db.add(Tenant(id=TENANT_ID, name="审计diff测试租户", code="audit_diff"))
    test_db.add(User(
        id=USER_ID,
        tenant_id=TENANT_ID,
        username="audit_diff_user",
        display_name="审计diff用户",
        role="user",
        status="active",
        hashed_password="x",
    ))
    kb = KnowledgeBase(tenant_id=TENANT_ID, name="审计diff知识库", created_by=USER_ID)
    test_db.add(kb)
    await test_db.commit()
    return kb.id


async def _seed_kb_with_item(test_db) -> uuid.UUID:
    """种子 Tenant + User + KnowledgeBase + KnowledgeItem，返回 item_id"""
    kb_id = await _seed_tenant_user_kb(test_db)
    item = KnowledgeItem(
        kb_id=kb_id,
        title="原始标题",
        content="原始内容",
        content_type="manual",
        tags=["test"],
        classification="internal",
        status="draft",
        version=1,
        created_by=USER_ID,
    )
    test_db.add(item)
    await test_db.commit()
    return item.id


# ============================================================
# 1. PUT 请求记录 before_value/after_value
# ============================================================

async def test_put_request_records_diff(admin_client, test_db, patch_audit_session):
    """PUT /api/v1/knowledge/items/{id} 修改 title → audit_logs.before_value/after_value 非空

    验证：
    - before_value 记录修改前快照（含原始 title）
    - after_value 从响应 body 解析（非空）
    """
    item_id = await _seed_kb_with_item(test_db)

    resp = await admin_client.put(f"/api/v1/knowledge/items/{item_id}", json={
        "title": "修改后标题",
        "content": "修改后内容",
    })
    assert resp.status_code == 200, resp.text

    # 查询审计日志（middleware 已通过 patch_audit_session 写入 test_db）
    logs = (await test_db.execute(
        select(AuditLog).where(
            AuditLog.resource_id == item_id,
            AuditLog.action == "update",
        ).order_by(AuditLog.created_at.desc())
    )).scalars().all()
    assert len(logs) >= 1, "应写入 update 审计日志"
    log = logs[0]
    # before_value 记录修改前快照
    assert log.before_value is not None, "PUT 请求 before_value 不应为 null"
    assert log.before_value.get("title") == "原始标题"
    assert log.before_value.get("version") == 1
    # after_value 从响应 body 解析（PUT 响应 data 含 id + version）
    assert log.after_value is not None, "PUT 请求 after_value 不应为 null"
    assert log.after_value.get("version") == 2


# ============================================================
# 2. POST 创建资源 before_value/after_value 为 null
# ============================================================

async def test_post_request_no_diff(admin_client, test_db, patch_audit_session):
    """POST /api/v1/knowledge/items 创建资源 → before_value/after_value 为 null

    创建无前值，POST 不在 PUT/PATCH diff 范围内。
    """
    kb_id = await _seed_tenant_user_kb(test_db)

    resp = await admin_client.post("/api/v1/knowledge/items", json={
        "kb_id": str(kb_id),
        "title": "新建条目",
        "content": "新建内容",
        "content_type": "manual",
    })
    assert resp.status_code == 200, resp.text

    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "create").order_by(AuditLog.created_at.desc())
    )).scalars().all()
    assert len(logs) >= 1, "应写入 create 审计日志"
    log = logs[0]
    assert log.before_value is None, "POST 创建资源 before_value 应为 null"
    assert log.after_value is None, "POST 创建资源 after_value 应为 null"


# ============================================================
# 3. GET 请求不写入 audit_logs
# ============================================================

async def test_get_request_not_audited(admin_client, test_db, patch_audit_session):
    """GET /api/v1/knowledge/items/{id} → 不写入 audit_logs（GET 不审计）"""
    item_id = await _seed_kb_with_item(test_db)

    before_count = (await test_db.execute(
        select(func.count()).select_from(AuditLog)
    )).scalar()

    resp = await admin_client.get(f"/api/v1/knowledge/items/{item_id}")
    assert resp.status_code == 200, resp.text

    after_count = (await test_db.execute(
        select(func.count()).select_from(AuditLog)
    )).scalar()
    assert after_count == before_count, "GET 请求不应写入 audit_logs"


# ============================================================
# 4. 回放 API 返回 before_value/after_value 字段
# ============================================================

async def test_replay_api_returns_diff(admin_client, test_db):
    """GET /api/v1/ops/audit/replay/user/{user_id} → 响应含 before_value/after_value 字段

    直接插入带 diff 的 AuditLog，验证回放 API 返回该字段。
    """
    user_id = uuid.uuid4()
    log = AuditLog(
        user_id=user_id,
        tenant_id=None,
        action="update",
        resource_type="knowledge",
        resource_id=uuid.uuid4(),
        before_value={"title": "旧标题", "version": 1},
        after_value={"title": "新标题", "version": 2},
        detail={
            "method": "PUT",
            "path": "/api/v1/knowledge/items/xxx",
            "status": 200,
            "duration_ms": 50,
        },
        ip_address="127.0.0.1",
        user_agent="test-agent",
    )
    test_db.add(log)
    await test_db.commit()

    resp = await admin_client.get(f"/api/v1/ops/audit/replay/user/{user_id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["data"]["total"] >= 1
    items = body["data"]["items"]
    # 找到带 diff 的记录
    target = next((i for i in items if i.get("before_value") is not None), None)
    assert target is not None, "回放响应应包含 before_value 字段"
    assert target["before_value"]["title"] == "旧标题"
    assert target["before_value"]["version"] == 1
    assert target["after_value"]["title"] == "新标题"
    assert target["after_value"]["version"] == 2


# ============================================================
# 5. 中间件读取失败时 diff 为 null 但响应正常
# ============================================================

async def test_diff_failure_no_block(admin_client, test_db, patch_audit_session):
    """PUT 路径无 UUID（不匹配 diff 资源）→ diff 为 null 但响应正常

    PUT /api/v1/ops/audit/retention 路径不匹配 knowledge/items/{uuid}，
    before_snapshot 为 None，after_value 也为 None，但响应正常返回 200。
    """
    # 先 GET 初始化 OpsConfig（GET 不审计，不影响计数）
    resp_get = await admin_client.get("/api/v1/ops/audit/retention")
    assert resp_get.status_code == 200

    # PUT 路径无 UUID，不匹配 diff 资源模式
    resp = await admin_client.put("/api/v1/ops/audit/retention", json={
        "retention_days": 180,
        "realtime_push_enabled": False,
        "off_hours_start": "23:00",
        "off_hours_end": "05:00",
    })
    assert resp.status_code == 200, resp.text

    # 查询审计日志（PUT 应被审计，但 diff 为 null）
    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "update").order_by(AuditLog.created_at.desc())
    )).scalars().all()
    assert len(logs) >= 1, "PUT 应写入审计日志"
    log = logs[0]
    assert log.before_value is None, "路径无 UUID 时 before_value 应为 null"
    assert log.after_value is None, "路径无 UUID 时 after_value 应为 null"
