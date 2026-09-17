"""投递失败暴露与二次重试 单元测试（Task 2）

覆盖 dispatch_pipeline_publish：
- .delay() 首次抛异常 → 退避重试一次 → 成功时最终返回 run_id，不落 failed
- .delay() 持续失败 → run 置 failed、来源条目 extra_meta 写 dispatch_error、返回 dict 携带 error
- force_re_dispatch 缺 file_path 场景返回 error dict
"""
import uuid
from types import SimpleNamespace

import pytest

import app.services.governance as gov
from app.workers import governance_tasks as _gt


class _ItemStub:
    """最小 KnowledgeItem 替身：仅承载 dispatch_error 写入所需字段。"""

    def __init__(self):
        self.id = uuid.uuid4()
        self.extra_meta = {}
        self.status = "pending"


class _FakeResult:
    def __init__(self, scalar=None, rows=None):
        self._scalar = scalar
        self._rows = rows or []

    def scalar_one_or_none(self):
        return self._scalar

    def scalars(self):
        return _FakeRows(self._rows)


class _FakeRows:
    def __init__(self, items):
        self._items = items

    def all(self):
        return self._items


class _FakeAsyncDB:
    """覆盖 dispatch_pipeline_publish 用到的异步 db 操作。"""

    def __init__(self, item):
        self.item = item
        self.run_added = []

    async def get(self, model, pk):
        if model.__name__ == "KnowledgeItem":
            return self.item
        return None

    async def execute(self, stmt):
        return _FakeResult()

    def add(self, obj):
        self.run_added.append(obj)

    async def flush(self):
        pass

    async def commit(self):
        pass

    async def merge(self, obj):
        return obj


@pytest.fixture(autouse=True)
def _patch_task(monkeypatch):
    # 用轻量假对象替换真实 Celery task，避免连接 broker
    monkeypatch.setattr(_gt, "pipeline_publish_task", SimpleNamespace())


async def test_delay_fails_then_success_returns_run_id(monkeypatch):
    """先抛后成功：重试一次成功，返回 run_id / pending，不写错误标记"""
    monkeypatch.setattr(gov, "DISPATCH_RETRY_DELAY", 0)
    item = _ItemStub()
    db = _FakeAsyncDB(item)
    calls = {"n": 0}

    def delay(*a, **k):
        calls["n"] += 1
        if calls["n"] == 1:
            raise ConnectionError("broker down")
        return SimpleNamespace(id="task-abc")

    _gt.pipeline_publish_task.delay = delay

    result = await gov.dispatch_pipeline_publish(db, item.id, source_type="document")
    assert calls["n"] == 2  # 首次失败 + 重试一次
    assert result["status"] == "pending"
    assert result["error"] is None
    assert result["run_id"]
    assert "dispatch_error" not in item.extra_meta


async def test_delay_always_fails_marks_failed_and_meta(monkeypatch):
    """持续失败：run 置 failed + extra_meta 写 dispatch_error + 返回携带 error"""
    monkeypatch.setattr(gov, "DISPATCH_RETRY_DELAY", 0)
    item = _ItemStub()
    db = _FakeAsyncDB(item)
    failed_calls = []

    def delay(*a, **k):
        raise RuntimeError("queue unreachable")

    _gt.pipeline_publish_task.delay = delay
    # 拦截 _mark_dispatch_failed 内对 set_run_status 的调用（避免真实 DB 连接）
    monkeypatch.setattr(
        gov, "_mark_dispatch_failed",
        lambda run_id, error: failed_calls.append((run_id, "failed")),
    )

    result = await gov.dispatch_pipeline_publish(db, item.id, source_type="document")
    assert result["status"] == "failed"
    assert result["error"] and "queue unreachable" in result["error"]
    assert result["run_id"]
    # run 置 failed 被触发
    assert len(failed_calls) == 1 and failed_calls[0][1] == "failed"
    # 来源条目 extra_meta 写 dispatch_error
    assert "dispatch_error" in item.extra_meta
    assert "error" in item.extra_meta["dispatch_error"]
    assert "ts" in item.extra_meta["dispatch_error"]


async def test_force_re_dispatch_no_file_path():
    """force_re_dispatch：条目无原文件则返回 error dict"""
    item = _ItemStub()
    item.file_path = None

    class _DB:
        async def execute(self, stmt):
            return _FakeResult(scalar=item)

        async def get(self, model, pk):
            return item

    result = await gov.force_re_dispatch(item.id, db=_DB())
    assert result["run_id"] is None
    assert "无原文件路径" in result["error"]