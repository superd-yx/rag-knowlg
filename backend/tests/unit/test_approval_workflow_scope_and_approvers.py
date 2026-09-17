"""审批流审批人范围（approver_scope）与审批人解析/兜底解析单元测试

覆盖：
- 改造1：_enrich_steps_approvers 对 role 步骤展开该 role 的 active、同租户成员
- 改造2：/pending(scope=my_submissions) item 含 current_step_approvers，与当前步骤配置一致
- 改造3：POST /workflows 传非法 approver_scope → 400；
         scope 非 any 时审批人必须落在该范围内（服务端强制），超出 → 400；
         PUT 更新同样强制；
         GET /workflow-approver-candidates?scope=kb_admin 仅返回 kb_admin 成员；
         scope=dept_leader 返回部门负责人
- 改造4：/approval/{id}/item 对 content 为空的 md 文件做兜底解析（返回文件文本）
"""
import contextlib
import uuid

import pytest

from app.api.v1.approval import _enrich_steps_approvers
from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.department import Department
from app.models.knowledge import KnowledgeBase, KnowledgeBaseMember, KnowledgeItem
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
OTHER_TENANT = uuid.UUID("00000000-0000-0000-0000-000000000200")
SUBMITTER = uuid.UUID("10000000-0000-0000-0000-000000000001")
APPROVER_A = uuid.UUID("20000000-0000-0000-0000-000000000001")
ROLE_APPROVER = uuid.UUID("20000000-0000-0000-0000-000000000002")
ROLE_APPROVER_DISABLED = uuid.UUID("20000000-0000-0000-0000-000000000003")
OTHER_TENANT_APPROVER = uuid.UUID("20000000-0000-0000-0000-000000000004")
KB_ADMIN = uuid.UUID("30000000-0000-0000-0000-000000000001")
KB_EDITOR = uuid.UUID("30000000-0000-0000-0000-000000000002")
DEPT_LEADER = uuid.UUID("30000000-0000-0000-0000-000000000003")


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


def _ctx(user_id: uuid.UUID, role: str = "user", tenant_id: uuid.UUID | None = TENANT_ID) -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(tenant_id) if tenant_id else None,
        "username": f"u{user_id.hex[:8]}",
    }


def _u(uid: uuid.UUID, **kwargs) -> User:
    kwargs.setdefault("tenant_id", TENANT_ID)
    kwargs.setdefault("username", f"u-{uid.hex}")
    kwargs.setdefault("role", "user")
    kwargs.setdefault("status", "active")
    return User(id=uid, **kwargs)


async def _get(client, url, user_ctx, params=None):
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    try:
        return await client.get(url, params=params)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _post(client, url, json_body, user_ctx):
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    try:
        return await client.post(url, json=json_body)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1. _enrich_steps_approvers role 展开 ====================

async def test_enrich_steps_role_expands_active_members(test_db, fake_session_factory):
    """role 步骤：approvers 仅含该 role 的 active、同租户成员"""
    test_db.add_all([
        _u(ROLE_APPROVER, role="approver", display_name="审批甲"),
        _u(ROLE_APPROVER_DISABLED, role="approver", status="disabled", display_name="离职乙"),
        _u(OTHER_TENANT_APPROVER, role="approver", tenant_id=OTHER_TENANT, display_name="外租丙"),
    ])
    await test_db.flush()

    enriched = await _enrich_steps_approvers(
        test_db, [{"name": "初审", "type": "manual", "role": "approver"}], TENANT_ID
    )
    approvers = enriched[0]["approvers"]
    ids = [a["id"] for a in approvers]
    assert str(ROLE_APPROVER) in ids
    assert str(ROLE_APPROVER_DISABLED) not in ids
    assert str(OTHER_TENANT_APPROVER) not in ids
    assert approvers[0]["name"] == "审批甲"


async def test_enrich_steps_approver_ids_priority_over_role(test_db, fake_session_factory):
    """有 approver_ids 时优先取 ids，忽略 role"""
    test_db.add_all([
        _u(APPROVER_A, role="approver"),
        _u(ROLE_APPROVER, role="approver"),
    ])
    await test_db.flush()

    enriched = await _enrich_steps_approvers(
        test_db,
        [{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)], "role": "approver"}],
        TENANT_ID,
    )
    assert [a["id"] for a in enriched[0]["approvers"]] == [str(APPROVER_A)]


# ==================== 2. /pending current_step_approvers ====================

async def _seed_pending(test_db):
    test_db.add(_u(SUBMITTER))
    test_db.add(_u(APPROVER_A, role="approver", display_name="审批甲"))
    wf = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="默认审批流",
        steps=[{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
        auto_rules={},
        status="active",
    )
    test_db.add(wf)
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title="文档", content="内容", status="pending_review")
    test_db.add(item)
    await test_db.flush()
    req = ApprovalRequest(
        workflow_id=wf.id,
        knowledge_id=item.id,
        submitter_id=SUBMITTER,
        status="pending",
        current_step=0,
        current_assignee_id=APPROVER_A,
        request_type="knowledge_item",
        remind_count=0,
    )
    test_db.add(req)
    await test_db.flush()
    return wf, kb, item, req


async def test_pending_item_contains_current_step_approvers(client, test_db, fake_session_factory):
    wf, kb, item, req = await _seed_pending(test_db)
    resp = await _get(
        client, "/api/v1/approval/pending", _ctx(SUBMITTER), params={"scope": "my_submissions"},
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    approvers = items[0]["current_step_approvers"]
    assert [a["id"] for a in approvers] == [str(APPROVER_A)]
    assert approvers[0]["name"] == "审批甲"


# ==================== 3. approver_scope 校验 & 候选查询 ====================

async def test_create_workflow_invalid_approver_scope_400(client, test_db, fake_session_factory):
    test_db.add(_u(APPROVER_A, role="approver"))
    await test_db.flush()
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{
            "name": "初审", "type": "manual",
            "approver_ids": [str(APPROVER_A)], "approver_scope": "bogus",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp.status_code == 400
    assert "审批人范围无效" in resp.json()["detail"]


async def test_create_workflow_valid_approver_scope(client, test_db, fake_session_factory):
    """合法 approver_scope 且审批人确实在范围内 → 创建成功并回显"""
    test_db.add(_u(APPROVER_A, role="approver"))
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    # APPROVER_A 需为知识库管理员，才能通过 scope=kb_admin 的范围强制校验
    test_db.add(KnowledgeBaseMember(kb_id=kb.id, user_id=APPROVER_A, role="kb_admin"))
    await test_db.flush()
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{
            "name": "初审", "type": "manual",
            "approver_ids": [str(APPROVER_A)], "approver_scope": "kb_admin",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["steps"][0]["approver_scope"] == "kb_admin"


async def test_create_workflow_scope_kb_admin_rejects_out_of_scope(client, test_db, fake_session_factory):
    """scope=kb_admin 但审批人只是 kb_editor → 400（服务端强制，前端绕过也拦得住）"""
    test_db.add(_u(APPROVER_A, role="user"))
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    test_db.add(KnowledgeBaseMember(kb_id=kb.id, user_id=APPROVER_A, role="kb_editor"))
    await test_db.flush()
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{
            "name": "初审", "type": "manual",
            "approver_ids": [str(APPROVER_A)], "approver_scope": "kb_admin",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp.status_code == 400
    assert "超出所选范围" in resp.json()["detail"]


async def test_create_workflow_scope_dept_leader_enforced(client, test_db, fake_session_factory):
    """scope=dept_leader：非部门负责人 400；部门负责人 200"""
    test_db.add_all([
        _u(APPROVER_A, role="user"),
        _u(DEPT_LEADER, role="user"),
    ])
    test_db.add(Department(name=f"研发部-{uuid.uuid4().hex[:6]}", leader_id=DEPT_LEADER))
    await test_db.flush()

    resp_bad = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf-bad",
        "steps": [{
            "name": "复审", "type": "manual",
            "approver_ids": [str(APPROVER_A)], "approver_scope": "dept_leader",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp_bad.status_code == 400
    assert "超出所选范围" in resp_bad.json()["detail"]

    resp_ok = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf-ok",
        "steps": [{
            "name": "复审", "type": "manual",
            "approver_ids": [str(DEPT_LEADER)], "approver_scope": "dept_leader",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp_ok.status_code == 200, resp_ok.text


async def test_create_workflow_scope_any_unrestricted(client, test_db, fake_session_factory):
    """scope=any 不做范围限制，任意在职同租户用户均可"""
    test_db.add(_u(APPROVER_A, role="user"))
    await test_db.flush()
    resp = await _post(client, "/api/v1/approval/workflows", {
        "name": "wf",
        "steps": [{
            "name": "初审", "type": "manual",
            "approver_ids": [str(APPROVER_A)], "approver_scope": "any",
        }],
    }, _ctx(SUBMITTER, role="admin"))
    assert resp.status_code == 200, resp.text


async def test_update_workflow_scope_enforced(client, test_db, fake_session_factory):
    """PUT 更新时同样强制校验范围"""
    wf = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="wf",
        steps=[{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
        auto_rules={},
        status="active",
    )
    test_db.add_all([_u(APPROVER_A, role="user"), wf])
    await test_db.flush()

    app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER, role="admin")
    try:
        resp = await client.put(f"/api/v1/approval/workflows/{wf.id}", json={
            "steps": [{
                "name": "初审", "type": "manual",
                "approver_ids": [str(APPROVER_A)], "approver_scope": "kb_admin",
            }],
        })
    finally:
        app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 400
    assert "超出所选范围" in resp.json()["detail"]


async def _seed_candidates(test_db):
    """kb_admin / kb_editor 成员 + 部门负责人"""
    test_db.add_all([
        _u(KB_ADMIN, role="user", display_name="库管甲"),
        _u(KB_EDITOR, role="user", display_name="编辑乙"),
        _u(DEPT_LEADER, role="user", display_name="负责人丙"),
    ])
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    test_db.add_all([
        KnowledgeBaseMember(kb_id=kb.id, user_id=KB_ADMIN, role="kb_admin"),
        KnowledgeBaseMember(kb_id=kb.id, user_id=KB_EDITOR, role="kb_editor"),
    ])
    test_db.add(Department(name=f"研发部-{uuid.uuid4().hex[:6]}", leader_id=DEPT_LEADER))
    await test_db.flush()
    return kb


async def test_approver_candidates_kb_admin(client, test_db, fake_session_factory):
    await _seed_candidates(test_db)
    resp = await _get(
        client, "/api/v1/approval/workflow-approver-candidates",
        _ctx(SUBMITTER, role="admin"), params={"scope": "kb_admin"},
    )
    assert resp.status_code == 200, resp.text
    ids = [i["id"] for i in resp.json()["data"]["items"]]
    assert ids == [str(KB_ADMIN)]
    assert str(KB_EDITOR) not in ids


async def test_approver_candidates_dept_leader(client, test_db, fake_session_factory):
    await _seed_candidates(test_db)
    resp = await _get(
        client, "/api/v1/approval/workflow-approver-candidates",
        _ctx(SUBMITTER, role="admin"), params={"scope": "dept_leader"},
    )
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert [i["id"] for i in items] == [str(DEPT_LEADER)]


async def test_approver_candidates_any_and_default(client, test_db, fake_session_factory):
    """scope=any 返回租户内全部 active 用户；缺省 scope 等同 any"""
    await _seed_candidates(test_db)
    resp = await _get(
        client, "/api/v1/approval/workflow-approver-candidates",
        _ctx(SUBMITTER, role="admin"), params={"scope": "any"},
    )
    assert resp.status_code == 200, resp.text
    ids = {i["id"] for i in resp.json()["data"]["items"]}
    assert {str(KB_ADMIN), str(KB_EDITOR), str(DEPT_LEADER)} <= ids

    # 缺省 scope（不传）→ 默认 any
    resp_default = await _get(
        client, "/api/v1/approval/workflow-approver-candidates",
        _ctx(SUBMITTER, role="admin"),
    )
    assert resp_default.status_code == 200, resp_default.text
    ids_default = {i["id"] for i in resp_default.json()["data"]["items"]}
    assert {str(KB_ADMIN), str(KB_EDITOR), str(DEPT_LEADER)} <= ids_default


# ==================== 4. md/txt 兜底解析 ====================

async def test_item_md_fallback_reparse(client, test_db, fake_session_factory, tmp_path):
    """content 为空、file_type=md 且文件存在 → 兜底解析返回文件文本"""
    test_db.add(_u(SUBMITTER))
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    md_file = tmp_path / "doc.md"
    md_file.write_text("# 标题\n兜底解析内容", encoding="utf-8")
    item = KnowledgeItem(
        kb_id=kb.id, title="文档", content=None,
        file_type="md", file_path=str(md_file), status="pending_review",
    )
    test_db.add(item)
    await test_db.flush()
    req = ApprovalRequest(
        workflow_id=None,
        knowledge_id=item.id,
        submitter_id=SUBMITTER,
        status="pending",
        current_step=0,
        request_type="knowledge_item",
    )
    test_db.add(req)
    await test_db.flush()

    resp = await _get(
        client, f"/api/v1/approval/{req.id}/item",
        _ctx(SUBMITTER, role="super_admin", tenant_id=None),
    )
    assert resp.status_code == 200, resp.text
    content = resp.json()["data"]["content"]
    assert content
    assert "兜底解析内容" in content


# ==================== 5. 被驳回电子流重新提交（治理整改） ====================

async def _seed_rejected(test_db):
    """seed 一个被驳回的 knowledge_item 审批请求 + rejected 条目 + 单人审批流"""
    test_db.add(_u(SUBMITTER))
    test_db.add(_u(APPROVER_A, role="approver", display_name="审批甲"))
    wf = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="默认审批流",
        steps=[{"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A)]}],
        auto_rules={},
        status="active",
    )
    test_db.add(wf)
    kb = KnowledgeBase(
        tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal", max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title="文档", content="内容", status="rejected")
    test_db.add(item)
    await test_db.flush()
    req = ApprovalRequest(
        workflow_id=wf.id,
        knowledge_id=item.id,
        submitter_id=SUBMITTER,
        status="rejected",
        current_step=0,
        current_assignee_id=None,
        request_type="knowledge_item",
    )
    test_db.add(req)
    await test_db.flush()
    return wf, kb, item, req


async def test_resubmit_rejected_flows_back_to_pending(client, test_db, fake_session_factory):
    """提交人重提被驳回电子流 → 请求回 pending、条目回 pending_review、重指派当前处理人"""
    wf, kb, item, req = await _seed_rejected(test_db)

    resp = await _post(client, f"/api/v1/approval/{req.id}/resubmit", {"comment": "已修正重提"}, _ctx(SUBMITTER))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "pending"
    assert data["current_assignee_id"] == str(APPROVER_A)

    await test_db.refresh(req)
    await test_db.refresh(item)
    assert req.status == "pending"
    assert req.current_step == 0
    assert req.completed_at is None
    # knowledge_item 重提 → 条目回 pending_review
    assert item.status == "pending_review"


async def test_resubmit_forbidden_for_non_submitter(client, test_db, fake_session_factory):
    """非提交人重提 → 403"""
    wf, kb, item, req = await _seed_rejected(test_db)
    other = uuid.UUID("50000000-0000-0000-0000-000000000001")
    resp = await _post(client, f"/api/v1/approval/{req.id}/resubmit", {"comment": "x"}, _ctx(other))
    assert resp.status_code == 403


async def test_resubmit_rejects_non_rejected(client, test_db, fake_session_factory):
    """非 rejected 状态的请求重提 → 400"""
    wf, kb, item, req = await _seed_rejected(test_db)
    req.status = "pending"
    await test_db.flush()
    resp = await _post(client, f"/api/v1/approval/{req.id}/resubmit", {"comment": "x"}, _ctx(SUBMITTER))
    assert resp.status_code == 400
