"""M3 绝密逻辑隔离（secret 级独立索引）单元测试

覆盖：
- has_secret_access 判定边界（策略直访 / kb_admin / 管理员 / 无资格）
- 写入路由：secret 条目在开关开启时路由到 secret collection/index（mock client 断言参数）；
  非 secret / 开关关闭 → 公开索引
- 检索路由：无 secret 资格用户不查询 secret collection/index（物理隔离）；
  有资格用户双索引并行（secret filter 固定带 classification=="secret" 纵深防御）
- 开关关闭完全回退单索引
"""
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.core.config import settings
from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
from app.rag.retriever import HybridRetriever

SECRET_COLLECTION = settings.MILVUS_COLLECTION_SECRET
SECRET_INDEX = settings.ES_INDEX_SECRET


@pytest.fixture
def retriever():
    return HybridRetriever()


# ==================== has_secret_access 判定边界 ====================

def test_has_secret_access_none_context(retriever):
    assert retriever.has_secret_access(None) is False


def test_has_secret_access_plain_member_without_policy(retriever):
    """普通成员 + 无直访策略：无 secret 资格"""
    ctx = {"role": "user", "tenant_id": "t1", "kb_memberships": {"kb1": "member"}}
    assert retriever.has_secret_access(ctx) is False


def test_has_secret_access_policy_allow_secret_preview(retriever):
    """kb_policies 中任一 allow_secret_preview=True → 有资格"""
    ctx = {
        "role": "user", "tenant_id": "t1",
        "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_secret_preview": True}},
    }
    assert retriever.has_secret_access(ctx) is True


def test_has_secret_access_kb_admin_membership(retriever):
    """kb_memberships 中任一 role == kb_admin → 有资格（无需策略）"""
    ctx = {"role": "user", "tenant_id": "t1", "kb_memberships": {"kb1": "kb_admin"}}
    assert retriever.has_secret_access(ctx) is True


def test_has_secret_access_admin_roles(retriever):
    """super_admin/admin 沿用「全部可见」语义，视为有 secret 资格"""
    assert retriever.has_secret_access({"role": "admin", "tenant_id": "t1"}) is True
    assert retriever.has_secret_access({"role": "super_admin", "tenant_id": None}) is True


# ==================== secret 索引 filter（纵深防御） ====================

def test_build_milvus_secret_filter_user_with_access(retriever):
    """有资格普通 user：固定 classification == "secret" + kb_id in [sec_kbs]"""
    expr = retriever._build_milvus_secret_filter({
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "kb_admin", "kb2": "member"},
        "kb_policies": {"kb1": {"allow_secret_preview": True}},
    })
    assert 'classification == "secret"' in expr
    assert 'kb_id in ["kb1"]' in expr


def test_build_milvus_secret_filter_admin(retriever):
    """admin：tenant 隔离 + classification == "secret"，不追加 kb_id"""
    expr = retriever._build_milvus_secret_filter({"tenant_id": "t1", "role": "admin"})
    assert expr == 'tenant_id == "t1" and classification == "secret"'


def test_build_es_secret_filter_user_with_access(retriever):
    """有资格普通 user：固定 classification == ["secret"] + knowledge_base_id"""
    filters = retriever._build_es_secret_filter({
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_secret_preview": True}},
    })
    assert filters == {
        "tenant_id": "t1",
        "classification": ["secret"],
        "knowledge_base_id": ["kb1"],
    }


# ==================== 写入路由（embedding_task，mock client 断言 collection/index 参数） ====================

class _FakeQuery:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def order_by(self, *args, **kwargs):
        return self

    def all(self):
        return self._rows


class _FakeSession:
    """同步会话替身：db.get / db.query 按模型过滤"""

    def __init__(self, objects):
        self.objects = objects

    def get(self, model, pk):
        return next((o for o in self.objects if isinstance(o, model) and o.id == pk), None)

    def query(self, model):
        return _FakeQuery([o for o in self.objects if isinstance(o, model)])

    def add(self, obj):
        self.objects.append(obj)

    def delete(self, obj):
        pass

    def flush(self):
        pass

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


class _FakeEmbeddingManager:
    async def load_model(self):
        return None

    async def embed_texts(self, texts):
        return [[0.1] * 1024 for _ in texts]


def _make_item(classification: str) -> KnowledgeItem:
    return KnowledgeItem(
        id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        classification=classification,
        status="approved",  # 避免状态机迁移分支
        content_hash=None,
        vector_hash=None,
        extra_meta={},
        effective_at=None,
        expire_at=None,
    )


def _make_kb(item: KnowledgeItem) -> KnowledgeBase:
    return KnowledgeBase(id=item.kb_id, tenant_id=uuid.uuid4())


def _make_chunks(item: KnowledgeItem, n: int = 1) -> list[DocumentChunk]:
    return [
        DocumentChunk(id=uuid.uuid4(), knowledge_id=item.id, chunk_index=i, content=f"内容{i}")
        for i in range(n)
    ]


def _patch_embed_task_env(monkeypatch, item, kb, chunks, isolation: bool):
    """公共 mock：DB 会话 / embedding / 写入客户端捕获 + 开关"""
    import app.workers.embedding_task as et

    session = _FakeSession([item, kb, *chunks])

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(et, "sync_session_scope", _scope)
    monkeypatch.setattr(et, "embedding_manager", _FakeEmbeddingManager())
    monkeypatch.setattr(et, "_mark_rebuild_done", lambda: None)
    monkeypatch.setattr("app.core.config.settings.SECRET_PHYSICAL_ISOLATION", isolation)

    calls = {"milvus": [], "es": []}

    def _fake_delete_milvus(ids, collection=None):
        calls["milvus"].append(("delete", collection))

    def _fake_upsert(rows, collection=None):
        calls["milvus"].append(("upsert", collection))
        return len(rows)

    def _fake_delete_es(ids, index=None):
        calls["es"].append(("delete", index))

    def _fake_index(rows, index=None):
        calls["es"].append(("index", index))
        return len(rows)

    monkeypatch.setattr(et, "delete_chunks_from_milvus", _fake_delete_milvus)
    monkeypatch.setattr(et, "upsert_chunks_to_milvus", _fake_upsert)
    monkeypatch.setattr(et, "delete_chunks_from_es", _fake_delete_es)
    monkeypatch.setattr(et, "index_chunks_to_es", _fake_index)
    return calls


def test_embed_write_routes_secret_to_secret_index(monkeypatch):
    """开关开启 + secret 条目：写入/删除均路由到 secret collection/index"""
    from app.workers.embedding_task import embed_chunks_task

    item = _make_item("secret")
    calls = _patch_embed_task_env(monkeypatch, item, _make_kb(item), _make_chunks(item), isolation=True)

    result = embed_chunks_task(str(item.id), force=True)
    assert result["status"] == "success"
    # 删除旧向量 + 写入均指向 secret collection/index（ES 为 upsert 幂等，无先删）
    assert calls["milvus"][0] == ("delete", SECRET_COLLECTION)
    assert calls["milvus"][1] == ("upsert", SECRET_COLLECTION)
    assert calls["es"] == [("index", SECRET_INDEX)]


def test_embed_write_routes_non_secret_to_public(monkeypatch):
    """开关开启 + internal 条目：仍走公开索引"""
    from app.workers.embedding_task import embed_chunks_task

    item = _make_item("internal")
    calls = _patch_embed_task_env(monkeypatch, item, _make_kb(item), _make_chunks(item), isolation=True)

    result = embed_chunks_task(str(item.id), force=True)
    assert result["status"] == "success"
    assert calls["milvus"][1] == ("upsert", None)
    assert calls["es"] == [("index", None)]


def test_embed_write_switch_off_falls_back_to_public(monkeypatch):
    """开关关闭 + secret 条目：完全回退公开索引（不路由 secret）"""
    from app.workers.embedding_task import embed_chunks_task

    item = _make_item("secret")
    calls = _patch_embed_task_env(monkeypatch, item, _make_kb(item), _make_chunks(item), isolation=False)

    result = embed_chunks_task(str(item.id), force=True)
    assert result["status"] == "success"
    assert calls["milvus"][1] == ("upsert", None)
    assert calls["es"] == [("index", None)]


# ==================== 删除路由（expiry_task 过期清理，mock 断言 collection/index 参数） ====================

class _ExpireEnv:
    """过期清理测试环境：真 SQLite 同步会话 + 捕获删除参数 + 开关"""

    def __init__(self, monkeypatch, item, isolation: bool):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker

        from app.core.database import Base
        from app.models.analytics import AuditLog
        from app.models.knowledge import KnowledgeBase as KBModel
        from app.models.knowledge import KnowledgeItem as KIModel

        import app.workers.expiry_task as et

        engine = create_engine("sqlite://", future=True)
        Base.metadata.create_all(engine)
        session = sessionmaker(bind=engine, expire_on_commit=False)()
        self.engine = engine
        self.session = session

        kb = KBModel(id=item.kb_id, tenant_id=uuid.uuid4(), name="KB")
        chunk = DocumentChunk(
            id=uuid.uuid4(), knowledge_id=item.id, chunk_index=0, content="内容"
        )
        session.add_all([kb, item, chunk])
        session.commit()

        @contextmanager
        def _scope():
            yield session

        monkeypatch.setattr(et, "sync_session_scope", _scope)
        monkeypatch.setattr(
            "app.core.config.settings.SECRET_PHYSICAL_ISOLATION", isolation
        )

        self.calls = {"milvus": [], "es": []}

        def _fake_delete_milvus(ids, collection=None):
            self.calls["milvus"].append(collection)

        def _fake_delete_es(ids, index=None):
            self.calls["es"].append(index)

        monkeypatch.setattr(et, "delete_chunks_from_milvus", _fake_delete_milvus)
        monkeypatch.setattr(et, "delete_chunks_from_es", _fake_delete_es)

    def close(self):
        self.session.close()
        self.engine.dispose()


def _expired_item(classification: str) -> KnowledgeItem:
    return KnowledgeItem(
        id=uuid.uuid4(),
        kb_id=uuid.uuid4(),
        title=f"doc-{classification}",
        classification=classification,
        status="approved",
        expire_at=datetime.utcnow() - timedelta(hours=1),
        extra_meta={},
    )


def test_expire_delete_routes_secret_to_secret_index(monkeypatch):
    """开关开启 + secret 条目过期清理：删除路由到 secret collection/index"""
    from app.workers.expiry_task import expire_knowledge_items

    env = _ExpireEnv(monkeypatch, _expired_item("secret"), isolation=True)
    try:
        result = expire_knowledge_items()
        assert result["expired_count"] == 1
        assert env.calls["milvus"] == [SECRET_COLLECTION]
        assert env.calls["es"] == [SECRET_INDEX]
    finally:
        env.close()


def test_expire_delete_routes_internal_to_public(monkeypatch):
    """开关开启 + internal 条目过期清理：仍走公开索引"""
    from app.workers.expiry_task import expire_knowledge_items

    env = _ExpireEnv(monkeypatch, _expired_item("internal"), isolation=True)
    try:
        result = expire_knowledge_items()
        assert result["expired_count"] == 1
        assert env.calls["milvus"] == [None]
        assert env.calls["es"] == [None]
    finally:
        env.close()


def test_expire_delete_switch_off_falls_back_to_public(monkeypatch):
    """开关关闭 + secret 条目过期清理：完全回退公开索引"""
    from app.workers.expiry_task import expire_knowledge_items

    env = _ExpireEnv(monkeypatch, _expired_item("secret"), isolation=False)
    try:
        result = expire_knowledge_items()
        assert result["expired_count"] == 1
        assert env.calls["milvus"] == [None]
        assert env.calls["es"] == [None]
    finally:
        env.close()


# ==================== 检索路由（mock search 断言 collection/index 参数） ====================

async def _patch_retrieve_env(retriever, monkeypatch, isolation: bool, user_context: dict):
    """公共 mock：开关 + search 捕获 + 关闭 reranker/graph + enrichment 直通"""
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_GRAPH", False)
    monkeypatch.setattr("app.core.config.settings.SECRET_PHYSICAL_ISOLATION", isolation)

    calls = {"milvus": [], "es": []}

    def _fake_milvus(query_vector, top_k=10, filter_expr=None, collection=None):
        calls["milvus"].append({"collection": collection, "filter_expr": filter_expr})
        return [{
            "chunk_id": "c1", "score": 0.9, "classification": "secret",
            "kb_id": "kb1", "tenant_id": "t1",
        }]

    def _fake_es(query, top_k=10, filters=None, index=None):
        calls["es"].append({"index": index, "filters": filters})
        return [{
            "chunk_id": "c2", "content": "x", "score": 5.0,
            "classification": "secret", "knowledge_base_id": "kb1", "tenant_id": "t1",
        }]

    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _fake_milvus)
    monkeypatch.setattr("app.rag.es_client.es_client.search", _fake_es)
    monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
    monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))
    monkeypatch.setattr(retriever, "_title_entity_search", AsyncMock(return_value=[]))
    return calls


async def test_retrieve_no_secret_access_skips_secret_index(retriever, monkeypatch):
    """开关开启 + 无 secret 资格用户：secret collection/index 物理上不参与检索"""
    user = {"tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"}}
    calls = await _patch_retrieve_env(retriever, monkeypatch, isolation=True, user_context=user)

    await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=user
    )
    # 仅公开索引被查询（未携带 secret collection/index 参数）
    assert len(calls["milvus"]) == 1
    assert calls["milvus"][0]["collection"] is None
    assert len(calls["es"]) == 1
    assert calls["es"][0]["index"] is None


async def test_retrieve_with_secret_access_queries_both_indexes(retriever, monkeypatch):
    """开关开启 + 有 secret 资格用户：公开 + secret 双索引并行，secret filter 固定密级纵深防御"""
    user = {
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_secret_preview": True}},
    }
    calls = await _patch_retrieve_env(retriever, monkeypatch, isolation=True, user_context=user)

    results = await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=user
    )
    # 向量：公开 + secret 各一次
    assert len(calls["milvus"]) == 2
    secret_milvus = [c for c in calls["milvus"] if c["collection"] == SECRET_COLLECTION]
    assert len(secret_milvus) == 1
    # 纵深防御：secret collection 的 filter 固定带 classification == "secret"
    assert 'classification == "secret"' in (secret_milvus[0]["filter_expr"] or "")
    # 关键词：公开 + secret 各一次
    assert len(calls["es"]) == 2
    secret_es = [c for c in calls["es"] if c["index"] == SECRET_INDEX]
    assert len(secret_es) == 1
    assert secret_es[0]["filters"].get("classification") == ["secret"]
    # 双索引结果合并后统一走密级兜底过滤（secret 结果在资格内可召回）
    assert len(results) >= 1


async def test_retrieve_switch_off_falls_back_to_single_index(retriever, monkeypatch):
    """开关关闭 + 有 secret 资格用户：完全回退单索引（secret 索引不参与）"""
    user = {
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_secret_preview": True}},
    }
    calls = await _patch_retrieve_env(retriever, monkeypatch, isolation=False, user_context=user)

    await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=user
    )
    assert len(calls["milvus"]) == 1
    assert calls["milvus"][0]["collection"] is None
    assert len(calls["es"]) == 1
    assert calls["es"][0]["index"] is None
