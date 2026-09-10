"""
图谱半自动构建：高置信实体/关系直写 Neo4j，低置信推人工确认队列

设计要点：
1. 复用 app.rag.entity_extractor / graph_client（与 workers/graph_builder.py 同链路）
2. 置信度分流：>= 0.8 直写（upsert_knowledge_item + write_relations_to_neo4j）
3. 低置信实体/关系以 QAPair（qa_type=graph_confirm, pending_review）形式
   进入人工确认工作台，确认后由 QA 向量化链路索引，或人工在 Neo4j 写入
4. 幂等：graph_client 为 MERGE 语义；QAPair 写入按 question 去重
"""
from app.core.logging import logger
from app.rag.entity_extractor import entity_extractor
from app.rag.graph_client import graph_client
from app.rag.pipeline.types import Entities

CONFIDENCE_THRESHOLD = 0.8


def split_by_confidence(entities: Entities) -> tuple[Entities, Entities]:
    """按置信度分流：高置信（>=0.8）直写，低置信人工确认"""
    high = Entities(
        entities=[e for e in entities.entities if e.confidence >= CONFIDENCE_THRESHOLD],
        relations=[r for r in entities.relations if r.confidence >= CONFIDENCE_THRESHOLD],
    )
    low = Entities(
        entities=[e for e in entities.entities if e.confidence < CONFIDENCE_THRESHOLD],
        relations=[r for r in entities.relations if r.confidence < CONFIDENCE_THRESHOLD],
    )
    return high, low


async def build_graph_semi_auto(
    knowledge_id, title: str, entities: Entities, kb_id: str = ""
) -> dict:
    """半自动构建知识图谱

    Args:
        knowledge_id: KnowledgeItem.id
        title: 知识条目标题
        entities: extractor 产出的实体/关系（含置信度）
        kb_id: 知识库 ID（关系写入时标注）

    Returns:
        {
            "written_entities": int,
            "written_relations": int,
            "pending_confirm": list[dict],   # 低置信，待人工确认
        }
    """
    high, low = split_by_confidence(entities)

    written_entities = 0
    written_relations = 0
    if high.entities:
        entity_dicts = [{"name": e.name, "type": e.type} for e in high.entities]
        ok = await graph_client.upsert_knowledge_item(str(knowledge_id), title, entity_dicts)
        written_entities = len(entity_dicts) if ok else 0
        if not ok:
            logger.warning(
                f"[pipeline.graph] 实体直写失败（Neo4j 降级），entity 待人工确认: "
                f"{len(entity_dicts)} 个"
            )
            # Neo4j 不可用时降级：高置信实体也转入人工确认，避免静默丢失
            low.entities.extend(high.entities)
            written_entities = 0

    if high.relations:
        triples = [
            {"subject": r.subject, "predicate": r.predicate, "object": r.object}
            for r in high.relations
        ]
        written_relations = await entity_extractor.write_relations_to_neo4j(triples, kb_id=kb_id)

    pending_confirm = [
        {"name": e.name, "type": e.type, "confidence": e.confidence, "kind": "entity"}
        for e in low.entities
    ] + [
        {
            "subject": r.subject, "predicate": r.predicate, "object": r.object,
            "confidence": r.confidence, "kind": "relation",
        }
        for r in low.relations
    ]

    return {
        "written_entities": written_entities,
        "written_relations": written_relations,
        "pending_confirm": pending_confirm,
    }


def persist_graph_confirms(db, knowledge_id, pending_confirm: list[dict]) -> int:
    """低置信实体/关系写入 QAPair（pending_review）作为人工确认队列

    Returns:
        新写入条数
    """
    from app.models.knowledge import QAPair
    try:
        from sqlalchemy import select
        existing = set(
            db.execute(
                select(QAPair.question).where(QAPair.knowledge_id == knowledge_id)
            ).scalars().all()
        )
    except Exception:
        existing = set()

    count = 0
    for item in pending_confirm:
        if item.get("kind") == "relation":
            question = (
                f"图谱确认：关系『{item['subject']} -{item['predicate']}-> {item['object']}』是否入库？"
            )
            answer = (
                f"待确认三元组：({item['subject']}, {item['predicate']}, {item['object']})。"
                f"确认后写入知识图谱。"
            )
        else:
            question = f"图谱确认：实体『{item['name']}』（类型 {item['type']}）是否入库？"
            answer = f"待确认实体：{item['name']}（类型：{item['type']}）。确认后写入知识图谱实体节点。"
        if question in existing:
            continue
        existing.add(question)
        db.add(QAPair(
            knowledge_id=knowledge_id,
            question=question,
            answer=answer,
            qa_type="graph_confirm",
            quality_score=float(item.get("confidence") or 0.5),
            status="pending_review",
        ))
        count += 1
    return count
