"""P1-06 知识加工流水线：跨文档冲突检测模块单元测试

覆盖：
- 共享实体 → 候选文档对
- 相似段落识别
- 结论差异标注：数值冲突 / 否定词冲突
- 无共享实体 → 不产报告
"""
from app.rag.pipeline.conflict_detector import ConflictDetector, _conclusion_diff
from app.rag.pipeline.types import ParsedDoc


def test_conclusion_diff_numeric():
    """数值冲突判定"""
    diff = _conclusion_diff(
        ["液压系统的工作温度不得超过 60℃，否则油液变质。"],
        ["液压系统的工作温度不得低于 80℃，否则粘度不足。"],
    )
    assert diff is not None
    assert "数值冲突" in diff


def test_conclusion_diff_negation():
    """否定词冲突判定"""
    diff = _conclusion_diff(
        ["液压系统必须使用 46 号抗磨液压油。"],
        ["液压系统不得使用 46 号抗磨液压油。"],
    )
    assert diff is not None
    assert "否定词冲突" in diff


def test_conclusion_diff_none():
    """结论一致 → 无差异"""
    diff = _conclusion_diff(
        ["液压系统必须使用 46 号抗磨液压油。"],
        ["液压系统必须使用 46 号抗磨液压油。"],
    )
    assert diff is None


def test_detect_conflicts_numeric():
    """共享实体 + 相似段落 + 数值结论冲突 → 报告（high/medium）"""
    doc_a = ParsedDoc(
        source_id="a",
        title="液压系统维护规范 A",
        content=(
            "液压系统的工作温度不得超过 60℃，否则油液变质影响系统稳定运行。"
            "维护时需检查油位与滤芯状态。"
        ),
    )
    doc_b = ParsedDoc(
        source_id="b",
        title="液压系统维护规范 B",
        content=(
            "液压系统的工作温度不得低于 80℃，否则粘度不足导致润滑失效。"
            "维护时需检查油位与滤芯状态。"
        ),
    )
    reports = ConflictDetector().detect([doc_a, doc_b])
    assert len(reports) == 1
    r = reports[0]
    assert r.item_a == "a" and r.item_b == "b"
    assert r.conclusion_diff and "数值冲突" in r.conclusion_diff
    assert r.confidence >= 0.7
    assert r.severity in ("high", "medium")
    assert any("液压" in e for e in r.shared_entities)


def test_detect_conflicts_negation():
    doc_a = ParsedDoc(
        source_id="a",
        title="润滑规程 A",
        content=("液压系统必须使用 46 号抗磨液压油，以保证泵组润滑性能稳定可靠。"),
    )
    doc_b = ParsedDoc(
        source_id="b",
        title="润滑规程 B",
        content=("液压系统不得使用 46 号抗磨液压油，以避免油品混用引发沉淀问题。"),
    )
    reports = ConflictDetector().detect([doc_a, doc_b])
    assert len(reports) == 1
    assert "否定词冲突" in reports[0].conclusion_diff


def test_detect_no_conflict_when_no_shared_entity():
    """无共享实体 → 不产报告"""
    doc_a = ParsedDoc(
        source_id="a",
        title="热处理规程",
        content=("淬火工艺的温度要求为 850 度，保温时间不少于 30 分钟。"),
    )
    doc_b = ParsedDoc(
        source_id="b",
        title="液压维护",
        content=("液压系统的工作压力应保持在 16MPa，并定期更换滤芯。"),
    )
    reports = ConflictDetector().detect([doc_a, doc_b])
    assert reports == []


def test_detect_single_doc():
    assert ConflictDetector().detect([ParsedDoc(source_id="a", title="t", content="内容")]) == []


def test_detect_similar_but_no_conclusion_diff():
    """相似段落但无结论差异 → 报告 severity=low，结论差异为空说明"""
    doc_a = ParsedDoc(
        source_id="a",
        title="设备点检 A",
        content=("设备点检需检查润滑系统油位、紧固件状态与过滤网清洁度。"),
    )
    doc_b = ParsedDoc(
        source_id="b",
        title="设备点检 B",
        content=("设备点检需检查润滑系统油位、紧固件状态与过滤网清洁度（同内容）。"),
    )
    reports = ConflictDetector().detect([doc_a, doc_b])
    assert len(reports) == 1
    assert reports[0].severity == "low"
