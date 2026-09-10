"""
知识加工流水线共享类型定义
"""
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ParsedDoc:
    """解析后的文档（流水线 parse 步的产物）

    Args:
        source_id:  源标识（知识条目 ID / 文档 ID）
        title:      文档标题
        content:    解析后的全文文本
        source_type: 来源类型 document / qa / url
        meta:       原始元数据（file_type / page 等）
        chunks:     若已有切片可直接使用（与 content 二选一或并用）
    """
    source_id: str
    title: str
    content: str = ""
    source_type: str = "document"
    meta: dict = field(default_factory=dict)
    chunks: list[str] = field(default_factory=list)


@dataclass
class CleanItem:
    """清洗后的单个条目（段落/片段级，后续按此抽取/生成 QA）"""
    text: str
    section: str = ""
    seq: int = 0
    content_hash: str = ""
    is_duplicate: bool = False


@dataclass
class DedupRecord:
    """去重轨迹（供血缘追溯 / 人工审计）"""
    keep_hash: str
    keep_preview: str
    dup_of_hash: str | None = None
    reason: str = ""          # exact / semantic
    similarity: float = 0.0


@dataclass
class CleanResult:
    """清洗结果"""
    items: list[CleanItem] = field(default_factory=list)
    dedup_trace: list[DedupRecord] = field(default_factory=list)
    removed_watermarks: int = 0
    unified_terms: int = 0
    original_count: int = 0
    final_count: int = 0

    @property
    def dedup_rate(self) -> float:
        """去重比例（0-1），用于「人工干预量下降」指标测算"""
        if self.original_count <= 0:
            return 0.0
        return round((self.original_count - self.final_count) / self.original_count, 4)


@dataclass
class EntityMention:
    """实体提及（含置信度，供半自动建图分流）"""
    name: str
    type: str = "device"
    confidence: float = 1.0
    synonyms: list[str] = field(default_factory=list)
    context: str = ""


@dataclass
class RelationTriple:
    """关系三元组（含置信度）"""
    subject: str
    predicate: str
    object: str
    confidence: float = 1.0
    context: str = ""


@dataclass
class Entities:
    """结构化抽取结果"""
    entities: list[EntityMention] = field(default_factory=list)
    relations: list[RelationTriple] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)       # markdown 表格
    key_values: dict = field(default_factory=dict)        # 键值对字段

    @property
    def high_confidence_entities(self) -> list[EntityMention]:
        return [e for e in self.entities if e.confidence >= 0.8]

    @property
    def low_confidence_entities(self) -> list[EntityMention]:
        return [e for e in self.entities if e.confidence < 0.8]

    @property
    def high_confidence_relations(self) -> list[RelationTriple]:
        return [r for r in self.relations if r.confidence >= 0.8]

    @property
    def low_confidence_relations(self) -> list[RelationTriple]:
        return [r for r in self.relations if r.confidence < 0.8]


@dataclass
class ConflictReport:
    """跨文档冲突报告"""
    item_a: str
    item_b: str
    paragraph_a: str
    paragraph_b: str
    topic: str = ""
    conclusion_diff: str = ""
    confidence: float = 0.0
    shared_entities: list[str] = field(default_factory=list)
    severity: str = "medium"   # high / medium / low

    def to_dict(self) -> dict[str, Any]:
        return {
            "item_a": self.item_a,
            "item_b": self.item_b,
            "paragraph_a": self.paragraph_a,
            "paragraph_b": self.paragraph_b,
            "topic": self.topic,
            "conclusion_diff": self.conclusion_diff,
            "confidence": round(self.confidence, 4),
            "shared_entities": self.shared_entities,
            "severity": self.severity,
        }


@dataclass
class QualityScore:
    """校验质量得分（0-1）"""
    total: float = 0.0
    uniqueness: float = 1.0
    completeness: float = 1.0
    rule_violations: list[str] = field(default_factory=list)
    details: dict = field(default_factory=dict)

    @property
    def passed(self) -> bool:
        return self.total >= 0.6

    def to_dict(self) -> dict[str, Any]:
        return {
            "total": round(self.total, 4),
            "uniqueness": round(self.uniqueness, 4),
            "completeness": round(self.completeness, 4),
            "rule_violations": self.rule_violations,
            "passed": self.passed,
            "details": self.details,
        }
