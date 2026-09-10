"""P1-06 知识加工流水线：结构化抽取模块单元测试

覆盖：
- markdown 表格保留
- 键值对字段识别（"字段名：值"）
- 实体抽取（复用 entity_extractor）
- 规则关系抽取（参数-取值模式）
"""
from app.rag.pipeline.extractor import extract_entities
from app.rag.pipeline.types import ParsedDoc

CONTENT = """| 参数 | 数值 |
| 淬火温度 | 850℃ |
| 保温时间 | 30 分钟 |

额定功率：7.5kW
防护等级：IP54

CNC加工中心 的主轴转速为 8000r/min。
液压系统的额定压力为 16MPa。
"""


def test_extract_tables_preserved_as_markdown():
    doc = ParsedDoc(source_id="d1", title="设备参数", content=CONTENT)
    entities = extract_entities(doc)
    assert len(entities.tables) >= 1
    assert "| 参数 | 数值 |" in entities.tables[0]
    assert "| 淬火温度 | 850℃ |" in entities.tables[0]


def test_extract_key_values():
    doc = ParsedDoc(source_id="d1", title="设备参数", content=CONTENT)
    entities = extract_entities(doc)
    assert entities.key_values.get("额定功率") == "7.5kW"
    assert entities.key_values.get("防护等级") == "IP54"


def test_extract_entities_names():
    doc = ParsedDoc(source_id="d1", title="设备参数", content=CONTENT)
    entities = extract_entities(doc)
    names = [e.name for e in entities.entities]
    # 规则模式命中：加工中心（工艺"加工"）/ 液压 / 主轴转速（参数"转速"）
    assert any("加工中心" in n or "CNC" in n for n in names)
    assert any("液压" in n for n in names)


def test_extract_relations_rule():
    doc = ParsedDoc(source_id="d1", title="设备参数", content=CONTENT)
    entities = extract_entities(doc)
    assert len(entities.relations) >= 2
    rel = {r.predicate: r for r in entities.relations}
    # "主轴转速为 8000r/min" 与 "额定压力为 16MPa"
    assert any("转速" in p for p in rel)
    assert any("压力" in p for p in rel)
    assert all(0 < r.confidence <= 1.0 for r in entities.relations)


def test_extract_high_low_confidence_split():
    doc = ParsedDoc(source_id="d1", title="设备参数", content=CONTENT)
    entities = extract_entities(doc)
    high = entities.high_confidence_entities
    low = entities.low_confidence_entities
    assert len(high) + len(low) == len(entities.entities)
    assert all(e.confidence >= 0.8 for e in high)
    assert all(e.confidence < 0.8 for e in low)


def test_extract_empty_doc():
    doc = ParsedDoc(source_id="d1", title="", content="")
    entities = extract_entities(doc)
    assert entities.entities == []
    assert entities.tables == []
