"""权限隔离强化 单元测试

覆盖（4 个已确认漏洞的修复回归）：
- 审批流预览权限（approval.py get_request_knowledge_item / list_request_qa_pairs）：
  submitter / 审批处理人 / KB 成员可预览；同租户非成员非审批人 → 403；qa_pairs 类型同样受约束
- file access token（knowledge.py download_item_file + security.py）：
  无权限用户持 token → 403；成员/审批提交人持 token 放行；token 绑定条目不一致 → 401
- 列表全文 content 权限（list_knowledge_items）：
  无权限用户 confidential 条目 content 为空 + permission_denied；admin 全量可见
- QA 对权限（update/delete/list_qa_pairs）：无权限 403、KB 编辑者放行、列表内容脱敏
"""
import uuid
from unittest.mock import AsyncMock

import pytest

from app.core.security import create_file_access_token, get_current_user
from app.main import app
from app.models.approval import ApprovalAssignee, ApprovalRequest
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeItem,
    QAPair,
)
from app.models.user import Tenant, User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
SUBMITTER = uuid.UUID("10000000-0000-0000-0000-000000000001")
APPROVER = uuid.UUID("20000000-0000-0000-0000-000000000002")
MEMBER = uuid.UUID("30000000-0000-0000-0000-000000000003")
EDITOR = uuid.UUID("40000000-0000-0000-0000-000000000004")
OUTSIDER = uuid.UUID("50000000-0000-0000-0000-000000000005")


@pytest.fixture(autouse=True)
def _silence_audit(monkeypatch):
    """静默密级审计写入（避免连接真实 DB；审计失败本身静默，此处彻底隔离）"""
    monkeypatch.setattr(
        "app.services.audit_classification.audit_classification_event", AsyncMock()
    )


def _ctx(user_id: uuid.UUID, role: str = "user") -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(TENANT_ID),
        "username": f"u{user_id.hex[:8]}",
    }


async def _seed_users(test_db):
    test_db.add_all([
        User(id=SUBMITTER, tenant_id=TENANT_ID, username="submitter", role="user",
             status="active", hashed_password="x"),
        User(id=APPROVER, tenant_id=TENANT_ID, username="approver", role="user",
             status="active", hashed_password="x"),
        User(id=MEMBER, tenant_id=TENANT_ID, username="member", role="user",
             status="active", hashed_password="x"),
        User(id=EDITOR, tenant_id=TENANT_ID, username="editor", role="user",
             status="active", hashed_password="x"),
        User(id=OUTSIDER, tenant_id=TENANT_ID, username="outsider", role="user",
             status="active", hashed_password="x"),
    ])
    await test_db.flush()


async def _seed_kb_item(test_db, *, classification="confidential", allow_preview=False):
    """建库 + 条目 + 成员（MEMBER=kb_viewer, EDITOR=kb_editor）；返回 (kb, item)"""
    await _seed_users(test_db)
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name="kb-perm",
        default_classification="internal",
        max_classification="secret",
        allow_confidential_preview=allow_preview,
        allow_secret_preview=False,
    )
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(
        kb_id=kb.id,
        title="敏感文档",
        content="机密全文内容-TOP-SECRET",
        classification=classification,
        status="pending_review",
    )
    test_db.add(item)
    await test_db.flush()
    test_db.add_all([
        KnowledgeBaseMember(kb_id=kb.id, user_id=MEMBER, role="kb_viewer"),
        KnowledgeBaseMember(kb_id=kb.id, user_id=EDITOR, role="kb_editor"),
        KnowledgeBaseMember(kb_id=kb.id, user_id=APPROVER, role="kb_admin"),
    ])
    await test_db.flush()
    return kb, item


async def _seed_approval(test_db, item, *, request_type="knowledge_item", status="pending",
                         submitter_id=SUBMITTER, assignee_id=APPROVER):
    """建审批请求 + 审批人池；返回 approval_req"""
    req = ApprovalRequest(
        knowledge_id=item.id,
        submitter_id=submitter_id,
        status=status,
        current_step=0,
        request_type=request_type,
        auto_check_result={"passed": True, "issues": []},
        current_assignee_id=assignee_id,
    )
    test_db.add(req)
    await test_db.flush()
    if assignee_id is not None:
        test_db.add(ApprovalAssignee(request_id=req.id, step=0, user_id=assignee_id))
    await test_db.flush()
    return req


async def _get(client, path, user_id=None, role="user", **params):
    if user_id is not None:
        app.dependency_overrides[get_current_user] = lambda: _ctx(user_id, role)
    try:
        return await client.get(path, params=params or None)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1. 审批流预览权限（漏洞1） ====================

async def test_approval_preview_submitter_allowed(client, test_db):
    """submitter（自己上传文档的人）可预览审批内容——即使非 KB 成员"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item, submitter_id=SUBMITTER)
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=SUBMITTER)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["content"] == "机密全文内容-TOP-SECRET"


async def test_approval_preview_approver_allowed(client, test_db):
    """当前审批处理人可预览"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item, assignee_id=APPROVER)
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=APPROVER)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["content"] == "机密全文内容-TOP-SECRET"


async def test_approval_preview_kb_member_allowed(client, test_db):
    """该条目所属 KB 的成员（kb_viewer）可预览"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item)
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=MEMBER)
    assert resp.status_code == 200, resp.text


async def test_approval_preview_outsider_forbidden(client, test_db):
    """同租户非成员非审批人 → 403"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item)
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=OUTSIDER)
    assert resp.status_code == 403
    assert "无权限查看该审批内容" in resp.json()["detail"]


async def test_approval_preview_admin_allowed(client, test_db):
    """全局 admin 不受成员约束"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item)
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=OUTSIDER, role="admin")
    assert resp.status_code == 200, resp.text


async def test_approval_preview_qa_type_outsider_forbidden(client, test_db):
    """qa_pairs 类型审批：返回的 QA 上下文同样受权限约束（非成员非审批人 → 403）"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item, request_type="qa_pairs")
    resp = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=OUTSIDER)
    assert resp.status_code == 403
    resp_ok = await _get(client, f"/api/v1/approval/{req.id}/item", user_id=SUBMITTER)
    assert resp_ok.status_code == 200, resp_ok.text


async def test_approval_qa_pairs_endpoint_outsider_forbidden(client, test_db):
    """GET /approval/{request_id}/qa-pairs 同样受审批预览权限约束"""
    kb, item = await _seed_kb_item(test_db)
    req = await _seed_approval(test_db, item, request_type="qa_pairs")
    resp = await _get(client, f"/api/v1/approval/{req.id}/qa-pairs", user_id=OUTSIDER)
    assert resp.status_code == 403
    resp_ok = await _get(client, f"/api/v1/approval/{req.id}/qa-pairs", user_id=APPROVER)
    assert resp_ok.status_code == 200, resp_ok.text


# ==================== 2. file access token（漏洞2） ====================

async def _seed_item_with_file(test_db, tmp_path, *, classification="confidential",
                               allow_preview=True):
    """建库 + 条目（带真实文件）+ 成员；文件端点按 access_type=download 校验，故开启下载直访策略"""
    kb, item = await _seed_kb_item(
        test_db, classification=classification, allow_preview=allow_preview
    )
    kb.allow_confidential_download = True
    await test_db.flush()
    f = tmp_path / "doc.txt"
    f.write_text("file-bytes-secret", encoding="utf-8")
    item.file_path = str(f)
    item.file_type = "txt"
    item.title = "敏感文档"
    await test_db.flush()
    return kb, item


async def _file_get(client, item_id, token):
    return await client.get(
        f"/api/v1/knowledge/items/{item_id}/file", params={"token": token}
    )


async def test_file_token_outsider_403(client, test_db, tmp_path):
    """无权限用户（非成员非审批提交人）持绑定 token → 403（密级/KB 成员校验不可绕过）"""
    kb, item = await _seed_item_with_file(test_db, tmp_path)
    token = create_file_access_token(str(OUTSIDER), str(item.id))
    resp = await _file_get(client, item.id, token)
    assert resp.status_code == 403
    assert "无法访问机密" in resp.json()["detail"] or "机密" in resp.json()["detail"]


async def test_file_token_member_allowed(client, test_db, tmp_path):
    """KB 成员 + 密级直访策略 → 持 token 放行"""
    kb, item = await _seed_item_with_file(test_db, tmp_path)
    token = create_file_access_token(str(MEMBER), str(item.id))
    resp = await _file_get(client, item.id, token)
    assert resp.status_code == 200, resp.text
    assert resp.text == "file-bytes-secret"


async def test_file_token_submitter_allowed(client, test_db, tmp_path):
    """审批提交人（非 KB 成员）持 token 放行——自己上传文档的审批电子流预览"""
    kb, item = await _seed_item_with_file(test_db, tmp_path)
    await _seed_approval(test_db, item, submitter_id=SUBMITTER)
    token = create_file_access_token(str(SUBMITTER), str(item.id))
    resp = await _file_get(client, item.id, token)
    assert resp.status_code == 200, resp.text
    assert resp.text == "file-bytes-secret"


async def test_file_token_mismatched_item_401(client, test_db, tmp_path):
    """token 绑定其他条目 → 401（防止"拿一个 token 下载任意文件"）"""
    kb, item = await _seed_item_with_file(test_db, tmp_path)
    other_item = KnowledgeItem(
        kb_id=kb.id, title="other", content="x", classification="internal"
    )
    test_db.add(other_item)
    await test_db.flush()
    token = create_file_access_token(str(MEMBER), str(other_item.id))
    resp = await _file_get(client, item.id, token)
    assert resp.status_code == 401


async def test_file_token_unbound_still_permission_gated(client, test_db, tmp_path):
    """未绑定 item_id 的通用 token：成员放行、无权限用户仍 403（条目级校验兜底）"""
    kb, item = await _seed_item_with_file(test_db, tmp_path)
    token = create_file_access_token(str(OUTSIDER))  # 无 item_id
    resp = await _file_get(client, item.id, token)
    assert resp.status_code == 403  # 无权限用户仍被拦截

    member_token = create_file_access_token(str(MEMBER))  # 无 item_id
    resp_ok = await _file_get(client, item.id, member_token)
    assert resp_ok.status_code == 200, resp_ok.text


# ==================== 3. 列表全文 content 权限（漏洞3） ====================

async def test_list_items_confidential_content_masked_for_outsider(client, test_db):
    """无权限用户：confidential 条目列表 content 为空 + permission_denied=True"""
    kb, item = await _seed_kb_item(test_db, allow_preview=False)
    resp = await _get(client, "/api/v1/knowledge/items", user_id=OUTSIDER)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]["items"][0]
    assert data["content"] == ""
    assert data["permission_denied"] is True


async def test_list_items_admin_full_content(client, test_db):
    """admin 列表返回全文 content，permission_denied=False"""
    kb, item = await _seed_kb_item(test_db, allow_preview=False)
    resp = await _get(client, "/api/v1/knowledge/items", user_id=OUTSIDER, role="admin")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]["items"][0]
    assert data["content"] == "机密全文内容-TOP-SECRET"
    assert data["permission_denied"] is False


async def test_list_items_member_policy_visible(client, test_db):
    """KB 成员 + 密级直访策略 → 列表返回全文"""
    kb, item = await _seed_kb_item(test_db, allow_preview=True)
    resp = await _get(client, "/api/v1/knowledge/items", user_id=MEMBER)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]["items"][0]
    assert data["content"] == "机密全文内容-TOP-SECRET"
    assert data["permission_denied"] is False


# ==================== 4. QA 对权限（漏洞4） ====================

async def _seed_qa(test_db, item, *, submitter_id=SUBMITTER):
    req = await _seed_approval(test_db, item, request_type="qa_pairs", submitter_id=submitter_id)
    qa = QAPair(
        knowledge_id=item.id,
        question="维护问题？",
        answer="机密答案-qa-secret",
        status="pending_review",
        approval_request_id=req.id,
    )
    test_db.add(qa)
    await test_db.flush()
    return qa


async def test_qa_update_outsider_forbidden(client, test_db):
    """无权限用户编辑 QA 对 → 403"""
    kb, item = await _seed_kb_item(test_db)
    qa = await _seed_qa(test_db, item)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OUTSIDER)
    try:
        resp = await client.put(
            f"/api/v1/knowledge/qa-pairs/{qa.id}", json={"answer": "hacked"}
        )
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_update_editor_allowed(client, test_db):
    """KB kb_editor 编辑 QA 对 → 放行"""
    kb, item = await _seed_kb_item(test_db)
    qa = await _seed_qa(test_db, item)
    app.dependency_overrides[get_current_user] = lambda: _ctx(EDITOR)
    try:
        resp = await client.put(
            f"/api/v1/knowledge/qa-pairs/{qa.id}", json={"answer": "updated"}
        )
        assert resp.status_code == 200, resp.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_delete_outsider_forbidden(client, test_db):
    """无权限用户删除 QA 对 → 403"""
    kb, item = await _seed_kb_item(test_db)
    qa = await _seed_qa(test_db, item)
    app.dependency_overrides[get_current_user] = lambda: _ctx(OUTSIDER)
    try:
        resp = await client.delete(f"/api/v1/knowledge/qa-pairs/{qa.id}")
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_delete_editor_allowed(client, test_db):
    """KB kb_editor 删除 pending QA 对 → 放行"""
    kb, item = await _seed_kb_item(test_db)
    qa = await _seed_qa(test_db, item)
    app.dependency_overrides[get_current_user] = lambda: _ctx(EDITOR)
    try:
        resp = await client.delete(f"/api/v1/knowledge/qa-pairs/{qa.id}")
        assert resp.status_code == 200, resp.text
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_qa_list_masked_for_outsider(client, test_db):
    """查看：无权限用户列表 confidential 条目 QA 对内容脱敏（question/answer 置空）"""
    kb, item = await _seed_kb_item(test_db, allow_preview=False)
    qa = await _seed_qa(test_db, item)
    resp = await _get(client, "/api/v1/knowledge/qa-pairs", user_id=OUTSIDER)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]["items"][0]
    assert data["question"] == ""
    assert data["answer"] == ""
    assert data["permission_denied"] is True
