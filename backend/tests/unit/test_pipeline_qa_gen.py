"""P1-06 知识加工流水线：QA 自动生成模块单元测试

覆盖：
- agenerate_qa 批量生成（mock QAGenerator）
- generate_qa 同步入口
- persist_qa_pairs 幂等写库（pending_review + quality_score=confidence）
"""
import uuid

import pytest

from app.rag.pipeline import qa_gen
from app.rag.pipeline.qa_gen import agenerate_qa, generate_qa, persist_qa_pairs

KNOWLEDGE_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return self

    def all(self):
        return self._rows


class FakeSession:
    """极简同步 session：execute/add 记录"""

    def __init__(self, existing_questions=None):
        self.added = []
        self.existing = existing_questions or []

    def execute(self, stmt):
        return _FakeResult(list(self.existing))

    def add(self, obj):
        self.added.append(obj)


@pytest.fixture
def mock_qa_generator(monkeypatch):
    async def fake_generate_qa_pairs(chunk, metadata=None):
        if not chunk or len(chunk.strip()) < 10:
            return []
        return [
            {"question": f"{chunk[:8]}是什么？", "answer": f"根据文档，{chunk[:20]}。", "qa_type": "factual", "quality_score": 0.86, "source": "llm"},
            {"question": f"如何操作{chunk[:8]}？", "answer": f"操作步骤：{chunk[:20]}。", "qa_type": "procedural", "quality_score": 0.72, "source": "rule"},
        ]

    monkeypatch.setattr(qa_gen.qa_generator, "generate_qa_pairs", fake_generate_qa_pairs)


@pytest.mark.asyncio
async def test_agenerate_qa_batch(mock_qa_generator):
    chunks = [
        "淬火工艺的温度要求为 850 度，保温时间不少于 30 分钟。",
        "设备维护周期为每季度一次，需更换滤芯。",
    ]
    rows = await agenerate_qa(chunks, metadata={"title": "测试"})
    assert len(rows) == 4
    for r in rows:
        assert r["question"] and r["answer"]
        assert 0 <= r["confidence"] <= 1
        assert r["qa_type"] in ("factual", "procedural", "reasoning")
        assert "source_chunk_index" in r


@pytest.mark.asyncio
async def test_agenerate_qa_skips_short_chunk(mock_qa_generator):
    rows = await agenerate_qa(["太短"], metadata={"title": "t"})
    assert rows == []


def test_generate_qa_sync_entry(mock_qa_generator):
    rows = generate_qa(["淬火工艺的温度要求为 850 度，保温时间不少于 30 分钟。"], {"title": "t"})
    assert len(rows) >= 1
    assert all("confidence" in r for r in rows)


def test_persist_qa_pairs_writes_pending_review(mock_qa_generator):
    rows = generate_qa(["淬火工艺的温度要求为 850 度，保温时间不少于 30 分钟。"], {"title": "t"})
    db = FakeSession()
    count = persist_qa_pairs(db, KNOWLEDGE_ID, rows)
    assert count == len(rows)
    from app.models.knowledge import QAPair
    assert all(isinstance(o, QAPair) for o in db.added)
    assert all(o.status == "pending_review" for o in db.added)
    assert all(o.quality_score is not None for o in db.added)
    assert all(o.knowledge_id == KNOWLEDGE_ID for o in db.added)


def test_persist_qa_pairs_idempotent(mock_qa_generator):
    """同 question 已存在 → 跳过（幂等）"""
    rows = generate_qa(["淬火工艺的温度要求为 850 度，保温时间不少于 30 分钟。"], {"title": "t"})
    existing_q = rows[0]["question"]
    db = FakeSession(existing_questions=[existing_q])
    count = persist_qa_pairs(db, KNOWLEDGE_ID, rows)
    assert count == len(rows) - 1


def test_persist_qa_pairs_empty():
    db = FakeSession()
    assert persist_qa_pairs(db, KNOWLEDGE_ID, []) == 0
