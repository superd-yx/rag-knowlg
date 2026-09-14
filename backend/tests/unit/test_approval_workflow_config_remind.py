"""审批流配置 CRUD 与催单 remind 单元测试

覆盖：
- steps 校验（缺 name / manual 无审批人 → 400）
- POST 创建成功且返回步骤含 approvers（GET /workflows 校验）
- 非 system:config 角色（role='user'）POST → 403
- 跨租户 PUT → 404
- remind 成功：remind_count=1、审批人收到通知、records 有 remind 动作
- 非提交人 remind → 403；状态 approved remind → 400
- 连续两次 remind（预置最近 remind record）→ 第二次 429
- /pending 响应 item 含 remind_count 与 workflow_steps[].approvers
"""
import contextlib
import uuid
from datetime import datetime

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.approval import delete_workflow, update_workflow, WorkflowUpdateRequest
from app.core.security import get_current_user
from app.main import app
from app.models.approval import (
    ApprovalAssignee,
    ApprovalNotification,
    ApprovalRecord,
    ApprovalRequest,
    ApprovalWorkflow,
)
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
OTHER_TENANT = uuid.UUID("00000000-0000-0000-0000-000000000200")
SUBMITTER = uuid.UUID("10000000-0000-0000-0000-000000000001")
APPROVER_A = uuid.UUID("20000000-0000-0000-0000-000000000001")


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


def _ctx(user_id: uuid.UUID, role: str = "user", tenant_id: uuid.UUID = TENANT_ID) -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(tenant_id) if tenant_id else None,
        "username": f"u{user_id.hex[:8]}",
    }


async def _seed_users(test_db):
    test_db.add_all([
        User(id=SUBMITTER, tenant_id=TENANT_ID, username=f"s-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=APPROVER_A, tenant_id=TENANT_ID, username=f"a-{uuid.uuid4().hex[:8]}", role="approver", status="active"),
    ])
    await test_db.flush()


async def _seed_wf_kb(test_db, status="pending"):
    """基础数据：workflow(步骤含 APPROVER_A) + kb + item + approval_request + assignee"""
    await _seed_users(test_db)
    wf = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="默认审批流",
        steps=[{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
        auto_rules={},
        status="active",
    )
    test_db.add(wf)
    kb = KnowledgeBase(tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}", default_classification="internal", max_classification="internal")
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title="文档", content="内容", status="pending_review")
    test_db.add(item)
    await test_db.flush()
    req = ApprovalRequest(
        workflow_id=wf.id,
        knowledge_id=item.id,
        submitter_id=SUBMITTER,
        status=status,
        current_step=0,
        current_assignee_id=APPROVER_A,
        request_type="knowledge_item",
        remind_count=0,
    )
    test_db.add(req)
    await test_db.flush()
    test_db.add(ApprovalAssignee(request_id=req.id, step=0, user_id=APPROVER_A))
    await test_db.flush()
    return wf, kb, item, req


async def _post(client, url, json_body, user_ctx):
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    try:
        return await client.post(url, json=json_body)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _get(client, url, user_ctx, params=None):
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    try:
        return await client.get(url, params=params)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1. 步骤校验 ====================

async def test_steps_validation_missing_name(client, test_db, fake_session_factory):
    await _seed_users(test_db)
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{"name": "", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
    }, _ctx(SUBMITTER, role="super_admin"))
    assert resp.status_code == 400
    assert "缺少名称" in resp.json()["detail"]


async def test_steps_validation_manual_without_approver(client, test_db, fake_session_factory):
    await _seed_users(test_db)
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{"name": "初审", "type": "manual"}],
    }, _ctx(SUBMITTER, role="super_admin"))
    assert resp.status_code == 400
    assert "必须配置审批人或角色" in resp.json()["detail"]


# ==================== 2. 创建 & enrich ====================

async def test_create_workflow_with_approvers(client, test_db, fake_session_factory):
    await _seed_users(test_db)
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "两级审批",
        "steps": [
            {"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]},
            {"name": "复审", "type": "auto"},
        ],
        "auto_rules": {"score": 0.8},
    }, _ctx(SUBMITTER, role="super_admin"))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "active"
    assert data["steps"][0]["approvers"] == [{
        "id": str(APPROVER_A),
        "name": data["steps"][0]["approvers"][0]["name"],
        "employee_no": None,
    }]
    assert data["steps"][0]["name"] == "初审"
    assert data["steps"][1]["type"] == "auto"

    # GET /workflows 校验 approvers
    resp = await _get(client, "/api/v1/approval/workflows", _ctx(SUBMITTER, role="super_admin"))
    assert resp.status_code == 200, resp.text
    found = [w for w in resp.json()["data"] if w["id"] == data["id"]]
    assert found
    assert found[0]["steps"][0]["approvers"][0]["id"] == str(APPROVER_A)


# ==================== 3. 权限 ====================

async def test_create_workflow_forbidden_for_user(client, test_db, fake_session_factory):
    await _seed_users(test_db)
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
    }, _ctx(SUBMITTER, role="user"))
    assert resp.status_code == 403


async def test_create_workflow_allowed_for_admin(client, test_db, fake_session_factory):
    """admin 角色可配置审批流（与前端入口可见角色一致）"""
    await _seed_users(test_db)
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf-by-admin",
        "steps": [{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp.status_code == 200, resp.text


async def test_cross_tenant_put_404(test_db, fake_session_factory):
    """跨租户更新审批流 → 404（不泄露存在性）"""
    wf, _, _, _ = await _seed_wf_kb(test_db)
    other_admin = _ctx(SUBMITTER, role="admin", tenant_id=OTHER_TENANT)
    with pytest.raises(HTTPException) as exc:
        await update_workflow(wf.id, WorkflowUpdateRequest(name="越权改名"), other_admin, test_db)
    assert exc.value.status_code == 404


# ==================== 4. DELETE ====================

async def test_delete_workflow_with_pending_ref_disables(test_db, fake_session_factory):
    """有进行中的审批引用 → 停用而非物理删除"""
    wf, _, _, _ = await _seed_wf_kb(test_db)
    resp = await delete_workflow(wf.id, _ctx(SUBMITTER, role="admin"), test_db)
    assert resp.data["status"] == "disabled"
    wf2 = (await test_db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.id == wf.id))).scalar_one()
    assert wf2.status == "disabled"


async def test_delete_workflow_without_ref_removes(test_db, fake_session_factory):
    """无进行中的审批引用 → 物理删除"""
    await _seed_users(test_db)
    wf = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="孤立审批流",
        steps=[{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
        auto_rules={},
        status="active",
    )
    test_db.add(wf)
    await test_db.flush()
    resp = await delete_workflow(wf.id, _ctx(SUBMITTER, role="admin"), test_db)
    assert resp.data["status"] == "deleted"
    gone = (await test_db.execute(select(ApprovalWorkflow).where(ApprovalWorkflow.id == wf.id))).scalar_one_or_none()
    assert gone is None


# ==================== 5. remind 成功 ====================

async def test_remind_success(client, test_db, fake_session_factory):
    wf, _, _, req = await _seed_wf_kb(test_db)
    resp = await _post(client, f"/api/v1/approval/{req.id}/remind", {"comment": "请尽快"}, _ctx(SUBMITTER))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["request_id"] == str(req.id)
    assert data["remind_count"] == 1

    req2 = (await test_db.execute(select(ApprovalRequest).where(ApprovalRequest.id == req.id))).scalar_one()
    assert req2.remind_count == 1

    # 审批人收到通知
    notifs = (await test_db.execute(
        select(ApprovalNotification).where(
            ApprovalNotification.user_id == APPROVER_A,
            ApprovalNotification.request_id == req.id,
        )
    )).scalars().all()
    assert len(notifs) == 1
    assert notifs[0].notification_type == "approval_reminded"
    assert "已" in notifs[0].content

    # records 有 remind 动作
    records = (await test_db.execute(
        select(ApprovalRecord).where(ApprovalRecord.request_id == req.id, ApprovalRecord.action == "remind")
    )).scalars().all()
    assert len(records) == 1
    assert records[0].approver_id == SUBMITTER
    assert records[0].comment == "请尽快"


# ==================== 5. remind 校验 ====================

async def test_remind_forbidden_non_submitter(client, test_db, fake_session_factory):
    wf, _, _, req = await _seed_wf_kb(test_db)
    # APPROVER_A 不是提交人 → 403
    resp = await _post(client, f"/api/v1/approval/{req.id}/remind", {}, _ctx(APPROVER_A))
    assert resp.status_code == 403
    assert "仅提交人可催单" in resp.json()["detail"]


async def test_remind_already_processed(client, test_db, fake_session_factory):
    wf, _, _, req = await _seed_wf_kb(test_db, status="approved")
    resp = await _post(client, f"/api/v1/approval/{req.id}/remind", {}, _ctx(SUBMITTER))
    assert resp.status_code == 400
    assert "该审批已处理" in resp.json()["detail"]


async def test_remind_rate_limit(client, test_db, fake_session_factory):
    """预置一条最近 remind record → 再次催单被限流 429"""
    wf, _, _, req = await _seed_wf_kb(test_db)
    test_db.add(ApprovalRecord(
        request_id=req.id, approver_id=SUBMITTER, step=0, action="remind",
        comment="", created_at=datetime.utcnow(),
    ))
    await test_db.flush()
    resp = await _post(client, f"/api/v1/approval/{req.id}/remind", {}, _ctx(SUBMITTER))
    assert resp.status_code == 429
    assert "过于频繁" in resp.json()["detail"]


# ==================== 7. /pending enrich ====================

async def test_pending_include_remind_count_and_approvers(client, test_db, fake_session_factory):
    wf, _, item, req = await _seed_wf_kb(test_db)
    resp = await _get(
        client, "/api/v1/approval/pending",
        _ctx(SUBMITTER), params={"scope": "my_submissions"},
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    it = items[0]
    assert it["id"] == str(req.id)
    assert it["remind_count"] == 0
    assert it["workflow_steps"][0]["approvers"] == [{
        "id": str(APPROVER_A),
        "name": it["workflow_steps"][0]["approvers"][0]["name"],
        "employee_no": None,
    }]