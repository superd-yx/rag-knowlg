"""RAG 检索器测试

验证 HybridRetriever.vector_search 在传入 query_embedding 时跳过重复 embedding，
未传入时调用 embed_query，以及零向量的边界处理。
"""
from unittest.mock import AsyncMock, MagicMock
import pytest


@pytest.mark.asyncio
async def test_vector_search_with_query_embedding_skips_embed(monkeypatch):
    """传入 query_embedding：embed_query 不应被调用"""
    from app.rag.retriever import HybridRetriever

    # 用带调用计数的 AsyncMock 覆盖 conftest 的全局 mock
    embed_mock = AsyncMock(return_value=[0.1] * 1024)
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager.embed_query", embed_mock
    )
    # mock load_model 避免真实加载
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager._model", MagicMock()
    )
    # mock milvus search
    milvus_search_mock = MagicMock(return_value=[{"chunk_id": "c1", "score": 0.9}])
    monkeypatch.setattr(
        "app.rag.milvus_client.milvus_client.search", milvus_search_mock
    )

    retriever = HybridRetriever()
    result = await retriever.vector_search(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024
    )

    assert isinstance(result, list)
    embed_mock.assert_not_awaited()  # 关键断言：未调用 embed_query


@pytest.mark.asyncio
async def test_vector_search_without_query_embedding_calls_embed(monkeypatch):
    """不传 query_embedding：embed_query 应被调用 1 次"""
    from app.rag.retriever import HybridRetriever

    embed_mock = AsyncMock(return_value=[0.1] * 1024)
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager.embed_query", embed_mock
    )
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager._model", MagicMock()
    )
    milvus_search_mock = MagicMock(return_value=[{"chunk_id": "c1", "score": 0.9}])
    monkeypatch.setattr(
        "app.rag.milvus_client.milvus_client.search", milvus_search_mock
    )

    retriever = HybridRetriever()
    result = await retriever.vector_search("测试查询", top_k=5)

    assert isinstance(result, list)
    embed_mock.assert_awaited_once()  # 关键断言：调用 1 次
    milvus_search_mock.assert_called_once()


@pytest.mark.asyncio
async def test_vector_search_with_zero_embedding_returns_empty(monkeypatch):
    """传入全零 embedding：直接返回空列表，不调用 milvus"""
    from app.rag.retriever import HybridRetriever

    embed_mock = AsyncMock(return_value=[0.1] * 1024)
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager.embed_query", embed_mock
    )
    monkeypatch.setattr(
        "app.rag.embedding.embedding_manager._model", MagicMock()
    )
    milvus_search_mock = MagicMock(return_value=[{"chunk_id": "c1", "score": 0.9}])
    monkeypatch.setattr(
        "app.rag.milvus_client.milvus_client.search", milvus_search_mock
    )

    retriever = HybridRetriever()
    # 全零 embedding（模拟模型未加载场景）
    result = await retriever.vector_search(
        "测试查询", top_k=5, query_embedding=[0.0] * 1024
    )

    assert result == []
    milvus_search_mock.assert_not_called()  # 零向量不触发 milvus 检索
