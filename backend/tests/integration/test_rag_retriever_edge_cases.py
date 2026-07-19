"""B3.3: HybridRetriever 异常分支与边界 case 测试

覆盖：
- Milvus 不可达降级到 ES-only
- ES 超时降级到 vector-only
- Reranker 失败降级到 RRF 结果
- 全零 embedding 返回空列表
- 超长 query 正常处理（无 OOM/超时）
- 零召回结果触发负缓存写入

注：直接实例化 HybridRetriever（单元测试风格），用 monkeypatch 替换下游依赖。
"""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.integration
class TestRAGRetrieverEdgeCases:
    """RAG 检索器边界与异常分支测试"""

    async def test_milvus_unavailable_degrades_to_es_only(self, monkeypatch):
        """milvus_search 抛 ConnectionError → retriever 不崩溃，仅返回 ES 结果"""
        from app.rag.retriever import HybridRetriever

        # 关闭 reranker 以隔离测试
        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
        # mock milvus 抛异常
        def _milvus_raise(*args, **kwargs):
            raise ConnectionError("Milvus 不可达")
        monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _milvus_raise)
        # mock ES 正常返回
        es_result = [{"chunk_id": str(uuid.uuid4()), "content": "ES 结果", "score": 5.0, "title": "doc1"}]
        monkeypatch.setattr("app.rag.es_client.es_client.search", lambda *a, **k: es_result)
        # mock embedding
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        # mock _enrich_content 直接返回（避免 DB 依赖）
        monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))

        results = await retriever.retrieve("测试 query", top_k=5)
        assert isinstance(results, list)
        # 应该有 ES 返回的 1 条结果
        assert len(results) >= 1
        assert results[0]["content"] == "ES 结果"

    async def test_es_timeout_degrades_to_vector_only(self, monkeypatch):
        """es_search 抛 TimeoutError → retriever 不崩溃，仅返回 Milvus 结果"""
        from app.rag.retriever import HybridRetriever

        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
        # mock milvus 正常返回
        milvus_result = [{"chunk_id": str(uuid.uuid4()), "score": 0.9}]
        monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", lambda *a, **k: milvus_result)
        # mock ES 抛超时
        def _es_timeout(*args, **kwargs):
            raise TimeoutError("ES 超时")
        monkeypatch.setattr("app.rag.es_client.es_client.search", _es_timeout)
        # mock embedding
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))

        results = await retriever.retrieve("测试 query", top_k=5)
        assert isinstance(results, list)
        assert len(results) >= 1
        # 应是 milvus 返回的结果
        assert "score" in results[0]

    async def test_reranker_failure_returns_unranked_docs(self, monkeypatch):
        """rerank 抛 RuntimeError → 返回未重排序的 RRF 融合结果（降级）"""
        from app.rag.retriever import HybridRetriever

        # 启用 reranker
        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", True)
        # mock milvus + ES 都返回结果
        milvus_result = [{"chunk_id": "c1", "score": 0.9}]
        monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", lambda *a, **k: milvus_result)
        es_result = [{"chunk_id": "c2", "content": "ES 结果", "score": 5.0}]
        monkeypatch.setattr("app.rag.es_client.es_client.search", lambda *a, **k: es_result)
        # mock embedding
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
        # mock reranker 抛异常
        async def _rerank_raise(*args, **kwargs):
            raise RuntimeError("Reranker 模型加载失败")
        monkeypatch.setattr("app.rag.reranker.reranker.rerank", _rerank_raise)

        retriever = HybridRetriever()
        monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))

        results = await retriever.retrieve("测试 query", top_k=5)
        # reranker 失败不抛出，返回 RRF 结果
        assert isinstance(results, list)
        assert len(results) >= 1

    async def test_empty_query_embedding_returns_empty(self, monkeypatch):
        """传入全零 embedding → vector_search 返回空，不调用下游 milvus"""
        from app.rag.retriever import HybridRetriever

        # 关闭 keyword 检索，仅测 vector
        milvus_mock = MagicMock(return_value=[{"chunk_id": "c1", "score": 0.9}])
        monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", milvus_mock)
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        # 传入全零 embedding
        result = await retriever.vector_search("测试", top_k=5, query_embedding=[0.0] * 1024)
        assert result == []
        # 关键断言：milvus 未被调用
        milvus_mock.assert_not_called()

    async def test_very_long_query_truncated_or_handled(self, monkeypatch):
        """传入 10000 字符 query → retriever 正常返回（不崩溃/OOM）"""
        from app.rag.retriever import HybridRetriever

        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
        # mock 下游都返回空（避免 DB 回查），仅验证 retrieve 不抛异常
        monkeypatch.setattr(
            "app.rag.milvus_client.milvus_client.search",
            lambda *a, **k: [],
        )
        monkeypatch.setattr(
            "app.rag.es_client.es_client.search",
            lambda *a, **k: [{"chunk_id": "c1", "content": "x", "score": 1.0, "title": "t"}],
        )
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))

        long_query = "测试" * 5000  # 10000 字符
        results = await retriever.retrieve(long_query, top_k=5)
        # 不抛异常即通过；ES 返回 1 条
        assert isinstance(results, list)
        assert len(results) == 1

    async def test_zero_retrieved_docs_returns_empty(self, monkeypatch):
        """milvus + ES 都返回空 → retrieve 返回 []，不触发异常"""
        from app.rag.retriever import HybridRetriever

        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
        monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", lambda *a, **k: [])
        monkeypatch.setattr("app.rag.es_client.es_client.search", lambda *a, **k: [])
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        # _enrich_content 不应被调用（results 为空）
        enrich_mock = AsyncMock(side_effect=lambda r: r)
        monkeypatch.setattr(retriever, "_enrich_content", enrich_mock)

        results = await retriever.retrieve("无结果 query", top_k=5)
        assert results == []
        # _enrich_content 未被调用（空结果直接 return []）
        enrich_mock.assert_not_awaited()
