"""Task 8: QA 智能生成防幻觉（faithfulness 硬门禁 + 来源标注）单元测试

覆盖：
- _faithfulness_score 三维忠实度打分正确性
- _score_enhanced 以 faithfulness 为核心
- _generate 硬门禁：<0.4 丢弃 / 0.4~0.7 压分+强制待确认 / >=0.7 正常+来源标注
- QAPairResponse 新增来源字段（Task 7 schema）
"""
from datetime import datetime

import pytest

from app.rag.qa_generator import QAGenerator

gen = QAGenerator()

FAITHFUL_CHUNK = (
    "淬火工艺要求淬火温度为 850 度，保温时间不少于 30 分钟，冷却介质为静置清水，"
    "淬火后应及时回火处理。回火温度一般为 650 度，采用空气冷却，防止工件开裂。"
    "操作前需检查炉膛温控仪表是否正常，并佩戴防护手套。"
)


class TestFaithfulnessScore:
    def test_high_faithful_answer(self):
        a = "根据文档，淬火温度为 850 度，保温时间不少于 30 分钟。"
        f = gen._faithfulness_score(a, FAITHFUL_CHUNK)
        assert 0.7 <= f <= 1.0

    def test_numbers_must_come_from_chunk(self):
        # 答案出现原文没有的数字 → 数值覆盖为 0 → 显著拉低
        a = "淬火温度为 9999 度，保温 120 分钟。"
        good = gen._faithfulness_score("淬火温度为 850 度，保温 30 分钟。", FAITHFUL_CHUNK)
        bad = gen._faithfulness_score(a, FAITHFUL_CHUNK)
        assert bad < good
        assert 0 <= bad <= 1.0

    def test_no_numbers_neutral(self):
        # 无数值答案不进数值子项，仅按术语/重合加权（不会报错，且收敛到 0~1）
        f = gen._faithfulness_score("该文档介绍了淬火工艺的相关要求。", FAITHFUL_CHUNK)
        assert 0 <= f <= 1.0

    def test_fabricated_answer_low(self):
        # 全然脱离原文内容 → 忠实度低
        f = gen._faithfulness_score("需要每年更换昂贵的德国进口伺服电机。", FAITHFUL_CHUNK)
        clean = gen._faithfulness_score("淬火温度为 850 度。", FAITHFUL_CHUNK)
        assert f < clean


class TestScoreEnhanced:
    def test_scores_are_bounded(self):
        qa = {"question": "淬火温度是多少？", "answer": "850 度。", "source": "rule", "qa_type": "factual"}
        s = gen._score_enhanced(qa, FAITHFUL_CHUNK)
        assert 0 <= s <= 1.0

    def test_source_annotation_bonus(self, monkeypatch):
        # 固定 faithfulness=0.5，使其余维度合计低于 1.0，source 标注的 +0.05 可见
        monkeypatch.setattr(gen, "_faithfulness_score", lambda a, c: 0.5)
        base_qa = {"question": "淬火温度是多少？", "answer": "850 度。", "source": "rule", "qa_type": "factual"}
        plain = gen._score_enhanced(base_qa, FAITHFUL_CHUNK)
        with_source = gen._score_enhanced(
            {**base_qa, "answer": "850 度。（依据：《热处理规范》，淬火）"}, FAITHFUL_CHUNK
        )
        assert with_source > plain


class _FakeLLM:
    def __init__(self, pairs):
        self._pairs = pairs

    async def _llm_generate_enhanced(self, chunk, title, section):
        return list(self._pairs)


class TestGenerateHardGate:
    def _run(self, monkeypatch, pairs, faith_map, meta):
        fake_llm = _FakeLLM(pairs)
        monkeypatch.setattr(gen, "_llm_generate_enhanced", fake_llm._llm_generate_enhanced)
        monkeypatch.setattr(gen, "_extract_parameter_qa", lambda sent, title, words: [])
        # 每个答案聚合 item（dict）→ 忠实度
        monkeypatch.setattr(
            gen, "_faithfulness_score", lambda a, c: faith_map[a]
        )
        monkeypatch.setattr(gen, "_score_enhanced", lambda qa, c: 0.85)
        import asyncio
        return asyncio.run(gen._generate(FAITHFUL_CHUNK, meta))

    def test_low_faith_dropped(self, monkeypatch):
        low_answer = "淬火温度应为 9999 度，必须购买进口设备。"
        pairs = [{"question": "淬火温度应该是多少？", "answer": low_answer, "qa_type": "factual", "source": "llm"}]
        out = self._run(monkeypatch, pairs, {low_answer: 0.1}, {"title": "热处理规范", "section": "淬火", "chunk_id": "c1"})
        assert out == []

    def test_mid_faith_forced_pending(self, monkeypatch):
        mid_answer = "淬火温度为 850 度，保温 30 分钟，其余未提及。"
        pairs = [{"question": "淬火要求是什么？", "answer": mid_answer, "qa_type": "factual", "source": "rule"}]
        out = self._run(monkeypatch, pairs, {mid_answer: 0.5}, {"title": "热处理规范", "section": "淬火"})
        assert len(out) == 1
        assert out[0]["pending_review"] is True
        assert out[0]["quality_score"] < 0.4
        assert out[0]["faithfulness"] == pytest.approx(0.5, abs=1e-3)

    def test_high_faith_normal_and_annotated(self, monkeypatch):
        good_answer = "淬火温度为 850 度，保温时间不少于 30 分钟。"
        pairs = [{"question": "淬火温度是多少？", "answer": good_answer, "qa_type": "factual", "source": "llm"}]
        out = self._run(monkeypatch, pairs, {good_answer: 0.85}, {"title": "热处理规范", "section": "淬火"})
        assert len(out) == 1
        assert out[0]["quality_score"] == pytest.approx(0.85)
        assert "pending_review" not in out[0]
        assert "（依据：《热处理规范》，淬火）" in out[0]["answer"]

    def test_high_faith_skips_annotation_when_no_title(self, monkeypatch):
        good_answer = "淬火温度为 850 度。"
        pairs = [{"question": "淬火温度？", "answer": good_answer, "qa_type": "factual", "source": "rule"}]
        out = self._run(monkeypatch, pairs, {good_answer: 0.9}, {})
        assert len(out) == 1
        assert "依据：《" not in out[0]["answer"]


class TestQAPairResponseFields:
    def test_new_fields_default_none(self):
        from app.schemas import QAPairResponse

        d = {
            "id": "00000000-0000-0000-0000-000000000001",
            "knowledge_id": "00000000-0000-0000-0000-000000000501",
            "question": "q",
            "answer": "a",
            "qa_type": "factual",
            "quality_score": 0.9,
            "status": "approved",
            "created_at": datetime.utcnow(),
        }
        model = QAPairResponse(**d)
        payload = model.model_dump(mode="json")
        assert payload["knowledge_title"] is None
        assert payload["kb_id"] is None
        assert payload["source_run_id"] is None

    def test_new_fields_serialize(self):
        from app.schemas import QAPairResponse

        d = {
            "id": "00000000-0000-0000-0000-000000000001",
            "knowledge_id": "00000000-0000-0000-0000-000000000501",
            "question": "q",
            "answer": "a",
            "qa_type": "factual",
            "quality_score": 0.9,
            "status": "approved",
            "created_at": datetime.utcnow(),
            "knowledge_title": "热处理规范",
            "kb_id": "00000000-0000-0000-0000-000000000801",
            "source_run_id": "run-123",
        }
        payload = QAPairResponse(**d).model_dump(mode="json")
        assert payload["knowledge_title"] == "热处理规范"
        assert payload["kb_id"] == "00000000-0000-0000-0000-000000000801"
        assert payload["source_run_id"] == "run-123"


def test_imports_ok():
    # 确保 jieba 可用性分支不破坏模块导入
    assert hasattr(gen, "_faithfulness_score")
    assert isinstance(gen._faithfulness_score("x", FAITHFUL_CHUNK), float)