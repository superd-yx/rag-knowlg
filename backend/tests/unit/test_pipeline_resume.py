"""知识加工流水线可恢复化单元测试

覆盖：
- 批次状态机（run_state）合法/非法迁移
- 步骤级重试次数与指数退避（run_step_with_retry）
- 断点续跑：跳过已成功步骤、保持同一 run_id、结果摘要落库
- 冲突落库幂等（ConflictRecord）
- LLM 增强开关关闭时行为与改造前一致（同步规则路径）
"""
import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import app.workers.pipeline_tasks as pt
from app.models.governance import CleanTask, ConflictRecord
from app.models.knowledge import KnowledgeItem
from app.models.pipeline import PipelineRun
from app.rag.pipeline import run_state as rs
from app.rag.pipeline.types import CleanResult, Entities, EntityMention, ParsedDoc


# ==================== 测试假件 ====================

class _FakeQuery:
    def __init__(self, session, model):
        self.session = session
        self.model = model

    def filter(self, *criteria, **kwargs):
        return self

    def order_by(self, *criteria):
        return self

    def limit(self, n):
        return self

    def all(self):
        return [o for o in self.session.objects if isinstance(o, self.model)]

    def first(self):
        return next((o for o in self.session.objects if isinstance(o, self.model)), None)


class FakeSession:
    def __init__(self):
        self.objects: list = []

    def add(self, obj):
        self.objects.append(obj)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass

    def query(self, model):
        return _FakeQuery(self, model)

    def get(self, model, pk):
        return next(
            (o for o in self.objects if isinstance(o, model) and getattr(o, "id", None) == pk),
            None,
        )


@pytest.fixture
def env(monkeypatch):
    """通用测试环境：内存假 session + 禁用重试/质量钩子（避免真实 DB/网络）"""
    session = FakeSession()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(pt, "sync_session_scope", _scope)
    monkeypatch.setattr(pt, "step_retry_config", lambda: (0, 0))
    monkeypatch.setattr(pt.time, "sleep", lambda *_: None)
    monkeypatch.setattr(pt, "_evaluate_doc_quality", lambda *a, **k: None)
    return session


# ==================== 1. 批次状态机 ====================

def test_state_machine_states():
    assert set(rs.RUN_STATES) == {"pending", "running", "awaiting_review",
                                  "publishing", "success", "failed"}


@pytest.mark.parametrize("current,target", [
    ("pending", "running"),
    ("pending", "failed"),
    ("running", "awaiting_review"),
    ("running", "publishing"),
    ("running", "success"),
    ("running", "failed"),
    ("awaiting_review", "publishing"),
    ("awaiting_review", "failed"),
    ("publishing", "success"),
    ("failed", "running"),
    ("success", "success"),   # 幂等：相同状态合法
])
def test_state_machine_legal_transitions(current, target):
    assert rs.can_transition(current, target) is True
    assert rs.transition(current, target) == target


@pytest.mark.parametrize("current,target", [
    ("pending", "publishing"),
    ("pending", "awaiting_review"),
    ("pending", "success"),
    ("success", "running"),        # 终态不可回迁
    ("success", "failed"),
    ("awaiting_review", "running"),
    ("publishing", "running"),
    ("bogus", "running"),
    ("running", "bogus"),
])
def test_state_machine_illegal_transitions(current, target):
    assert rs.can_transition(current, target) is False
    with pytest.raises(rs.InvalidRunTransitionError):
        rs.transition(current, target)


# ==================== 2. 步骤级重试 ====================

def test_run_step_retries_then_succeeds(env, monkeypatch):
    """失败 2 次后成功：退避指数递增，落 retrying 记录 + 1 条 success"""
    calls = {"n": 0}
    sleeps: list[int] = []
    monkeypatch.setattr(pt, "step_retry_config", lambda: (2, 5))
    monkeypatch.setattr(pt.time, "sleep", lambda s: sleeps.append(s))

    def fn():
        calls["n"] += 1
        if calls["n"] < 3:
            raise RuntimeError("boom")
        return {"ok": True}

    out = pt.run_step_with_retry("pl-1", "extract", fn)
    assert out == {"ok": True}
    assert calls["n"] == 3
    assert sleeps == [5, 10]  # 指数退避 base * 2^(n-1)
    tasks = [o for o in env.objects if isinstance(o, CleanTask)]
    assert [t.status for t in tasks].count("retrying") == 2
    assert [t.status for t in tasks].count("success") == 1


def test_run_step_retries_exhausted_marks_failed(env, monkeypatch):
    """重试耗尽仍失败：落 failed 记录并抛出"""
    monkeypatch.setattr(pt, "step_retry_config", lambda: (2, 0))
    monkeypatch.setattr(pt.time, "sleep", lambda *_: None)

    def fn():
        raise RuntimeError("always-fail")

    with pytest.raises(RuntimeError):
        pt.run_step_with_retry("pl-2", "clean", fn)
    tasks = [o for o in env.objects if isinstance(o, CleanTask)]
    assert [t.status for t in tasks].count("retrying") == 2
    failed = [t for t in tasks if t.status == "failed"]
    assert len(failed) == 1 and failed[0].task_type == "clean"


def test_run_step_no_retry_when_disabled(env, monkeypatch):
    monkeypatch.setattr(pt, "step_retry_config", lambda: (0, 0))
    calls = {"n": 0}

    def fn():
        calls["n"] += 1
        raise RuntimeError("fail")

    with pytest.raises(RuntimeError):
        pt.run_step_with_retry("pl-3", "parse", fn)
    assert calls["n"] == 1
    tasks = [o for o in env.objects if isinstance(o, CleanTask)]
    assert [t.status for t in tasks] == ["failed"]


# ==================== 3. 断点续跑 ====================

def _seed_failed_run(env, run_id: str, source_id: str, prior: dict | None = None):
    env.add(PipelineRun(
        run_id=run_id,
        source_id=uuid.UUID(source_id),
        source_type="document",
        status="failed",
        total_steps=6,
        error="抽取失败",
        result_summary=prior or {},
    ))
    env.add(CleanTask(run_id=run_id, task_type="parse", status="success"))
    env.add(CleanTask(run_id=run_id, task_type="clean", status="success"))


def test_resume_skips_completed_keeps_run_id(env, monkeypatch):
    source_id = str(uuid.uuid4())
    run_id = "pl-resume-0001"
    prior = {"qa_count": 4, "quality_score": 0.8, "step_durations": {"parse": 10}}
    _seed_failed_run(env, run_id, source_id, prior)

    calls = {"parse": 0, "clean": 0, "extract": 0, "qa": 0, "validate": 0, "graph": 0}
    doc = ParsedDoc(source_id=source_id, title="t", content="内容", chunks=["段落A"])
    monkeypatch.setattr(pt, "_step_parse", lambda sid: calls.__setitem__("parse", calls["parse"] + 1) or doc)
    monkeypatch.setattr(
        pt, "_step_clean",
        lambda rid, d, c: calls.__setitem__("clean", calls["clean"] + 1) or CleanResult(original_count=1, final_count=1),
    )
    monkeypatch.setattr(
        pt, "_step_extract",
        lambda rid, d, c: calls.__setitem__("extract", calls["extract"] + 1) or (Entities(), []),
    )
    monkeypatch.setattr(pt, "_step_generate_qa", lambda rid, d, c: calls.__setitem__("qa", calls["qa"] + 1) or 3)
    monkeypatch.setattr(pt, "_step_validate", lambda rid, d, c: calls.__setitem__("validate", calls["validate"] + 1) or MagicMock(total=0.9))
    monkeypatch.setattr(
        pt, "_step_build_graph",
        lambda rid, d, e, c: calls.__setitem__("graph", calls["graph"] + 1)
        or {"written_entities": 1, "written_relations": 0, "pending_confirm": [], "confirm_count": 0},
    )
    monkeypatch.setattr(pt, "_count_pending_confirms", lambda sid: 0)

    result = pt.resume_pipeline_run(run_id)

    # 同一 run_id，轨迹连续
    assert result["run_id"] == run_id
    run = next(o for o in env.objects if isinstance(o, PipelineRun))
    assert run.run_id == run_id
    assert run.status == "publishing"

    # 已成功步骤（parse/clean）仅重建产物，不重复落成功记录
    assert calls["parse"] == 1 and calls["clean"] == 1
    parse_ok = [o for o in env.objects
                if isinstance(o, CleanTask) and o.task_type == "parse" and o.status == "success"]
    assert len(parse_ok) == 1

    # 未完成步骤被实际执行并落成功记录
    for st in ("extract", "generate_qa", "validate", "build_graph"):
        assert any(isinstance(o, CleanTask) and o.task_type == st and o.status == "success"
                   for o in env.objects), st
    assert calls["extract"] == 1 and calls["qa"] == 1

    # 结果摘要：qa_count 用本次 generate_qa 结果
    summary = result["result_summary"]
    for key in ("qa_count", "pending_confirm_count", "quality_score", "entity_count",
                "relation_count", "conflict_count", "step_durations", "total_ms"):
        assert key in summary, key
    assert summary["qa_count"] == 3
    assert summary["pending_confirm_count"] == 0


def test_resume_success_run_is_noop(env):
    source_id = str(uuid.uuid4())
    run_id = "pl-done-0001"
    env.add(PipelineRun(run_id=run_id, source_id=uuid.UUID(source_id), status="success", total_steps=6))
    res = pt.resume_pipeline_run(run_id)
    assert res["status"] == "success" and res["resumed"] is False


def test_resume_template_run_skips_completed(env, monkeypatch):
    """qa_generate 模板批次续跑：按模板跳过已完成步骤，legacy 独有的 build_graph 不执行"""
    source_id = str(uuid.uuid4())
    run_id = "pl-tpl-resume-0001"
    env.add(PipelineRun(
        run_id=run_id, source_id=uuid.UUID(source_id), source_type="qa_generate",
        pipeline_template="qa_generate", status="failed", total_steps=7,
        error="校验失败", result_summary={"qa_count": 4, "quality_score": 0.6},
    ))
    env.add(CleanTask(run_id=run_id, task_type="parse", status="success"))
    env.add(CleanTask(run_id=run_id, task_type="clean", status="success"))
    env.add(CleanTask(run_id=run_id, task_type="extract", status="success"))

    calls = {"extract": 0, "qa": 0, "validate": 0, "embed": 0, "graph": 0}
    doc = ParsedDoc(source_id=source_id, title="t", content="内容", chunks=["段落A"])
    monkeypatch.setattr(pt, "_step_parse", lambda sid: doc)
    monkeypatch.setattr(pt, "_step_clean", lambda rid, d, c: CleanResult(original_count=1, final_count=1))
    monkeypatch.setattr(
        pt, "_step_extract",
        lambda rid, d, c: calls.__setitem__("extract", calls["extract"] + 1) or (Entities(), []),
    )
    monkeypatch.setattr(pt, "_step_generate_qa", lambda rid, d, c: calls.__setitem__("qa", calls["qa"] + 1) or 3)
    monkeypatch.setattr(pt, "_step_validate",
                        lambda rid, d, c: calls.__setitem__("validate", calls["validate"] + 1) or MagicMock(total=0.9))
    monkeypatch.setattr(pt, "_step_embed",
                        lambda rid, d, c, template_key="qa_generate": calls.__setitem__("embed", calls["embed"] + 1)
                        or {"dispatched": True, "target": "qa_pairs"})
    monkeypatch.setattr(
        pt, "_step_build_graph",
        lambda rid, d, e, c: calls.__setitem__("graph", calls["graph"] + 1) or {},
    )
    monkeypatch.setattr(pt, "_count_pending_confirms", lambda sid: 0)

    result = pt.resume_pipeline_run(run_id)

    assert result["status"] == "success"
    # 已完成（parse/clean/extract）跳过执行；qa_generate 模板无 build_graph
    assert calls == {"extract": 0, "qa": 1, "validate": 1, "embed": 1, "graph": 0}
    run = next(o for o in env.objects if isinstance(o, PipelineRun))
    assert run.pipeline_template == "qa_generate"
    # 续跑按模板落 CleanTask 成功记录（无 legacy 的 build_graph）
    success_types = {o.task_type for o in env.objects
                     if isinstance(o, CleanTask) and o.status == "success"}
    assert success_types == {"parse", "clean", "extract", "generate_qa", "validate", "embed"}
    assert result["result_summary"]["qa_count"] == 3


def test_resume_awaiting_review_not_step_resumable(env):
    source_id = str(uuid.uuid4())
    run_id = "pl-await-0001"
    env.add(PipelineRun(run_id=run_id, source_id=uuid.UUID(source_id),
                        status="awaiting_review", total_steps=6))
    res = pt.resume_pipeline_run(run_id)
    assert res["status"] == "awaiting_review" and res["resumed"] is False


def test_resume_missing_run(env):
    res = pt.resume_pipeline_run("pl-missing")
    assert res["status"] == "error" and "不存在" in res["error"]


def test_resume_celery_task_delegates(env, monkeypatch):
    """pipeline.resume 任务名与函数名可被 API 层引用"""
    assert pt.resume_pipeline_task.name == "pipeline.resume"
    called = {}
    monkeypatch.setattr(pt, "resume_pipeline_run", lambda rid, actor_id=None: called.update(rid=rid) or {"status": "success"})
    out = pt.resume_pipeline_task("pl-x", actor_id=None)
    assert out["status"] == "success" and called["rid"] == "pl-x"


# ==================== 4. 冲突落库幂等 ====================

def test_persist_conflict_records_idempotent(env):
    run_id = "pl-conf-0001"
    conflicts = [{
        "item_a": "a", "item_b": "b", "topic": "温度参数",
        "paragraph_a": "A...", "paragraph_b": "B...",
        "conclusion_diff": "数值冲突", "confidence": 0.72,
        "shared_entities": ["液压系统"], "severity": "high",
    }]
    added1 = pt._persist_conflict_records(run_id, conflicts)
    added2 = pt._persist_conflict_records(run_id, conflicts)
    assert added1 == 1
    assert added2 == 0
    rows = [o for o in env.objects if isinstance(o, ConflictRecord)]
    assert len(rows) == 1
    r = rows[0]
    assert r.run_id == run_id
    assert r.topic == "温度参数"
    assert r.status == "pending"
    assert r.severity == "high"
    assert r.confidence == 0.72
    assert r.detail["conclusion_diff"] == "数值冲突"


def test_persist_conflict_records_maps_uuid(env):
    """合法 UUID 的文档对写入 doc_a_id/doc_b_id"""
    a, b = uuid.uuid4(), uuid.uuid4()
    run_id = "pl-conf-0002"
    pt._persist_conflict_records(run_id, [{"item_a": str(a), "item_b": str(b), "topic": "t", "severity": "low"}])
    r = next(o for o in env.objects if isinstance(o, ConflictRecord))
    assert str(r.doc_a_id) == str(a)
    assert str(r.doc_b_id) == str(b)


# ==================== 5. LLM 增强开关 ====================

def test_extract_relations_switch_off_uses_sync(monkeypatch):
    """关闭时：走同步 extract_entities（与改造前一致）"""
    doc = ParsedDoc(source_id="s1", title="t", content="内容")
    calls = {"sync": 0, "async": 0}
    monkeypatch.setattr(pt, "_llm_relations_enabled", lambda: False)
    monkeypatch.setattr(pt, "extract_entities", lambda d: calls.__setitem__("sync", calls["sync"] + 1) or Entities())

    async def fake_async(d, with_llm_relations=True):
        calls["async"] += 1
        return Entities()

    monkeypatch.setattr(pt, "aextract_entities", fake_async)
    pt._step_extract("pl-x", doc, {"conflict_check": False})
    assert calls == {"sync": 1, "async": 0}


def test_extract_relations_switch_on_uses_llm(monkeypatch):
    """开启时：走 aextract_entities(with_llm_relations=True)"""
    doc = ParsedDoc(source_id="s1", title="t", content="内容")
    calls = {"sync": 0, "async": 0, "flag": None}
    monkeypatch.setattr(pt, "_llm_relations_enabled", lambda: True)
    monkeypatch.setattr(pt, "extract_entities", lambda d: calls.__setitem__("sync", calls["sync"] + 1) or Entities())

    async def fake_async(d, with_llm_relations=True):
        calls["async"] += 1
        calls["flag"] = with_llm_relations
        return Entities()

    monkeypatch.setattr(pt, "aextract_entities", fake_async)
    pt._step_extract("pl-x", doc, {"conflict_check": False})
    assert calls["sync"] == 0 and calls["async"] == 1 and calls["flag"] is True


class _FakeReport:
    def to_dict(self):
        return {
            "item_a": "a", "item_b": "b", "topic": "液压系统",
            "paragraph_a": "A", "paragraph_b": "B",
            "conclusion_diff": "数值冲突", "confidence": 0.7,
            "shared_entities": ["液压系统"], "severity": "medium",
        }


class _FakeDetector:
    def __init__(self):
        self.calls = {"detect": 0, "adetect": 0}

    def detect(self, items):
        self.calls["detect"] += 1
        return [_FakeReport()]

    async def adetect(self, items, llm=None):
        self.calls["adetect"] += 1
        return [_FakeReport()]


def test_conflict_annotation_switch(env, monkeypatch):
    """冲突检测开关：关闭走 detect，开启走 adetect"""
    kb_id = uuid.uuid4()
    doc = ParsedDoc(source_id="s1", title="t", content="内容", meta={"kb_id": str(kb_id)})
    env.add(KnowledgeItem(id=uuid.uuid4(), kb_id=kb_id, title="兄弟文档",
                          content="内容", status="approved"))

    import app.rag.entity_extractor as ee_mod

    class _E:
        def __init__(self, name):
            self.name = name

    monkeypatch.setattr(ee_mod.entity_extractor, "extract",
                        lambda text, max_entities=10: [_E("液压系统")])
    fake = _FakeDetector()
    monkeypatch.setattr(pt, "conflict_detector", fake)

    entities = Entities(entities=[EntityMention(name="液压系统")])

    # 关闭：同步 detect
    monkeypatch.setattr(pt, "_llm_conflict_annotation_enabled", lambda: False)
    reports = pt._detect_conflicts_for(doc, entities)
    assert fake.calls == {"detect": 1, "adetect": 0}
    assert len(reports) == 1 and reports[0]["topic"] == "液压系统"

    # 开启：异步 adetect
    monkeypatch.setattr(pt, "_llm_conflict_annotation_enabled", lambda: True)
    pt._detect_conflicts_for(doc, entities)
    assert fake.calls["adetect"] == 1
