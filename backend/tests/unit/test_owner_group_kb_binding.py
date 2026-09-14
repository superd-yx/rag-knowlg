"""M8 责任岗-知识库绑定（owner group ⋈ knowledge base）单元测试

覆盖：
- 创建责任岗必须绑定知识库（多 kb / 空 kb / 不存在的 kb）
- 管理权限由绑定知识库的 kb_admin 决定（全局管理员不受限）
- kb_admin 不能把无权限的知识库挂到责任岗上
- 列表按租户作用域过滤 + can_manage 计算 + kb_id 过滤
- available-users 端点（kb_id 权限校验 / 租户过滤 / keyword 模糊匹配）
"""
import contextlib
import uuid
from datetime import datetime

import pytest
from sqlalchemy import func, select

from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import (
    KnowledgeBase,
    KnowledgeBaseMember,
    KnowledgeGroup,
    KnowledgeGroupBase,
    KnowledgeGroupMember,
)
from app.models.user import User

TENANT_A = uuid.UUID("00000000-0000-0000-0000-000000000100")
TENANT_B = uuid.UUID("00000000-0000-0000-0000-000000000200")

ADMIN = uuid.UUID("10000000-0000-0000-0000-000000000001")     # 全局 super_admin
KBADMIN_A = uuid.UUID("20000000-0000-0000-0000-000000000002")  # 知识库 A 的 kb_admin
USER_A = uuid.UUID("30000000-0000-0000-0000-000000000003")     # 租户 A 普通用户
KBADMIN_B = uuid.UUID("40000000-0000-0000-0000-000000000004")  # 知识库 B（另一租户）的 kb_admin
USER_B = uuid.UUID("50000000-0000-0000-0000-000000000005")     # 租户 B 普通用户
OUTSIDER = uuid.UUID("60000000-0000-0000-0000-000000000006")   # 租户 A 无任何权限用户


@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""
    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


def _ctx(user_id: uuid.UUID, role: str = "user", tenant_id=TENANT_A) -> dict:
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "username": f"u{user_id.hex[:8]}",
    }


@contextlib.contextmanager
def _as(user_id: uuid.UUID, role: str = "user", tenant_id=TENANT_A):
    """临时以指定用户身份调用接口"""
    app.dependency_overrides[get_current_user] = lambda: _ctx(user_id, role=role, tenant_id=tenant_id)
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _seed(test_db):
    """建两个租户各自的用户 + 知识库 + kb_admin；返回 (kb_a, kb_b)"""
    suffix = uuid.uuid4().hex[:8]
    users = [
        User(id=ADMIN, tenant_id=None, username=f"admin-{suffix}", role="super_admin", status="active"),
        User(id=KBADMIN_A, tenant_id=TENANT_A, username=f"kbadmA-{suffix}", display_name="A库管理员", status="active"),
        User(id=USER_A, tenant_id=TENANT_A, username=f"userA-{suffix}", display_name="A普通用户",
             employee_no=f"EMP-A-{suffix}", status="active"),
        User(id=KBADMIN_B, tenant_id=TENANT_B, username=f"kbadmB-{suffix}", display_name="B库管理员", status="active"),
        User(id=USER_B, tenant_id=TENANT_B, username=f"userB-{suffix}", display_name="B普通用户",
             employee_no=f"EMP-B-{suffix}", status="active"),
        User(id=OUTSIDER, tenant_id=TENANT_A, username=f"out-{suffix}", display_name="无权限用户", status="active"),
    ]
    test_db.add_all(users)
    kb_a = KnowledgeBase(
        tenant_id=TENANT_A, name=f"kbA-{suffix}", default_classification="internal",
        max_classification="secret", approver_source="kb_admins", secret_required_approvals=1,
    )
    kb_b = KnowledgeBase(
        tenant_id=TENANT_B, name=f"kbB-{suffix}", default_classification="internal",
        max_classification="secret", approver_source="kb_admins", secret_required_approvals=1,
    )
    test_db.add_all([kb_a, kb_b])
    await test_db.flush()
    test_db.add(KnowledgeBaseMember(kb_id=kb_a.id, user_id=KBADMIN_A, role="kb_admin",
                                    granted_by=KBADMIN_A, granted_at=datetime(2026, 1, 1)))
    test_db.add(KnowledgeBaseMember(kb_id=kb_b.id, user_id=KBADMIN_B, role="kb_admin",
                                    granted_by=KBADMIN_B, granted_at=datetime(2026, 1, 1)))
    await test_db.flush()
    return kb_a, kb_b


async def _create_group(client, name, kb_ids, member_ids=None,
                        actor=ADMIN, role="super_admin", tenant_id=None):
    payload: dict = {"name": name, "kb_ids": [str(x) for x in kb_ids]}
    if member_ids is not None:
        payload["member_ids"] = [str(x) for x in member_ids]
    with _as(actor, role=role, tenant_id=tenant_id):
        return await client.post("/api/v1/knowledge/groups", json=payload)


async def _count_groups(test_db) -> int:
    return (await test_db.execute(select(func.count()).select_from(KnowledgeGroup))).scalar_one()


# ==================== 1. 创建：kb 绑定校验 ====================

async def test_create_group_with_multiple_kbs(client, test_db, fake_session_factory):
    """创建带多个 kb_ids 成功，返回 kb_ids / kb_names 正确"""
    kb_a, kb_b = await _seed(test_db)
    resp = await _create_group(client, "双库责任岗", [kb_a.id, kb_b.id], member_ids=[USER_A])
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert set(data["kb_ids"]) == {str(kb_a.id), str(kb_b.id)}
    assert set(data["kb_names"]) == {kb_a.name, kb_b.name}
    assert data["member_count"] == 1
    assert data["can_manage"] is True

    # 落库校验
    gid = uuid.UUID(data["id"])
    rows = (await test_db.execute(
        select(KnowledgeGroupBase.kb_id).where(KnowledgeGroupBase.group_id == gid)
    )).scalars().all()
    assert set(rows) == {kb_a.id, kb_b.id}


async def test_create_group_empty_kb_ids_400(client, test_db, fake_session_factory):
    """kb_ids 为空 → 400，且无写入"""
    await _seed(test_db)
    resp = await _create_group(client, "无库责任岗", [])
    assert resp.status_code == 400
    assert "知识库" in resp.json()["detail"]
    assert await _count_groups(test_db) == 0


async def test_create_group_nonexistent_kb_400(client, test_db, fake_session_factory):
    """kb_ids 含不存在的知识库 → 400 且无写入"""
    await _seed(test_db)
    resp = await _create_group(client, "越权责任岗", [uuid.uuid4()])
    assert resp.status_code == 400
    assert "知识库不存在" in resp.json()["detail"]
    assert await _count_groups(test_db) == 0


# ==================== 2. 全局管理员不受绑定限制 ====================

async def test_global_admin_can_manage_any_group(client, test_db, fake_session_factory):
    """全局管理员可创建/更新/删除任意责任岗（含跨租户绑定）"""
    kb_a, kb_b = await _seed(test_db)
    resp = await _create_group(client, "管理员建组", [kb_b.id])
    assert resp.status_code == 200, resp.text
    gid = resp.json()["data"]["id"]

    with _as(ADMIN, role="super_admin", tenant_id=None):
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={
            "name": "管理员改名",
            "kb_ids": [str(kb_a.id)],
        })
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["name"] == "管理员改名"
        assert data["kb_ids"] == [str(kb_a.id)]
        assert data["kb_names"] == [kb_a.name]

        resp = await client.delete(f"/api/v1/knowledge/groups/{gid}")
        assert resp.status_code == 200, resp.text
    assert await _count_groups(test_db) == 0


# ==================== 3. kb_admin 按绑定库授权 ====================

async def test_kb_admin_a_crud_group_bound_to_a(client, test_db, fake_session_factory):
    """知识库 A 的 kb_admin 可创建并编辑/删除绑定到 A 的责任岗（含成员增删）"""
    kb_a, _ = await _seed(test_db)
    resp = await _create_group(client, "A库责任岗", [kb_a.id],
                               actor=KBADMIN_A, role="user", tenant_id=TENANT_A)
    assert resp.status_code == 200, resp.text
    gid = resp.json()["data"]["id"]

    with _as(KBADMIN_A, tenant_id=TENANT_A):
        # 加成员
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={
            "member_ids": [str(USER_A)],
        })
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["member_count"] == 1
        assert resp.json()["data"]["can_manage"] is True
        # 清空成员
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={"member_ids": []})
        assert resp.status_code == 200, resp.text
        assert resp.json()["data"]["member_count"] == 0
        # 删除
        resp = await client.delete(f"/api/v1/knowledge/groups/{gid}")
        assert resp.status_code == 200, resp.text
    assert await _count_groups(test_db) == 0
    assert (await test_db.execute(select(KnowledgeGroupMember))).scalars().all() == []
    assert (await test_db.execute(select(KnowledgeGroupBase))).scalars().all() == []


async def test_kb_admin_a_cannot_bind_kb_b(client, test_db, fake_session_factory):
    """kb_admin A 提交自己无管理权限的知识库 B → 403（创建与更新均拒绝）"""
    kb_a, kb_b = await _seed(test_db)
    resp = await _create_group(client, "越权绑定", [kb_b.id],
                               actor=KBADMIN_A, role="user", tenant_id=TENANT_A)
    assert resp.status_code == 403
    assert await _count_groups(test_db) == 0

    # 先由全局管理员建一个绑定 A 的组，再尝试改绑到 B
    resp = await _create_group(client, "A库责任岗", [kb_a.id])
    gid = resp.json()["data"]["id"]
    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={"kb_ids": [str(kb_b.id)]})
    assert resp.status_code == 403, resp.text
    # 原绑定保持不变
    rows = (await test_db.execute(
        select(KnowledgeGroupBase.kb_id).where(KnowledgeGroupBase.group_id == uuid.UUID(gid))
    )).scalars().all()
    assert rows == [kb_a.id]


async def test_kb_admin_a_cannot_manage_group_not_bound_to_a(client, test_db, fake_session_factory):
    """kb_admin A 编辑/删除未绑定 A 的责任岗（B 库）→ 403"""
    _, kb_b = await _seed(test_db)
    resp = await _create_group(client, "B库责任岗", [kb_b.id])
    gid = resp.json()["data"]["id"]

    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.put(f"/api/v1/knowledge/groups/{gid}", json={"name": "越权改名"})
        assert resp.status_code == 403, resp.text
        resp = await client.delete(f"/api/v1/knowledge/groups/{gid}")
        assert resp.status_code == 403, resp.text
    assert await _count_groups(test_db) == 1


# ==================== 4. 列表租户作用域 + can_manage + kb_id 过滤 ====================

async def test_list_scoped_by_tenant_and_can_manage(client, test_db, fake_session_factory):
    """非全局管理员只看到本租户知识库绑定的责任岗，且 can_manage 按 kb_admin 身份计算"""
    kb_a, kb_b = await _seed(test_db)
    gid_a = (await _create_group(client, "A库责任岗", [kb_a.id])).json()["data"]["id"]
    gid_b = (await _create_group(client, "B库责任岗", [kb_b.id])).json()["data"]["id"]

    # kb_admin A（租户 A）→ 只见 A 库责任岗，且可管理
    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.get("/api/v1/knowledge/groups")
    assert resp.status_code == 200
    items = {g["id"]: g for g in resp.json()["data"]["items"]}
    assert gid_a in items and gid_b not in items
    assert items[gid_a]["can_manage"] is True
    assert items[gid_a]["kb_ids"] == [str(kb_a.id)]

    # 普通用户 A（租户 A）→ 可见但不可管理
    with _as(USER_A, tenant_id=TENANT_A):
        resp = await client.get("/api/v1/knowledge/groups")
    items = {g["id"]: g for g in resp.json()["data"]["items"]}
    assert gid_a in items and gid_b not in items
    assert items[gid_a]["can_manage"] is False

    # 全局管理员未切换租户 → 全部可见
    with _as(ADMIN, role="super_admin", tenant_id=None):
        resp = await client.get("/api/v1/knowledge/groups")
    items = {g["id"]: g for g in resp.json()["data"]["items"]}
    assert gid_a in items and gid_b in items


async def test_list_filter_by_kb_id(client, test_db, fake_session_factory):
    """GET /groups?kb_id= 只返回绑定了该知识库的责任岗"""
    kb_a, kb_b = await _seed(test_db)
    gid_a = (await _create_group(client, "A库责任岗", [kb_a.id])).json()["data"]["id"]
    gid_b = (await _create_group(client, "B库责任岗", [kb_b.id])).json()["data"]["id"]

    with _as(ADMIN, role="super_admin", tenant_id=None):
        resp = await client.get(f"/api/v1/knowledge/groups?kb_id={kb_b.id}")
    assert resp.status_code == 200
    gids = [g["id"] for g in resp.json()["data"]["items"]]
    assert gids == [gid_b]
    assert gid_a not in gids


# ==================== 5. available-users ====================

async def test_available_users_with_kb_id(client, test_db, fake_session_factory):
    """传 kb_id：按该库租户过滤用户，支持 keyword；非该库管理员 403"""
    kb_a, kb_b = await _seed(test_db)
    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.get(f"/api/v1/knowledge/groups/available-users?kb_id={kb_a.id}")
    assert resp.status_code == 200, resp.text
    body = resp.json()["data"]
    assert isinstance(body, list)  # 直接返回列表，不包 items
    ids = {u["id"] for u in body}
    assert ids == {str(KBADMIN_A), str(USER_A), str(OUTSIDER)}
    assert str(USER_B) not in ids and str(KBADMIN_B) not in ids

    # keyword 模糊匹配（employee_no）
    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.get(
            f"/api/v1/knowledge/groups/available-users?kb_id={kb_a.id}&keyword=EMP-A-"
        )
    assert resp.status_code == 200
    matched = [u["id"] for u in resp.json()["data"]]
    assert matched == [str(USER_A)]

    # 非该库管理员调用 → 403
    with _as(USER_A, tenant_id=TENANT_A):
        resp = await client.get(f"/api/v1/knowledge/groups/available-users?kb_id={kb_a.id}")
    assert resp.status_code == 403


async def test_available_users_without_kb_id_scoped_by_tenant(client, test_db, fake_session_factory):
    """未传 kb_id：非全局管理员只返回本租户用户"""
    await _seed(test_db)
    with _as(KBADMIN_A, tenant_id=TENANT_A):
        resp = await client.get("/api/v1/knowledge/groups/available-users")
    assert resp.status_code == 200, resp.text
    ids = {u["id"] for u in resp.json()["data"]}
    assert ids == {str(KBADMIN_A), str(USER_A), str(OUTSIDER)}
    assert str(USER_B) not in ids

    # 全局管理员未切换租户 → 全部用户
    with _as(ADMIN, role="super_admin", tenant_id=None):
        resp = await client.get("/api/v1/knowledge/groups/available-users")
    ids = {u["id"] for u in resp.json()["data"]}
    assert str(USER_B) in ids
