"""停滞流水线巡检（pipeline.stuck_reaper）单元测试

覆盖：
- 新鲜 pending 批次（未超时）不被误伤（不重投、不置 failed）
- 停滞 pending 超时批次触发一次重投，并写入 stuck_redispatch 标记
- 已重投仍停滞的批次置 failed（重投耗尽）
- force_re_dispatch / sync_session_scope 均被 mock，不触真实 DB/治理逻辑
"""
from datetime import datetime, timedelta, timezone
from contextlib import contextmanager
import uuid
from unittest.mock import MagicMock

import pytest

import app.workers.governance_tasks as gt
from app.models.pipeline import PipelineRun


def _op_name(criterion):
    """返回 SQLAlchemy 表达式的比较操作名（eq/lt/is_ 等），失败回退 None"""
    op = getattr(criterion, "operator", None)
    return getattr(op, "__name__", None) if callable(op) else None


def _split_value(criterion):
    col = getattr(criterion, "left", None)
    right = getattr(criterion, "right", None)
    # right 可能是 BindParameter(.value) 或 Null/字面量；is_(None) 时 value 保持 None
    value = getattr(right, "value", None)
    return getattr(col, "name", None), value


class _StuckQuery:
    """极简 fake query：对 filter 条件做手写求值，支持 ==/< /is (None)"""

    def __init__(self, session, model):
        self.session = session
        self.model = model
        self._criteria = []

    def filter(self, *criteria):
        self._criteria = list(criteria)
        return self

    def all(self):
        objs = [o for o in self.session.objects if isinstance(o, self.model)]
        return [o for o in objs if all(self._match(o, c) for c in self._criteria)]

    def _match(self, obj, c):
        name, value = _split_value(c)
        if name is None:
            return True
        op = _op_name(c)
        if op in ("eq",):
            return getattr(obj, name) == value
        if op in ("lt", "le"):
            return getattr(obj, name) < value
        if op == "is_" and value is None:
            return getattr(obj, name) is None
        if op == "isnot" and value is None:
            return getattr(obj, name) is not None
        # 未知操作符保守放行，避免误拦
        return True


class StuckSession:
    def __init__(self):
        self.objects: list = []

    def add(self, obj):
        self.objects.append(obj)

    def query(self, model):
        return _StuckQuery(self, model)


def _make_run(**kw):
    src = kw.pop("source_id", str(uuid.uuid4()))
    return PipelineRun(
        run_id=kw.pop("run_id", f"pl-stuck-{uuid.uuid4().hex[:8]}"),
        source_id=uuid.UUID(src),
        source_type="document",
        status=kw.pop("status", "pending"),
        current_step=kw.pop("current_step", None),
        created_at=kw.pop("created_at", datetime.now(timezone.utc)),
        result_summary=kw.pop("result_summary", None),
    )


def _gov_module():
    import app.services.governance
    if not hasattr(app.services.governance, "force_re_dispatch"):
        app.services.governance.force_re_dispatch = MagicMock()
    return app.services.governance


@pytest.fixture
def env(monkeypatch):
    session = StuckSession()
    state = {"dispatch": 0}

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr("app.workers.db.sync_session_scope", _scope)
    fake = MagicMock(side_effect=lambda sid: state.__setitem__("dispatch", state["dispatch"] + 1))
    _gov_module().force_re_dispatch = fake
    monkeypatch.setattr("app.services.governance.force_re_dispatch", fake)
    state["_gov"] = fake
    state["session"] = session
    return state


def _stale():
    # 远超 30min 阈值的历史时间
    return datetime.now(timezone.utc) - timedelta(minutes=60)


def _sess(env):
    return env["session"]


# ==================== 测试用例 ====================

def test_reaper_fresh_pending_not_touched(env):
    """新鲜 pending（未超时）不重投、不置 failed"""
    session = _sess(env)
    fresh = _make_run(created_at=datetime.now(timezone.utc))
    session.add(fresh)
    res = gt.pipeline_stuck_reaper()
    assert res["status"] == "success"
    assert res["respawned"] == 0 and res["exhausted"] == 0
    assert fresh.status == "pending"
    assert env["dispatch"] == 0


def test_reaper_stale_pending_dispatched_once(env):
    """停滞 pending 超时：触发一次重投并打 stuck_redispatch 标记"""
    session = _sess(env)
    stale = _make_run(created_at=_stale())
    session.add(stale)
    res = gt.pipeline_stuck_reaper()
    assert res["respawned"] == 1 and res["exhausted"] == 0
    assert stale.result_summary.get("stuck_redispatch") is True
    assert stale.status == "pending"
    assert env["dispatch"] == 1


def test_reaper_redispatched_then_stale_fails(env):
    """已重投标记仍停滞 → 置 failed + 回填错误"""
    session = _sess(env)
    already = _make_run(created_at=_stale(), result_summary={"stuck_redispatch": True})
    session.add(already)
    res = gt.pipeline_stuck_reaper()
    assert res["exhausted"] == 1 and res["respawned"] == 0
    assert already.status == "failed"
    assert already.error == "stuck re-dispatch exhausted"


def test_reaper_idempotent_across_scans(env):
    """两次巡检：第二轮的已标记 run 不再重复重投，而是判 failed"""
    session = _sess(env)
    run = _make_run(created_at=_stale())
    session.add(run)
    gt.pipeline_stuck_reaper()  # 第一轮：重投并打标记
    gt.pipeline_stuck_reaper()  # 第二轮：停止重投
    assert env["dispatch"] == 1
    assert run.status == "failed"
    assert run.error == "stuck re-dispatch exhausted"


def test_reaper_not_failed_before_redispatch(env):
    """已标记 run 不再二次重投，直接判 failed"""
    session = _sess(env)
    run = _make_run(created_at=_stale(), result_summary={"stuck_redispatch": True})
    session.add(run)
    gt.pipeline_stuck_reaper()
    assert env["dispatch"] == 0
    assert run.status == "failed"