"""P1-06 知识加工流水线：流水线状态机 + 编排任务单元测试

覆盖：
- create_pipeline_run / update_pipeline_run 状态机
- run_pipeline_task 全链路成功（mock 各步骤）→ publishing（发布前态）
- run_pipeline_task 失败 → status=failed + error

可恢复化后：待确认项为 0 时流水线收尾为 publishing（发布完成后置 success），
以待确认项 >0 时收尾为 awaiting_review；本文件同步更新对应状态断言。
"""
import uuid
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import app.workers.pipeline_tasks as pt
from app.models.pipeline import PipelineRun
from app.rag.pipeline.types import CleanResult, Entities, ParsedDoc


class _FakeQuery:
    def __init__(self, session, model):
        self.session = session
        self.model = model

    def filter(self, *criteria, **kwargs):
        return self

    def all(self):
        return [o for o in self.session.objects if isinstance(o, self.model)]

    def first(self):
        return next((o for o in self.session.objects if isinstance(o, self.model)), None)


class FakeSession:
    def __init__(self):
        self.objects = []
        self.committed = 0

    def add(self, obj):
        self.objects.append(obj)

    def commit(self):
        self.committed += 1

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
def fake_session(monkeypatch):
    session = FakeSession()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(pt, "sync_session_scope", _scope)
    return session


@pytest.fixture(autouse=True)
def _no_step_retry(monkeypatch):
    """测试中禁用步骤级重试与退避等待，避免无谓 sleep"""
    monkeypatch.setattr(pt, "step_retry_config", lambda: (0, 0))
    monkeypatch.setattr(pt.time, "sleep", lambda *_: None)
    # 文档质量评估钩子会触达真实 DB，这里置为空操作
    monkeypatch.setattr(pt, "_evaluate_doc_quality", lambda *a, **k: None)


def test_create_and_update_run(fake_session):
    source_id = str(uuid.uuid4())
    run_id = pt.create_pipeline_run(source_id, "document", {"conflict_check": True})
    assert run_id.startswith("pl-")
    run = fake_session.objects[0]
    assert isinstance(run, PipelineRun)
    assert run.status == "pending"
    assert run.current_step is None
    assert run.total_steps == 6

    pt.update_pipeline_run(run_id, status="running", current_step="clean")
    assert run.status == "running"
    assert run.current_step == "clean"


def test_update_missing_run_noop(fake_session):
    pt.update_pipeline_run("pl-nonexistent", status="failed")  # 不抛错


def test_run_pipeline_task_success(monkeypatch, fake_session):
    source_id = str(uuid.uuid4())
    doc = ParsedDoc(source_id=source_id, title="测试文档", content="内容", chunks=["段落A", "段落B"])
    monkeypatch.setattr(pt, "_step_parse", lambda sid: doc)
    monkeypatch.setattr(
        pt, "_step_clean",
        lambda rid, d, c: CleanResult(
            original_count=3, final_count=2,
            removed_watermarks=1, unified_terms=1,
        ),
    )
    monkeypatch.setattr(pt, "_step_extract", lambda rid, d, c: (Entities(), []))
    monkeypatch.setattr(pt, "_step_generate_qa", lambda rid, d, c: 5)
    monkeypatch.setattr(pt, "_step_validate", lambda rid, d, c: MagicMock(total=0.85))
    monkeypatch.setattr(
        pt, "_step_build_graph",
        lambda rid, d, e, c: {
            "written_entities": 1, "written_relations": 0,
            "pending_confirm": [], "confirm_count": 0,
        },
    )

    result = pt.run_pipeline_task(source_id)

    # 无待确认项 → 收尾为 publishing（发布完成后由 mark_run_published 置 success）
    assert result["status"] == "success"
    assert result["qa_count"] == 5
    assert result["clean"]["final_count"] == 2
    assert result["result_summary"]["pending_confirm_count"] == 0
    run = fake_session.objects[0]
    assert run.status == "publishing"
    assert run.current_step == "publish"
    assert result["run_id"] == run.run_id


def test_run_pipeline_task_awaiting_review(monkeypatch, fake_session):
    """产出待确认项 → 状态 awaiting_review，不自动发布"""
    source_id = str(uuid.uuid4())
    doc = ParsedDoc(source_id=source_id, title="待确认文档", content="内容", chunks=["段落A"])
    monkeypatch.setattr(pt, "_step_parse", lambda sid: doc)
    monkeypatch.setattr(pt, "_step_clean", lambda rid, d, c: CleanResult(original_count=1, final_count=1))
    monkeypatch.setattr(pt, "_step_extract", lambda rid, d, c: (Entities(), []))
    monkeypatch.setattr(pt, "_step_generate_qa", lambda rid, d, c: 2)
    monkeypatch.setattr(pt, "_step_validate", lambda rid, d, c: MagicMock(total=0.7))
    monkeypatch.setattr(
        pt, "_step_build_graph",
        lambda rid, d, e, c: {"written_entities": 0, "written_relations": 0,
                              "pending_confirm": [], "confirm_count": 1},
    )
    monkeypatch.setattr(pt, "_count_pending_confirms", lambda sid: 1)

    result = pt.run_pipeline_task(source_id)
    assert result["status"] == "awaiting_review"
    run = fake_session.objects[0]
    assert run.status == "awaiting_review"
    assert run.result_summary["pending_confirm_count"] == 1


def test_run_pipeline_task_failure(monkeypatch, fake_session):
    source_id = str(uuid.uuid4())
    monkeypatch.setattr(pt, "_step_parse", lambda sid: (_ for _ in ()).throw(ValueError("无内容可加工")))

    result = pt.run_pipeline_task(source_id)

    assert result["status"] == "error"
    assert "无内容可加工" in result["error"]
    run = fake_session.objects[0]
    assert run.status == "failed"
    assert run.error == "无内容可加工"
    assert run.finished_at is not None
    # 失败也写入已完成部分的 result_summary
    assert "result_summary" in result


def test_run_pipeline_task_failure_on_later_step(monkeypatch, fake_session):
    """中途步骤失败：PipelineRun 记录 failed + error"""
    source_id = str(uuid.uuid4())
    doc = ParsedDoc(source_id=source_id, title="t", content="内容")
    monkeypatch.setattr(pt, "_step_parse", lambda sid: doc)
    monkeypatch.setattr(
        pt, "_step_clean",
        lambda rid, d, c: CleanResult(original_count=1, final_count=1),
    )

    def _boom(rid, d, c):
        raise RuntimeError("抽取失败")

    monkeypatch.setattr(pt, "_step_extract", _boom)

    result = pt.run_pipeline_task(source_id)
    assert result["status"] == "error"
    run = fake_session.objects[0]
    assert run.status == "failed"
    assert "抽取失败" in run.error
    # 失败前已推进到 extract 步骤
    assert run.current_step == "extract"
