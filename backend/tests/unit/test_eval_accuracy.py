"""Task 14/15 评测侧单元测试

覆盖：
- A2 取值归一化 / 匹配口径（±0.005、φ28.00、500/450/400、千分位）
- A1 context_recall 基于标注（无标注退化）
- A2 numeric_match_rate / source_accuracy
- B2 禁用数值（串答）判定：命中即失败
- eval_accuracy.py 离线 replay 门禁退出码 + --llm 优雅降级
"""
from pathlib import Path

import pytest

from app.rag import evaluation as ev
from app.rag.evaluation import EvaluationPipeline

import scripts.eval_accuracy as eval_acc

FIXTURES = Path(__file__).resolve().parents[2] / ".ci" / "eval"
CASES = str(FIXTURES / "dmu50_cases.jsonl")
REPLAY_PASS = str(FIXTURES / "dmu50_replay_pass.jsonl")
REPLAY_FAIL = str(FIXTURES / "dmu50_replay_crossanswer.jsonl")


# ---------------------------------------------------------------------------
# A2 归一化 / 匹配口径
# ---------------------------------------------------------------------------
def test_extract_values_strips_signs_units_and_separators():
    assert ev._extract_values("±0.005") == {0.005}
    assert ev._extract_values("定位精度 0.005mm") == {0.005}
    # φ28.00 剥离非 ASCII 符号后归一化为 28.0（去尾零）
    assert ev._extract_values("φ28.00 mm") == {28.0}
    assert ev._extract_values("18,000 r/min") == {18000.0}
    # 型号代码大写化、去空格
    assert ev._extract_values("主轴锥度 sk40") == {"SK40"}
    assert ev._extract_values("TNC 640") == {"TNC640"}


def test_parse_expected_values_splits_slash_list():
    assert ev._parse_expected_values(["500/450/400"]) == {500.0, 450.0, 400.0}
    assert ev._parse_expected_values(["18000", "SK40", "±0.005"]) == {18000.0, "SK40", 0.005}


def test_value_present_tolerance_boundary():
    # 28.00 与 28 匹配（去尾零）；0.005 与 0.005 匹配；0.005 与 0.01 不匹配
    assert ev._value_present(28.0, {28.0})
    assert ev._value_present(0.005, {0.005})
    assert not ev._value_present(0.005, {0.01})
    assert ev._value_present("SK40", {"SK40"})
    assert not ev._value_present("SK40", {"SK50"})


def test_source_hit_uses_title_and_section_path():
    docs = [{"title": "德马吉 DMU 50 五轴万能加工中心", "section_path": "设备参数 > 主轴", "chunk_meta": {}}]
    assert ev._source_hit({"title": "德马吉 DMU 50 五轴万能加工中心", "section_path": "设备参数"}, docs) is True
    assert ev._source_hit({"section_path": "加工工艺卡"}, docs) is False
    assert ev._source_hit(None, docs) is None


def test_source_hit_reads_section_path_from_chunk_meta():
    docs = [{"title": "设备参数表", "chunk_meta": {"section_path": "德马吉 DMU 50 > 设备参数"}}]
    assert ev._source_hit("设备参数", docs) is True


# ---------------------------------------------------------------------------
# A1 / A2 指标计算
# ---------------------------------------------------------------------------
def _case_result(answer: str, *, expected_values=None, expected_source=None, expected_answer=None):
    return {
        "query": "德马吉 DMU 50 五轴万能加工中心参数基准",
        "actual": answer,
        "context": [{
            "content": "主轴最高转速 18000 r/min，主轴锥度 SK40，X/Y/Z 行程 500/450/400 mm",
            "title": "德马吉 DMU 50 五轴万能加工中心",
            "section_path": "设备参数",
        }],
        "retrieved_docs": 1,
        "expected_answer": expected_answer if expected_answer is not None else "",
        "expected_values": expected_values,
        "expected_source": expected_source,
    }


@pytest.mark.asyncio
async def test_metrics_correct_answer_scores_full(monkeypatch):
    pipe = EvaluationPipeline()
    monkeypatch.setattr(pipe, "_evaluate_faithfulness", lambda a, c: 1.0)
    results = [_case_result(
        "德马吉 DMU 50 主轴最高转速 18000 r/min，主轴锥度 SK40，X/Y/Z 行程 500/450/400 mm。",
        expected_values=["18000", "SK40", "500/450/400"],
        expected_answer="主轴最高转速 18000 r/min，主轴锥度 SK40，X/Y/Z 行程 500/450/400 mm。",
        expected_source={"title": "德马吉 DMU 50 五轴万能加工中心", "section_path": "设备参数"},
    )]
    metrics = await pipe._calculate_metrics(results, None)
    assert metrics["numeric_match_rate"] == 1.0
    assert metrics["source_accuracy"] == 1.0
    assert metrics["context_recall"] == 1.0


@pytest.mark.asyncio
async def test_metrics_wrong_answer_numeric_zero(monkeypatch):
    pipe = EvaluationPipeline()
    monkeypatch.setattr(pipe, "_evaluate_faithfulness", lambda a, c: 1.0)
    results = [_case_result(
        "主轴转速 8000 r/min，定位精度 0.15 mm，刀具直径 φ28.00 mm。",
        expected_values=["18000", "SK40", "500/450/400"],
        expected_answer="主轴最高转速 18000 r/min，主轴锥度 SK40，X/Y/Z 行程 500/450/400 mm。",
        expected_source={"title": "德马吉 DMU 50 五轴万能加工中心", "section_path": "设备参数"},
    )]
    metrics = await pipe._calculate_metrics(results, None)
    assert metrics["numeric_match_rate"] == 0.0
    # 检索上下文仍然正确 → context_recall / source_accuracy 不受答案影响
    assert metrics["context_recall"] == 1.0
    assert metrics["source_accuracy"] == 1.0


@pytest.mark.asyncio
async def test_context_recall_falls_back_without_annotation(monkeypatch):
    pipe = EvaluationPipeline()
    monkeypatch.setattr(pipe, "_evaluate_faithfulness", lambda a, c: 1.0)
    results = [_case_result("任意答案", expected_answer="")]
    metrics = await pipe._calculate_metrics(results, None)
    assert metrics["context_recall"] == 1.0  # 有结果即 1（向后兼容退化行为）
    assert metrics["numeric_match_rate"] is None
    assert metrics["source_accuracy"] is None


# ---------------------------------------------------------------------------
# B2 串答判定 + 指标端到端（fixture）
# ---------------------------------------------------------------------------
def test_replay_pass_fixture_all_green():
    report, cases = eval_acc.run_from_files(CASES, REPLAY_PASS)
    assert report["total"] == len(cases)
    assert report["hit_rate"] == 1.0
    assert report["numeric_match_rate"] == 1.0
    assert report["source_accuracy"] == 1.0
    assert report["forbidden_violations"] == 0
    assert all(d["passed"] for d in report["details"])


def test_replay_crossanswer_fixture_flags_failure():
    report, _ = eval_acc.run_from_files(CASES, REPLAY_FAIL)
    baseline = next(d for d in report["details"] if d["id"] == "dmu50-spec-baseline")
    # 参数基准问题串答成工艺卡数值 → 命中 4 个禁用值，判为失败
    assert baseline["passed"] is False
    assert set(baseline["forbidden_hits"]) == {"8000", "0.15", "28.00", "φ28"}
    assert baseline["numeric_match_rate"] == 0.0
    assert report["forbidden_violations"] >= 4


def test_main_entrypoint_exit_codes(capsys):
    assert eval_acc.main(["--cases-file", CASES, "--replay-file", REPLAY_PASS]) == 0
    assert eval_acc.main(["--cases-file", CASES, "--replay-file", REPLAY_FAIL]) == 1


def test_main_requires_both_files():
    assert eval_acc.main(["--cases-file", CASES]) == 2


# ---------------------------------------------------------------------------
# A3 --llm 优雅降级
# ---------------------------------------------------------------------------
def test_parse_judge_score():
    assert eval_acc._parse_judge_score('{"score": 1, "reason": "一致"}') == 1.0
    assert eval_acc._parse_judge_score('{"score": 0, "reason": "冲突"}') == 0.0
    assert eval_acc._parse_judge_score("无关文本") is None


class _RaisingLLM:
    def invoke(self, _prompt):
        raise ConnectionError("connection refused")


class _OkLLM:
    def invoke(self, _prompt):
        class _Resp:
            content = '{"score": 1, "reason": "ok"}'
        return _Resp()


def test_llm_judge_degrades_on_failure():
    report, cases = eval_acc.run_from_files(CASES, REPLAY_PASS)
    report = eval_acc.run_llm_judge(report, cases, _RaisingLLM())
    # 连接失败 → 退回非 LLM 指标，不抛异常
    assert report["llm_accuracy"] is None
    assert "llm_note" in report
    # 非 LLM 指标仍然完整
    assert report["numeric_match_rate"] == 1.0


def test_llm_judge_success_path():
    report, cases = eval_acc.run_from_files(CASES, REPLAY_PASS)
    report = eval_acc.run_llm_judge(report, cases, _OkLLM())
    assert report["llm_accuracy"] == 1.0
    assert report["llm_judged"] == len(cases)


def test_main_with_llm_unavailable_still_exit_zero(monkeypatch, capsys):
    # 模拟 LLM 不可用（无 API key / 路由返回 None）
    monkeypatch.setattr(eval_acc, "_load_llm", lambda: None)
    code = eval_acc.main(["--cases-file", CASES, "--replay-file", REPLAY_PASS, "--llm"])
    assert code == 0
    assert "退回非 LLM 指标" in capsys.readouterr().out
