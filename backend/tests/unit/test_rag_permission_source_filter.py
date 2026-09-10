"""P0-01 权限进检索：密级/KB 成员源头过滤 单元测试

覆盖：
- _build_milvus_filter / _build_es_filter：不同角色/成员资格的源头过滤表达式
- 密级越权用例不依赖后置过滤（断言 filter 表达式正确 + mock 后端层断言 filter 参数）
- 管理员/超管不被密级过滤
- 源头拦截计数（permission_filtered_count 新语义）
- _post_filter_by_permission 保留为兜底（legacy 无 kb_id 数据）
"""
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.rag.retriever import HybridRetriever


@pytest.fixture
def retriever():
    return HybridRetriever()


# ==================== Milvus filter 表达式 ====================

def test_build_milvus_filter_super_admin_global(retriever):
    """平台级 super_admin（无租户）：全局可见，不加任何过滤"""
    assert retriever._build_milvus_filter(
        {"tenant_id": None, "role": "super_admin", "kb_memberships": "*"}
    ) is None


def test_build_milvus_filter_admin_tenant_only(retriever):
    """归属租户的 admin：全部可见，仅 tenant 隔离，不加密级过滤"""
    expr = retriever._build_milvus_filter({"tenant_id": "t1", "role": "admin"})
    assert expr == 'tenant_id == "t1"'
    assert "classification" not in expr


def test_build_milvus_filter_user_with_kb_memberships(retriever):
    """普通 user + KB 成员资格 + 密级直访策略：public/internal OR (confidential/secret AND kb_id in [...])"""
    expr = retriever._build_milvus_filter({
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "member", "kb2": "viewer"},
        "kb_policies": {
            "kb1": {"allow_confidential_preview": True, "allow_secret_preview": True},
            "kb2": {"allow_confidential_preview": True},
        },
    })
    assert expr == (
        'tenant_id == "t1" and (classification in ["public", "internal"] or '
        '(classification == "confidential" and kb_id in ["kb1", "kb2"]) or '
        '(classification == "secret" and kb_id in ["kb1"]))'
    )


def test_build_milvus_filter_user_only_membership_no_policy(retriever):
    """普通 user + KB 成员资格但无密级直访策略：敏感内容默认不可见（严格治理语义）"""
    expr = retriever._build_milvus_filter({
        "tenant_id": "t1", "role": "user",
        "kb_memberships": {"kb1": "member", "kb2": "viewer"},
    })
    # 无 policies → 仅 public/internal 直见，confidential/secret 走审批提权
    assert expr == 'tenant_id == "t1" and (classification in ["public", "internal"])'


def test_build_milvus_filter_user_kb_admin_membership(retriever):
    """普通 user 作为 kb_admin：无需策略即可直访该库全部密级"""
    expr = retriever._build_milvus_filter({
        "tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "kb_admin"},
    })
    assert expr == (
        'tenant_id == "t1" and (classification in ["public", "internal"] or '
        '(classification == "confidential" and kb_id in ["kb1"]) or '
        '(classification == "secret" and kb_id in ["kb1"]))'
    )


def test_build_milvus_filter_user_set_memberships(retriever):
    """chat.py 传入 dict 格式的 kb_memberships 兼容；set 格式不含角色/策略，仅 public/internal"""
    expr = retriever._build_milvus_filter({
        "tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_confidential_preview": True}},
    })
    assert expr.startswith('tenant_id == "t1" and (classification in ["public", "internal"] or ')
    assert 'kb_id in ["kb1"]' in expr


def test_build_milvus_filter_user_without_kb(retriever):
    """普通 user 无任何 KB 成员资格：只能看到 public/internal"""
    expr = retriever._build_milvus_filter({
        "tenant_id": "t1", "role": "user", "kb_memberships": {},
    })
    assert expr == 'tenant_id == "t1" and classification in ["public", "internal"]'


def test_build_milvus_filter_user_no_tenant(retriever):
    """无租户的普通用户：安全默认，不返回任何向量结果"""
    assert retriever._build_milvus_filter(
        {"tenant_id": None, "role": "user"}
    ) == 'tenant_id == "__none__"'


def test_build_milvus_filter_switched_tenant(retriever):
    """显式切租户：按切到的租户过滤（不加密级，保持既有语义）"""
    assert retriever._build_milvus_filter(
        {"tenant_id": None, "role": "super_admin", "switched_tenant_id": "t2"}
    ) == 'tenant_id == "t2"'


# ==================== ES filter 结构 ====================

def test_build_es_filter_user_with_kb_memberships(retriever):
    """普通 user + KB 成员资格 + 密级直访策略：输出 kb_access 结构（es_client 转 bool.should）"""
    filters = retriever._build_es_filter({
        "tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_confidential_preview": True}},
    })
    assert filters == {
        "tenant_id": "t1",
        "kb_access": [{"classification": "confidential", "kb_ids": ["kb1"]}],
    }


def test_build_es_filter_user_without_kb(retriever):
    """普通 user 无 KB 成员资格：仅 classification in [public, internal]"""
    filters = retriever._build_es_filter({
        "tenant_id": "t1", "role": "user", "kb_memberships": set(),
    })
    assert filters == {"tenant_id": "t1", "classification": ["public", "internal"]}


def test_build_es_filter_admin_tenant_only(retriever):
    """归属租户的 admin：仅 tenant 隔离，不加密级过滤"""
    filters = retriever._build_es_filter({"tenant_id": "t1", "role": "admin"})
    assert filters == {"tenant_id": "t1"}
    assert "classification" not in filters
    assert "kb_access" not in filters


def test_build_es_filter_super_admin_global(retriever):
    """平台级 super_admin（无租户）：不加任何过滤"""
    assert retriever._build_es_filter(
        {"tenant_id": None, "role": "super_admin", "kb_memberships": "*"}
    ) is None


def test_es_filter_clauses_kb_access_builds_bool_should():
    """es_client._build_filter_clauses：kb_access 转 OR 分支（不依赖后置过滤）"""
    from app.rag.es_client import ESClientManager

    es = object.__new__(ESClientManager)
    clauses = es._build_filter_clauses({
        "tenant_id": "t1",
        "kb_access": {"classification": ["confidential", "secret"], "kb_ids": ["kb1"]},
    })
    assert {"term": {"tenant_id": "t1"}} in clauses
    should = next(
        c["bool"]["should"]
        for c in clauses
        if isinstance(c, dict) and "bool" in c and "should" in c["bool"]
    )
    # 分支 1：public/internal 直接可见
    assert {"terms": {"classification": ["public", "internal"]}} in should
    # 分支 2：confidential/secret 且属于 kb1
    restricted = [s for s in should if "bool" in s][0]["bool"]["must"]
    assert {"terms": {"classification": ["confidential", "secret"]}} in restricted
    assert {"terms": {"knowledge_base_id": ["kb1"]}} in restricted


def test_es_filter_clauses_blocked_count_uses_must_not():
    """es_client._build_filter_clauses：knowledge_base_id_not 转 bool.must_not（源头拦截计数）"""
    from app.rag.es_client import ESClientManager

    es = object.__new__(ESClientManager)
    clauses = es._build_filter_clauses({
        "tenant_id": "t1",
        "classification": ["confidential", "secret"],
        "knowledge_base_id_not": ["kb1"],
    })
    assert {"term": {"tenant_id": "t1"}} in clauses
    assert {"terms": {"classification": ["confidential", "secret"]}} in clauses
    assert {
        "bool": {"must_not": [{"terms": {"knowledge_base_id": ["kb1"]}}]}
    } in clauses


# ==================== 源头拦截计数 ====================

def test_build_blocked_count_expressions(retriever):
    """受限用户源头拦截计数表达式：密级 + KB 成员 not in"""
    user = {"tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"}}
    assert retriever._build_blocked_milvus_count_expr(user) == (
        'tenant_id == "t1" and classification in ["confidential", "secret"]'
        ' and kb_id not in ["kb1"]'
    )
    assert retriever._build_blocked_es_count_filters(user) == {
        "tenant_id": "t1",
        "classification": ["confidential", "secret"],
        "knowledge_base_id_not": ["kb1"],
    }
    # 无成员资格：不拼接 kb_id not in []
    empty = {"tenant_id": "t1", "role": "user", "kb_memberships": set()}
    assert retriever._build_blocked_milvus_count_expr(empty) == (
        'tenant_id == "t1" and classification in ["confidential", "secret"]'
    )
    assert "knowledge_base_id_not" not in retriever._build_blocked_es_count_filters(empty)


async def test_count_blocked_with_timeout_sum_milvus_and_es(retriever, monkeypatch):
    """源头拦截计数 = Milvus count + ES count"""
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.count", lambda expr: 3)
    monkeypatch.setattr("app.rag.es_client.es_client.count", lambda filters: 2)
    n = await retriever._count_blocked_with_timeout(
        {"tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"}}
    )
    assert n == 5


async def test_count_blocked_with_timeout_failure_degrades_to_zero(retriever, monkeypatch):
    """计数失败静默降级为 0，不影响主流程"""
    def _raise(*args, **kwargs):
        raise ConnectionError("不可达")
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.count", _raise)
    monkeypatch.setattr("app.rag.es_client.es_client.count", _raise)
    n = await retriever._count_blocked_with_timeout(
        {"tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"}}
    )
    assert n == 0


# ==================== 后置过滤兜底 ====================

def test_post_filter_by_permission_backstop_drops_unauthorized_secret(retriever):
    """后置兜底：无直访策略的 secret 改为 M9 脱敏披露保留，低于脱敏起点的 confidential 丢弃"""
    ctx = {
        "role": "user", "tenant_id": "t1",
        "kb_memberships": {"kb1": "member", "kb2": "member"},
        "kb_policies": {"kb1": {"allow_confidential_preview": True, "allow_secret_preview": True}},
    }
    results = [
        {"chunk_id": "a", "classification": "internal", "content": "普通"},
        {"chunk_id": "b", "classification": "confidential", "knowledge_base_id": "kb1", "content": "x"},  # 直访放行
        {"chunk_id": "c", "classification": "secret", "knowledge_base_id": "kb2", "content": "绝密 123456"},  # 无策略 → M9 脱敏披露
        {"chunk_id": "d", "classification": "confidential", "kb_id": None, "content": "x"},  # legacy 无 kb_id + 低于 secret 起点 → 丢弃
    ]
    out = retriever._post_filter_by_permission(results, ctx)
    assert [r["chunk_id"] for r in out] == ["a", "b", "c"]
    assert out[2]["masked"] is True
    assert out[2]["need_approval"] is True
    assert out[2]["masked_summary"]
    assert "123456" not in (out[2].get("content") or "")
    assert retriever.masked_count == 1
    assert retriever.permission_filtered_count == 1


def test_post_filter_by_permission_admin_all_visible(retriever):
    """管理员不被密级过滤"""
    ctx = {"role": "admin", "tenant_id": "t1"}
    results = [
        {"chunk_id": "a", "classification": "secret", "knowledge_base_id": "other-kb"},
    ]
    assert len(retriever._post_filter_by_permission(results, ctx)) == 1


# ==================== 检索主流程：源头隔离（mock 后端层断言 filter 参数） ====================

async def _setup_retrieve_mocks(retriever, monkeypatch, milvus_result, es_result):
    """公共 mock：关闭 reranker/graph，mock 搜索/embedding/enrich/title"""
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_GRAPH", False)
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search",
                        lambda *a, **k: milvus_result)
    monkeypatch.setattr("app.rag.es_client.es_client.search",
                        lambda *a, **k: es_result)
    embed_mock = AsyncMock(return_value=[0.1] * 1024)
    monkeypatch.setattr("app.rag.embedding.embedding_manager.embed_query", embed_mock)
    monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
    monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))
    monkeypatch.setattr(retriever, "_title_entity_search", AsyncMock(return_value=[]))
    return embed_mock


async def test_retrieve_passes_source_filters_to_backends(retriever, monkeypatch):
    """普通 user：源头过滤条件传给 Milvus/ES（不依赖后置过滤）"""
    captured = {}

    def _fake_milvus(query_vector, top_k=10, filter_expr=None):
        captured["milvus_expr"] = filter_expr
        return [{"chunk_id": "c1", "score": 0.9, "classification": "confidential", "kb_id": "kb1"}]

    def _fake_es(query, top_k=10, filters=None):
        captured["es_filters"] = filters
        return [{"chunk_id": "c2", "content": "x", "score": 5.0,
                 "classification": "confidential", "knowledge_base_id": "kb1"}]

    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_GRAPH", False)
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _fake_milvus)
    monkeypatch.setattr("app.rag.es_client.es_client.search", _fake_es)
    monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
    monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))
    monkeypatch.setattr(retriever, "_title_entity_search", AsyncMock(return_value=[]))

    user_context = {
        "tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_confidential_preview": True, "allow_secret_preview": True}},
    }
    results = await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=user_context
    )
    # 源头过滤表达式正确（密级越权在源头拦截，不依赖后置过滤）
    assert captured["milvus_expr"] == (
        'tenant_id == "t1" and (classification in ["public", "internal"] or '
        '(classification == "confidential" and kb_id in ["kb1"]) or '
        '(classification == "secret" and kb_id in ["kb1"]))'
    )
    assert captured["es_filters"] == {
        "tenant_id": "t1",
        "kb_access": [
            {"classification": "confidential", "kb_ids": ["kb1"]},
            {"classification": "secret", "kb_ids": ["kb1"]},
        ],
    }
    # 用户是 kb1 成员，confidential 结果仍可召回
    assert len(results) >= 1


async def test_retrieve_admin_not_classification_filtered(retriever, monkeypatch):
    """管理员/超管：同一问题检索不被密级过滤（仅 tenant 隔离）"""
    captured = {}

    def _fake_milvus(query_vector, top_k=10, filter_expr=None):
        captured["milvus_expr"] = filter_expr
        return [{"chunk_id": "c1", "score": 0.9, "classification": "secret"}]

    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_RERANKER", False)
    monkeypatch.setattr("app.core.config.settings.RAG_ENABLE_GRAPH", False)
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.search", _fake_milvus)
    monkeypatch.setattr("app.rag.es_client.es_client.search",
                        lambda *a, **k: [{"chunk_id": "c2", "content": "x", "score": 5.0,
                                          "classification": "secret"}])
    monkeypatch.setattr("app.rag.embedding.embedding_manager._model", MagicMock())
    monkeypatch.setattr(retriever, "_enrich_content", AsyncMock(side_effect=lambda r: r))
    monkeypatch.setattr(retriever, "_title_entity_search", AsyncMock(return_value=[]))

    admin_ctx = {"tenant_id": "t1", "role": "admin"}
    results = await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=admin_ctx
    )
    assert captured["milvus_expr"] == 'tenant_id == "t1"'
    assert "classification" not in captured["milvus_expr"]
    assert len(results) >= 1


async def test_retrieve_source_count_written_for_restricted_user(retriever, monkeypatch):
    """受限用户：permission_filtered_count 记录源头拦截数（Milvus + ES）"""
    await _setup_retrieve_mocks(
        retriever, monkeypatch,
        milvus_result=[{"chunk_id": "c1", "score": 0.9, "classification": "internal"}],
        es_result=[{"chunk_id": "c2", "content": "x", "score": 5.0,
                    "classification": "internal"}],
    )
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.count", lambda expr: 3)
    monkeypatch.setattr("app.rag.es_client.es_client.count", lambda filters: 2)

    user_context = {"tenant_id": "t1", "role": "user", "kb_memberships": {"kb1": "member"}}
    await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=user_context
    )
    assert retriever.permission_filtered_count == 5


async def test_retrieve_admin_skips_source_count(retriever, monkeypatch):
    """管理员/超管不执行源头拦截计数（无受限语义）"""
    milvus_count_mock = MagicMock(return_value=99)
    es_count_mock = MagicMock(return_value=99)
    await _setup_retrieve_mocks(
        retriever, monkeypatch,
        milvus_result=[{"chunk_id": "c1", "score": 0.9, "classification": "secret"}],
        es_result=[],
    )
    monkeypatch.setattr("app.rag.milvus_client.milvus_client.count", milvus_count_mock)
    monkeypatch.setattr("app.rag.es_client.es_client.count", es_count_mock)

    admin_ctx = {"tenant_id": "t1", "role": "admin"}
    await retriever.retrieve(
        "测试查询", top_k=5, query_embedding=[0.1] * 1024, user_context=admin_ctx
    )
    assert retriever.permission_filtered_count == 0
    milvus_count_mock.assert_not_called()
    es_count_mock.assert_not_called()
