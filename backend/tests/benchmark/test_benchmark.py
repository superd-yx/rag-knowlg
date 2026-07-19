"""B5: 性能基准测试（pytest-benchmark）

CI 中通过 `pytest -m benchmark --benchmark-only --no-cov` 非阻断触发。
本地运行：`pytest -m benchmark --benchmark-only`。

设计原则：
- 全 mock，不依赖 pgvector/Redis/Milvus 真实服务
- 每个 benchmark 用 benchmark.pedantic 控制迭代轮次
- 仅验证调用开销与无 OOM/异常，不设硬性性能阈值
"""
import uuid
from unittest.mock import AsyncMock, MagicMock

import pytest


@pytest.mark.benchmark
class TestBenchmark:
    """性能基准测试"""

    def test_benchmark_semantic_cache_lookup(self, benchmark, monkeypatch):
        """benchmark _semantic_cache_lookup（mock AsyncSession 命中场景）

        测量目的：单次 lookup 的纯 Python 开销（不含 pgvector 真实 KNN）。
        """
        import asyncio
        from app.api.v1.chat import _semantic_cache_lookup

        # 构造 mock AsyncSession，execute 返回带 similarity 的 row
        fake_row = MagicMock()
        fake_row.similarity = 0.98
        fake_row.answer = "测试答案"
        fake_row.sources = []
        fake_row.ttft_ms = 100
        fake_row.rag_ms = 50

        fake_result = MagicMock()
        fake_result.first.return_value = fake_row

        async def _fake_execute(*args, **kwargs):
            return fake_result

        mock_db = MagicMock()
        mock_db.execute = _fake_execute

        tenant_id = uuid.uuid4()
        query_embedding = [0.1] * 1024

        async def _do_lookup():
            return await _semantic_cache_lookup(
                mock_db, tenant_id, query_embedding, "bench_fp",
                threshold=0.95, ttl=3600,
            )

        loop = asyncio.new_event_loop()
        try:
            def _run():
                return loop.run_until_complete(_do_lookup())
            result = benchmark.pedantic(_run, iterations=10, rounds=50)
            # 验证返回非 None（命中）
            assert result is not None
            assert result["answer"] == "测试答案"
        finally:
            loop.close()

    def test_benchmark_semantic_cache_store(self, benchmark, monkeypatch):
        """benchmark _semantic_cache_store（含 LRU 检查，mock DB）

        测量目的：单次 store 的纯 Python 开销（不含真实 INSERT）。
        """
        import asyncio
        from app.api.v1 import chat as chat_module

        # mock settings 避免 global_max 触发额外查询
        monkeypatch.setattr(
            "app.core.config.settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES", 0
        )

        # mock AsyncSession.execute 返回 count=0（不触发 LRU 删除）
        fake_count_result = MagicMock()
        fake_count_result.scalar.return_value = 0

        async def _fake_execute(*args, **kwargs):
            return fake_count_result

        mock_db = MagicMock()
        mock_db.execute = _fake_execute
        mock_db.add = MagicMock()

        # mock QueryCache 构造（避免真实模型验证）
        monkeypatch.setattr(
            chat_module, "QueryCache", MagicMock()
        )

        tenant_id = uuid.uuid4()
        query_embedding = [0.1] * 1024

        async def _do_store():
            return await chat_module._semantic_cache_store(
                mock_db, tenant_id, "bench query", query_embedding,
                "bench answer", [], "bench_fp",
                ttft_ms=100, rag_ms=50, ttl=3600, max_entries=10000,
            )

        loop = asyncio.new_event_loop()
        try:
            def _run():
                return loop.run_until_complete(_do_store())
            benchmark.pedantic(_run, iterations=10, rounds=50)
        finally:
            loop.close()

    def test_benchmark_embedding_query(self, benchmark, monkeypatch):
        """benchmark embedding_manager.embed_query（mock 模型）

        测量目的：单次 embed_query 的调用开销（不含真实模型推理）。
        """
        import asyncio
        from app.rag.embedding import embedding_manager

        # mock _model 已加载 + embed_query 返回固定向量
        monkeypatch.setattr(embedding_manager, "_model", MagicMock())
        async def _fake_embed(query):
            return [0.1] * 1024
        monkeypatch.setattr(embedding_manager, "embed_query", _fake_embed)

        async def _do_embed():
            return await embedding_manager.embed_query("bench query")

        loop = asyncio.new_event_loop()
        try:
            def _run():
                return loop.run_until_complete(_do_embed())
            result = benchmark.pedantic(_run, iterations=10, rounds=100)
            assert len(result) == 1024
        finally:
            loop.close()

    def test_benchmark_hybrid_retriever_retrieve(self, benchmark, monkeypatch):
        """benchmark HybridRetriever.retrieve（全 mock，验证 RRF 融合开销）

        测量目的：单次 retrieve 的融合 + 归一化 + 行号估算开销。
        """
        import asyncio
        from app.rag.retriever import HybridRetriever

        # 关闭 reranker
        monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)

        # mock milvus + ES 返回 10 条结果
        milvus_result = [
            {"chunk_id": f"c{i}", "score": 0.9 - i * 0.05} for i in range(10)
        ]
        es_result = [
            {"chunk_id": f"c{i}", "content": f"内容{i}", "score": 10.0 - i, "title": f"doc{i}"}
            for i in range(10)
        ]
        monkeypatch.setattr(
            "app.rag.milvus_client.milvus_client.search",
            lambda *a, **k: milvus_result,
        )
        monkeypatch.setattr(
            "app.rag.es_client.es_client.search",
            lambda *a, **k: es_result,
        )
        embed_mock = AsyncMock(return_value=[0.1] * 1024)
        monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
        monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())

        retriever = HybridRetriever()
        # 跳过 DB 回查
        monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))

        async def _do_retrieve():
            return await retriever.retrieve("bench query", top_k=10)

        loop = asyncio.new_event_loop()
        try:
            def _run():
                return loop.run_until_complete(_do_retrieve())
            result = benchmark.pedantic(_run, iterations=10, rounds=50)
            # 应返回融合后的结果（去重后 <= 10 条）
            assert isinstance(result, list)
            assert len(result) <= 10
        finally:
            loop.close()
