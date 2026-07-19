"""rag/retriever.py 单元测试

覆盖：
- RRF 融合排序（多源结果合并 + 去重）
- 分数归一化
- 行号估算（含 QA chunk_index=-1 置 None）
- 空 results 返回空列表
- vector_search 复用 query_embedding（不重复 embed）
"""
import pytest

from app.rag.retriever import HybridRetriever


@pytest.fixture
def retriever():
    return HybridRetriever()


def test_rrf_fusion_merges_and_dedupes(retriever):
    """RRF 融合：同一 chunk_id 出现多次应去重并累加分数"""
    results = [
        {"chunk_id": "c1", "content": "doc1", "score": 0.9, "source": "vector"},
        {"chunk_id": "c2", "content": "doc2", "score": 5.0, "source": "keyword"},
        {"chunk_id": "c1", "content": "doc1", "score": 4.0, "source": "keyword"},  # 重复
    ]
    merged = retriever._rrf_fusion(results)
    # 去重后只剩 2 条
    assert len(merged) == 2
    # c1 在两个源中都出现，RRF 分数应更高，排第一
    assert merged[0]["chunk_id"] == "c1"
    assert merged[0]["rrf_score"] > merged[1]["rrf_score"]


def test_rrf_fusion_empty_results(retriever):
    """空 results 返回空列表"""
    assert retriever._rrf_fusion([]) == []
    assert retriever._rrf_fusion(None) == []


def test_normalize_scores_range_0_to_1(retriever):
    """归一化后 relevance_score 在 [0, 1]"""
    results = [
        {"rerank_score": 0.8},
        {"rerank_score": 0.4},
        {"rerank_score": 0.6},
    ]
    normalized = retriever._normalize_scores(results)
    scores = [r["relevance_score"] for r in normalized]
    assert min(scores) >= 0.0
    assert max(scores) <= 1.0
    # 最高分应为 1.0，最低分应为 0.0
    assert scores[0] == 1.0
    assert scores[1] == 0.0


def test_normalize_scores_empty_results(retriever):
    """空 results 归一化返回空列表"""
    assert retriever._normalize_scores([]) == []


def test_attach_line_numbers_normal_chunk(retriever):
    """正常 chunk_index 行号 = idx*25+1 ~ (idx+1)*25"""
    results = [{"chunk_index": 2}]
    out = retriever._attach_line_numbers(results)
    assert out[0]["start_line"] == 51  # 2*25+1
    assert out[0]["end_line"] == 75    # 3*25


def test_attach_line_numbers_qa_chunk(retriever):
    """QA chunk_index=-1 行号置 None"""
    results = [{"chunk_index": -1}]
    out = retriever._attach_line_numbers(results)
    assert out[0]["start_line"] is None
    assert out[0]["end_line"] is None


def test_attach_line_numbers_missing_chunk_index(retriever):
    """chunk_index 缺失时行号置 None"""
    results = [{}]
    out = retriever._attach_line_numbers(results)
    assert out[0]["start_line"] is None
    assert out[0]["end_line"] is None


async def test_vector_search_reuses_query_embedding(retriever, monkeypatch):
    """vector_search 复用传入的 query_embedding，不重复调用 embed_query"""
    # 跟踪 embed_query 调用次数
    call_count = {"n": 0}

    async def _fake_embed_query(query):
        call_count["n"] += 1
        return [0.1] * 1024

    async def _fake_load_model():
        return None

    # 模拟 embedding_manager._model 已加载
    class _FakeEmbMgr:
        _model = object()  # 非None 表示已加载

        async def load_model(self):
            return None

    fake_mgr = _FakeEmbMgr()
    monkeypatch.setattr("app.rag.embedding.embedding_manager", fake_mgr)
    monkeypatch.setattr(fake_mgr, "embed_query", _fake_embed_query)

    # mock milvus_client.search
    async def _fake_milvus_search(query_vector, top_k=10):
        return [{"chunk_id": "c1", "score": 0.9}]
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _fake_milvus_search)

    # 传入非空 query_embedding
    pre_computed_emb = [0.2] * 1024
    await retriever.vector_search("test query", top_k=5, query_embedding=pre_computed_emb)

    # 应该没有调用 embed_query（因为已传入 query_embedding）
    assert call_count["n"] == 0


async def test_vector_search_zero_embedding_returns_empty(retriever, monkeypatch):
    """零向量 query_embedding 跳过向量检索返回空列表"""
    async def _fake_load_model():
        return None

    class _FakeEmbMgr:
        _model = object()

        async def load_model(self):
            return None

    fake_mgr = _FakeEmbMgr()
    monkeypatch.setattr("app.rag.embedding.embedding_manager", fake_mgr)

    # 零向量
    zero_emb = [0.0] * 1024
    result = await retriever.vector_search("test", top_k=5, query_embedding=zero_emb)
    assert result == []
