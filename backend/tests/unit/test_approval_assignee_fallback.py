"""审批处理人指派兜底 单元测试（Task 4）

覆盖：
- _resolve_fallback_assignees 候选优先级（approver → admin）与空结果回退
- init_request_assignees 在正常解析无审批人时落入兜底候选，而非 current_assignee_id=None
"""
import uuid

import pytest

from app.api.v1 import approval as approval_api


class _UserStub:
    def __init__(self, uid, role="approver", status="active", tenant_id=None):
        self.id = uid
        self.role = role
        self.status = status
        self.tenant_id = tenant_id


class _Rows:
    def __init__(self, items):
        self._items = items

    def all(self):
        return self._items


class _Result:
    def __init__(self, rows=None, scalar=None):
        self._rows = rows or []
        self._scalar = scalar

    def scalars(self):
        return _Rows(self._rows)

    def scalar_one_or_none(self):
        return self._scalar


class _QueueDB:
    """按调用顺序返回预置 execute result 的假异步 db。"""

    def __init__(self, *results):
        self._results = list(results)

    async def execute(self, stmt):
        return self._results.pop(0)


async def test_fallback_prefers_approver_over_admin():
    appr = _UserStub(uuid.uuid4(), role="approver")
    adm = _UserStub(uuid.uuid4(), role="admin")
    db = _QueueDB(_Result(rows=[appr]), _Result(rows=[adm]))  # admin 分支不应触达
    who, uids = await approval_api._resolve_fallback_assignees(db, tenant_id=uuid.uuid4())
    assert who == appr.id
    assert uids == [appr.id]


async def test_fallback_falls_to_admin_when_no_approver():
    appr_none = _Result(rows=[])
    adm = _UserStub(uuid.uuid4(), role="admin")
    db = _QueueDB(appr_none, _Result(rows=[adm]))
    who, uids = await approval_api._resolve_fallback_assignees(db, tenant_id=uuid.uuid4())
    assert who == adm.id
    assert uids == [adm.id]


async def test_fallback_none_when_no_candidate():
    db = _QueueDB(_Result(rows=[]), _Result(rows=[]))
    who, uids = await approval_api._resolve_fallback_assignees(db, tenant_id=None)
    assert who is None
    assert uids == []


class _ApprovalRequestStub:
    def __init__(self, workflow_id):
        self.id = uuid.uuid4()
        self.workflow_id = workflow_id
        self.current_step = None
        self.current_assignee_id = None


class _WorkflowStub:
    steps = [{"type": "manual", "role": None, "approver_ids": []}]


class _WfDB:
    """init_request_assignees 用的假 db：execute 返回 ApprovalWorkflow，记录 db.add。"""

    def __init__(self, wf):
        self._wf = wf
        self.added = []
        self._executed = 0

    async def execute(self, stmt):
        # init_request_assignees 内首个 execute 恒为 ApprovalWorkflow 查询
        self._executed += 1
        return _Result(scalar=self._wf)

    def add(self, obj):
        self.added.append(obj)


async def test_init_falls_back_when_normal_resolve_empty(monkeypatch):
    """正常解析（_resolve_next_assignees）为空时，走兜底候选而非 None"""
    cand = _UserStub(uuid.uuid4(), role="admin")

    async def empty_next(*a, **k):
        return None, []

    monkeypatch.setattr(approval_api, "_resolve_next_assignees", empty_next)
    # 复用真实兜底函数：其内部仅 execute User 查询
    from unittest.mock import AsyncMock

    async def fake_fallback(db, tenant_id):
        # 返回首候选（模拟 execute 解析出 cand）
        return cand.id, [cand.id]

    monkeypatch.setattr(approval_api, "_resolve_fallback_assignees", fake_fallback)

    req = _ApprovalRequestStub(workflow_id=uuid.uuid4())
    db = _WfDB(_WorkflowStub())
    await approval_api.init_request_assignees(db, req, tenant_id=uuid.uuid4())

    assert req.current_assignee_id == cand.id  # 落到兜底候选，而非 None
    assert req.current_step == 0
    # ApprovalAssignee 写入
    assert len(db.added) == 1
    assert db.added[0].user_id == cand.id


async def test_init_no_fallback_when_normal_resolve_ok():
    """正常解析已有审批人：不触发兜底，使用正常候选人"""
    normal = _UserStub(uuid.uuid4(), role="approver")
    req = _ApprovalRequestStub(workflow_id=uuid.uuid4())
    db = _WfDB(_WorkflowStub())

    # 不 monkeypatch _resolve_next_assignees：该函数在 approver_ids/role 均空时应返回 (None,[]),
    # 从而触发兜底。为避免真实查库，直接验证"有空审批人时不停在兜底"的编排：改用带 normal 的 next 解析
    from unittest.mock import AsyncMock
    async def normal_next(*a, **k):
        return normal.id, [normal.id]

    original_next = approval_api._resolve_next_assignees
    approval_api._resolve_next_assignees = normal_next
    try:
        await approval_api.init_request_assignees(db, req, tenant_id=uuid.uuid4())
    finally:
        approval_api._resolve_next_assignees = original_next

    assert req.current_assignee_id == normal.id
    assert len(db.added) == 1
    assert db.added[0].user_id == normal.id