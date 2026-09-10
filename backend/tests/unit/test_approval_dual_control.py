"""M2 双人复核 单元测试

覆盖：
- 双人通过：第一人 partially_approved 不生成令牌；第二人（不同人）通过生成令牌
- 同一人二次审批 403；申请人不能审批自己 403
- 任一人拒绝 → rejected 不生成令牌（含第一人通过后的中间态驳回）
- 审批人不足 2 人 → 409（request-access 路径）
- 审批人来源配置路由（kb_admins / global_approvers / custom_group 回退 kb_admins）
- confidential 单人审批直接通过（不破坏现状）
"""
import contextlib
import uuid
from datetime import datetime

import pytest
from sqlalchemy import select

from app.api.v1.knowledge import _resolve_document_approvers
from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.knowledge import (
    DocumentAccessToken,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeItem,
)
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
SUBMITTER = uuid.UUID("10000000-0000-0000-0000-000000000001")
APPROVER_A = uuid.UUID("20000000-0000-0000-0000-000000000001")
APPROVER_B = uuid.UUID("30000000-0000-0000-0000-000000000001")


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


async def _seed_kb(
    test_db,
    *,
    classification: str = "secret",
    secret_required_approvals: int = 2,
    approver_source: str = "kb_admins",
    only_a_admin: bool = False,
    extra_users: list[User] | None = None,
):
    """建库 + 条目 + 单步审批流 + 审批人；返回 (kb, item, workflow)"""
    test_db.add_all([
        User(id=SUBMITTER, tenant_id=TENANT_ID, username=f"submitter-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=APPROVER_A, tenant_id=TENANT_ID, username=f"approver_a-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=APPROVER_B, tenant_id=TENANT_ID, username=f"approver_b-{uuid.uuid4().hex[:8]}", role="user", status="active"),
    ])
    if extra_users:
        test_db.add_all(extra_users)
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal",
        max_classification="secret",
        secret_required_approvals=secret_required_approvals,
        approver_source=approver_source,
    )
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(
        kb_id=kb.id, title="secret doc", classification=classification,
        content="content", status="approved",
    )
    test_db.add(item)
    wf = ApprovalWorkflow(tenant_id=TENANT_ID, name="wf", steps=[], auto_rules={}, status="active")
    test_db.add(wf)
    members = [
        KnowledgeBaseMember(kb_id=kb.id, user_id=APPROVER_A, role="kb_admin", granted_by=SUBMITTER, granted_at=datetime(2026, 1, 1)),
    ]
    if not only_a_admin:
        members.append(
            KnowledgeBaseMember(kb_id=kb.id, user_id=APPROVER_B, role="kb_admin", granted_by=SUBMITTER, granted_at=datetime(2026, 1, 2))
        )
    test_db.add_all(members)
    await test_db.flush()
    return kb, item, wf


async def _request_access(client, item_id, user_id, access_type="preview"):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(
            f"/api/v1/knowledge/items/{item_id}/request-access",
            json={"access_type": access_type},
        )
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _approve(client, request_id, user_id, comment="ok"):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(f"/api/v1/approval/{request_id}/approve", json={"comment": comment})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _reject(client, request_id, user_id, comment="no"):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(f"/api/v1/approval/{request_id}/reject", json={"comment": comment})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _get_req(test_db, request_id) -> ApprovalRequest:
    return (await test_db.execute(
        select(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(request_id))
    )).scalar_one()


async def _count_tokens(test_db, request_id) -> int:
    return len((await test_db.execute(
        select(DocumentAccessToken).where(DocumentAccessToken.request_id == uuid.UUID(request_id))
    )).scalars().all())


# ==================== 1. 双人通过 ====================

async def test_first_approver_partially_approved_no_token(client, test_db, fake_session_factory):
    """第一人通过 → partially_approved 中间态，不生成令牌"""
    kb, item, _ = await _seed_kb(test_db)
    resp = await _request_access(client, item.id, SUBMITTER)
    assert resp.status_code == 200, resp.text
    rid = resp.json()["data"]["request_id"]
    req = await _get_req(test_db, rid)
    assert req.required_approvals == 2
    assert req.status == "pending"
    assert req.current_assignee_id == APPROVER_A  # 第一个 kb_admin 为主审批人

    resp = await _approve(client, rid, APPROVER_A)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "partially_approved"
    assert data["dual_control"] == {"required": 2, "approved": 1}

    req = await _get_req(test_db, rid)
    assert req.status == "partially_approved"
    assert req.approved_by_ids == [str(APPROVER_A)]
    assert await _count_tokens(test_db, rid) == 0


async def test_second_approver_issues_token(client, test_db, fake_session_factory):
    """第二人（不同人）通过 → approved + 30min 令牌"""
    kb, item, _ = await _seed_kb(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    assert (await _approve(client, rid, APPROVER_A)).status_code == 200

    resp = await _approve(client, rid, APPROVER_B)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "approved"
    assert data["dual_control"] is None  # 终态不再带复核进度

    req = await _get_req(test_db, rid)
    assert req.status == "approved"
    assert sorted(req.approved_by_ids) == sorted([str(APPROVER_A), str(APPROVER_B)])
    assert await _count_tokens(test_db, rid) == 1
    token = (await test_db.execute(
        select(DocumentAccessToken).where(DocumentAccessToken.request_id == uuid.UUID(rid))
    )).scalar_one()
    assert token.user_id == SUBMITTER
    minutes_left = (token.expires_at - datetime.utcnow()).total_seconds() / 60
    assert 25 <= minutes_left <= 30  # 30 分钟有效期


# ==================== 2. 防勾结 ====================

async def test_same_approver_cannot_approve_twice(client, test_db, fake_session_factory):
    """同一人二次审批 → 403"""
    kb, item, _ = await _seed_kb(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    assert (await _approve(client, rid, APPROVER_A)).status_code == 200
    resp = await _approve(client, rid, APPROVER_A)
    assert resp.status_code == 403
    assert "请勿重复复核" in resp.json()["detail"]


async def test_submitter_cannot_approve_own_request(client, test_db, fake_session_factory):
    """申请人不能审批自己 → 403（模拟申请人被错误设为审批人的异常场景）"""
    kb, item, _ = await _seed_kb(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    req = await _get_req(test_db, rid)
    req.current_assignee_id = SUBMITTER  # 模拟异常配置
    await test_db.flush()
    resp = await _approve(client, rid, SUBMITTER)
    assert resp.status_code == 403
    assert "申请人不能审批" in resp.json()["detail"]


# ==================== 3. 任一人拒绝 → 终态 ====================

async def test_reject_any_approver_terminal(client, test_db, fake_session_factory):
    """任一人拒绝 → rejected，不生成令牌"""
    kb, item, _ = await _seed_kb(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    resp = await _reject(client, rid, APPROVER_A)
    assert resp.status_code == 200, resp.text
    req = await _get_req(test_db, rid)
    assert req.status == "rejected"
    assert await _count_tokens(test_db, rid) == 0


async def test_reject_after_partially_approved(client, test_db, fake_session_factory):
    """第一人通过后，第二人拒绝 → rejected（中间态可驳回）"""
    kb, item, _ = await _seed_kb(test_db)
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    assert (await _approve(client, rid, APPROVER_A)).status_code == 200
    resp = await _reject(client, rid, APPROVER_B)
    assert resp.status_code == 200, resp.text
    req = await _get_req(test_db, rid)
    assert req.status == "rejected"
    assert await _count_tokens(test_db, rid) == 0


# ==================== 4. 审批人不足 → 409 ====================

async def test_request_access_409_insufficient_approvers(client, test_db, fake_session_factory):
    """secret 双人复核但审批人（排除申请人后）不足 2 人 → 409"""
    kb, item, _ = await _seed_kb(test_db, only_a_admin=True)  # 仅 APPROVER_A 为 kb_admin
    resp = await _request_access(client, item.id, SUBMITTER)
    assert resp.status_code == 409
    assert "审批人不足" in resp.json()["detail"]


# ==================== 5. confidential 不破坏现状 ====================

async def test_confidential_single_approval_issues_token(client, test_db, fake_session_factory):
    """confidential 单人审批：一次通过即发令牌（required_approvals=1）"""
    kb, item, _ = await _seed_kb(test_db, classification="confidential")
    rid = (await _request_access(client, item.id, SUBMITTER)).json()["data"]["request_id"]
    req = await _get_req(test_db, rid)
    assert req.required_approvals == 1
    resp = await _approve(client, rid, APPROVER_A)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "approved"
    assert await _count_tokens(test_db, rid) == 1


# ==================== 6. 审批人来源配置路由 ====================

async def test_approver_source_kb_admins(test_db):
    """kb_admins（默认）：返回该 KB 全部 kb_admin，排除申请人"""
    kb, item, _ = await _seed_kb(test_db, approver_source="kb_admins")
    users = await _resolve_document_approvers(test_db, kb, SUBMITTER)
    assert sorted(u.id for u in users) == sorted([APPROVER_A, APPROVER_B])
    assert SUBMITTER not in {u.id for u in users}


async def test_approver_source_global_approvers(test_db):
    """global_approvers：返回全局 approver 角色用户，排除申请人"""
    approver_user = User(
        id=uuid.uuid4(), tenant_id=TENANT_ID,
        username=f"gapprover-{uuid.uuid4().hex[:8]}",
        role="approver", status="active",
    )
    kb, item, _ = await _seed_kb(
        test_db, approver_source="global_approvers", extra_users=[approver_user],
    )
    users = await _resolve_document_approvers(test_db, kb, SUBMITTER)
    ids = {u.id for u in users}
    assert approver_user.id in ids
    assert SUBMITTER not in ids


async def test_approver_source_custom_group_falls_back(test_db):
    """custom_group：未配置组 id 时回退 kb_admins（M8 组表落地后仅缺省组回退）"""
    kb, item, _ = await _seed_kb(test_db, approver_source="custom_group")
    users = await _resolve_document_approvers(test_db, kb, SUBMITTER)
    assert sorted(u.id for u in users) == sorted([APPROVER_A, APPROVER_B])


async def test_approver_source_custom_group_resolves_group_members(test_db):
    """custom_group：配置了组 id 时从责任岗成员表（knowledge_group_members）解析"""
    from app.models.knowledge import KnowledgeGroup, KnowledgeGroupMember
    kb, item, _ = await _seed_kb(test_db, approver_source="custom_group")
    group = KnowledgeGroup(name="审批组")
    test_db.add(group)
    await test_db.flush()
    kb.approver_group_id = group.id
    test_db.add(KnowledgeGroupMember(group_id=group.id, user_id=APPROVER_B))
    await test_db.flush()
    users = await _resolve_document_approvers(test_db, kb, SUBMITTER)
    ids = {u.id for u in users}
    assert ids == {APPROVER_B}  # 仅组内成员（排除申请人 SUBMITTER）
    assert APPROVER_A not in ids
