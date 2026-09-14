"""审批 × 向量化 门禁 单元测试

覆盖需求：
1. 审批通过时条目为 parsed → item.status 仍为 parsed，审批请求为 approved
2. 审批通过时条目为 indexed → item.status == "approved"
3. 向量化完成后若存在已通过审批请求 → 把 indexed 补推进 approved
4. GET /approval/pending 与 /approval/history 返回 item_status
5. POST /knowledge/items/{id}/reprocess：有权限成功（返回 run_id）/ 无权限 403 / 条目不存在 404
"""
import contextlib
import uuid
from contextlib import contextmanager
from datetime import datetime

import pytest
from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.knowledge import (
    DocumentChunk,
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeItem,
)
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
SUPER_ADMIN = uuid.UUID("00000000-0000-0000-0000-000000000001")
SUBMITTER = uuid.UUID("10000000-0000-0000-0000-000000000001")
APPROVER = uuid.UUID("20000000-0000-0000-0000-000000000001")
EDITOR = uuid.UUID("30000000-0000-0000-0000-000000000001")
OUTSIDER = uuid.UUID("40000000-0000-0000-0000-000000000001")


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


@pytest.fixture(autouse=True)
def _no_celery_dispatch(monkeypatch):
    """审批端点内触发的 Celery 派发替换为 no-op，避免测试中连 broker"""
    monkeypatch.setattr("app.api.v1.approval._trigger_chunks_vectorization", lambda *a, **k: None)
    monkeypatch.setattr("app.api.v1.approval._trigger_graph_build", lambda *a, **k: None)


def _ctx(user_id: uuid.UUID, role: str = "user") -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(TENANT_ID),
        "username": f"u{user_id.hex[:8]}",
    }


def _super_admin_ctx() -> dict:
    return {"user_id": str(SUPER_ADMIN), "role": "super_admin", "tenant_id": None, "username": "admin"}


async def _seed_item(
    test_db,
    *,
    status: str = "parsed",
    file_path: str | None = "data/uploads/kb/item.txt",
    file_type: str | None = "txt",
):
    """建库 + 成员 + 审批流 + 知识条目；返回 (kb, item, workflow)"""
    test_db.add_all([
        User(id=SUBMITTER, tenant_id=TENANT_ID, username=f"sub-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=APPROVER, tenant_id=TENANT_ID, username=f"apr-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=EDITOR, tenant_id=TENANT_ID, username=f"edt-{uuid.uuid4().hex[:8]}", role="user", status="active"),
        User(id=OUTSIDER, tenant_id=TENANT_ID, username=f"out-{uuid.uuid4().hex[:8]}", role="user", status="active"),
    ])
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name=f"kb-{uuid.uuid4().hex[:8]}",
        default_classification="internal",
        max_classification="secret",
    )
    test_db.add(kb)
    await test_db.flush()
    test_db.add(KnowledgeBaseMember(
        kb_id=kb.id, user_id=EDITOR, role="kb_editor",
        granted_by=SUBMITTER, granted_at=datetime(2026, 1, 1),
    ))
    wf = ApprovalWorkflow(tenant_id=TENANT_ID, name="wf", steps=[], auto_rules={}, status="active")
    test_db.add(wf)
    item = KnowledgeItem(
        kb_id=kb.id,
        title=f"doc-{uuid.uuid4().hex[:8]}",
        classification="internal",
        content="content",
        status=status,
        file_path=file_path,
        file_type=file_type,
    )
    test_db.add(item)
    await test_db.flush()
    return kb, item, wf


async def _make_request(test_db, kb, item, wf, *, request_type: str = "knowledge_item", status: str = "pending"):
    req = ApprovalRequest(
        workflow_id=wf.id,
        knowledge_id=item.id,
        submitter_id=SUBMITTER,
        status=status,
        current_step=0,
        request_type=request_type,
        auto_check_result={},
        current_assignee_id=APPROVER,
    )
    test_db.add(req)
    await test_db.flush()
    return req


async def _approve(client, request_id, user_id):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(f"/api/v1/approval/{request_id}/approve", json={"comment": "ok"})
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _reprocess(client, item_id, user_id):
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id)
    try:
        return await client.post(f"/api/v1/knowledge/items/{item_id}/reprocess")
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1 / 2：审批通过按条目加工状态推进 ====================

async def test_approve_when_parsed_keeps_parsed(client, test_db, fake_session_factory):
    """条目为 parsed（向量化中）→ 不置 approved，审批请求仍为 approved"""
    kb, item, wf = await _seed_item(test_db, status="parsed")
    req = await _make_request(test_db, kb, item, wf)

    resp = await _approve(client, req.id, APPROVER)
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "approved"

    await test_db.refresh(item)
    await test_db.refresh(req)
    assert item.status == "parsed"      # 保持解析/向量化中，等 worker 推进
    assert req.status == "approved"     # 审批结果不变


async def test_approve_when_indexed_promotes_approved(client, test_db, fake_session_factory):
    """条目为 indexed（向量化完成）→ 置为 approved"""
    kb, item, wf = await _seed_item(test_db, status="indexed")
    req = await _make_request(test_db, kb, item, wf)

    resp = await _approve(client, req.id, APPROVER)
    assert resp.status_code == 200, resp.text

    await test_db.refresh(item)
    assert item.status == "approved"


async def test_approve_when_failed_keeps_failed(client, test_db, fake_session_factory):
    """条目为 failed → 保持不动（等用户重试），不抛异常"""
    kb, item, wf = await _seed_item(test_db, status="failed")
    req = await _make_request(test_db, kb, item, wf)

    resp = await _approve(client, req.id, APPROVER)
    assert resp.status_code == 200, resp.text

    await test_db.refresh(item)
    assert item.status == "failed"


async def test_approve_when_draft_not_touched_by_gating(client, test_db, fake_session_factory):
    """非受控状态（draft）走原有逻辑分支：门禁函数返回 False，不改变既有迁移行为"""
    from app.api.v1.approval import _promote_approved_if_indexed

    class _Item:
        status = "draft"
        id = uuid.uuid4()

    assert _promote_approved_if_indexed(_Item()) is False


# ==================== 3：向量化完成后补推进 approved ====================

class _FakeQuery:
    """同步会话 Query 替身：支持 filter/order_by 链式与 all/first"""
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSyncSession:
    """同步会话替身：db.get / db.query 按模型过滤"""
    def __init__(self, objects):
        self.objects = objects

    def get(self, model, pk):
        return next(
            (o for o in self.objects if isinstance(o, model) and getattr(o, "id", None) == pk),
            None,
        )

    def query(self, model):
        return _FakeQuery([o for o in self.objects if isinstance(o, model)])

    def commit(self):
        pass

    def close(self):
        pass


class _FakeEmbeddingManager:
    async def load_model(self):
        return None

    async def embed_texts(self, texts):
        return [[0.1] * 1024 for _ in texts]


def _patch_embed_env(monkeypatch, objects):
    """mock 向量化任务外部依赖（会话 / embedding / Milvus+ES 写入）"""
    import app.workers.embedding_task as et

    @contextmanager
    def _scope():
        yield _FakeSyncSession(objects)

    monkeypatch.setattr(et, "sync_session_scope", _scope)
    monkeypatch.setattr(et, "embedding_manager", _FakeEmbeddingManager())
    monkeypatch.setattr(et, "_mark_rebuild_done", lambda: None)
    monkeypatch.setattr(et, "delete_chunks_from_milvus", lambda *a, **k: None)
    monkeypatch.setattr(et, "upsert_chunks_to_milvus", lambda rows, collection=None: len(rows))
    monkeypatch.setattr(et, "index_chunks_to_es", lambda rows, index=None: len(rows))


def _build_sync_objects(*, with_approved_request: bool):
    kb_id = uuid.uuid4()
    item = KnowledgeItem(
        id=uuid.uuid4(), kb_id=kb_id, classification="internal", status="parsed",
        content_hash=None, vector_hash=None, extra_meta={},
        effective_at=None, expire_at=None,
    )
    kb = KnowledgeBase(id=kb_id, tenant_id=uuid.uuid4())
    chunk = DocumentChunk(id=uuid.uuid4(), knowledge_id=item.id, chunk_index=0, content="内容0")
    objects = [item, kb, chunk]
    if with_approved_request:
        objects.append(ApprovalRequest(
            knowledge_id=item.id, submitter_id=uuid.uuid4(),
            status="approved", request_type="knowledge_item", auto_check_result={},
        ))
    return item, objects


def test_embedding_completion_promotes_approved(monkeypatch):
    """存在已通过审批请求 → 向量化完成后 indexed 补推进 approved"""
    from app.workers.embedding_task import embed_chunks_task

    item, objects = _build_sync_objects(with_approved_request=True)
    _patch_embed_env(monkeypatch, objects)

    result = embed_chunks_task(str(item.id), force=True)
    assert result["status"] == "success"
    assert item.status == "approved"


def test_embedding_completion_keeps_indexed_without_approval(monkeypatch):
    """无已通过审批请求 → 向量化完成后停在 indexed"""
    from app.workers.embedding_task import embed_chunks_task

    item, objects = _build_sync_objects(with_approved_request=False)
    _patch_embed_env(monkeypatch, objects)

    result = embed_chunks_task(str(item.id), force=True)
    assert result["status"] == "success"
    assert item.status == "indexed"


# ==================== 4：审批列表返回 item_status ====================

async def _get_list(client, path):
    app.dependency_overrides[get_current_user] = lambda: _super_admin_ctx()
    try:
        return await client.get(path)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def test_pending_and_history_return_item_status(client, test_db, fake_session_factory):
    """/pending 与 /history 的 knowledge_item 返回条目状态，其它类型返回 null"""
    kb, item, wf = await _seed_item(test_db, status="indexed")

    pend_k = await _make_request(test_db, kb, item, wf, request_type="knowledge_item", status="pending")
    pend_d = await _make_request(test_db, kb, item, wf, request_type="document_access", status="pending")
    hist_k = await _make_request(test_db, kb, item, wf, request_type="knowledge_item", status="approved")
    hist_d = await _make_request(test_db, kb, item, wf, request_type="document_access", status="approved")

    resp = await _get_list(client, "/api/v1/approval/pending")
    assert resp.status_code == 200, resp.text
    by_id = {it["id"]: it for it in resp.json()["data"]["items"]}
    assert by_id[str(pend_k.id)]["item_status"] == "indexed"
    assert by_id[str(pend_d.id)]["item_status"] is None

    resp = await _get_list(client, "/api/v1/approval/history")
    assert resp.status_code == 200, resp.text
    by_id = {it["id"]: it for it in resp.json()["data"]["items"]}
    assert by_id[str(hist_k.id)]["item_status"] == "indexed"
    assert by_id[str(hist_d.id)]["item_status"] is None


# ==================== 5：重新解析（重试）接口 ====================

async def test_reprocess_success_returns_run_id(client, test_db, fake_session_factory, monkeypatch):
    """有权限（kb_editor）→ 返回 run_id/mode，且不修改 item.status"""
    from app.core.config import settings

    monkeypatch.setattr(settings, "GOVERNANCE_ENABLE", True)

    run_id = f"pl-{uuid.uuid4().hex[:16]}"

    async def _fake_dispatch(db, source_id, source_type="document", config=None,
                             classification=None, effective_at=None, expire_at=None, actor_id=None):
        return run_id

    monkeypatch.setattr("app.services.governance.dispatch_pipeline_publish", _fake_dispatch)

    kb, item, wf = await _seed_item(test_db, status="failed")
    resp = await _reprocess(client, item.id, EDITOR)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["item_id"] == str(item.id)
    assert data["mode"] == "governance"
    assert data["run_id"] == run_id

    await test_db.refresh(item)
    assert item.status == "failed"  # 状态由流水线/向量化后续推进，接口不直接修改


async def test_reprocess_forbidden_without_membership(client, test_db, fake_session_factory):
    """非 KB 成员 → 403"""
    kb, item, wf = await _seed_item(test_db, status="failed")
    resp = await _reprocess(client, item.id, OUTSIDER)
    assert resp.status_code == 403


async def test_reprocess_not_found(client, test_db, fake_session_factory):
    """条目不存在 → 404"""
    await _seed_item(test_db, status="failed")
    resp = await _reprocess(client, uuid.uuid4(), EDITOR)
    assert resp.status_code == 404


async def test_reprocess_missing_file_path_400(client, test_db, fake_session_factory):
    """无原文件路径 → 400"""
    kb, item, wf = await _seed_item(test_db, status="failed", file_path=None)
    resp = await _reprocess(client, item.id, EDITOR)
    assert resp.status_code == 400
