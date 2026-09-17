"""查询属性归一（SubTask 12.1）：把查询中的属性词归一为语义属性（设备规格 / 工艺参数）

单一事实源：
- DEVICE_SPEC_TERMS / PROCESS_PARAM_TERMS 是"设备规格"与"工艺参数"两个语义属性的词表；
- TABLE_ATTR_KEYWORDS 是二者去重后的并集（严格超集），既供
  retriever._rrf_fusion 的"表格行级加权"判断，也供 normalize_attribute 使用，
  避免"表格行级加权"与"属性归一"各维护一套词表而产生漂移。

本模块只放属性词典与归一函数，不夹带其他职责。
"""
from typing import Any

ATTRIBUTE_DEVICE_SPEC = "device_spec"
ATTRIBUTE_PROCESS_PARAM = "process_param"

# 设备规格属性词（设备参数表 / 规格书口径）
DEVICE_SPEC_TERMS: tuple[str, ...] = (
    # 沿用既有 _TABLE_ATTR_KEYWORDS 全部成员，保证"表格行级加权"的命中面只增不减
    "参数", "规格", "基准", "型号", "行程", "精度", "锥度", "转速", "功率", "刀库", "工作台",
    # 设备规格专属表达
    "参数基准", "设备参数", "技术参数", "规格参数", "设备规格", "参数表", "规格表", "技术规格",
    "主轴转速", "主轴功率", "定位精度", "重复定位精度", "工作台尺寸", "台面尺寸", "刀库容量",
    "外形尺寸", "行程范围", "最大行程",
)

# 工艺参数属性词（工艺卡 / 切削工艺规程口径）
PROCESS_PARAM_TERMS: tuple[str, ...] = (
    "工艺卡参数", "工艺卡", "工艺规程", "工艺参数", "切削参数", "切削用量", "切削速度",
    "进给速度", "进给量", "每齿进给", "每转进给", "切削深度", "背吃刀量", "侧吃刀量", "吃刀量",
    "切削宽度", "切削力", "切削温度",
)

# 属性归一命中后追加到"检索查询文本"（关键词检索 + 图谱实体抽取用）的同义扩展词
_EXPANSION_TERMS: dict[str, tuple[str, ...]] = {
    ATTRIBUTE_DEVICE_SPEC: ("设备参数", "技术参数", "规格参数", "参数表"),
    ATTRIBUTE_PROCESS_PARAM: ("工艺规程", "切削参数", "切削用量", "工艺参数"),
}


def _build_term_attributes() -> tuple[tuple[str, str], ...]:
    """把两份词表展平成 (词, 属性) 列表：按词长降序（最长优先），同词只保留首个归属"""
    seen: set[str] = set()
    items: list[tuple[str, str]] = []
    for term in DEVICE_SPEC_TERMS:
        if term not in seen:
            seen.add(term)
            items.append((term, ATTRIBUTE_DEVICE_SPEC))
    for term in PROCESS_PARAM_TERMS:
        if term not in seen:
            seen.add(term)
            items.append((term, ATTRIBUTE_PROCESS_PARAM))
    items.sort(key=lambda it: (-len(it[0]), it[0]))
    return tuple(items)


_TERM_ATTRIBUTES: tuple[tuple[str, str], ...] = _build_term_attributes()

# 参数类属性词全集（去重并集）：供 retriever._rrf_fusion 的表格行级加权使用
TABLE_ATTR_KEYWORDS: tuple[str, ...] = tuple(term for term, _ in _TERM_ATTRIBUTES)


def normalize_attribute(query: str) -> dict[str, Any]:
    """把查询中的属性词归一为语义属性

    匹配策略：按词长降序做"最长优先 + 区间独占"匹配。长词命中后其占用区间不再计入短词，
    从而避免把"切削参数"里的"参数"单独算作设备规格（这正是同设备不同属性混淆的根因）。

    返回：
        {
          "attribute": "device_spec" | "process_param" | None,
          "matched_terms": [...],    # 命中的属性词
          "expansion_terms": [...],  # 建议追加到检索查询文本的同义扩展词（attribute 为 None 时为空）
        }
    """
    result: dict[str, Any] = {
        "attribute": None,
        "matched_terms": [],
        "expansion_terms": [],
    }
    if not query:
        return result

    consumed = [False] * len(query)
    matched: list[tuple[str, str]] = []
    for term, attribute in _TERM_ATTRIBUTES:
        start = query.find(term)
        while start != -1:
            end = start + len(term)
            if not all(consumed[start:end]):
                for i in range(start, end):
                    consumed[i] = True
                matched.append((term, attribute))
                break
            start = query.find(term, start + 1)

    if not matched:
        return result

    device_hits = [t for t, a in matched if a == ATTRIBUTE_DEVICE_SPEC]
    process_hits = [t for t, a in matched if a == ATTRIBUTE_PROCESS_PARAM]

    if device_hits and not process_hits:
        attribute: str | None = ATTRIBUTE_DEVICE_SPEC
    elif process_hits and not device_hits:
        attribute = ATTRIBUTE_PROCESS_PARAM
    elif device_hits and process_hits:
        # 两侧都有命中（区间独占后仍可能各自命中）：按命中词总长度决出主属性
        d_len = sum(len(t) for t in device_hits)
        p_len = sum(len(t) for t in process_hits)
        if d_len == p_len:
            attribute = ATTRIBUTE_DEVICE_SPEC  # 平局偏向设备规格（本阶段治理的主要场景）
        else:
            attribute = ATTRIBUTE_DEVICE_SPEC if d_len > p_len else ATTRIBUTE_PROCESS_PARAM
    else:
        attribute = None

    result["attribute"] = attribute
    result["matched_terms"] = [t for t, _ in matched]
    if attribute:
        result["expansion_terms"] = [
            t for t in _EXPANSION_TERMS[attribute] if t not in query
        ]
    return result
