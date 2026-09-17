"""Task 4 删除权限管控 单元测试

覆盖：
- 只读用户（kb_viewer）删 KB → 403（delete_knowledge_base 权限升级为 kb_admin）
- kb_editor 删 QA → 403（QA 删除权限收紧，editor 不再具备删除权）
- 高密级 KB（max_classification=secret / allow_secret_preview=True）删除 → 生成 pending 的
  kb_deletion 审批，KB 置 pending_deletion，返回 needs_approval
- 非高密级 KB 直接物理删除
- 已审批条目 / confidential 草稿条目删除 → knowledge_deletion 审批；internal 草稿直接删除
- 已审批 QA / confidential 条目 QA 删除 → qa_deletion 审批
- kb_deletion 审批通过 → 物理删除 KB 及其条目/QA/切片/成员（保留审批历史）
"""
import uuid
from datetime import datetime

from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeItem,
    QAPair,
)
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
KB_ADMIN = uuid.UUID("10000000-0000-0000-0000-000000000001")
KB_EDITOR = uuid.UUID("20000000-0000-0000-0000-000000000002")
VIEWER = uuid.UUID("30000000-0000-0000-0000-000000000003")
SUPER = uuid.UUID("40000000-0000-0000-0000-000000000004")


def _ctx(user_id: uuid.UUID, role: str = "user") -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(TENANT_ID),
        "username": f"u{user_id.hex[:8]}",
    }


def _super_ctx() -> dict:
    return {"user_id": str(SUPER), "role": "super_admin", "tenant_id": None, "username": "super"}


async def _seed_kb(
    test_db,
    *,
    max_classification: str = "internal",
    allow_secret_preview: bool = False,
    item_classification: str = "internal",
    item_status: str = "draft",
    with_qa: bool = False,
    qa_status: str = "approved",
):
    """建用户 + KB + 成员（kb_admin/kb_editor/kb_viewer）+ 条目（可选 QA/切片）；返回 (kb, item, qa)"""
    users = [
        User(id=KB_ADMIN, tenant_id=TENANT_ID, username=f"admin-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=KB_EDITOR, tenant_id=TENANT_ID, username=f"editor-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=VIEWER, tenant_id=TENANT_ID, username=f"viewer-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=SUPER, tenant_id=TENANT_ID, username=f"super-{uuid.uuid4().hex[:8]}", role="super_admin", status="active"),
    ]
    test_db.add_all(users)
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal",
        max_classification=max_classification,
        allow_secret_preview=allow_secret_preview,
    )
    test_db.add(kb)
    await test_db.flush()
    test_db.add_all([
        KnowledgeBaseMember(kb_id=kb.id, user_id=KB_ADMIN, role="kb_admin", granted_by=KB_ADMIN, granted_at=datetime(2026, 1, 1)),
        KnowledgeBaseMember(kb_id=kb.id, user_id=KB_EDITOR, role="kb_editor", granted_by=KB_ADMIN, granted_at=datetime(2026, 1, 1)),
        KnowledgeBaseMember(kb_id=kb.id, user_id=VIEWER, role="kb_viewer", granted_by=KB_ADMIN, granted_at=datetime(2026, 1, 1)),
    ])
    item = KnowledgeItem(
        kb_id=kb.id,
        title=f"doc-{uuid.uuid4().hex[:8]}",
        content="content",
        classification=item_classification,
        status=item_status,
    )
    test_db.add(item)
    await test_db.flush()
    test_db.add(DocumentChunk(knowledge_id=item.id, chunk_index=0, content="chunk-content"))
    qa = None
    if with_qa:
        qa = QAPair(
            knowledge_id=item.id,
            question=f"q-{uuid.uuid4().hex[:8]}",
            answer="answer",
            qa_type="manual",
            status=qa_status,
            quality_score=0.9,
        )
        test_db.add(qa)
        await test_db.flush()
    return kb, item, qa


async def _call(client, method: str, url: str, user_ctx: dict, json=None):
    app.dependency_overrides[get_current_user] = lambda: user_ctx
    try:
        resp = await client.request(method, url, json=json)
        return resp
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _row(test_db, model, **filters):
    return (await test_db.execute(
        select(model).where(*[getattr(model, k) == v for k, v in filters.items()])
    )).scalar_one_or_none()


# ==================== 1. 权限收紧：只读/editor 不可删除 ====================

async def test_viewer_delete_kb_403(client, test_db):
    """只读用户（kb_viewer）删 KB → 403，KB 仍在"""
    kb, _, _ = await _seed_kb(test_db)
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(VIEWER))
    assert resp.status_code == 403, resp.text
    assert await _row(test_db, KnowledgeBase, id=kb.id) is not None


async def test_editor_delete_qa_403(client, test_db):
    """kb_editor 删 QA → 403（删除权限收紧：仅 kb_admin / 全局 admin）"""
    _, item, qa = await _seed_kb(test_db, with_qa=True)
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/qa-pairs/{qa.id}", _ctx(KB_EDITOR))
    assert resp.status_code == 403, resp.text
    assert await _row(test_db, QAPair, id=qa.id) is not None


# ==================== 2. 高密级 KB 删除 → kb_deletion 审批 ====================

async def test_high_classification_kb_delete_creates_approval(client, test_db):
    """max_classification=secret 的 KB 删除 → needs_approval + pending_deletion + kb_deletion 请求"""
    kb, _, _ = await _seed_kb(test_db, max_classification="secret")
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["needs_approval"] is True
    assert data["approval_request_id"]
    assert (await _row(test_db, KnowledgeBase, id=kb.id)).status == "pending_deletion"
    req = await _row(test_db, ApprovalRequest, id=uuid.UUID(data["approval_request_id"]))
    assert req is not None and req.request_type == "kb_deletion" and req.status == "pending"
    assert req.kb_id == kb.id
    # 幂等：再次删除复用同一 pending 请求
    resp2 = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(KB_ADMIN))
    assert resp2.json()["data"]["approval_request_id"] == data["approval_request_id"]


async def test_allow_secret_preview_kb_delete_creates_approval(client, test_db):
    """allow_secret_preview=True 的 KB 删除 → 同样需审批"""
    kb, _, _ = await _seed_kb(test_db, allow_secret_preview=True)
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["needs_approval"] is True
    assert (await _row(test_db, KnowledgeBase, id=kb.id)).status == "pending_deletion"


async def test_non_high_classification_kb_direct_delete(client, test_db):
    """internal KB（无绝密直访策略）删除 → 直接物理删除"""
    kb, item, _ = await _seed_kb(test_db, with_qa=True)
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert await _row(test_db, KnowledgeBase, id=kb.id) is None
    assert await _row(test_db, KnowledgeItem, id=item.id) is None


# ==================== 3. 条目删除审批条件扩展 ====================

async def test_approved_item_delete_requires_approval(client, test_db):
    """已审批（approved）条目删除 → knowledge_deletion 审批"""
    kb, item, _ = await _seed_kb(test_db, item_status="approved")
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/items/{item.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["needs_approval"] is True
    assert (await _row(test_db, KnowledgeItem, id=item.id)).status == "pending_deletion"
    req = await _row(test_db, ApprovalRequest, knowledge_id=item.id, request_type="knowledge_deletion")
    assert req is not None and req.status == "pending"


async def test_confidential_draft_item_delete_requires_approval(client, test_db):
    """confidential 条目（即使 draft）删除 → 需审批"""
    kb, item, _ = await _seed_kb(test_db, item_classification="confidential", item_status="draft")
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/items/{item.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["needs_approval"] is True
    assert (await _row(test_db, KnowledgeItem, id=item.id)).status == "pending_deletion"


async def test_internal_draft_item_direct_delete(client, test_db):
    """internal 草稿条目删除 → 直接删除"""
    kb, item, _ = await _seed_kb(test_db)
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/items/{item.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert await _row(test_db, KnowledgeItem, id=item.id) is None


# ==================== 4. QA 删除审批条件 ====================

async def test_approved_qa_delete_requires_approval(client, test_db):
    """已审批（approved）QA 删除 → qa_deletion 审批"""
    _, item, qa = await _seed_kb(test_db, with_qa=True, qa_status="approved")
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/qa-pairs/{qa.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["needs_approval"] is True
    assert (await _row(test_db, QAPair, id=qa.id)).status == "pending_deletion"
    req = await _row(test_db, ApprovalRequest, request_type="qa_deletion", status="pending")
    assert req is not None


async def test_confidential_item_qa_delete_requires_approval(client, test_db):
    """confidential 条目下的 QA（pending_review 未审批）删除 → 需审批"""
    _, item, qa = await _seed_kb(
        test_db, item_classification="confidential", with_qa=True, qa_status="pending_review"
    )
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/qa-pairs/{qa.id}", _ctx(KB_ADMIN))
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["needs_approval"] is True
    assert (await _row(test_db, QAPair, id=qa.id)).status == "pending_deletion"


# ==================== 5. kb_deletion 审批通过 → 物理删除 ====================

async def test_kb_deletion_approval_physically_deletes(client, test_db):
    """kb_deletion 审批通过后：KB/条目/QA/切片/成员全部物理删除，审批历史保留"""
    kb, item, qa = await _seed_kb(
        test_db,
        max_classification="secret",
        item_status="approved",
        with_qa=True,
        qa_status="approved",
    )
    resp = await _call(client, "DELETE", f"/api/v1/knowledge/bases/{kb.id}", _ctx(KB_ADMIN))
    request_id = uuid.UUID(resp.json()["data"]["approval_request_id"])

    approve_resp = await _call(
        client, "POST", f"/api/v1/approval/{request_id}/approve", _super_ctx(), json={"comment": "ok"}
    )
    assert approve_resp.status_code == 200, approve_resp.text
    assert "知识库已删除" in approve_resp.json()["message"]

    # 物理删除断言
    assert await _row(test_db, KnowledgeBase, id=kb.id) is None
    assert await _row(test_db, KnowledgeItem, id=item.id) is None
    assert await _row(test_db, QAPair, id=qa.id) is None
    assert await _row(test_db, DocumentChunk, knowledge_id=item.id) is None
    assert await _row(test_db, KnowledgeBaseMember, kb_id=kb.id) is None
    # 审批历史保留（kb_id 已解除引用，避免悬空外键）
    req = await _row(test_db, ApprovalRequest, id=request_id)
    assert req is not None and req.status == "approved" and req.kb_id is None
