"""全局测试 fixtures"""
import asyncio
import os
import subprocess
import pytest
import pytest_asyncio
from httpx import AsyncClient, ASGITransport
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from app.core.database import Base, get_db
from app.main import app

# 测试用 SQLite 内存数据库
TEST_DATABASE_URL = "sqlite+aiosqlite:///:memory:"

# 真实 Postgres 模式（CI）：仅当显式设置 DATABASE_URL 且 RAG_TEST_PG=1 时启用，
# 否则默认 SQLite 保证本地/现有用例的隔离与稳定性。
USE_PG = (
    os.getenv("DATABASE_URL", "").startswith("postgresql")
    and os.getenv("RAG_TEST_PG") == "1"
)


@pytest.fixture(scope="session", autouse=USE_PG)
def _pg_alembic_upgrade():
    """真实 Postgres 模式下，先在空库执行全量迁移（Alembic upgrade head）。"""
    if USE_PG:
        subprocess.run(["alembic", "upgrade", "head"], check=True)
    yield


@pytest_asyncio.fixture
async def test_engine():
    if USE_PG:
        # schema 由 alembic 迁移生成，不再用 Base.metadata.create_all
        engine = create_async_engine(os.getenv("DATABASE_URL"), echo=False)
    else:
        engine = create_async_engine(TEST_DATABASE_URL, echo=False)
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    yield engine
    async with engine.begin() as conn:
        if not USE_PG:
            await conn.run_sync(Base.metadata.drop_all)
    await engine.dispose()


@pytest_asyncio.fixture
async def test_db(test_engine):
    SessionLocal = async_sessionmaker(test_engine, class_=AsyncSession, expire_on_commit=False)
    async with SessionLocal() as session:
        yield session


@pytest_asyncio.fixture
async def client(test_db):
    """覆盖 get_db 依赖，注入测试数据库"""
    async def override_get_db():
        yield test_db

    app.dependency_overrides[get_db] = override_get_db
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as ac:
        yield ac
    app.dependency_overrides.clear()


@pytest.fixture(autouse=True)
def mock_redis(monkeypatch):
    """用 fakeredis 替换 get_redis"""
    import fakeredis.aioredis
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)

    async def _fake_get_redis():
        return fake

    monkeypatch.setattr("app.core.security.get_redis", _fake_get_redis)
    yield fake
    fake.flushall()


@pytest.fixture(autouse=True)
def mock_external_services(monkeypatch):
    """mock Milvus / ES / Embedding / Reranker / LLM 等外部服务"""
    # mock Milvus search
    async def _fake_milvus_search(query_vector, top_k=10):
        return [{"chunk_id": "test-chunk-1", "score": 0.9, "source": "vector"}]
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _fake_milvus_search)

    # mock ES search
    def _fake_es_search(query, top_k=10):
        return [{"chunk_id": "test-chunk-1", "content": "测试内容", "score": 5.0, "source": "keyword"}]
    monkeypatch.setattr("app.rag.es_client.es_client.search", _fake_es_search)

    # mock Embedding
    async def _fake_embed_query(query):
        return [0.1] * 1024
    async def _fake_embed_texts(texts):
        return [[0.1] * 1024 for _ in texts]
    monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", _fake_embed_query)
    monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_texts", _fake_embed_texts)
    monkeypatch.setattr("app.rag.embedding.embedding_manager.load_model", lambda: asyncio.sleep(0))

    # mock Reranker
    async def _fake_rerank(query, docs, top_k=5):
        return docs[:top_k]
    monkeypatch.setattr("app.rag.reranker.reranker.rerank", _fake_rerank)
    monkeypatch.setattr("app.rag.reranker.reranker.load_model", lambda: asyncio.sleep(0))


# ============================================================
# B2: 认证与业务流程测试 fixtures
# ============================================================

@pytest.fixture
def auth_token_super_admin():
    """super_admin 用户上下文（用于 mock get_current_user 依赖）

    用法：
        app.dependency_overrides[get_current_user] = lambda: auth_token_super_admin
    """
    return {
        "user_id": "00000000-0000-0000-0000-000000000001",
        "role": "super_admin",
        "tenant_id": None,
        "username": "admin",
    }


@pytest.fixture
def auth_token_tenant_user():
    """普通租户用户上下文（tenant_id 非空，用于多租户隔离测试）"""
    return {
        "user_id": "00000000-0000-0000-0000-000000000002",
        "role": "user",
        "tenant_id": "00000000-0000-0000-0000-000000000100",
        "username": "tenant_user",
    }


@pytest.fixture
def mock_llm_generator(monkeypatch):
    """mock ResponseGenerator.generate_stream 返回固定流式 token

    非 autouse：仅 e2e/正向业务流程测试需要，其他测试不强制 mock。
    """
    async def _fake_generate_stream(*args, **kwargs):
        for token in ["这是", "测试", "响应", "内容"]:
            yield token

    async def _fake_generate(*args, **kwargs):
        return "这是测试响应内容"

    monkeypatch.setattr("app.rag.generator.generator.generate_stream", _fake_generate_stream)
    monkeypatch.setattr("app.rag.generator.generator.generate", _fake_generate)
