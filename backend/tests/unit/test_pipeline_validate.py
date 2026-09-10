"""P1-06 知识加工流水线：质量校验模块单元测试

覆盖：
- 唯一性打分（重复内容降分）
- 完整性打分（过短/空内容降分）
- 规则校验（占位符、水印残留）
- passed 阈值
"""
from app.rag.pipeline.types import CleanItem
from app.rag.pipeline.validate import validate


def test_validate_unique():
    items = [CleanItem(text="内容 A"), CleanItem(text="内容 A"), CleanItem(text="内容 B")]
    score = validate(items)
    assert score.uniqueness == pytest_approx(2 / 3)
    assert score.total < 1.0


def test_validate_completeness():
    items = [CleanItem(text="完整内容段落，长度足够。"), CleanItem(text="短")]
    score = validate(items)
    assert score.completeness == 0.5
    assert 0 < score.total < 1.0


def test_validate_placeholder_violation():
    items = [CleanItem(text="此处内容待补充，需要人工完善。")]
    score = validate(items)
    assert any("占位" in v or "待完善" in v for v in score.rule_violations)


def test_validate_watermark_residue():
    items = [CleanItem(text="第 3 页\n正常内容段落。")]
    score = validate(items)
    assert any("页眉页脚" in v for v in score.rule_violations)


def test_validate_passed_threshold():
    items = [CleanItem(text="这是一段足够长且完整的内容，用于通过质量校验。")] * 3
    score = validate(items)
    assert score.passed is True
    assert score.total >= 0.6


def test_validate_empty():
    score = validate([])
    assert score.total == 0.0
    assert score.passed is False


def pytest_approx(v):
    from pytest import approx
    return approx(v, abs=0.01)
