"""
结构化抽取：markdown 表格保留 + 键值对字段识别 + 实体/关系抽取

设计要点：
1. 表格行（| a | b | 或制表符分隔）保留为 markdown 表格文本
2. 键值对识别："字段名：值" 行模式
3. 实体抽取复用 app.rag.entity_extractor（规则优先，CPU 跑），
   按命中特征给出置信度（含数值/出现在键值字段→更高，纯缩写→较低）
4. 关系抽取：同步走规则（参数-取值模式），异步可选 LLM 三元组（复用 extract_relations）
5. [13.1/13.2] 设备参数表结构化抽取：从表格切片抽 (设备, 参数项, 数值, 单位)，
   产出实体/关系复用既有图谱构建链路落库（见 app.rag.device_spec_extractor）
"""
import re

from app.core.logging import logger
from app.rag.device_spec_extractor import (
    device_name_aliases,
    extract_device_spec_triples,
)
from app.rag.entity_extractor import ENTITY_DEVICE, entity_extractor
from app.rag.pipeline.types import Entities, EntityMention, ParsedDoc, RelationTriple

# [13.1] 设备参数表结构化抽取的置信度：规则明确（表头 + 行标签双命中），
# 高于图谱直写阈值（默认 0.8），故经 build_graph_semi_auto 直写 Neo4j；
# 若租户把阈值调高，则会自动落入既有人工确认队列（复用既有分流逻辑）
DEVICE_SPEC_CONFIDENCE = 0.9

# 键值对模式："字段名：值"（行首，字段名 2-20 字符）
KV_PATTERN = re.compile(
    r"^([\u4e00-\u9fffA-Za-z][\u4e00-\u9fffA-Za-z0-9_（）()\- ]{0,20}?)\s*[:：]\s*(.{2,80})$"
)
# markdown 表格行
TABLE_LINE = re.compile(r"^\s*\|.*\|\s*$")
# 制表符/多空格分隔的多列表格行
TSV_LINE = re.compile(r"^\s*[^\s|]+\s{2,}[^\s|]+.*$")

# 参数关键词（用于规则关系抽取 + 键值对过滤）
PARAM_KEYWORDS = [
    "温度", "压力", "流量", "转速", "速度", "电压", "电流", "功率", "频率",
    "浓度", "湿度", "尺寸", "公差", "硬度", "强度", "精度", "粗糙度", "间隙",
]
# 数值+单位取值
VALUE_PATTERN = re.compile(
    r"([\d.]+(?:\s*±\s*[\d.]+)?)\s*(℃|°C|度|MPa|kPa|Pa|mm|cm|m|kg|g|V|A|kW|W|Hz|"
    r"r/min|rpm|%|mm/min|m/s|N|kN)?"
)
# 规则关系模式：...参数(为|是|应为|不得低于|不超过)...数值
RELATION_PATTERN = re.compile(
    r"([\u4e00-\u9fffA-Za-z0-9\-]{2,30}?)(?:设备|装置|系统|泵|阀|机|器|机床|工艺|工序|"
    r"加工中心|生产线|单元)?\s*(?:的)?\s*"
    r"(温度|压力|流量|转速|速度|电压|电流|功率|频率|浓度|湿度|尺寸|公差|硬度|强度|精度)"
    r"\s*(?:为|是|应为|要求为|不得低于|不得高于|不超过|不低于|不大于|不小于|保持)?\s*"
    r"([\d.]+(?:\s*±\s*[\d.]+)?\s*(?:℃|°C|度|MPa|kPa|Pa|mm|cm|m|kg|g|V|A|kW|W|Hz|r/min|rpm|%|mm/min|m/s|N|kN)?)"
)


def _detect_tables(content: str) -> list[str]:
    """识别表格行并保留为 markdown 表格"""
    tables: list[str] = []
    buffer: list[str] = []
    for line in content.split("\n"):
        stripped = line.strip()
        is_table = bool(TABLE_LINE.match(stripped)) or (
            "|" in stripped and stripped.count("|") >= 2
        )
        if is_table:
            # 归一化为 markdown 表格（| 分隔）
            if not stripped.startswith("|"):
                stripped = "| " + stripped.replace("|", " | ") + " |"
            buffer.append(stripped)
        else:
            if buffer:
                tables.append("\n".join(buffer))
                buffer = []
    if buffer:
        tables.append("\n".join(buffer))
    return tables


def _extract_key_values(content: str) -> dict:
    """键值对字段识别（"字段名：值" 行模式）"""
    kv: dict = {}
    for line in content.split("\n"):
        stripped = line.strip()
        if not stripped or TABLE_LINE.match(stripped):
            continue
        m = KV_PATTERN.match(stripped)
        if m:
            field = m.group(1).strip()
            value = m.group(2).strip()
            if field and value and field not in kv:
                kv[field] = value
    return kv


def _rule_entities(text: str) -> list[EntityMention]:
    """规则实体抽取（复用 entity_extractor）+ 置信度估计"""
    mentions: list[EntityMention] = []
    raw = entity_extractor.extract(text, max_entities=30)
    if not raw:
        return mentions
    # 出现次数：次数越多置信度越高
    counts = {name: text.count(name) for name in set(r.name for r in raw)}
    for ent in raw:
        count = counts.get(ent.name, 1)
        confidence = 1.0
        if re.fullmatch(r"[A-Z]{2,5}", ent.name):
            confidence = 0.8          # 纯缩写可能为误报
        elif count < 2:
            confidence = 0.85
        # 出现在键值字段（如 "温度：850℃"）的实体更可信
        mentions.append(EntityMention(
            name=ent.name,
            type=ent.type,
            confidence=confidence,
            synonyms=ent.synonyms or [],
        ))
    return mentions


def _rule_relations(content: str, entity_names: set[str]) -> list[RelationTriple]:
    """规则关系抽取：参数-取值模式"""
    relations: list[RelationTriple] = []
    seen: set[tuple[str, str, str]] = set()
    for m in RELATION_PATTERN.finditer(content):
        subject = m.group(1).strip()
        param = m.group(2)
        value = m.group(3).strip()
        if len(subject) < 2 or not value:
            continue
        key = (subject, param, value)
        if key in seen:
            continue
        seen.add(key)
        # 主体是否在实体集合中（影响置信度）
        in_entities = any(
            subject in en or en in subject for en in entity_names
        )
        relations.append(RelationTriple(
            subject=subject,
            predicate=f"{param}要求",
            object=value,
            confidence=0.9 if in_entities else 0.7,
            context=content[max(0, m.start() - 20): m.end() + 20],
        ))
    return relations[:20]


def _device_spec_entities_and_relations(
    doc: ParsedDoc,
) -> tuple[list[EntityMention], list[RelationTriple]]:
    """[13.1/13.2] 从文档的「设备参数表」切片抽取 (设备, 参数项, 数值, 单位) → 实体 + 关系三元组

    挂在既有 extract 环节上（不新增管线阶段），产出交给既有图谱构建链路落库：

    - 关系：``subject=设备, predicate=参数项, object="数值 单位"``，经
      ``build_graph_semi_auto`` → ``entity_extractor.write_relations_to_neo4j`` 落库；
      写入用 ``MERGE``，同一文档重复构建不会产生重复三元组；
    - 实体：设备名（type=device），经 ``graph_client.upsert_knowledge_item`` 建立
      ``(Entity)-[:MENTIONS]->(KnowledgeItem)``，使 ``graph_search`` 的实体查询能命中该知识条目；
      同时补「仅型号」别名（``德马吉 DMU 50`` → ``DMU 50``），因查询侧分词只切出型号前缀。

    输入切片优先取 ``doc.chunks``（DocumentChunk.content），无切片时退化为 ``doc.content``；
    非「设备参数表」切片或无法确定设备名时返回空（见 device_spec_extractor 的规则与跳过情形）。
    """
    chunks = doc.chunks or ([doc.content] if doc.content else [])
    devices: list[str] = []
    relations: list[RelationTriple] = []
    seen_rel: set[tuple[str, str, str]] = set()
    for device, param, value, unit in extract_device_spec_triples(chunks, item_title=doc.title):
        obj = f"{value} {unit}".strip() if unit else value
        key = (device, param, obj)
        if key in seen_rel:
            continue
        seen_rel.add(key)
        relations.append(RelationTriple(
            subject=device,
            predicate=param,
            object=obj,
            confidence=DEVICE_SPEC_CONFIDENCE,
            context="device_spec",
        ))
        if device not in devices:
            devices.append(device)

    entities: list[EntityMention] = []
    seen_name: set[str] = set()
    for device in devices:
        for name in device_name_aliases(device):
            if name and name not in seen_name:
                seen_name.add(name)
                entities.append(EntityMention(
                    name=name,
                    type=ENTITY_DEVICE,
                    confidence=DEVICE_SPEC_CONFIDENCE,
                ))
    return entities, relations


def extract_entities(doc: ParsedDoc) -> Entities:
    """同步结构化抽取：表格 + 键值对 + 规则实体/关系 + 设备参数表结构化记录"""
    content = doc.content or "\n".join(doc.chunks or [])
    tables = _detect_tables(content)
    key_values = _extract_key_values(content)

    # 键值对中的值也参与实体抽取上下文
    kv_text = " ".join(f"{k} {v}" for k, v in key_values.items())
    entities = _rule_entities(f"{doc.title} {content[:3000]} {kv_text}")
    entity_names = {e.name for e in entities}
    relations = _rule_relations(content, entity_names)

    # [13.1/13.2] 设备参数表 → 结构化 (设备, 参数项, 数值, 单位)，与规则抽取结果合并（去重）
    spec_entities, spec_relations = _device_spec_entities_and_relations(doc)
    if spec_entities:
        known_entities = {e.name for e in entities}
        entities.extend(e for e in spec_entities if e.name not in known_entities)
    if spec_relations:
        known_relations = {(r.subject, r.predicate, r.object) for r in relations}
        relations.extend(
            r for r in spec_relations
            if (r.subject, r.predicate, r.object) not in known_relations
        )

    return Entities(
        entities=entities,
        relations=relations,
        tables=tables,
        key_values=key_values,
    )


async def aextract_entities(doc: ParsedDoc, with_llm_relations: bool = True) -> Entities:
    """异步结构化抽取：规则抽取 + 可选 LLM 关系三元组"""
    result = extract_entities(doc)
    if with_llm_relations:
        try:
            triples = await entity_extractor.extract_relations(
                doc.content or "\n".join(doc.chunks or []),
                title=doc.title,
                kb_id=doc.meta.get("kb_id", "") if doc.meta else "",
            )
            known = {(r.subject, r.predicate, r.object) for r in result.relations}
            for t in triples:
                key = (t["subject"], t["predicate"], t["object"])
                if key not in known:
                    result.relations.append(RelationTriple(
                        subject=t["subject"],
                        predicate=t["predicate"],
                        object=t["object"],
                        confidence=0.95,   # LLM 抽取视为高置信候选（仍走人工确认队列）
                        context="llm",
                    ))
        except Exception as e:
            logger.warning(f"[pipeline.extractor] LLM 关系抽取失败: {e}")
    return result
