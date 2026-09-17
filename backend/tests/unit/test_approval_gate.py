"""Task 5 审批后门禁 单元测试

覆盖：
- 未审批条目 POST /governance/pipelines → 400（仅已审批可触发加工/QA 生成）
- 未审批条目 POST /knowledge/items/{id}/qa-pairs/generate → 400
- 已审批（approved）条目两接口放行（create_pipeline 200 / generate_qa_pairs 200）
"""
import uuid

from sqlalchemy import select

from app.api.v1 import governance as gov_api
from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem, QAPair
from app.models.user import User

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")
SUPER = uuid.UUID("40000000-0000-0000-0000-000000000004")

SUPER_CTX = {
    "user_id": str(SUPER),
    "role": "super_admin",
    "tenant_id": None,
    "username": "super",
}


async def _seed_item(test_db, *, status: str = "draft", content: str = "这是足够长的测试内容，用于问答对生成。") -> uuid.UUID:
    """种子 Tenant + 用户 + KB + 条目，返回 item_id"""
    test_db.add(User(id=SUPER, tenant_id=TENANT_ID, username=f"super-{uuid.uuid4().hex[:8]}", role="super_admin", status="active"))
    kb = KnowledgeBase(tenant_id=TENANT_ID, name=f"kb-{uuid.uuid4().hex[:8]}", default_classification="internal")
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title=f"doc-{uuid.uuid4().hex[:8]}", content=content, status=status)
    test_db.add(item)
    await test_db.flush()
    # 预置切片，供 generate_qa_pairs 正常走生成流程
    test_db.add(DocumentChunk(knowledge_id=item.id, chunk_index=0, content=content))
    await test_db.flush()
    return item.id


async def _call(client, method: str, url: str, json=None):
    app.dependency_overrides[get_current_user] = lambda: SUPER_CTX
    try:
        return await client.request(method, url, json=json)
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 1. create_pipeline 门禁 ====================

async def test_create_pipeline_rejects_unapproved_item(client, test_db):
    """未审批（pending_review）条目 → 400 门禁拒绝"""
    item_id = await _seed_item(test_db, status="pending_review")
    resp = await _call(client, "POST", "/api/v1/governance/pipelines", json={
        "source_id": str(item_id),
        "source_type": "document",
        "config": {},
    })
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "仅已审批（approved）知识条目可触发加工/QA 生成"


async def test_create_pipeline_rejects_draft_item(client, test_db):
    """草稿（draft）条目 → 400 门禁拒绝"""
    item_id = await _seed_item(test_db, status="draft")
    resp = await _call(client, "POST", "/api/v1/governance/pipelines", json={
        "source_id": str(item_id),
        "source_type": "document",
        "config": {},
    })
    assert resp.status_code == 400, resp.text


async def test_create_pipeline_allows_approved_item(client, test_db, monkeypatch):
    """已审批（approved）条目 → 200 放行并派发管线任务"""
    dispatched: list = []
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline", lambda sid, st, cfg, rid: dispatched.append(rid))
    item_id = await _seed_item(test_db, status="approved")
    resp = await _call(client, "POST", "/api/v1/governance/pipelines", json={
        "source_id": str(item_id),
        "source_type": "document",
        "config": {},
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["run_id"].startswith("pl-")
    assert len(dispatched) == 1


# ==================== 2. generate_qa_pairs 门禁 ====================

async def test_generate_qa_rejects_unapproved_item(client, test_db):
    """未审批（draft）条目 → 400 门禁拒绝"""
    item_id = await _seed_item(test_db, status="draft")
    resp = await _call(client, "POST", f"/api/v1/knowledge/items/{item_id}/qa-pairs/generate")
    assert resp.status_code == 400, resp.text
    assert resp.json()["detail"] == "仅已审批（approved）知识条目可生成问答对"


async def test_generate_qa_allows_approved_item(client, test_db, monkeypatch):
    """已审批（approved）条目 → 200 放行并生成 QA 对（提交审批流）"""
    async def _fake_generate(chunk, metadata=None):
        return [{"question": "测试问题是什么？", "answer": "测试答案内容足够长以通过校验。", "qa_type": "factual", "quality_score": 0.8}]
    monkeypatch.setattr("app.rag.qa_generator.qa_generator.generate_qa_pairs", _fake_generate)
    item_id = await _seed_item(test_db, status="approved")
    resp = await _call(client, "POST", f"/api/v1/knowledge/items/{item_id}/qa-pairs/generate")
    assert resp.status_code == 200, resp.text
    # QA 对已落库并挂接审批流
    qa = (await test_db.execute(
        select(QAPair).where(QAPair.knowledge_id == item_id)
    )).scalars().first()
    assert qa is not None and qa.status == "pending_review"
