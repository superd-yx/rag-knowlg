"""M8 权限申请扩展 + 维护责任人 单元测试

覆盖：
- edit 授权闭环：审批通过 → knowledge_base_members 写 kb_editor + expires_at（非令牌）
- 编辑四道约束：非编辑者 403；owner 组成员默认编辑权（OWNER_EDIT_BY_DEFAULT）
- 密级条目无责任岗拒绝入库（POST /items / 责任岗必填校验）
- 复核端点三动作（valid / needs_update / classification_change）+ 超期 warn/freeze 策略
- 到期回收：expires_at 过期 → 删除成员 + 失效缓存 + 审计
- 责任岗 API CRUD（knowledge_groups）
"""
import contextlib
import uuid
from datetime import datetime, timedelta

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.knowledge import (
    _assert_owner_group_required,
    _is_owner_group_member,
)
from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.knowledge import (
    DocumentAccessToken,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroup,
    KnowledgeGroupMember,
    KnowledgeItem,
)
from app.models.user import User
from app.workers.expiry_task import mark_overdue_item_reviews, reap_expired_kb_members

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
OWNER = uuid.UUID("10000000-0000-0000-0000-000000000001")     # 责任岗成员
SUBMITTER = uuid.UUID("20000000-0000-0000-0000-000000000002")  # 申请人（申请 edit）
APPROVER = uuid.UUID("30000000-0000-0000-0000-000000000003")   # kb_admin 审批人（非责任岗成员）
OTHER = uuid.UUID("40000000-0000-0000-0000-000000000004")      # 无任何权限


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


def _ctx(user_id: uuid.UUID, role: str = "user") -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(TENANT_ID),
        "username": f"u{user_id.hex[:8]}",
    }


async def _seed(
    test_db,
    *,
    classification: str = "confidential",
    allow_confidential_preview: bool = False,
    group_member_ids: list[uuid.UUID] | None = None,
    with_next_review: bool = True,
):
    """建库 + 责任岗 + 条目 + 单步审批流 + 审批人；返回 (kb, item, group, users)"""
    users = {
        "owner": User(id=OWNER, tenant_id=TENANT_ID, username=f"owner-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        "submitter": User(id=SUBMITTER, tenant_id=TENANT_ID, username=f"submitter-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        "approver": User(id=APPROVER, tenant_id=TENANT_ID, username=f"approver-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        "other": User(id=OTHER, tenant_id=TENANT_ID, username=f"other-{uuid.uuid4().hex[:8]}", role="user", status="active"),
    }
    test_db.add_all(users.values())
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal",
        max_classification="secret",
        approver_source="kb_admins",
        secret_required_approvals=1,
        allow_confidential_preview=allow_confidential_preview,
    )
    test_db.add(kb)
    await test_db.flush()
    group = KnowledgeGroup(name=f"责任人组-{uuid.uuid4().hex[:8]}", description="密级条目维护责任人")
    test_db.add(group)
    await test_db.flush()
    test_db.add(KnowledgeGroupMember(group_id=group.id, user_id=OWNER))
    for uid in (group_member_ids or []):
        if uid != OWNER:
            test_db.add(KnowledgeGroupMember(group_id=group.id, user_id=uid))
    wf = ApprovalWorkflow(tenant_id=TENANT_ID, name="wf", steps=[], auto_rules={}, status="active")
    test_db.add(wf)
    # APPROVER 为 kb_admin（审批人，非责任岗成员，满足 Owner≠审批人）
    test_db.add(KnowledgeBaseMember(
        kb_id=kb.id, user_id=APPROVER, role="kb_admin",
        granted_by=OWNER, granted_at=datetime(2026, 1, 1),
    ))
    item = KnowledgeItem(
        kb_id=kb.id,
        title=f"doc-{uuid.uuid4().hex[:8]}",
        classification=classification,
        content="content",
        status="approved",
        owner_group_id=group.id,
        review_interval_days=90,
        next_review_at=(datetime.utcnow() + timedelta(days=90)) if with_next_review else None,
    )
    test_db.add(item)
    await test_db.flush()
    return kb, item, group, users


async def _request_access(client, item_id, user_id, body: dict):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(
            f"/api/v1/knowledge/items/{item_id}/request-access", json=body
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _approve(client, request_id, user_id, comment="ok"):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(f"/api/v1/approval/{request_id}/approve", json={"comment": comment})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _get_member(test_db, kb_id, user_id) -> KnowledgeBaseMember | None:
    return (await test_db.execute(
        select(KnowledgeBaseMember).where(
            KnowledgeBaseMember.kb_id == kb_id,
            KnowledgeBaseMember.user_id == user_id,
        )
    )).scalar_one_or_none()


# ==================== 1. edit 授权闭环 ====================

async def test_edit_approval_writes_member_grant(client, test_db, fake_session_factory):
    """edit 审批通过 → 成员表写 kb_editor + expires_at=now+授权天数（非令牌）"""
    kb, item, _, _ = await _seed(test_db)
    resp = await _request_access(client, item.id, SUBMITTER, {
        "access_type": "edit",
        "reason": "需要维护该文档",
        "duration_days": 15,
    })
    assert resp.status_code == 200, resp.text
    rid = resp.json()["data"]["request_id"]

    resp = await _approve(client, rid, APPROVER)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "approved"

    # 成员授权写入（非令牌）
    member = await _get_member(test_db, kb.id, SUBMITTER)
    assert member is not None
    assert member.role == "kb_editor"
    assert member.granted_by == APPROVER
    days_left = (member.expires_at - datetime.utcnow()).total_seconds() / 86400
    assert 14 <= days_left <= 15  # 15 天授权
    # 未生成 DocumentAccessToken
    tokens = (await test_db.execute(
        select(DocumentAccessToken).where(DocumentAccessToken.request_id == uuid.UUID(rid))
    )).scalars().all()
    assert len(tokens) == 0


async def test_edit_approval_default_duration(client, test_db, fake_session_factory):
    """edit 未传 duration_days → 默认全局 EDIT_GRANT_DAYS=30"""
    kb, item, _, _ = await _seed(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER, {
        "access_type": "edit", "reason": "需要维护",
    })).json()["data"]["request_id"]
    assert (await _approve(client, rid, APPROVER)).status_code == 200
    member = await _get_member(test_db, kb.id, SUBMITTER)
    days_left = (member.expires_at - datetime.utcnow()).total_seconds() / 86400
    assert 29 <= days_left <= 30


async def test_edit_request_requires_reason(client, test_db, fake_session_factory):
    """edit 申请缺少 reason → 400"""
    kb, item, _, _ = await _seed(test_db)
    resp = await _request_access(client, item.id, SUBMITTER, {"access_type": "edit"})
    assert resp.status_code == 400
    assert "申请原因" in resp.json()["detail"]


async def test_edit_request_excludes_owner_from_approvers(client, test_db, fake_session_factory):
    """Owner ≠ 审批人：edit 申请审批人解析排除责任岗成员"""
    kb, item, _, _ = await _seed(test_db)
    # OWNER 同时是 kb_admin（加入 KB 成员）——但仍应被排除
    test_db.add(KnowledgeBaseMember(kb_id=kb.id, user_id=OWNER, role="kb_admin"))
    await test_db.flush()
    resp = await _request_access(client, item.id, SUBMITTER, {
        "access_type": "edit", "reason": "需要维护",
    })
    assert resp.status_code == 200, resp.text
    approvers = resp.json()["data"]["approvers"]
    assert str(OWNER) not in approvers
    assert str(APPROVER) in approvers


# ==================== 2. 编辑权限校验 ====================

async def test_edit_permission_denied_for_non_editor(client, test_db, fake_session_factory):
    """非编辑者（非成员非责任岗）PUT /items → 403"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OTHER)
    try:
        resp = await client.put(f"/api/v1/knowledge/items/{item.id}", json={
            "content": "篡改内容", "change_reason": "test",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


async def test_edit_permission_owner_group_member(client, test_db, fake_session_factory):
    """责任岗成员默认具备编辑权（OWNER_EDIT_BY_DEFAULT=True）——无需 KB 成员资格"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER)
    try:
        resp = await client.put(f"/api/v1/knowledge/items/{item.id}", json={
            "content": "责任岗成员更新内容", "change_reason": "M8 测试",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    # 版本强制留痕
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    assert item2.version == 2
    assert item2.content == "责任岗成员更新内容"


async def test_edit_permission_disabled_owner_edit(client, test_db, fake_session_factory, monkeypatch):
    """OWNER_EDIT_BY_DEFAULT=False 时，责任岗成员无编辑权 → 403"""
    from app.core.config import settings
    monkeypatch.setattr(settings, "OWNER_EDIT_BY_DEFAULT", False)
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER)
    try:
        resp = await client.put(f"/api/v1/knowledge/items/{item.id}", json={
            "content": "x", "change_reason": "test",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


async def test_edit_content_change_triggers_vectorize_and_audit(client, test_db, fake_session_factory, monkeypatch):
    """内容变更 → 触发重向量化 + 缓存失效 + item_edit 审计（失败不阻塞）"""
    from app.models.analytics import AuditLog
    kb, item, _, _ = await _seed(test_db)
    monkeypatch.setattr("app.workers.embedding_task.embed_chunks_task", None)  # 模拟不可用

    app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER)
    try:
        resp = await client.put(f"/api/v1/knowledge/items/{item.id}", json={
            "content": "更新后的内容正文", "change_reason": "M8 内容变更",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["version"] == 2
    # item_edit 审计已写入（session 提交路径）
    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "item_edit")
    )).scalars().all()
    assert any(str(l.resource_id) == str(item.id) for l in logs)


# ==================== 3. 密级条目无责任岗拒绝入库 ====================

async def test_confidential_item_without_owner_group_rejected(client, test_db, fake_session_factory):
    """POST /items：confidential 无 owner_group_id → 400"""
    kb, item, group, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER)
    try:
        resp = await client.post("/api/v1/knowledge/items", json={
            "kb_id": str(kb.id), "title": "机密条目", "content": "x",
            "classification": "confidential",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 400
    assert "维护责任人组" in resp.json()["detail"]


async def test_confidential_item_with_owner_group_ok(client, test_db, fake_session_factory):
    """POST /items：confidential 带 owner_group_id → 200，且写入首次复核时间"""
    kb, item, group, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER)
    try:
        resp = await client.post("/api/v1/knowledge/items", json={
            "kb_id": str(kb.id), "title": "机密条目", "content": "",
            "classification": "confidential",
            "owner_group_id": str(group.id),
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    created = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.title == "机密条目")
    )).scalar_one()
    assert created.owner_group_id == group.id
    assert created.next_review_at is not None


def test_assert_owner_group_required_unit():
    """责任岗必填校验纯函数：密级无组抛 400；public/internal 不强制"""
    with pytest.raises(HTTPException) as exc:
        _assert_owner_group_required("secret", None)
    assert exc.value.status_code == 400
    _assert_owner_group_required("internal", None)  # 不抛
    _assert_owner_group_required("confidential", uuid.uuid4())  # 不抛


# ==================== 4. 复核端点三动作 + 超期策略 ====================

async def test_review_valid_refreshes_next_review_at(client, test_db, fake_session_factory):
    """复核 valid → next_review_at 刷新为 now + review_interval_days（90）"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER)  # 责任岗成员复核
    try:
        resp = await client.post(f"/api/v1/knowledge/items/{item.id}/review", json={"action": "valid"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    days_left = (item2.next_review_at - datetime.utcnow()).total_seconds() / 86400
    assert 89 <= days_left <= 90


async def test_review_needs_update_marks_meta(client, test_db, fake_session_factory):
    """复核 needs_update → extra_meta.needs_update=True"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER)
    try:
        resp = await client.post(f"/api/v1/knowledge/items/{item.id}/review", json={"action": "needs_update"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    assert (item2.extra_meta or {}).get("needs_update") is True


async def test_review_classification_change_creates_approval(client, test_db, fake_session_factory):
    """复核 classification_change → 走 M1 密级变更审批（降级）"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER)
    try:
        resp = await client.post(f"/api/v1/knowledge/items/{item.id}/review", json={
            "action": "classification_change",
            "target_classification": "internal",
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["classification_change"] is True
    req = (await test_db.execute(
        select(ApprovalRequest).where(ApprovalRequest.knowledge_id == item.id)
    )).scalar_one()
    assert req.auto_check_result.get("classification_downgrade") is True


async def test_review_permission_denied(client, test_db, fake_session_factory):
    """非责任岗成员 / 非 kb_admin 复核 → 403"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OTHER)
    try:
        resp = await client.post(f"/api/v1/knowledge/items/{item.id}/review", json={"action": "valid"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


async def test_overdue_marking_and_warn_strategy(test_db, fake_session_factory):
    """复核到期标记：next_review_at 已过 → needs_review 标记（warn 策略不冻结访问）"""
    from app.api.v1.knowledge import _check_document_access_permission
    kb, item, _, users = await _seed(test_db, allow_confidential_preview=True)
    item.next_review_at = datetime.utcnow() - timedelta(days=1)
    await test_db.flush()
    # OWNER 加入 KB 成员（warn 模式访问走成员直访路径）
    test_db.add(KnowledgeBaseMember(kb_id=kb.id, user_id=OWNER, role="kb_editor"))
    await test_db.flush()

    marked = await mark_overdue_item_reviews(test_db, now=datetime.utcnow())
    assert marked == 1
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    assert (item2.extra_meta or {}).get("needs_review") is True

    # warn（默认）：策略放行 + 成员 → 访问不被冻结
    await _check_document_access_permission(test_db, item2, kb, _ctx(OWNER), "preview")
    # 幂等：重复执行不再重复标记
    assert await mark_overdue_item_reviews(test_db, now=datetime.utcnow()) == 0


async def test_overdue_freeze_strategy_blocks_access(test_db, fake_session_factory, monkeypatch):
    """freeze 策略：复核超期 → 访问按无权限处理（403）"""
    from app.core.config import settings
    from app.api.v1.knowledge import _check_document_access_permission
    monkeypatch.setattr(settings, "REVIEW_OVERDUE_ACTION", "freeze")
    kb, item, _, _ = await _seed(test_db, allow_confidential_preview=True)
    item.next_review_at = datetime.utcnow() - timedelta(days=1)
    await test_db.flush()
    test_db.add(KnowledgeBaseMember(kb_id=kb.id, user_id=OWNER, role="kb_editor"))
    await test_db.flush()
    await mark_overdue_item_reviews(test_db, now=datetime.utcnow())
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    with pytest.raises(HTTPException) as exc:
        await _check_document_access_permission(test_db, item2, kb, _ctx(OWNER), "preview")
    assert exc.value.status_code == 403
    assert "复核已超期" in exc.value.detail["message"]


# ==================== 4.1 复核到期通知通道（M8） ====================

async def test_overdue_notifies_owner_group_members(test_db, fake_session_factory, monkeypatch):
    """复核到期 → 向 owner_group 全体成员推送提醒 + 审计含 notified_member_count"""
    from app.models.analytics import AuditLog
    kb, item, group, _ = await _seed(test_db, group_member_ids=[APPROVER])
    item.next_review_at = datetime.utcnow() - timedelta(days=1)
    await test_db.flush()

    calls = []

    async def _fake_push(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("app.core.notify.push_audit_alert", _fake_push)
    marked = await mark_overdue_item_reviews(test_db, now=datetime.utcnow())
    assert marked == 1
    # 组内成员：OWNER + APPROVER → 通知 2 次
    assert len(calls) == 2
    for c in calls:
        assert c["rule_name"] == "item_review_overdue"
        assert "复核到期" in c["title"]
        assert c["context"]["classification"] == "confidential"
        assert c["context"]["item_id"] == str(item.id)

    # 审计 detail 含 notified_member_count
    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "item_review_overdue")
    )).scalars().all()
    assert len(logs) == 1
    assert logs[0].detail["notified_member_count"] == 2


async def test_overdue_notify_failure_silent(test_db, fake_session_factory, monkeypatch):
    """通知失败静默：不阻断标记/审计，notified_member_count=0"""
    from app.models.analytics import AuditLog
    kb, item, group, _ = await _seed(test_db)
    item.next_review_at = datetime.utcnow() - timedelta(days=1)
    await test_db.flush()

    async def _boom(**kwargs):
        raise RuntimeError("alertmanager down")

    monkeypatch.setattr("app.core.notify.push_audit_alert", _boom)
    marked = await mark_overdue_item_reviews(test_db, now=datetime.utcnow())
    assert marked == 1  # 通知失败不阻断标记
    item2 = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item.id)
    )).scalar_one()
    assert (item2.extra_meta or {}).get("needs_review") is True
    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "item_review_overdue")
    )).scalars().all()
    assert len(logs) == 1
    assert logs[0].detail["notified_member_count"] == 0


# ==================== 5. 到期回收 ====================

async def test_reap_expired_members(test_db, fake_session_factory):
    """成员授权过期 → 回收（删除成员关系 + 失效缓存）"""
    kb, item, _, _ = await _seed(test_db)
    expired = KnowledgeBaseMember(
        kb_id=kb.id, user_id=SUBMITTER, role="kb_editor",
        granted_by=APPROVER,
        expires_at=datetime.utcnow() - timedelta(days=1),
    )
    kept = KnowledgeBaseMember(
        kb_id=kb.id, user_id=OTHER, role="kb_editor",
        granted_by=APPROVER,
        expires_at=datetime.utcnow() + timedelta(days=10),
    )
    test_db.add_all([expired, kept])
    await test_db.flush()

    reaped = await reap_expired_kb_members(test_db, now=datetime.utcnow())
    assert reaped == 1
    # 过期成员已删除；未过期保留
    assert await _get_member(test_db, kb.id, SUBMITTER) is None
    assert await _get_member(test_db, kb.id, OTHER) is not None


async def test_reap_ignores_no_expiry(test_db, fake_session_factory):
    """expires_at 为 NULL（永久授权）不被回收"""
    kb, item, _, _ = await _seed(test_db)
    test_db.add(KnowledgeBaseMember(
        kb_id=kb.id, user_id=SUBMITTER, role="kb_editor", granted_by=APPROVER, expires_at=None,
    ))
    await test_db.flush()
    assert await reap_expired_kb_members(test_db, now=datetime.utcnow()) == 0
    assert await _get_member(test_db, kb.id, SUBMITTER) is not None


# ==================== 6. 责任岗 API CRUD ====================

async def test_group_crud(client, test_db, fake_session_factory):
    """责任岗 CRUD：创建 → 列表 → 更新成员 → 删除（未被引用）"""
    kb, item, group, _ = await _seed(test_db)
    # 创建
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER, role="super_admin")
    try:
        resp = await client.post("/api/v1/knowledge/groups", json={
            "name": "新责任岗",
            "description": "测试",
            "member_ids": [str(APPROVER)],
            "kb_ids": [str(kb.id)],
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    gid = resp.json()["data"]["id"]

    # 列表
    app.dependency_overrides[get_current_user] = lambda: _ctx(OTHER)
    try:
        resp = await client.get("/api/v1/knowledge/groups")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200
    gids = [g["id"] for g in resp.json()["data"]["items"]]
    assert gid in gids

    # 更新成员（全量重设）
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER, role="super_admin")
    try:
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={
            "name": "更名责任岗",
            "member_ids": [str(SUBMITTER)],
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["name"] == "更名责任岗"
    member_ids = [m["user_id"] for m in resp.json()["data"]["members"]]
    assert str(SUBMITTER) in member_ids
    assert str(APPROVER) not in member_ids

    # 删除（未被条目引用）
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER, role="super_admin")
    try:
        resp = await client.delete(f"/api/v1/knowledge/groups/{gid}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 200, resp.text


async def test_group_delete_rejected_when_referenced(client, test_db, fake_session_factory):
    """被条目引用的责任岗不可删除 → 400"""
    kb, item, group, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OWNER, role="super_admin")
    try:
        resp = await client.delete(f"/api/v1/knowledge/groups/{group.id}")
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 400
    assert "引用" in resp.json()["detail"]


async def test_group_create_requires_admin(client, test_db, fake_session_factory):
    """普通用户不可创建责任岗 → 403"""
    kb, item, _, _ = await _seed(test_db)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OTHER)
    try:
        resp = await client.post("/api/v1/knowledge/groups", json={"name": "越权责任岗"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


# ==================== 7. M2 custom_group 接入 ====================

async def test_approver_source_custom_group_uses_group_members(test_db, fake_session_factory):
    """custom_group：审批人从责任岗成员表解析（M2 接入）"""
    from app.api.v1.knowledge import _resolve_document_approvers
    kb, item, group, users = await _seed(test_db)
    # 建一个审批组：成员 = APPROVER + OWNER
    kb.approver_source = "custom_group"
    kb.approver_group_id = group.id
    test_db.add(KnowledgeGroupMember(group_id=group.id, user_id=APPROVER))
    await test_db.flush()

    approvers = await _resolve_document_approvers(test_db, kb, SUBMITTER)
    ids = {u.id for u in approvers}
    # 组内成员均被解析为审批人（排除申请人 SUBMITTER）
    assert APPROVER in ids
    assert OWNER in ids
    assert SUBMITTER not in ids
    # Owner≠审批人：edit 申请时才通过 exclude_user_ids 排除 owner 组成员
    approvers_edit = await _resolve_document_approvers(
        test_db, kb, SUBMITTER, exclude_user_ids={OWNER}
    )
    edit_ids = {u.id for u in approvers_edit}
    assert OWNER not in edit_ids
    assert APPROVER in edit_ids


async def test_is_owner_group_member(test_db):
    """责任岗成员判断（含父组）"""
    kb, item, group, _ = await _seed(test_db)
    assert await _is_owner_group_member(test_db, group.id, OWNER) is True
    assert await _is_owner_group_member(test_db, group.id, OTHER) is False
    assert await _is_owner_group_member(test_db, None, OWNER) is False
    # 父组继承
    parent = KnowledgeGroup(name="父组")
    test_db.add(parent)
    await test_db.flush()
    group.parent_group_id = parent.id
    test_db.add(KnowledgeGroupMember(group_id=parent.id, user_id=OTHER))
    await test_db.flush()
    assert await _is_owner_group_member(test_db, group.id, OTHER) is True
