"""租户可见性一致性回归测试（_tenant_visible vs 详情/操作类端点）

背景
----
列表查询使用 `_scope_filter`：super_admin(scope=None) 全量；其他角色可见
「全局行(tenant_id IS NULL) + 本租户行」。但详情/操作类端点曾用
`tenant_id != scope` 严格相等判定，导致租户级管理员在列表里能看到全局资源，
点进去却报「不存在」。典型复现：超管创建的全局连接器(tenant_id IS NULL)，
租户管理员点「测试」返回 404「连接器不存在」。

本测试锁定：
1. `_tenant_visible` 真值表（须与 `_scope_filter` 同语义）；
2. 全局连接器对租户管理员不再 404（修复点，含 HTTP 端点路径）；
3. 他租户资源对租户管理员仍 404（确认隔离未被打开）；
4. 其余 4 处知识条目/KB 判定无跨租户泄漏。
"""
import uuid

import pytest
from fastapi import HTTPException

from app.api.v1 import governance as gov_api
from app.core.security import get_current_user
from app.main import app
from app.models.governance import DataSourceConnector
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant

from tests.unit.test_governance_helpers import TENANT_ID

OTHER_TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000200")

# 租户级管理员（非 super_admin，tenant_id 非空 → _tenant_scope 返回自身租户）
TENANT_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000003",
    "role": "tenant_admin",
    "tenant_id": str(TENANT_ID),
}


@pytest.fixture
def tenant_admin_client(client):
    app.dependency_overrides[get_current_user] = lambda: TENANT_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


async def _seed_two_tenants_with_kb(test_db):
    """种子两个租户 + 各自知识库，返回 (本租户 kb_id, 他租户 kb_id)"""
    test_db.add(Tenant(id=TENANT_ID, name="租户A", code="gov_tv_a"))
    test_db.add(Tenant(id=OTHER_TENANT_ID, name="租户B", code="gov_tv_b"))
    own_kb = KnowledgeBase(tenant_id=TENANT_ID, name="本租户库")
    other_kb = KnowledgeBase(tenant_id=OTHER_TENANT_ID, name="他租户库")
    test_db.add_all([own_kb, other_kb])
    await test_db.flush()
    return own_kb.id, other_kb.id


async def _add_item(test_db, kb_id, title) -> uuid.UUID:
    item = KnowledgeItem(kb_id=kb_id, title=title, content="内容",
                         content_type="manual", status="draft")
    test_db.add(item)
    await test_db.flush()
    return item.id


# ==================== 1. _tenant_visible 真值表 ====================

def test_tenant_visible_truth_table():
    """与 _scope_filter 同语义：scope=None 全量；全局行(owner None)对所有租户可见；否则须相等"""
    other = uuid.uuid4()
    # scope 为空（super_admin 未切换）= 全量可见
    assert gov_api._tenant_visible(uuid.uuid4(), None) is True
    assert gov_api._tenant_visible(None, None) is True
    # 全局行（tenant_id IS NULL）= 所有租户可见
    assert gov_api._tenant_visible(None, TENANT_ID) is True
    # 本租户行
    assert gov_api._tenant_visible(TENANT_ID, TENANT_ID) is True
    # 他租户行
    assert gov_api._tenant_visible(other, TENANT_ID) is False


# ==================== 2/3. _get_connector 可见性（用户复现路径） ====================

async def test_get_connector_global_visible_for_tenant_admin(test_db):
    """修复点：全局连接器(tenant_id IS NULL)对租户管理员不再抛 404"""
    connector = DataSourceConnector(
        id=uuid.uuid4(), name="全局连接器", connector_type="http_api", tenant_id=None,
    )
    test_db.add(connector)
    await test_db.flush()

    got = await gov_api._get_connector(test_db, connector.id, TENANT_ADMIN)
    assert got.id == connector.id


async def test_get_connector_own_tenant_visible(test_db):
    """本租户连接器对租户管理员可见"""
    connector = DataSourceConnector(
        id=uuid.uuid4(), name="本租户连接器", connector_type="http_api", tenant_id=TENANT_ID,
    )
    test_db.add(connector)
    await test_db.flush()

    got = await gov_api._get_connector(test_db, connector.id, TENANT_ADMIN)
    assert got.id == connector.id


async def test_get_connector_other_tenant_404(test_db):
    """反向用例：他租户连接器对租户管理员仍抛 404（隔离未被打开）"""
    connector = DataSourceConnector(
        id=uuid.uuid4(), name="他租户连接器", connector_type="http_api",
        tenant_id=OTHER_TENANT_ID,
    )
    test_db.add(connector)
    await test_db.flush()

    with pytest.raises(HTTPException) as ei:
        await gov_api._get_connector(test_db, connector.id, TENANT_ADMIN)
    assert ei.value.status_code == 404
    assert ei.value.detail == "连接器不存在"


async def test_connector_test_endpoint_global_connector(
    tenant_admin_client, test_db, monkeypatch
):
    """HTTP 端点路径：租户管理员对全局连接器调用 /test 应为 200 而非 404 连接器不存在"""
    async def _fake_test(source_type, config):
        return {"status": "connected", "detail": "ok", "elapsed_ms": 1}

    monkeypatch.setattr(
        "app.rag.data_source_engine.data_source_engine.test", _fake_test)

    connector = DataSourceConnector(
        id=uuid.uuid4(), name="全局连接器", connector_type="http_api",
        config={"url": "http://example.com/api"}, tenant_id=None,
    )
    test_db.add(connector)
    await test_db.flush()

    resp = await tenant_admin_client.post(
        f"/api/v1/governance/connectors/{connector.id}/test")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "connected"


async def test_connector_test_endpoint_other_tenant_404(
    tenant_admin_client, test_db
):
    """HTTP 端点路径：他租户连接器 → 404（隔离未被打开）"""
    connector = DataSourceConnector(
        id=uuid.uuid4(), name="他租户连接器", connector_type="http_api",
        tenant_id=OTHER_TENANT_ID,
    )
    test_db.add(connector)
    await test_db.flush()

    resp = await tenant_admin_client.post(
        f"/api/v1/governance/connectors/{connector.id}/test")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "连接器不存在"


# ==================== 4. 其余 4 处知识条目/KB 判定的隔离回归 ====================

async def test_documents_detail_isolates_other_tenant(tenant_admin_client, test_db):
    """GET /documents/{id}：本租户可见、他租户 404（含 KB 归属判定）"""
    own_kb, other_kb = await _seed_two_tenants_with_kb(test_db)
    own_item = await _add_item(test_db, own_kb, "本租户文档")
    other_item = await _add_item(test_db, other_kb, "他租户文档")

    resp = await tenant_admin_client.get(
        f"/api/v1/governance/documents/{own_item}")
    assert resp.status_code == 200, resp.text

    resp = await tenant_admin_client.get(
        f"/api/v1/governance/documents/{other_item}")
    assert resp.status_code == 404
    assert resp.json()["detail"] == "文档不存在"


async def test_documents_actions_isolates_other_tenant(
    tenant_admin_client, test_db, monkeypatch
):
    """POST /documents/actions：逐条返回，他租户条目 success=False 且不整体抛异常"""
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline",
                        lambda *a, **k: None)
    own_kb, other_kb = await _seed_two_tenants_with_kb(test_db)
    own_item = await _add_item(test_db, own_kb, "本租户文档")
    other_item = await _add_item(test_db, other_kb, "他租户文档")

    resp = await tenant_admin_client.post("/api/v1/governance/documents/actions", json={
        "action": "mark_reviewed",
        "knowledge_ids": [str(own_item), str(other_item)],
    })
    assert resp.status_code == 200, resp.text
    results = {r["knowledge_id"]: r for r in resp.json()["data"]["results"]}
    assert results[str(own_item)]["success"] is True
    assert results[str(other_item)]["success"] is False
    assert "无权操作" in results[str(other_item)]["error"]


async def test_pipelines_isolates_other_tenant(
    tenant_admin_client, test_db, monkeypatch
):
    """POST /pipelines：KB 归属校验，他租户条目 → 404"""
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline",
                        lambda *a, **k: None)
    own_kb, other_kb = await _seed_two_tenants_with_kb(test_db)
    other_item = await _add_item(test_db, other_kb, "他租户文档")

    resp = await tenant_admin_client.post("/api/v1/governance/pipelines", json={
        "source_id": str(other_item), "source_type": "document",
    })
    assert resp.status_code == 404
    assert resp.json()["detail"] == "知识条目不存在"


async def test_graph_enqueue_review_isolates_other_tenant(
    tenant_admin_client, test_db
):
    """POST /graph/relations/enqueue-review：他租户条目 → 404"""
    own_kb, other_kb = await _seed_two_tenants_with_kb(test_db)
    other_item = await _add_item(test_db, other_kb, "他租户文档")

    resp = await tenant_admin_client.post(
        "/api/v1/knowledge/graph/relations/enqueue-review", json={
            "knowledge_id": str(other_item),
            "relations": [{"subject": "泵", "predicate": "位于", "object": "泵房"}],
        })
    assert resp.status_code == 404
    assert resp.json()["detail"] == "知识条目不存在"
