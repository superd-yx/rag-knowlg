"""P0-02 知识生命周期：生效/失效策略 单元测试

覆盖：
- embedding_task.lifecycle_skip_reason：过期/未生效 → 跳过向量化
- retriever._filter_by_lifecycle：DB 级即时过滤（到期 100% 不召回）+ 计数
- API：创建/更新/列表/详情返回 effective_at/expire_at，显式 null 可清除效期
"""
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User
from app.rag.retriever import HybridRetriever
from app.workers.embedding_task import lifecycle_skip_reason


# ==================== 索引写入过滤（embedding_task） ====================

def test_lifecycle_skip_reason_expired():
    """expire_at 已过 → 跳过向量化（reason=expired）"""
    now = datetime.utcnow()
    assert lifecycle_skip_reason(
        None, now - timedelta(days=1), now=now
    ) == "expired"


def test_lifecycle_skip_reason_not_effective():
    """effective_at 未到 → 跳过向量化（reason=not_effective）"""
    now = datetime.utcnow()
    assert lifecycle_skip_reason(
        now + timedelta(days=1), None, now=now
    ) == "not_effective"


def test_lifecycle_skip_reason_within_window():
    """生效期内（或未设效期）→ 不跳过"""
    now = datetime.utcnow()
    assert lifecycle_skip_reason(
        now - timedelta(days=1), now + timedelta(days=1), now=now
    ) is None
    assert lifecycle_skip_reason(None, None, now=now) is None
    # 边界：恰好到期视为已过期
    assert lifecycle_skip_reason(None, now, now=now) == "expired"
    # 边界：恰好生效不视为未生效
    assert lifecycle_skip_reason(now, None, now=now) is None


# ==================== 检索期 DB 级过滤（retriever） ====================

@pytest.fixture
def retriever():
    return HybridRetriever()


def test_filter_by_lifecycle_drops_expired_and_not_effective(retriever):
    """到期/未生效结果被丢弃，有效与未设效期结果保留"""
    now = datetime.utcnow()
    results = [
        {"chunk_id": "a", "effective_at": now - timedelta(days=1), "expire_at": now + timedelta(days=1)},  # 有效
        {"chunk_id": "b", "expire_at": now - timedelta(minutes=1)},  # 已过期
        {"chunk_id": "c", "effective_at": now + timedelta(hours=1)},  # 未生效
        {"chunk_id": "d"},  # 未设效期
        {"chunk_id": "e", "effective_at": None, "expire_at": None},  # 显式 None
    ]
    out = retriever._filter_by_lifecycle(results)
    assert [r["chunk_id"] for r in out] == ["a", "d", "e"]
    assert retriever.lifecycle_filtered_count == 2


def test_filter_by_lifecycle_boundary_expire_at_equals_now(retriever):
    """边界：expire_at 恰好等于当前时间 → 视为已到期，不召回"""
    now = datetime.utcnow()
    out = retriever._filter_by_lifecycle([{"chunk_id": "x", "expire_at": now}])
    assert out == []
    assert retriever.lifecycle_filtered_count == 1


def test_filter_by_lifecycle_empty_input(retriever):
    """空结果集：不报错、不计数"""
    assert retriever._filter_by_lifecycle([]) == []
    assert retriever.lifecycle_filtered_count == 0


# ==================== API：效期字段的创建/更新/返回 ====================

SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000500")
USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")


async def _seed_kb(test_db) -> uuid.UUID:
    test_db.add(Tenant(id=TENANT_ID, name="测试租户_生命周期", code="test_lifecycle"))
    test_db.add(User(
        id=USER_ID,
        tenant_id=TENANT_ID,
        username="lifecycle_user",
        display_name="生命周期用户",
        role="user",
        status="active",
        hashed_password="x",
    ))
    kb = KnowledgeBase(tenant_id=TENANT_ID, name="生命周期测试知识库", created_by=USER_ID)
    test_db.add(kb)
    await test_db.flush()
    return kb.id


@pytest.mark.integration
async def test_api_create_update_list_effective_expire(client, test_db):
    """创建带效期 → 详情/列表返回 → PUT 修改/清除效期"""
    kb_id = await _seed_kb(test_db)
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        # 1) 创建时带效期
        resp = await client.post("/api/v1/knowledge/items", json={
            "kb_id": str(kb_id),
            "title": "生命周期条目",
            "content": "内容",
            "effective_at": "2026-01-01T00:00:00Z",
            "expire_at": "2027-01-01T00:00:00Z",
        })
        assert resp.status_code == 200, resp.text
        item_id = resp.json()["data"]["id"]

        # DB 落库为 UTC naive
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
        )).scalar_one()
        assert item.effective_at == datetime(2026, 1, 1)
        assert item.expire_at == datetime(2027, 1, 1)

        # 2) 详情返回效期字段（带 +00:00 序列化）
        detail = (await client.get(f"/api/v1/knowledge/items/{item_id}")).json()["data"]
        assert detail["effective_at"] == "2026-01-01T00:00:00+00:00"
        assert detail["expire_at"] == "2027-01-01T00:00:00+00:00"

        # 3) 列表返回效期字段
        listed = (await client.get("/api/v1/knowledge/items")).json()["data"]["items"]
        target = next(i for i in listed if i["id"] == item_id)
        assert target["effective_at"] == "2026-01-01T00:00:00+00:00"
        assert target["expire_at"] == "2027-01-01T00:00:00+00:00"

        # 4) PUT 修改效期（带时区偏移输入被归一化）
        upd = await client.put(f"/api/v1/knowledge/items/{item_id}", json={
            "expire_at": "2028-06-01T08:00:00+08:00",  # = 2028-06-01T00:00:00Z
        })
        assert upd.status_code == 200, upd.text
        assert upd.json()["data"]["version"] == 2  # 版本 +1，效期随版本同步
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
        )).scalar_one()
        assert item.effective_at == datetime(2026, 1, 1)  # 未修改的继承
        assert item.expire_at == datetime(2028, 6, 1)

        # 5) 显式 null 清除效期
        upd2 = await client.put(f"/api/v1/knowledge/items/{item_id}", json={"expire_at": None})
        assert upd2.status_code == 200, upd2.text
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
        )).scalar_one()
        assert item.expire_at is None
        assert item.effective_at == datetime(2026, 1, 1)
    finally:
        app.dependency_overrides.pop(get_current_user, None)
