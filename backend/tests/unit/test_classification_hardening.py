"""M1 密级上限校验 单元测试

覆盖：
- classification.py 纯函数（cls_level / cls_gt / cls_ge）
- 条目/QA 写入超过 KB 密级上限被 400 拒绝（_assert_classification_within_limit + API 端点）
- PUT /bases 下调 default_classification / max_classification 时存在更高密级条目被拒绝
- PUT /items 密级提升超过上限被拒绝；AUTO_ESCALATE_KB=True 时自动升级上限
- PUT /items 密级降级走审批流（auto_check_result 标记 classification_downgrade）
"""
import uuid

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.api.v1.knowledge import (
    _assert_classification_within_limit,
    _max_item_classification,
)
from app.core.classification import cls_ge, cls_gt, cls_level
from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest
from app.models.knowledge import KnowledgeBase, KnowledgeGroup, KnowledgeItem


# ==================== classification.py 纯函数 ====================

def test_cls_level_known_values():
    assert cls_level("public") == 0
    assert cls_level("internal") == 1
    assert cls_level("confidential") == 2
    assert cls_level("secret") == 3


def test_cls_level_unknown_falls_back_to_internal():
    """未知/空值按 internal=1 处理（安全默认，不放大权限）"""
    assert cls_level("top_secret") == 1
    assert cls_level("") == 1
    assert cls_level(None) == 1


def test_cls_gt():
    assert cls_gt("secret", "confidential")
    assert cls_gt("confidential", "internal")
    assert cls_gt("internal", "public")
    assert not cls_gt("internal", "internal")
    assert not cls_gt("internal", "secret")
    # 未知值按 internal 比较
    assert not cls_gt("weird", "secret")
    assert cls_gt("secret", "weird")


def test_cls_ge():
    assert cls_ge("secret", "secret")
    assert cls_ge("secret", "confidential")
    assert cls_ge("internal", "internal")
    assert not cls_ge("internal", "confidential")


# ==================== 上限校验 helper（不依赖 DB） ====================

def test_assert_classification_within_limit_ok():
    """密级 ≤ KB 上限：不抛异常"""
    kb = KnowledgeBase(name="kb", max_classification="secret")
    _assert_classification_within_limit(kb, "secret")
    _assert_classification_within_limit(kb, "internal")


def test_assert_classification_within_limit_rejects_above():
    """密级 > KB 上限：抛 400，提示先升级知识库密级上限"""
    kb = KnowledgeBase(name="kb", max_classification="internal")
    with pytest.raises(HTTPException) as exc:
        _assert_classification_within_limit(kb, "confidential")
    assert exc.value.status_code == 400
    assert "密级上限" in exc.value.detail


# ==================== _max_item_classification（最小依赖，test_db） ====================

async def test_max_item_classification(test_db):
    """查询 KB 内密级最高的条目的密级"""
    kb = KnowledgeBase(
        tenant_id=uuid.uuid4(),
        name="kb",
        default_classification="internal",
        max_classification="secret",
    )
    test_db.add(kb)
    await test_db.flush()
    test_db.add_all([
        KnowledgeItem(kb_id=kb.id, title="a", classification="internal"),
        KnowledgeItem(kb_id=kb.id, title="b", classification="secret"),
        KnowledgeItem(kb_id=kb.id, title="c", classification="confidential"),
    ])
    await test_db.flush()
    assert await _max_item_classification(test_db, kb.id) == "secret"


async def test_max_item_classification_empty_kb(test_db):
    """空库返回 None"""
    kb = KnowledgeBase(
        tenant_id=uuid.uuid4(),
        name="kb",
        default_classification="internal",
        max_classification="internal",
    )
    test_db.add(kb)
    await test_db.flush()
    assert await _max_item_classification(test_db, kb.id) is None


# ==================== API 端点校验（client + test_db） ====================

async def _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal") -> str:
    """经 API 创建知识库，返回 kb_id"""
    app.dependency_overrides[get_current_user] = lambda: auth_token_tenant_user
    resp = await client.post("/api/v1/knowledge/bases", json={
        "name": f"kb-{uuid.uuid4().hex[:8]}",
        "default_classification": default_cls,
        "max_classification": max_cls,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["id"]


async def _create_owner_group(test_db) -> str:
    """M8: 直接落库创建责任岗（供密级条目 owner_group_id 使用），返回组 id"""
    g = KnowledgeGroup(name=f"测试责任岗-{uuid.uuid4().hex[:8]}")
    test_db.add(g)
    await test_db.flush()
    return str(g.id)


async def _create_item(client, auth_token_tenant_user, kb_id: str, classification: str = None, owner_group_id: str = None) -> str:
    """经 API 创建手动条目（content 为空，避免触发治理链路），返回 item_id"""
    app.dependency_overrides[get_current_user] = lambda: auth_token_tenant_user
    body = {"kb_id": kb_id, "title": f"item-{uuid.uuid4().hex[:8]}", "content": ""}
    if classification:
        body["classification"] = classification
    if owner_group_id:
        body["owner_group_id"] = owner_group_id
    resp = await client.post("/api/v1/knowledge/items", json=body)
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["id"]


async def test_post_item_rejected_above_kb_limit(client, auth_token_tenant_user):
    """POST /items：条目密级超过 KB 上限 → 400"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal")
    resp = await client.post("/api/v1/knowledge/items", json={
        "kb_id": kb_id,
        "title": "越限条目",
        "classification": "secret",
    })
    assert resp.status_code == 400
    assert "密级上限" in resp.json()["detail"]


async def test_post_item_within_limit_ok(client, auth_token_tenant_user, test_db):
    """POST /items：条目密级 ≤ KB 上限 → 200（confidential 需带责任岗）"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="confidential")
    group_id = await _create_owner_group(test_db)
    item_id = await _create_item(client, auth_token_tenant_user, kb_id, classification="confidential", owner_group_id=group_id)
    assert item_id


async def test_put_base_lower_max_classification_rejected(client, auth_token_tenant_user, test_db):
    """PUT /bases：下调 max_classification 时库内存在更高密级条目 → 400"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="confidential", max_cls="confidential")
    group_id = await _create_owner_group(test_db)
    await _create_item(client, auth_token_tenant_user, kb_id, classification="confidential", owner_group_id=group_id)
    resp = await client.put(f"/api/v1/knowledge/bases/{kb_id}", json={"max_classification": "internal"})
    assert resp.status_code == 400
    assert "密级" in resp.json()["detail"]


async def test_put_base_lower_default_classification_rejected(client, auth_token_tenant_user, test_db):
    """PUT /bases：下调 default_classification 时库内存在更高密级条目 → 400"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="confidential", max_cls="confidential")
    group_id = await _create_owner_group(test_db)
    await _create_item(client, auth_token_tenant_user, kb_id, classification="confidential", owner_group_id=group_id)
    resp = await client.put(f"/api/v1/knowledge/bases/{kb_id}", json={"default_classification": "internal"})
    assert resp.status_code == 400


async def test_put_base_raise_max_classification_ok(client, auth_token_tenant_user):
    """PUT /bases：上调 max_classification（无更高密级条目）→ 200"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal")
    resp = await client.put(f"/api/v1/knowledge/bases/{kb_id}", json={"max_classification": "secret"})
    assert resp.status_code == 200


async def test_put_item_escalate_above_limit_rejected(client, auth_token_tenant_user, test_db):
    """PUT /items：密级提升超过 KB 上限且 AUTO_ESCALATE_KB=False → 400（条目需先有责任岗）"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal")
    group_id = await _create_owner_group(test_db)
    item_id = await _create_item(client, auth_token_tenant_user, kb_id, classification="internal", owner_group_id=group_id)
    resp = await client.put(f"/api/v1/knowledge/items/{item_id}", json={"classification": "secret"})
    assert resp.status_code == 400
    assert "密级上限" in resp.json()["detail"]


async def test_put_item_escalate_auto_escalates_kb(
    client, auth_token_tenant_user, monkeypatch, test_db
):
    """PUT /items：AUTO_ESCALATE_KB=True 时密级提升自动升级 KB 上限并成功"""
    monkeypatch.setattr("app.core.config.settings.AUTO_ESCALATE_KB", True)
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal")
    group_id = await _create_owner_group(test_db)
    item_id = await _create_item(client, auth_token_tenant_user, kb_id, classification="internal", owner_group_id=group_id)
    resp = await client.put(f"/api/v1/knowledge/items/{item_id}", json={"classification": "secret"})
    assert resp.status_code == 200, resp.text
    # KB 上限自动升级为 secret
    kb_resp = await client.get(f"/api/v1/knowledge/bases/{kb_id}")
    assert kb_resp.status_code == 200
    assert kb_resp.json()["data"]["max_classification"] == "secret"


async def test_put_item_downgrade_creates_approval_request(client, auth_token_tenant_user, test_db):
    """PUT /items：密级降级不直接改密级，创建审批请求并标记 classification_downgrade"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="secret", max_cls="secret")
    group_id = await _create_owner_group(test_db)
    item_id = await _create_item(client, auth_token_tenant_user, kb_id, classification="secret", owner_group_id=group_id)
    resp = await client.put(f"/api/v1/knowledge/items/{item_id}", json={"classification": "internal"})
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["classification_downgrade"] is True
    # 条目密级保持 secret（未直接修改）
    item = await test_db.get(KnowledgeItem, uuid.UUID(item_id))
    assert item.classification == "secret"
    # 审批请求已创建并标记降级信息
    req_result = await test_db.execute(
        select(ApprovalRequest).where(
            ApprovalRequest.knowledge_id == uuid.UUID(item_id),
            ApprovalRequest.request_type == "knowledge_item",
            ApprovalRequest.status == "pending",
        )
    )
    req = req_result.scalars().first()
    assert req is not None
    acr = req.auto_check_result or {}
    assert acr.get("classification_downgrade") is True
    assert acr.get("target_classification") == "internal"
    assert acr.get("classification_from") == "secret"


async def test_qa_pair_rejected_when_item_above_limit(client, auth_token_tenant_user, test_db):
    """POST /qa-pairs：条目密级超过 KB 上限（历史越限数据）→ 400"""
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal")
    # 直接插入越限条目，模拟历史数据
    item = KnowledgeItem(
        kb_id=uuid.UUID(kb_id),
        title="历史越限条目",
        classification="secret",
        content=None,
    )
    test_db.add(item)
    await test_db.flush()
    resp = await client.post("/api/v1/knowledge/qa-pairs", json={
        "knowledge_id": str(item.id),
        "question": "测试问题",
        "answer": "测试答案",
    })
    assert resp.status_code == 400
    assert "密级上限" in resp.json()["detail"]
