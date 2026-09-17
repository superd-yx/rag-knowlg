"""设备参数表结构化抽取（SubTask 13.1）：「设备-参数项-数值-单位」四元组（全规则，无 LLM）

背景与目标
- 提问「设备参数基准」时，整张设备参数表是一个切片，和短查询的语义相似度被稀释；
  前序阶段已完成表格行级索引（``table_utils``）、表格内容压缩、token 预算与属性归一
  （``attr_normalizer``）；
- 本模块把「设备参数表」抽成 ``(设备, 参数项, 数值, 单位)`` 结构化记录，让「实体 + 属性」
  可以精确匹配，而不再只依赖向量相似度。

抽取规则（确定性：同输入必得同输出，这是落库幂等的前提）
1. 只抽取被判定为「设备参数表」的切片：
   - 切片必须含 ``[表格]...[/表格]`` 块（即 ``source_type == 'table'``，见
     ``app.api.v1.knowledge.extract_chunk_meta``）；本模块用 ``table_utils.split_table_rows``
     直接判定并拆行（复用既有行切分，不重写表格解析）；
   - 表头把参数项当作列头、行是工序（工艺卡形态，如 ``主轴转速 | 进给速度 | 孔径``）时，
     判为**工艺参数表**，不抽取；
   - 行标签（每行首个参数单元格）必须命中 ``DEVICE_SPEC_TERMS`` 设备规格语义，否则跳过该切片。
2. 参数项 / 数值 / 单位按表头列语义定位（参数列 / 数值列 / 单位列）：
   - 单位列缺失或写作 ``-`` 时单位置空字符串（**不臆造单位**）；仅当完全没有单位列时，
     才从数值单元格尾部剥离已知单位词；
   - 参数项或数值为空 / ``-`` 的数据行跳过。
3. 设备名按优先级推断，任一级都无法确定则**跳过整个切片**（不编造设备名）：
   1) 切片正文中的设备型号（``retriever.detect_device_models``，形如 ``德马吉 DMU 50``）；
   2) 切片章节路径 / 小节标题（``chunk_meta.section_path``，缺省时从切片内的 markdown 标题提取）；
   3) 所属知识条目标题（``item_title``）。

本模块只负责抽取，不写库；落库由既有图谱构建链路
（``pipeline.extractor`` → ``pipeline.graph_builder`` → ``graph_client``）完成。
"""
from __future__ import annotations

import re

from app.rag.attr_normalizer import DEVICE_SPEC_TERMS, PROCESS_PARAM_TERMS
from app.rag.table_utils import split_table_rows

# 表头中的「元信息列」特征（承载列名而非数据），用于识别工艺参数表的列头
_META_HEADER_HINTS: tuple[str, ...] = (
    "参数", "项目", "名称", "指标", "数值", "值", "区间", "范围",
    "单位", "备注", "说明", "序号", "规格",
)

# 无单位列时用于从数值单元格尾部剥离的单位词（按长度降序匹配，避免 "mm" 被 "m" 抢先命中）
_UNIT_TOKENS: tuple[str, ...] = (
    "mm/min", "m/min", "r/min", "N·m", "N.m", "kg/m", "kN", "MPa", "kPa", "rpm",
    "mm", "cm", "μm", "um", "kW", "Hz", "kg", "min", "°C", "℃", "°",
    "%", "N", "V", "A", "W", "m", "g", "T", "s", "度", "秒", "把", "件", "个", "次",
)
_UNIT_TOKENS_SORTED: tuple[str, ...] = tuple(sorted(_UNIT_TOKENS, key=lambda u: (-len(u), u)))

# 缺省值标记（单位或数值写作这些时，视为缺失）
_EMPTY_MARKS: frozenset[str] = frozenset({"-", "—", "－", "/", "N/A", "无", "待定"})

# 泛化设备词：entity_extractor 可能切出「设备」这类通用词，不能当作设备名（避免编造）
_GENERIC_DEVICE_WORDS: frozenset[str] = frozenset({
    "设备", "装置", "系统", "机器", "机械", "机床", "仪器", "工具", "产线", "生产线",
    "参数", "参数表", "设备参数", "设备参数表", "机器设备",
})


def _iter_table_rows(chunk_text: str) -> list[tuple[list[str], list[str]]]:
    """把切片中的 ``[表格]`` 块拆成 ``[(表头单元格, 数据行单元格), ...]``

    复用 ``table_utils.split_table_rows``：其每条输出形如
    ``表头: 列1 | 列2\\n值1 | 值2``，这里再按 ``|`` 拆成单元格。
    无 ``[表格]`` 块（非表格切片）时返回空列表。
    """
    out: list[tuple[list[str], list[str]]] = []
    for row_text in split_table_rows(chunk_text):
        head, _, body = row_text.partition("\n")
        head = head.strip()
        if head.startswith("表头:"):
            head = head[len("表头:"):]
        header_cells = [c.strip() for c in head.split("|")]
        row_cells = [c.strip() for c in body.split("|")]
        out.append((header_cells, row_cells))
    return out


def _is_meta_header(cell: str) -> bool:
    """表头单元格是否为「元信息列」（参数项列 / 数值列 / 单位列 / 备注列等）"""
    return any(hint in cell for hint in _META_HEADER_HINTS)


def _hits_terms(text: str, terms: tuple[str, ...]) -> bool:
    return bool(text) and any(term in text for term in terms)


def _locate_columns(header_cells: list[str]) -> tuple[int | None, int | None, int | None]:
    """按表头词义定位（参数项列, 数值列, 单位列）的列下标，未命中为 None"""
    param_idx: int | None = None
    value_idx: int | None = None
    unit_idx: int | None = None
    for i, cell in enumerate(header_cells):
        if not cell:
            continue
        if unit_idx is None and "单位" in cell:
            unit_idx = i
        if param_idx is None and any(k in cell for k in ("参数", "项目", "名称", "指标")) \
                and not any(k in cell for k in ("单位", "数值", "值")):
            param_idx = i
        if value_idx is None and any(k in cell for k in ("数值", "值", "区间", "范围")) \
                and "单位" not in cell:
            value_idx = i
    return param_idx, value_idx, unit_idx


def _is_device_spec_table(header_cells: list[str], row_cells_list: list[list[str]]) -> bool:
    """判定是否为「设备参数表」（而非工艺参数表 / 其它表格）

    - 工艺参数表特征：参数项是**列头**（如 ``主轴转速 | 进给速度 | 孔径``），行是工序，
      且行标签不含设备规格词 → 判为工艺参数表，返回 False；
    - 设备参数表特征：参数项是**行标签**（每行首个参数单元格），命中 ``DEVICE_SPEC_TERMS``。
    """
    param_idx, _, _ = _locate_columns(header_cells)
    label_col = param_idx if param_idx is not None else 0

    data_cols = [c for c in header_cells if c and not _is_meta_header(c)]
    process_cols = [c for c in data_cols if _hits_terms(c, PROCESS_PARAM_TERMS)]

    labels: list[str] = []
    for cells in row_cells_list:
        if not cells:
            continue
        idx = label_col if label_col < len(cells) else 0
        labels.append(cells[idx])
    device_labels = [c for c in labels if _hits_terms(c, DEVICE_SPEC_TERMS)]

    # 工艺卡形态：参数项在列头且行标签没有设备规格词
    if process_cols and not device_labels:
        return False
    return bool(device_labels)


def _split_unit_from_value(value: str) -> tuple[str, str]:
    """无单位列时，从数值单元格尾部剥离已知单位词，返回 ``(数值, 单位)``"""
    text = value.strip()
    for unit in _UNIT_TOKENS_SORTED:
        if text.endswith(unit) and len(text) > len(unit):
            head = text[: -len(unit)].strip()
            if head:
                return head, unit
    return text, ""


def _parse_row(
    header_cells: list[str], row_cells: list[str]
) -> tuple[str, str, str] | None:
    """解析单个数据行 → ``(参数项, 数值, 单位)``；无法解析时返回 None

    单位缺失（列缺失 / ``-`` / 空）时置空字符串，不臆造。
    """
    if not row_cells:
        return None
    param_idx, value_idx, unit_idx = _locate_columns(header_cells)

    # 参数项：命中参数列，否则退化取首列
    if param_idx is not None and param_idx < len(row_cells):
        param = row_cells[param_idx].strip()
    else:
        param = row_cells[0].strip()
    if not param or param in _EMPTY_MARKS:
        return None

    # 数值：命中数值列，否则取首个含数字的其它单元格
    if value_idx is not None and value_idx < len(row_cells):
        value = row_cells[value_idx].strip()
    else:
        value = ""
        for i, cell in enumerate(row_cells):
            if i == param_idx or i == unit_idx:
                continue
            if re.search(r"\d", cell):
                value = cell.strip()
                break
    if not value or value in _EMPTY_MARKS:
        return None

    # 单位：有单位列时严格以该列为准（"-"/空 → 空字符串，不臆造）；无单位列才从数值尾部剥离
    unit = ""
    if unit_idx is not None:
        if unit_idx < len(row_cells):
            cell_unit = row_cells[unit_idx].strip()
            unit = "" if cell_unit in _EMPTY_MARKS else cell_unit
    else:
        value, unit = _split_unit_from_value(value)
        if not value:
            return None
    return param, value, unit


def _attach_brand(text: str, model: str) -> str:
    """把型号与其紧邻的中文品牌词拼成设备名（如 ``DMU 50`` + ``德马吉`` → ``德马吉 DMU 50``）"""
    idx = text.find(model)
    if idx <= 0:
        return model
    window = text[max(0, idx - 12): idx]
    m = re.search(r"([\u4e00-\u9fff]{2,6})\s*$", window)
    if m:
        brand = m.group(1)
        if brand not in _GENERIC_DEVICE_WORDS:
            return f"{brand} {model}"
    return model


def _device_from_text(text: str) -> str:
    """从一个文本源推断设备名：设备型号优先，其次设备类实体；无法确定返回空串"""
    if not text:
        return ""
    try:
        from app.rag.retriever import detect_device_models
        models = detect_device_models(text)
    except Exception:
        models = []
    if models:
        return _attach_brand(text, models[0])
    # 退化：实体抽取器切出的"设备"类实体（过滤泛化词，避免编造设备名）
    try:
        from app.rag.entity_extractor import ENTITY_DEVICE, entity_extractor
        for ent in entity_extractor.extract(text, max_entities=10):
            name = (ent.name or "").strip()
            if ent.type == ENTITY_DEVICE and len(name) >= 3 and name not in _GENERIC_DEVICE_WORDS:
                return name
    except Exception:
        pass
    return ""


def _section_path_from_text(text: str) -> str:
    """从切片内的 markdown 标题提取章节路径（最多 3 级），与 extract_chunk_meta 口径一致"""
    headings = re.findall(r"^#{1,3}\s+(.+)$", text or "", re.MULTILINE)
    return " > ".join(h.strip() for h in headings[:3])


def infer_device(content: str, section_path: str = "", item_title: str = "") -> str:
    """按优先级推断设备名（正文型号 → 章节路径/小节标题 → 知识条目标题）

    任一级都无法确定时返回空串（调用方据此跳过该切片，不编造设备名）。
    """
    device = _device_from_text(content)
    if device:
        return device
    device = _device_from_text(section_path)
    if device:
        return device
    return _device_from_text(item_title)


def device_name_aliases(device: str) -> list[str]:
    """设备名的图谱别名：完整名 + 型号串

    查询侧 ``entity_extractor`` 按分词只会切出型号前缀（``德马吉 DMU 50`` → ``DMU``），
    补充型号串（``DMU 50``）作为实体别名可提升图谱实体命中率。保持出现顺序、去重。
    """
    names: list[str] = [device] if device else []
    try:
        from app.rag.retriever import detect_device_models
        for model in detect_device_models(device or ""):
            if model and model not in names:
                names.append(model)
    except Exception:
        pass
    return names


def extract_device_specs(
    chunk_text: str,
    chunk_meta: dict | None = None,
    item_title: str = "",
) -> list[tuple[str, str, str, str]]:
    """从**一个表格切片**抽取 ``[(设备, 参数项, 数值, 单位), ...]``

    Args:
        chunk_text: 切片内容（含 ``[表格]...[/表格]`` 块的父/行级表格切片）
        chunk_meta: 切片元数据（``source_type`` / ``section_path`` 等）；
            显式给出 ``source_type`` 且不为 ``table`` 时直接跳过
        item_title: 所属知识条目 ``KnowledgeItem.title``（设备推断的第 3 优先级）

    Returns:
        四元组列表；切片不是「设备参数表」或无法确定设备名时返回 ``[]``（安全跳过）
    """
    if not chunk_text:
        return []
    meta = chunk_meta or {}
    if meta.get("source_type") and meta["source_type"] != "table":
        return []

    rows = _iter_table_rows(chunk_text)
    if not rows:
        return []  # 无 [表格] 块 → 非表格切片

    header_cells = rows[0][0]
    row_cells_list = [cells for _, cells in rows]
    if not _is_device_spec_table(header_cells, row_cells_list):
        return []

    section_path = meta.get("section_path") or _section_path_from_text(chunk_text)
    device = infer_device(chunk_text, section_path=section_path, item_title=item_title)
    if not device:
        return []  # 无法确定设备 → 跳过整个切片（不编造）

    specs: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for _, cells in rows:
        parsed = _parse_row(header_cells, cells)
        if parsed is None:
            continue
        param, value, unit = parsed
        spec = (device, param, value, unit)
        if spec in seen:
            continue
        seen.add(spec)
        specs.append(spec)
    return specs


def extract_device_spec_triples(
    chunks: list[str], item_title: str = ""
) -> list[tuple[str, str, str, str]]:
    """批量切片 → 去重后的四元组列表（图谱构建链路复用的统一入口，确定性）"""
    out: list[tuple[str, str, str, str]] = []
    seen: set[tuple[str, str, str, str]] = set()
    for chunk in chunks or []:
        for spec in extract_device_specs(chunk, item_title=item_title):
            if spec not in seen:
                seen.add(spec)
                out.append(spec)
    return out
