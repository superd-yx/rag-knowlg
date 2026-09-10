"""P1-17 Task 13：演示价值可视化——权限沙盘 preview-search 接口 单元测试

覆盖：
- 非管理员调用返回 403（不越权）
- 同一问题双视角对比：管理员全可见 / 受限用户仅 public/internal + 成员 KB
- 被隔离文档（confidential/secret 且非成员 KB）聚合正确
- KB 成员资格放行密级文档
- admin 调用者租户作用域收敛（body.tenant_id 被忽略，不跨租户）
- 检索失败降级为空结果不抛异常
"""
import uuid

import pytest

from app.core.security import get_current_user
from app.main import app

ALL_DOCS = [
    {
        "chunk_id": "c1",
        "title": "公开流程手册",
        "content": "报销与审批流程说明",
        "classification": "public",
        "knowledge_base_id": "kb-open",
        "kb_name": "流程制度库",
        "source": "vector",
        "relevance_score": 0.9,
    },
    {
        "chunk_id": "c2",
        "title": "薪酬保密制度",
        "content": "薪酬体系与保密要求",
        "classification": "confidential",
        "knowledge_base_id": "kb-secret",
        "kb_name": "人事制度库",
        "source": "vector",
        "relevance_score": 0.85,
    },
    {
        "chunk_id": "c3",
        "title": "高管任命决议",
        "content": "高管任命与组织调整决议",
        "classification": "secret",
        "knowledge_base_id": "kb-secret2",
        "kb_name": "组织干部库",
        "source": "vector",
        "relevance_score": 0.8,
    },
]

RESTRICTED_TITLES = ("薪酬保密制度", "高管任命决议")


class _FakeHybridRetriever:
    """模拟 HybridRetriever：源头过滤语义与 P0-01 一致（admin 全可见，user 按密级+KB 成员）"""

    def __init__(self):
        self.permission_filtered_count = 0

    async def retrieve(self, query, top_k=10, query_embedding=None, user_context=None):
        ctx = user_context or {}
        if ctx.get("role") == "admin":
            return [dict(d) for d in ALL_DOCS]
        members = ctx.get("kb_memberships") or set()
        out = []
        for d in ALL_DOCS:
            if d["classification"] in ("public", "internal"):
                out.append(dict(d))
                continue
            kb_id = d.get("knowledge_base_id")
            if kb_id and kb_id in members:
                out.append(dict(d))
        # 受限用户：统计被源头拦截的条数（密级且非成员 KB）
        self.permission_filtered_count = len(ALL_DOCS) - len(out)
        return out


@pytest.fixture
def mock_retriever(monkeypatch):
    monkeypatch.setattr("app.api.v1.governance.HybridRetriever", _FakeHybridRetriever)


@pytest.fixture
def admin_client(client, mock_retriever):
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": str(uuid.uuid4()),
        "role": "admin",
        "tenant_id": "t-tenant-1",
        "username": "admin1",
    }
    yield client
    app.dependency_overrides.pop(get_current_user, None)


async def test_preview_search_non_admin_forbidden(client, mock_retriever):
    """普通用户调用返回 403（权限沙盘仅管理端可用）"""
    app.dependency_overrides[get_current_user] = lambda: {
        "user_id": str(uuid.uuid4()),
        "role": "user",
        "tenant_id": "t-tenant-1",
        "username": "zhangsan",
    }
    resp = await client.post("/api/v1/governance/preview-search", json={
        "query": "薪酬保密制度",
        "as_role": "user",
        "kb_memberships": [],
    })
    app.dependency_overrides.pop(get_current_user, None)
    assert resp.status_code == 403


async def test_preview_search_dual_view_and_blocked_docs(admin_client):
    """同一问题：管理员全可见，受限用户仅 public，被隔离文档聚合正确"""
    resp = await admin_client.post("/api/v1/governance/preview-search", json={
        "query": "薪酬制度与任命决议",
        "as_role": "user",
        "kb_memberships": [],
        "top_k": 10,
    })
    assert resp.status_code == 200
    data = resp.json()["data"]

    views = data["views"]
    assert views["admin"]["total"] == 3
    assert views["restricted"]["total"] == 1
    assert views["restricted"]["sources"][0]["title"] == "公开流程手册"
    # 受限视角未泄露密级文档内容
    leaked = [s["title"] for s in views["restricted"]["sources"]]
    assert not any(t in leaked for t in RESTRICTED_TITLES)

    # 被隔离文档：薪酬保密制度(confidential) + 高管任命决议(secret)
    blocked = {b["title"]: b for b in data["blocked_docs"]}
    assert set(blocked.keys()) == set(RESTRICTED_TITLES)
    assert blocked["薪酬保密制度"]["classification"] == "confidential"
    assert blocked["高管任命决议"]["classification"] == "secret"

    # 摘要内容
    assert "管理员视角" in views["admin"]["summary"]
    assert "受限用户视角" in views["restricted"]["summary"]


async def test_preview_search_kb_membership_grants_access(admin_client):
    """受限用户具备 kb-secret 成员资格：confidential 可见，secret（非成员 KB）仍被隔离"""
    resp = await admin_client.post("/api/v1/governance/preview-search", json={
        "query": "薪酬制度与任命决议",
        "as_role": "user",
        "kb_memberships": ["kb-secret"],
        "top_k": 10,
    })
    assert resp.status_code == 200
    data = resp.json()["data"]

    titles = {s["title"] for s in data["views"]["restricted"]["sources"]}
    assert "公开流程手册" in titles
    assert "薪酬保密制度" in titles          # 成员 KB 内密级放行
    assert "高管任命决议" not in titles      # 非成员 KB secret 仍隔离

    blocked = {b["title"] for b in data["blocked_docs"]}
    assert "高管任命决议" in blocked
    assert "薪酬保密制度" not in blocked


async def test_preview_search_admin_tenant_scope_enforced(admin_client):
    """admin 调用者：body.tenant_id 被忽略，强制使用自身租户（不越权跨租户）"""
    resp = await admin_client.post("/api/v1/governance/preview-search", json={
        "query": "薪酬制度",
        "as_role": "user",
        "tenant_id": "t-other-tenant",   # 越权指定其他租户 → 被忽略
        "kb_memberships": [],
    })
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["tenant_id"] == "t-tenant-1"


async def test_preview_search_invalid_restricted_role_defaults_to_user(admin_client):
    """as_role 传 admin 等越权角色时回退为 user，不允许模拟管理员视角"""
    resp = await admin_client.post("/api/v1/governance/preview-search", json={
        "query": "薪酬制度",
        "as_role": "admin",
        "kb_memberships": [],
    })
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["restricted"]["role"] == "user"
    assert data["views"]["restricted"]["total"] == 1  # 仍为受限视角


async def test_preview_search_retrieve_failure_degrades(admin_client, monkeypatch):
    """检索失败降级为空结果，不抛异常"""
    class _BoomRetriever:
        async def retrieve(self, *a, **k):
            raise RuntimeError("后端不可达")

    monkeypatch.setattr("app.api.v1.governance.HybridRetriever", _BoomRetriever)
    resp = await admin_client.post("/api/v1/governance/preview-search", json={
        "query": "任意问题",
        "as_role": "user",
        "kb_memberships": [],
    })
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["views"]["admin"]["total"] == 0
    assert data["views"]["restricted"]["total"] == 0
    assert data["blocked_docs"] == []
