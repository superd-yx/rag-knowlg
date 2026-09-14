"""知识库所属部门（department）单元测试

覆盖：
- 创建知识库可指定存在的部门；不存在的部门 → 400；不传 → 未分配
- 更新知识库可修改部门，传 null 可清空；不存在部门 → 400
- 列表接口按 department_id 筛选、unassigned 筛出未分配部门
- 列表响应含 department_id / department_name
"""
import contextlib
import uuid

from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.department import Department
from app.models.knowledge import KnowledgeBase

TENANT_ID = "00000000-0000-0000-0000-000000000100"
USER_ID = "00000000-0000-0000-0000-000000000002"


def _ctx():
    return {"user_id": USER_ID, "role": "user", "tenant_id": TENANT_ID, "username": "dept_user"}


@contextlib.contextmanager
def _as():
    """临时以租户用户身份调用接口"""
    app.dependency_overrides[get_current_user] = lambda: _ctx()
    try:
        yield
    finally:
        app.dependency_overrides.pop(get_current_user, None)


async def _seed_department(test_db, name: str | None = None) -> Department:
    dept = Department(name=name or f"部门-{uuid.uuid4().hex[:8]}")
    test_db.add(dept)
    await test_db.flush()
    return dept


async def _create_kb(client, name: str, department_id=None):
    """经 API 创建知识库（未显式传 department_id 时不下发该字段）"""
    payload: dict = {"name": name}
    if department_id is not None:
        payload["department_id"] = department_id
    with _as():
        return await client.post("/api/v1/knowledge/bases", json=payload)


async def _get_kb(test_db, kb_id: uuid.UUID) -> KnowledgeBase:
    return (await test_db.execute(
        select(KnowledgeBase).where(KnowledgeBase.id == kb_id)
    )).scalar_one()


async def _list_bases(client, query: str = ""):
    with _as():
        return await client.get(f"/api/v1/knowledge/bases{query}")


# ==================== 1. 创建 ====================

async def test_create_kb_with_department(client, test_db):
    """创建知识库时传合法 department_id → 200 且库中记录带该部门"""
    dept = await _seed_department(test_db)
    resp = await _create_kb(client, "带部门知识库", str(dept.id))
    assert resp.status_code == 200, resp.text
    kb_id = uuid.UUID(resp.json()["data"]["id"])
    kb = await _get_kb(test_db, kb_id)
    assert kb.department_id == dept.id


async def test_create_kb_with_nonexistent_department_400(client, test_db):
    """传不存在的 department_id → 400「部门不存在」且无写入"""
    resp = await _create_kb(client, "部门不存在库", str(uuid.uuid4()))
    assert resp.status_code == 400, resp.text
    assert "部门不存在" in resp.json()["detail"]
    assert (await test_db.execute(select(KnowledgeBase))).scalars().all() == []


async def test_create_kb_without_department(client, test_db):
    """不传 department_id → 创建成功且 department_id 为空（向后兼容）"""
    resp = await _create_kb(client, "无部门知识库")
    assert resp.status_code == 200, resp.text
    kb = await _get_kb(test_db, uuid.UUID(resp.json()["data"]["id"]))
    assert kb.department_id is None


# ==================== 2. 更新 ====================

async def test_update_kb_department_and_clear(client, test_db):
    """更新知识库可设置部门，也可传 null 清空"""
    dept = await _seed_department(test_db)
    kb_id = uuid.UUID((await _create_kb(client, "更新部门库")).json()["data"]["id"])

    with _as():
        resp = await client.put(
            f"/api/v1/knowledge/bases/{kb_id}", json={"department_id": str(dept.id)}
        )
    assert resp.status_code == 200, resp.text
    assert (await _get_kb(test_db, kb_id)).department_id == dept.id

    # 传 null 清空
    with _as():
        resp = await client.put(
            f"/api/v1/knowledge/bases/{kb_id}", json={"department_id": None}
        )
    assert resp.status_code == 200, resp.text
    assert (await _get_kb(test_db, kb_id)).department_id is None


async def test_update_kb_with_nonexistent_department_400(client, test_db):
    """更新时传不存在的 department_id → 400，原值不变"""
    kb_id = uuid.UUID((await _create_kb(client, "更新校验库")).json()["data"]["id"])
    with _as():
        resp = await client.put(
            f"/api/v1/knowledge/bases/{kb_id}", json={"department_id": str(uuid.uuid4())}
        )
    assert resp.status_code == 400, resp.text
    assert "部门不存在" in resp.json()["detail"]
    assert (await _get_kb(test_db, kb_id)).department_id is None


# ==================== 3. 列表筛选与响应字段 ====================

async def test_list_filter_by_department_and_name(client, test_db):
    """列表按 department_id 筛选生效，且响应含 department_id / department_name"""
    dept_a = await _seed_department(test_db)
    dept_b = await _seed_department(test_db)
    kb_a = uuid.UUID((await _create_kb(client, "A库", str(dept_a.id))).json()["data"]["id"])
    kb_b = uuid.UUID((await _create_kb(client, "B库", str(dept_b.id))).json()["data"]["id"])

    resp = await _list_bases(client, f"?department_id={dept_a.id}")
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert {i["id"] for i in items} == {str(kb_a)}
    assert str(kb_b) not in {i["id"] for i in items}
    assert items[0]["department_id"] == str(dept_a.id)
    assert items[0]["department_name"] == dept_a.name


async def test_list_filter_unassigned(client, test_db):
    """department_id=unassigned 筛出未分配部门的库"""
    dept = await _seed_department(test_db)
    await _create_kb(client, "有部门库", str(dept.id))
    kb_none = uuid.UUID((await _create_kb(client, "未分配库")).json()["data"]["id"])

    resp = await _list_bases(client, "?department_id=unassigned")
    assert resp.status_code == 200, resp.text
    items = resp.json()["data"]["items"]
    assert {i["id"] for i in items} == {str(kb_none)}
    assert items[0]["department_id"] is None
    assert items[0]["department_name"] is None


# ==================== 4. 详情响应字段 ====================

async def test_get_kb_detail_returns_department(client, test_db):
    """详情接口返回 department_id / department_name（无部门时为 null）"""
    dept = await _seed_department(test_db)
    kb_with = uuid.UUID((await _create_kb(client, "详情带部门库", str(dept.id))).json()["data"]["id"])
    kb_without = uuid.UUID((await _create_kb(client, "详情无部门库")).json()["data"]["id"])

    with _as():
        resp = await client.get(f"/api/v1/knowledge/bases/{kb_with}")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["department_id"] == str(dept.id)
    assert data["department_name"] == dept.name

    with _as():
        resp = await client.get(f"/api/v1/knowledge/bases/{kb_without}")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["department_id"] is None
    assert data["department_name"] is None
