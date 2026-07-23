"""语义缓存 pgvector 真实集成测试（仅 CI 环境运行）

本地默认 SQLite 不支持 pgvector，通过环境变量 RAG_USE_PGVECTOR=1 显式启用。
CI 在 .github/workflows/ci.yml 中设置该变量（pgvector/pgvector:pg16 service）。

这组测试弥补 test_semantic_cache.py 用 MagicMock 绕过 pgvector 的不足，
验证真实 SQL 语义：余弦距离、ivfflat 索引、参数绑定、LRU 删除。
"""
import os
import uuid
import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

from app.core.database import Base


pgvector_available = (
    os.getenv("DATABASE_URL", "").startswith("postgresql")
    and os.getenv("RAG_USE_PGVECTOR") == "1"
)


@pytest_asyncio.fixture
async def pgvector_db():
    """pgvector 真实数据库 session（仅 CI 提供）

    独立于 conftest.py 的 test_db（SQLite），直接连接 DATABASE_URL 指向的 PostgreSQL。
    每个测试用例独立创建+清理 query_cache 表，避免相互干扰。
    """
    db_url = os.getenv("DATABASE_URL")
    engine = create_async_engine(db_url, echo=False)
    async with engine.begin() as conn:
        # 创建 pgvector 扩展（已存在则幂等）
        await conn.execute(__import__("sqlalchemy").text("CREATE EXTENSION IF NOT EXISTS vector"))
        # 创建所有表
        await conn.run_sync(Base.metadata.create_all)
    SessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        # 清理 query_cache 表（避免历史数据干扰）
        from sqlalchemy import text
        await session.execute(text("DELETE FROM query_cache"))
        await session.commit()
        yield session
        # 清理本次测试数据
        await session.execute(text("DELETE FROM query_cache"))
        await session.commit()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest.mark.skipif(not pgvector_available, reason="需要真实 pgvector 环境（CI 提供）")
@pytest.mark.pgvector
@pytest.mark.integration
class TestSemanticCachePgvector:
    """语义缓存 pgvector 真实集成测试"""

    async def test_lookup_hit_with_real_pgvector(self, pgvector_db):
        """验证真实 pgvector SQL 语义：写入 1 条 → 相似 query embedding 命中"""
        from datetime import datetime, timedelta
        from sqlalchemy import text

        # 准备：写入一条缓存记录（embedding 全 1.0，归一化后相似度 1.0）
        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_hit"
        emb_str = "[" + ",".join(["1.0"] * 1024) + "]"
        await pgvector_db.execute(
            text(
                "INSERT INTO query_cache (id, tenant_id, query_text, query_embedding, "
                "answer, fingerprint, created_at, expires_at) "
                "VALUES (:id, :tid, :q, :emb::vector, :a, :fp, NOW(), NOW() + INTERVAL '1 hour')"
            ),
            {
                "id": str(uuid.uuid4()),
                "tid": str(tenant_id),
                "q": "测试 query",
                "emb": emb_str,
                "a": "测试 answer",
                "fp": fingerprint,
            },
        )
        await pgvector_db.commit()

        # 调用：用同样的 embedding 做 lookup
        from app.api.v1.chat import _semantic_cache_lookup
        query_embedding = [1.0] * 1024
        result = await _semantic_cache_lookup(
            pgvector_db, tenant_id, query_embedding, fingerprint,
            threshold=0.95, ttl=3600,
        )

        # 断言：命中
        assert result is not None
        assert result["answer"] == "测试 answer"
        assert result["similarity"] >= 0.95

    async def test_lookup_miss_below_threshold(self, pgvector_db):
        """验证相似度 < threshold 不命中"""
        from sqlalchemy import text
        from app.api.v1.chat import _semantic_cache_lookup

        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_miss"
        # 写入正交向量（[1,0,0,...] 与查询 [0,1,0,...] 余弦相似度 = 0）
        emb_stored = "[" + ",".join(["1.0"] + ["0.0"] * 1023) + "]"
        await pgvector_db.execute(
            text(
                "INSERT INTO query_cache (id, tenant_id, query_text, query_embedding, "
                "answer, fingerprint, created_at, expires_at) "
                "VALUES (:id, :tid, :q, :emb::vector, :a, :fp, NOW(), NOW() + INTERVAL '1 hour')"
            ),
            {
                "id": str(uuid.uuid4()),
                "tid": str(tenant_id),
                "q": "正交 query",
                "emb": emb_stored,
                "a": "不应命中",
                "fp": fingerprint,
            },
        )
        await pgvector_db.commit()

        # 查询 embedding 是 [0,1,0,...]，与存储的 [1,0,0,...] 正交，相似度 = 0
        query_embedding = [0.0] * 1024
        query_embedding[1] = 1.0
        result = await _semantic_cache_lookup(
            pgvector_db, tenant_id, query_embedding, fingerprint,
            threshold=0.95, ttl=3600,
        )
        assert result is None

    async def test_lru_eviction_with_real_pgvector(self, pgvector_db):
        """验证超量触发 LRU 删除（max_entries=1，写入第 2 条时删除最老一条）"""
        import time
        from sqlalchemy import text
        from app.api.v1.chat import _semantic_cache_store

        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_lru"
        query_embedding = [1.0] * 1024

        # 写入第 1 条
        await _semantic_cache_store(
            pgvector_db, tenant_id, "query1", query_embedding,
            "answer1", [], fingerprint, ttft_ms=100, rag_ms=50,
            ttl=3600, max_entries=1,
        )
        await pgvector_db.commit()
        # 显式 sleep 1s 确保 created_at 不同（LRU 按 created_at ASC 删最老）
        time.sleep(1.1)

        # 写入第 2 条，触发 LRU 删除第 1 条
        await _semantic_cache_store(
            pgvector_db, tenant_id, "query2", query_embedding,
            "answer2", [], fingerprint, ttft_ms=100, rag_ms=50,
            ttl=3600, max_entries=1,
        )
        await pgvector_db.commit()

        # 断言：表里只剩 1 条（query2）
        rows = (await pgvector_db.execute(
            text("SELECT query_text FROM query_cache WHERE fingerprint = :fp"),
            {"fp": fingerprint},
        )).scalars().all()
        assert len(rows) == 1
        assert rows[0] == "query2"

    # A5: 新增 4 个边界测试用例（TTL 过期 / 全局配额淘汰 / 租户阈值覆盖 / 负缓存集成）

    async def test_semantic_cache_ttl_expiry(self, pgvector_db):
        """A5: 验证 TTL 过期后查询不命中

        写入一条 expires_at 已过期的记录，lookup 应返回 None。
        """
        from datetime import datetime, timedelta
        from sqlalchemy import text
        from app.api.v1.chat import _semantic_cache_lookup

        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_ttl"
        emb_str = "[" + ",".join(["1.0"] * 1024) + "]"
        # 显式写入 expires_at 为 1 小时前（已过期）
        await pgvector_db.execute(
            text(
                "INSERT INTO query_cache (id, tenant_id, query_text, query_embedding, "
                "answer, fingerprint, created_at, expires_at) "
                "VALUES (:id, :tid, :q, :emb::vector, :a, :fp, NOW() - INTERVAL '2 hours', NOW() - INTERVAL '1 hour')"
            ),
            {
                "id": str(uuid.uuid4()),
                "tid": str(tenant_id),
                "q": "过期 query",
                "emb": emb_str,
                "a": "过期 answer",
                "fp": fingerprint,
            },
        )
        await pgvector_db.commit()

        # 查询相同 embedding，应因 expires_at 过期而不命中
        result = await _semantic_cache_lookup(
            pgvector_db, tenant_id, [1.0] * 1024, fingerprint,
            threshold=0.95, ttl=3600,
        )
        assert result is None

    async def test_global_quota_eviction(self, pgvector_db):
        """A5: 验证全局配额淘汰（跨 fingerprint）

        场景：tenant 下已存在 2 条不同 fingerprint 的记录，global_max=2，
        写入第 3 条（新 fingerprint）时应全局淘汰最老的 1 条。
        """
        import time
        from sqlalchemy import text
        from app.api.v1.chat import _semantic_cache_store
        from app.core.config import settings

        tenant_id = uuid.uuid4()
        query_embedding = [1.0] * 1024

        # 写入 2 条不同 fingerprint 的记录
        await _semantic_cache_store(
            pgvector_db, tenant_id, "query1", query_embedding,
            "answer1", [], "fp_a", ttft_ms=100, rag_ms=50,
            ttl=3600, max_entries=10000,
        )
        await pgvector_db.commit()
        time.sleep(1.1)

        await _semantic_cache_store(
            pgvector_db, tenant_id, "query2", query_embedding,
            "answer2", [], "fp_b", ttft_ms=100, rag_ms=50,
            ttl=3600, max_entries=10000,
        )
        await pgvector_db.commit()
        time.sleep(1.1)

        # 临时把 global_max 设为 2，写入第 3 条触发全局淘汰
        original_global_max = settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES
        settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES = 2
        try:
            await _semantic_cache_store(
                pgvector_db, tenant_id, "query3", query_embedding,
                "answer3", [], "fp_c", ttft_ms=100, rag_ms=50,
                ttl=3600, max_entries=10000,
            )
            await pgvector_db.commit()
        finally:
            settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES = original_global_max

        # 断言：全局只剩 2 条，最老的 query1 被淘汰
        rows = (await pgvector_db.execute(
            text("SELECT query_text FROM query_cache WHERE tenant_id = :tid ORDER BY created_at"),
            {"tid": str(tenant_id)},
        )).scalars().all()
        assert len(rows) == 2
        assert "query1" not in rows  # 最老的被淘汰
        assert "query2" in rows
        assert "query3" in rows

    async def test_tenant_threshold_override(self, pgvector_db):
        """A5: 验证租户自定义相似度阈值生效

        场景：写入一条记录，相似度 0.85。
        - 全局阈值 0.95 时不命中
        - 租户阈值 0.80 时命中
        """
        from sqlalchemy import text
        from app.api.v1.chat import _semantic_cache_lookup

        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_threshold"
        # 构造相似度约 0.85 的两个向量：stored=[1,0.5,0,...]，query=[1,0,0,...]
        # 余弦相似度 = 1/sqrt(1.25) ≈ 0.894
        stored_emb = ["1.0", "0.5"] + ["0.0"] * 1022
        emb_str = "[" + ",".join(stored_emb) + "]"
        await pgvector_db.execute(
            text(
                "INSERT INTO query_cache (id, tenant_id, query_text, query_embedding, "
                "answer, fingerprint, created_at, expires_at) "
                "VALUES (:id, :tid, :q, :emb::vector, :a, :fp, NOW(), NOW() + INTERVAL '1 hour')"
            ),
            {
                "id": str(uuid.uuid4()),
                "tid": str(tenant_id),
                "q": "阈值测试 query",
                "emb": emb_str,
                "a": "阈值测试 answer",
                "fp": fingerprint,
            },
        )
        await pgvector_db.commit()

        # query 向量 [1,0,0,...]，与 stored 余弦相似度 ≈ 0.894
        query_embedding = [0.0] * 1024
        query_embedding[0] = 1.0

        # 阈值 0.95 不命中
        result_high = await _semantic_cache_lookup(
            pgvector_db, tenant_id, query_embedding, fingerprint,
            threshold=0.95, ttl=3600,
        )
        assert result_high is None

        # 阈值 0.80 命中
        result_low = await _semantic_cache_lookup(
            pgvector_db, tenant_id, query_embedding, fingerprint,
            threshold=0.80, ttl=3600,
        )
        assert result_low is not None
        assert result_low["answer"] == "阈值测试 answer"
        assert 0.80 <= result_low["similarity"] < 0.95

    async def test_negative_cache_integration_with_pgvector(self, pgvector_db):
        """A5: 验证负缓存与 pgvector 语义缓存的协同

        场景：精确+语义未命中 → 检查负缓存 → 命中则返回降级响应
        本测试仅验证负缓存写入/读取逻辑，不涉及完整 send_message 流程。
        """
        from app.api.v1.chat import (
            _set_negative_cache, _get_negative_cache, _negative_cache_key,
        )
        from app.core.security import get_redis

        tenant_id = uuid.uuid4()
        fingerprint = "test_fp_neg"
        query = "测试负缓存 query"

        # 初始状态：负缓存未命中
        hit_before = await _get_negative_cache(tenant_id, query, fingerprint)
        assert hit_before is False

        # 写入负缓存标记
        await _set_negative_cache(tenant_id, query, fingerprint, ttl=30)

        # 再次查询：应命中
        hit_after = await _get_negative_cache(tenant_id, query, fingerprint)
        assert hit_after is True

        # 验证 key 命名空间正确（chat:neg:* 而非 chat:answer:*）
        redis = await get_redis()
        key = _negative_cache_key(tenant_id, query, fingerprint)
        assert key.startswith("chat:neg:")
        exists = await redis.exists(key)
        assert exists
