"""P0-03 检索链 / P0-04 问答级推理链审计 测试

覆盖：
- retriever.chain_trace：检索链结构（question→route→recall→fusion→rerank）与结果完整字段
- retriever._enrich_content：回查补 version / item_id（命中文档(版本)）
- chat._build_qa_record_payload / _write_qa_record_async：QARecord 写入
- _TraceCollector.flush：chain_trace 落库 chat_traces（仅 rag_retrieval 节点）
- API：GET /api/v1/analytics/qa-records（列表过滤）与 /qa-records/{id}（详情回溯）+ 租户隔离
"""
import contextlib
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from app.api.v1.chat import (
    _TraceCollector,
    _build_qa_record_payload,
    _write_qa_record_async,
)
from app.core.security import get_current_user
from app.main import app
from app.models.analytics import QARecord
from app.models.chat import ChatTrace
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User
from app.rag.retriever import HybridRetriever

SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000500")
TENANT_OTHER = uuid.UUID("00000000-0000-0000-0000-000000000100")
USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")


@pytest.fixture
def retriever():
    return HybridRetriever()


# ==================== P0-03: 检索链 chain_trace 与结果完整字段 ====================

async def _setup_retrieve_mocks(retriever, monkeypatch, milvus_result, es_result):
    """公共 mock：关闭 reranker/graph，mock 搜索/embedding/enrich/title"""
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_GRAPH", False)
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search",
                        lambda *a, **k: milvus_result)
    monkeypatch.setattr("app.rag.es_client.es_client.search",
                        lambda *a, **k: es_result)
    monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query",
                        AsyncMock(return_value=[0.1] * 1024))
    monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
    monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))
    monkeypatch.setattr(retriever, "_title_entity_search", AsyncMock(return_value=[]))


async def test_retriever_chain_trace_structure(retriever, monkeypatch):
    """retrieve() 后 chain_trace 携带 question/route/recall(明细)/fusion/rerank 结构"""
    await _setup_retrieve_mocks(
        retriever, monkeypatch,
        milvus_result=[{"chunk_id": "c1", "score": 0.9, "source": "vector"}],
        es_result=[{"chunk_id": "c2", "content": "x", "score": 5.0, "source": "keyword"}],
    )
    results = await retriever.retrieve("SMT 贴片机维护", top_k=5, query_embedding=[0.1] * 1024)
    assert results

    ct = retriever.chain_trace
    assert ct["question"] == "SMT 贴片机维护"
    assert ct["route"] == "hybrid"
    assert ct["fusion"] == "rrf"
    assert ct["generation"] is None  # 生成阶段由 chat.py 补齐

    sources = {r["source"]: r for r in ct["recall"]}
    assert set(sources) == {"vector", "keyword", "graph"}
    assert sources["vector"]["status"] == "success"
    assert sources["vector"]["count"] == 1
    assert sources["keyword"]["status"] == "success"
    assert sources["keyword"]["count"] == 1
    assert sources["graph"]["status"] == "skipped"
    assert ct["rerank"]["enabled"] is False
    assert ct["rerank"]["count"] == 0


async def test_retriever_chain_trace_built_on_empty_recall(retriever, monkeypatch):
    """无召回时仍构建检索链（recall 明细保留，便于审计展示"检索了但没命中"）"""
    await _setup_retrieve_mocks(retriever, monkeypatch, milvus_result=[], es_result=[])
    results = await retriever.retrieve("不存在的设备", top_k=5, query_embedding=[0.1] * 1024)
    assert results == []
    ct = retriever.chain_trace
    assert ct["route"] == "hybrid"
    assert {r["source"] for r in ct["recall"]} == {"vector", "keyword", "graph"}


async def test_retrieve_results_carry_complete_fields(retriever, monkeypatch):
    """最终结果携带 chunk_id/content(原文快照)/version/item_id/行号/source/relevance_score"""
    await _setup_retrieve_mocks(
        retriever, monkeypatch,
        milvus_result=[{"chunk_id": "c1", "score": 0.9, "source": "vector"}],
        es_result=[],
    )
    results = await retriever.retrieve("SMT 维护", top_k=5, query_embedding=[0.1] * 1024)
    assert results
    for r in results:
        assert "chunk_id" in r
        assert "content" in r
        assert "title" in r
        assert "version" in r
        assert "item_id" in r
        assert "start_line" in r
        assert "end_line" in r
        assert "source" in r
        assert "relevance_score" in r


@pytest.mark.integration
async def test_enrich_content_adds_version_and_item_id(test_db, test_engine, monkeypatch):
    """_enrich_content 回查 PG 时补 version（知识项当前版本）与 item_id"""
    test_db.add(Tenant(id=TENANT_ID, name="测试租户_qa", code="test_qa"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="qa_user",
                     display_name="QA用户", role="user", status="active", hashed_password="x"))
    kb = KnowledgeBase(tenant_id=TENANT_ID, name="QA审计知识库", created_by=USER_ID)
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title="SMT 贴片机维护规程", content="内容", version=5)
    test_db.add(item)
    await test_db.flush()
    chunk = DocumentChunk(knowledge_id=item.id, chunk_index=0,
                          content="SMT 贴片机维护步骤：……", token_count=64)
    test_db.add(chunk)
    await test_db.commit()

    # 让函数内的 async_session_factory 指向测试引擎（yield 同一 test_db 会话，
    # 保证 SQLite 内存库跨连接可见已 seed 数据）
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)

    retriever_inst = HybridRetriever()
    out = await retriever_inst._enrich_content([
        {"chunk_id": str(chunk.id), "source": "vector"},
    ])
    assert out[0]["content"] == "SMT 贴片机维护步骤：……"
    assert out[0]["title"] == "SMT 贴片机维护规程"
    assert out[0]["version"] == 5
    assert out[0]["item_id"] == str(item.id)


# ==================== P0-04: QARecord payload 构建与写入 ====================

def _sample_sources():
    return [
        {
            "title": "SMT 贴片机维护规程",
            "chunk_id": "chunk-a",
            "content": "维护步骤一：断电……" * 10,
            "chunk_index": 0,
            "relevance_score": 0.92,
            "start_line": 1,
            "end_line": 12,
            "source": "vector",
            "item_id": "item-1",
            "version": 5,
            "kb_id": "kb-1",
        },
        {
            "title": "SMT 贴片机维护规程",  # 同一文档的不同 chunk
            "chunk_id": "chunk-b",
            "content": "维护步骤二：润滑……",
            "chunk_index": 1,
            "relevance_score": 0.80,
            "start_line": 13,
            "end_line": 24,
            "source": "keyword",
            "item_id": "item-1",
            "version": 5,
            "kb_id": "kb-1",
        },
    ]


def test_build_qa_record_payload_fields_and_dedup():
    """payload 含提问人/问题/路由/命中文档(去重+版本)/命中段落/答案/证据链/chain_trace"""
    chain = {
        "question": "SMT 怎么维护",
        "route": "hybrid",
        "recall": [{"source": "vector", "count": 2, "status": "success", "duration_ms": 30}],
        "fusion": "rrf",
        "rerank": {"enabled": False, "count": 0, "status": "skipped"},
        "generation": {"model": "gpt-4", "duration_ms": 800, "status": "success"},
    }
    payload = _build_qa_record_payload(
        session_id=uuid.uuid4(),
        message_id="00000000-0000-0000-0000-000000000099",
        tenant_id=TENANT_ID,
        user_id="00000000-0000-0000-0000-000000000501",
        question="SMT 怎么维护",
        intent_route="knowledge_qa",
        answer="按规程断电后润滑",
        sources=_sample_sources(),
        chain_trace=chain,
    )
    assert payload["intent_route"] == "knowledge_qa"
    assert payload["answer"] == "按规程断电后润滑"
    # 命中文档按 item_id+title 去重（同一文档两个 chunk 只算一条）
    assert len(payload["hit_documents"]) == 1
    assert payload["hit_documents"][0] == {"item_id": "item-1", "title": "SMT 贴片机维护规程", "version": 5}
    # 命中段落两条，均带高亮行号/来源/相关度
    assert len(payload["hit_chunks"]) == 2
    assert payload["hit_chunks"][0]["start_line"] == 1
    assert payload["hit_chunks"][0]["end_line"] == 12
    assert payload["hit_chunks"][0]["source"] == "vector"
    # 证据链引用与 chain_trace 全量
    assert len(payload["citations"]) == 2
    assert payload["chain_trace"]["generation"]["status"] == "success"
    # UUID 转换
    assert isinstance(payload["user_id"], uuid.UUID)
    assert isinstance(payload["message_id"], uuid.UUID)


@pytest.mark.integration
async def test_write_qa_record_async_persists(test_db, test_engine, monkeypatch):
    """_write_qa_record_async 写入 QARecord（含 user_name 回查）"""
    test_db.add(Tenant(id=TENANT_ID, name="测试租户_qa", code="test_qa"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="qa_user",
                     display_name="QA用户", role="user", status="active", hashed_password="x"))
    await test_db.commit()

    # yield 同一 test_db 会话，保证 SQLite 内存库跨连接可见已 seed 数据
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)

    payload = _build_qa_record_payload(
        session_id=uuid.uuid4(),
        message_id=uuid.uuid4(),
        tenant_id=TENANT_ID,
        user_id=str(USER_ID),
        question="SMT 怎么维护",
        intent_route="knowledge_qa",
        answer="按规程断电后润滑",
        sources=_sample_sources(),
        chain_trace={"question": "SMT 怎么维护", "route": "hybrid", "recall": [], "fusion": "rrf",
                     "rerank": {"enabled": False, "count": 0}, "generation": None},
    )
    await _write_qa_record_async(payload)

    row = (await test_db.execute(select(QARecord))).scalars().first()
    assert row is not None
    assert row.question == "SMT 怎么维护"
    assert row.intent_route == "knowledge_qa"
    assert row.answer == "按规程断电后润滑"
    assert row.user_name == "QA用户"  # 异步回查 users 表补齐
    assert row.hit_documents[0]["version"] == 5
    assert row.chain_trace["route"] == "hybrid"
    assert row.retention_hold is False


@pytest.mark.integration
async def test_trace_flush_writes_chain_trace_on_rag_node(test_db, test_engine, monkeypatch):
    """chain_trace 仅写在 rag_retrieval 节点上（ChatTrace 落库）"""
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)

    trace = _TraceCollector(session_id=uuid.uuid4(), tenant_id=None, user_id=USER_ID)
    trace.chain_trace = {
        "question": "SMT 怎么维护", "route": "hybrid",
        "recall": [{"source": "vector", "count": 1, "status": "success", "duration_ms": 10}],
        "fusion": "rrf",
        "rerank": {"enabled": False, "count": 0, "status": "skipped"},
        "generation": None,
    }
    await trace.record("rag_retrieval", "success", duration_ms=20)
    await trace.record("llm_generate", "success", duration_ms=30)
    await trace.flush()

    rows = (await test_db.execute(select(ChatTrace))).scalars().all()
    assert len(rows) == 2
    rag_row = next(r for r in rows if r.node_name == "rag_retrieval")
    llm_row = next(r for r in rows if r.node_name == "llm_generate")
    assert rag_row.chain_trace["question"] == "SMT 怎么维护"
    assert rag_row.chain_trace["recall"][0]["source"] == "vector"
    assert llm_row.chain_trace is None  # 仅汇总节点携带，避免全量复制


# ==================== P0-04: 查询接口 ====================

async def _seed_qa_records(test_db, count: int = 2) -> list[uuid.UUID]:
    ids = []
    for i in range(count):
        rec = QARecord(
            tenant_id=TENANT_ID,
            user_id=USER_ID,
            user_name="QA用户",
            question=f"SMT 维护问题 {i}",
            intent_route="knowledge_qa",
            hit_documents=[{"item_id": "item-1", "title": "SMT 维护规程", "version": 5}],
            hit_chunks=[{"chunk_id": "chunk-a", "paragraph": "维护步骤", "start_line": 1,
                         "end_line": 12, "source": "vector", "relevance_score": 0.9}],
            answer=f"回答 {i}",
            citations=[{"chunk_id": "chunk-a", "title": "SMT 维护规程", "start_line": 1,
                        "end_line": 12, "source": "vector", "relevance_score": 0.9, "version": 5}],
            chain_trace={"question": f"SMT 维护问题 {i}", "route": "hybrid", "recall": [],
                         "fusion": "rrf", "rerank": {"enabled": False, "count": 0},
                         "generation": {"model": "gpt-4", "duration_ms": 100, "status": "success"}},
        )
        test_db.add(rec)
        await test_db.flush()
        ids.append(rec.id)
    await test_db.commit()
    return ids


@pytest.mark.integration
async def test_qa_record_api_list_filters(client, test_db):
    """列表接口：按关键词过滤 + 分页 + 返回命中文档(版本)"""
    await _seed_qa_records(test_db)
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.get("/api/v1/analytics/qa-records")
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["total"] == 2
        assert len(data["items"]) == 2
        item = data["items"][0]
        assert item["question"].startswith("SMT 维护问题")
        assert item["user_name"] == "QA用户"
        assert item["hit_documents"][0]["version"] == 5
        assert item["intent_route"] == "knowledge_qa"
        assert item["created_at"] is not None

        # 关键词过滤
        resp_kw = await client.get("/api/v1/analytics/qa-records", params={"keyword": "维护问题 1"})
        assert resp_kw.status_code == 200
        assert resp_kw.json()["data"]["total"] == 1

        # 分页 page_size=1
        resp_pg = await client.get("/api/v1/analytics/qa-records", params={"page": 1, "page_size": 1})
        assert resp_pg.status_code == 200
        assert len(resp_pg.json()["data"]["items"]) == 1
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.integration
async def test_qa_record_api_detail_full_trace(client, test_db):
    """详情接口：返回完整回溯链路（问题→路由→命中文档→段落→答案→证据链→chain_trace）"""
    ids = await _seed_qa_records(test_db)
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.get(f"/api/v1/analytics/qa-records/{ids[0]}")
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["question"] == "SMT 维护问题 0"
        assert data["intent_route"] == "knowledge_qa"
        assert data["hit_documents"] == [{"item_id": "item-1", "title": "SMT 维护规程", "version": 5}]
        assert data["hit_chunks"][0]["start_line"] == 1
        assert data["answer"] == "回答 0"
        assert data["citations"][0]["chunk_id"] == "chunk-a"
        assert data["chain_trace"]["generation"]["status"] == "success"
        assert data["retention_hold"] is False

        # 不存在 → 404
        resp_404 = await client.get(f"/api/v1/analytics/qa-records/{uuid.uuid4()}")
        assert resp_404.status_code == 404
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.integration
async def test_qa_record_api_tenant_isolation(client, test_db):
    """租户隔离：其他租户用户看不到本租户记录（列表为空、详情 404）"""
    await _seed_qa_records(test_db)
    other_user = {
        "user_id": "00000000-0000-0000-0000-000000000002",
        "role": "user",
        "tenant_id": str(TENANT_OTHER),
    }
    app.dependency_overrides[get_current_user] = lambda: other_user
    try:
        resp = await client.get("/api/v1/analytics/qa-records")
        assert resp.status_code == 200
        assert resp.json()["data"]["total"] == 0
    finally:
        app.dependency_overrides.pop(get_current_user, None)
