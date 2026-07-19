"""B3.2: 知识项 CRUD 完整数据流与版本管理集成测试

覆盖：
- 创建知识条目（POST /knowledge/items）
- 读取知识条目（GET /knowledge/items/{id}）
- 更新知识条目并创建新版本（PUT /knowledge/items/{id}）
- 列出历史版本（GET /knowledge/items/{id}/versions）
- 回滚到指定版本（POST /knowledge/items/{id}/rollback）
- 删除知识条目（DELETE /knowledge/items/{id}）

依赖：super_admin 可跨租户操作，避免 tenant_id=None 限制。
"""
import uuid

import pytest
from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import KnowledgeBase, KnowledgeItem, KnowledgeVersion
from app.models.user import Tenant, User


SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000300")
USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000301")


async def _seed_tenant_and_kb(test_db) -> uuid.UUID:
    """种子 Tenant + User + KnowledgeBase，返回 kb_id"""
    test_db.add(Tenant(id=TENANT_ID, name="测试租户_CRUD", code="test_crud"))
    test_db.add(User(
        id=USER_ID,
        tenant_id=TENANT_ID,
        username="crud_user",
        display_name="CRUD用户",
        role="user",
        status="active",
        hashed_password="x",
    ))
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name="CRUD测试知识库",
        created_by=USER_ID,
    )
    test_db.add(kb)
    await test_db.flush()
    return kb.id


@pytest.mark.integration
class TestKnowledgeCRUD:
    """知识项 CRUD 完整链路测试"""

    async def test_create_knowledge_item(self, client, test_db):
        """POST /knowledge/items → 200，DB 可查到，status=draft"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "CRUD测试条目",
                "content": "初始内容",
                "content_type": "manual",
                "tags": ["test"],
            })
            assert resp.status_code == 200, resp.text
            item_id = resp.json()["data"]["id"]
            # DB 验证
            item = (await test_db.execute(
                select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
            )).scalar_one()
            assert item.title == "CRUD测试条目"
            assert item.content == "初始内容"
            assert item.status == "draft"
            assert item.version == 1
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_read_knowledge_item(self, client, test_db):
        """GET /knowledge/items/{id} → 200，返回完整字段"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            create_resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "读取测试",
                "content": "内容主体",
                "tags": ["read"],
            })
            item_id = create_resp.json()["data"]["id"]

            resp = await client.get(f"/api/v1/knowledge/items/{item_id}")
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert data["title"] == "读取测试"
            assert data["content"] == "内容主体"
            assert data["version"] == 1
            assert "id" in data
            assert "kb_id" in data
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_update_knowledge_item_creates_new_version(self, client, test_db):
        """PUT /knowledge/items/{id} → 返回新 version_no，旧版本写入 KnowledgeVersion"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            create_resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "V1标题",
                "content": "V1内容",
            })
            item_id = create_resp.json()["data"]["id"]

            # 更新 → version +1
            update_resp = await client.put(f"/api/v1/knowledge/items/{item_id}", json={
                "title": "V2标题",
                "content": "V2内容",
                "change_reason": "更新测试",
            })
            assert update_resp.status_code == 200, update_resp.text
            new_version = update_resp.json()["data"]["version"]
            assert new_version == 2

            # DB 验证：item 当前为 v2
            item = (await test_db.execute(
                select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
            )).scalar_one()
            assert item.title == "V2标题"
            assert item.version == 2

            # DB 验证：旧版本 v1 写入 KnowledgeVersion
            old_versions = (await test_db.execute(
                select(KnowledgeVersion).where(KnowledgeVersion.item_id == uuid.UUID(item_id))
            )).scalars().all()
            assert len(old_versions) == 1
            assert old_versions[0].version == 1
            assert old_versions[0].title == "V1标题"
            assert old_versions[0].content == "V1内容"
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_list_knowledge_item_versions(self, client, test_db):
        """GET /knowledge/items/{id}/versions → 返回当前 + 历史版本"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            create_resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "版本V1",
                "content": "版本V1内容",
            })
            item_id = create_resp.json()["data"]["id"]

            # 连续 2 次更新
            await client.put(f"/api/v1/knowledge/items/{item_id}", json={
                "title": "版本V2", "content": "v2", "change_reason": "v2",
            })
            await client.put(f"/api/v1/knowledge/items/{item_id}", json={
                "title": "版本V3", "content": "v3", "change_reason": "v3",
            })

            resp = await client.get(f"/api/v1/knowledge/items/{item_id}/versions")
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            # 当前 v3 + 历史快照 v1 + v2 = 3 条
            assert data["current_version"] == 3
            versions = [item["version"] for item in data["items"]]
            assert 3 in versions  # 当前版本
            assert 1 in versions  # 历史 v1
            assert 2 in versions  # 历史 v2
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_rollback_knowledge_item_version(self, client, test_db):
        """POST /knowledge/items/{id}/rollback?version=1 → 当前内容回滚到 v1，version+1"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            create_resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "原版标题",
                "content": "原版内容",
            })
            item_id = create_resp.json()["data"]["id"]

            # 更新到 v2
            await client.put(f"/api/v1/knowledge/items/{item_id}", json={
                "title": "修改后标题",
                "content": "修改后内容",
                "change_reason": "v2",
            })

            # 回滚到 v1
            resp = await client.post(
                f"/api/v1/knowledge/items/{item_id}/rollback?version=1"
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["version"] == 3  # version+1
            assert resp.json()["data"]["rolled_back_from"] == 1

            # DB 验证：item 内容回滚到 v1
            item = (await test_db.execute(
                select(KnowledgeItem).where(KnowledgeItem.id == uuid.UUID(item_id))
            )).scalar_one()
            assert item.title == "原版标题"
            assert item.content == "原版内容"
            assert item.version == 3
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_delete_knowledge_item(self, client, test_db):
        """DELETE /knowledge/items/{id} → 200，后续 GET 返回 404"""
        kb_id = await _seed_tenant_and_kb(test_db)
        app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
        try:
            create_resp = await client.post("/api/v1/knowledge/items", json={
                "kb_id": str(kb_id),
                "title": "待删除条目",
                "content": "x",
            })
            item_id = create_resp.json()["data"]["id"]

            # DELETE
            del_resp = await client.delete(f"/api/v1/knowledge/items/{item_id}")
            assert del_resp.status_code == 200, del_resp.text

            # 后续 GET → 404
            get_resp = await client.get(f"/api/v1/knowledge/items/{item_id}")
            assert get_resp.status_code == 404
        finally:
            app.dependency_overrides.pop(get_current_user, None)
