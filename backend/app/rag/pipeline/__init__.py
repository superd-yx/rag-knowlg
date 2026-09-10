"""
知识加工流水线（P1-06）

流水线：parse -> clean -> extract -> generate_qa -> validate -> build_graph
模块：
- cleaner:           清洗（去水印/页眉页脚、精确+语义去重、单位术语统一）
- extractor:         结构化抽取（markdown 表格、键值对、实体/关系）
- qa_gen:            QA 自动生成（复用 app.rag.qa_generator，写 QAPair）
- conflict_detector: 跨文档冲突检测（共享实体 + 相似段落 + 结论差异）
- graph_builder:     图谱半自动构建（高置信直写 Neo4j，低置信进确认队列）
- validate:          唯一性/完整性/规则校验与质量打分
"""
from app.rag.pipeline.cleaner import PipelineCleaner, clean, load_rules
from app.rag.pipeline.conflict_detector import ConflictDetector
from app.rag.pipeline.extractor import extract_entities
from app.rag.pipeline.graph_builder import build_graph_semi_auto
from app.rag.pipeline.qa_gen import generate_qa, persist_qa_pairs
from app.rag.pipeline.validate import validate
from app.rag.pipeline.types import (
    CleanItem,
    CleanResult,
    ConflictReport,
    DedupRecord,
    Entities,
    EntityMention,
    ParsedDoc,
    QualityScore,
    RelationTriple,
)

__all__ = [
    "PipelineCleaner",
    "clean",
    "load_rules",
    "ConflictDetector",
    "extract_entities",
    "build_graph_semi_auto",
    "generate_qa",
    "persist_qa_pairs",
    "validate",
    "ParsedDoc",
    "CleanItem",
    "CleanResult",
    "DedupRecord",
    "Entities",
    "EntityMention",
    "RelationTriple",
    "ConflictReport",
    "QualityScore",
]
