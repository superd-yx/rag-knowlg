"""embed_chunks_task「已向量化跳过」分支补质量刷新 测试"""
import uuid
from contextlib import contextmanager

from app.models.knowledge import DocumentChunk, KnowledgeItem
from tests.unit.test_governance_helpers import FakeSession


def test_embed_skip_branch_refreshes_quality(monkeypatch):
    from app.workers.embedding_task import embed_chunks_task

    item = KnowledgeItem(
        id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        title="已向量化条目",
        content="内容",
        classification="internal",
        status="approved",
        content_hash="h1",
        vector_hash="h1",
    )
    session = FakeSession()
    session.add(item)
    session.add(DocumentChunk(knowledge_id=item.id, chunk_index=0, content="切片内容"))

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr("app.workers.embedding_task.sync_session_scope", _scope)
    calls: list = []

    def _fake_eval(kid):
        calls.append(kid)

    monkeypatch.setattr("app.services.doc_quality.evaluate_document_quality_sync", _fake_eval)

    result = embed_chunks_task(str(item.id))

    assert result["status"] == "skipped"
    assert result["reason"] == "content_unchanged"
    assert calls == [item.id]
