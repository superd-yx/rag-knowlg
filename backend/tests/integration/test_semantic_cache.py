"""语义缓存单元测试

由于 SQLite 不支持 pgvector 的 `<=>` 算子，本测试通过 mock AsyncSession.execute
验证 _semantic_cache_lookup / _semantic_cache_store 的内部逻辑分支：
- miss / hit / below_threshold / exception 路径
- LRU 配额管控（超量删除 + 未超量不删除）
"""
from unittest.mock import MagicMock, AsyncMock
import pytest


@pytest.mark.asyncio
async def test_semantic_cache_miss_returns_none():
    """空结果：lookup 返回 None"""
    from app.api.v1.chat import _semantic_cache_lookup

    mock_db = MagicMock()
    mock_result = MagicMock()
    mock_result.first.return_value = None
    mock_db.execute = AsyncMock(return_value=mock_result)

    result = await _semantic_cache_lookup(
        mock_db, None, [0.1] * 1024, "fp_test", 0.95, 3600
    )
    assert result is None
    mock_db.execute.assert_awaited_once()


@pytest.mark.asyncio
async def test_semantic_cache_lookup_hit():
    """相似度 >= threshold：返回命中数据"""
    from app.api.v1.chat import _semantic_cache_lookup

    mock_db = MagicMock()
    mock_result = MagicMock()
    mock_row = MagicMock()
    mock_row.answer = "机床维护要点：定期润滑、检查主轴"
    mock_row.sources = []
    mock_row.ttft_ms = 100
    mock_row.rag_ms = 50
    mock_row.similarity = 0.98
    mock_result.first.return_value = mock_row
    mock_db.execute = AsyncMock(return_value=mock_result)

    result = await _semantic_cache_lookup(
        mock_db, None, [0.1] * 1024, "fp_test", 0.95, 3600
    )
    assert result is not None
    assert result["answer"] == "机床维护要点：定期润滑、检查主轴"
    assert result["similarity"] == 0.98
    assert result["ttft_ms"] == 100
    assert result["rag_ms"] == 50


@pytest.mark.asyncio
async def test_semantic_cache_below_threshold_returns_none():
    """相似度 < threshold：不命中"""
    from app.api.v1.chat import _semantic_cache_lookup

    mock_db = MagicMock()
    mock_result = MagicMock()
    mock_row = MagicMock()
    mock_row.answer = "irrelevant"
    mock_row.sources = None
    mock_row.ttft_ms = None
    mock_row.rag_ms = None
    mock_row.similarity = 0.5  # 低于 0.95
    mock_result.first.return_value = mock_row
    mock_db.execute = AsyncMock(return_value=mock_result)

    result = await _semantic_cache_lookup(
        mock_db, None, [0.1] * 1024, "fp_test", 0.95, 3600
    )
    assert result is None


@pytest.mark.asyncio
async def test_semantic_cache_exception_returns_none():
    """SQL 异常：函数捕获后返回 None，不抛出"""
    from app.api.v1.chat import _semantic_cache_lookup

    mock_db = MagicMock()
    mock_db.execute = AsyncMock(side_effect=Exception("pgvector not available"))

    result = await _semantic_cache_lookup(
        mock_db, None, [0.1] * 1024, "fp_test", 0.95, 3600
    )
    assert result is None


@pytest.mark.asyncio
async def test_semantic_cache_store_no_eviction_when_below_max():
    """store：当前条数 < max_entries，不触发 LRU 删除"""
    from app.api.v1.chat import _semantic_cache_store

    mock_db = MagicMock()
    count_result = MagicMock()
    count_result.scalar.return_value = 5000  # 未超 10000
    mock_db.execute = AsyncMock(side_effect=[count_result])
    mock_db.add = MagicMock()
    mock_db.flush = AsyncMock()

    await _semantic_cache_store(
        mock_db, None, "query_text", [0.1] * 1024, "answer_text",
        [], "fp_test", 100, 50, 3600, max_entries=10000,
    )

    # 只调用 1 次 execute（count），无 delete
    assert mock_db.execute.await_count == 1
    mock_db.add.assert_called_once()
    mock_db.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_semantic_cache_store_lru_eviction_when_exceeds_max():
    """store：当前条数 >= max_entries，触发 LRU 删除最老记录"""
    from app.api.v1.chat import _semantic_cache_store

    mock_db = MagicMock()
    # 第 1 次 execute：count 返回 10001（超过 10000）
    count_result = MagicMock()
    count_result.scalar.return_value = 10001
    # 第 2 次 execute：delete 返回
    delete_result = MagicMock()
    mock_db.execute = AsyncMock(side_effect=[count_result, delete_result])
    mock_db.add = MagicMock()
    mock_db.flush = AsyncMock()

    await _semantic_cache_store(
        mock_db, None, "query_text", [0.1] * 1024, "answer_text",
        [], "fp_test", 100, 50, 3600, max_entries=10000,
    )

    # 调用 2 次 execute（count + delete），evict_n = 10001 - 10000 + 1 = 2
    assert mock_db.execute.await_count == 2
    mock_db.add.assert_called_once()
    mock_db.flush.assert_awaited_once()

    # 验证第 2 次调用是 DELETE 语句，参数包含 evict_n=2
    second_call_args = mock_db.execute.await_args_list[1]
    second_sql = str(second_call_args.args[0])
    assert "DELETE" in second_sql.upper()
    assert second_call_args.kwargs["params"]["n"] == 2


@pytest.mark.asyncio
async def test_semantic_cache_store_exception_swallowed():
    """store：异常被捕获，不影响调用方"""
    from app.api.v1.chat import _semantic_cache_store

    mock_db = MagicMock()
    mock_db.execute = AsyncMock(side_effect=Exception("DB connection lost"))

    # 不应抛出
    await _semantic_cache_store(
        mock_db, None, "query_text", [0.1] * 1024, "answer_text",
        [], "fp_test", 100, 50, 3600, max_entries=10000,
    )
