"""表格切片行级拆分的共享工具（入库侧与检索侧复用）

背景与约束：
- 表格切片在 content 中的形态为 ``[表格]`` + 每行由 `` | `` 连接 + ``[/表格]``
  （见 ``app/api/v1/knowledge.py`` 的 parse_document_content），
  ``extract_chunk_meta`` 会把 ``source_type`` 置为 ``table``；
- 为提升「参数类」问题的召回精度，入库时在父表格切片之外额外生成
  「表头 + 单行」的行级子切片，作为独立条目写入 Milvus / ES；
- Milvus 只存 ``chunk_id``（VARCHAR 64）与向量，检索结果必须靠 ``chunk_id``
  回查 PostgreSQL 的 ``document_chunks`` 表才能拿到 content。行级子切片并非
  真实记录，故采用**确定性、可逆的合成 ID**：``{父UUID}#r{行号}``
  （长度 = 36 + 3 + 行号位数，远小于 64）。

本模块只负责两件事：行文本拆分、合成 ID 的构造与解析。两者都要求确定性
（同一输入必然得到同一输出），以保证检索侧能用父切片内容重建出完全一致的行文本。
"""
from __future__ import annotations

import re
import uuid

# 合成行级 chunk_id 的行号后缀标记
_ROW_ID_SEP = "#r"

# 单个 [表格]...[/表格] 块（DOTALL 跨行匹配；要求闭合标记存在）
_TABLE_BLOCK_RE = re.compile(r"\[表格\](.*?)\[/表格\]", re.DOTALL)


def split_table_rows(content: str) -> list[str]:
    """把父表格切片内容拆分为「表头 + 单行」的行级文本列表。

    - 输入：父表格切片的 content（可含 ``[表格] ... [/表格]`` 之外的正文）
    - 输出：每个数据行对应一条可独立理解的行文本，格式为
      ``表头: 列1 | 列2 | 列3\\n行1 | 行2 | 行3``
    - 仅处理闭合的 ``[表格]...[/表格]`` 块；块内首个非空行视为表头，
      其余非空行视为数据行；仅表头无数据行的块不产出任何行
    - 非表格内容 / 缺少闭合标记 → 返回空列表（安全降级）
    - 确定性：纯字符串处理，不依赖随机数或字典迭代顺序，
      相同输入必得相同输出（检索侧据此按行号重建行文本，行号从 1 开始）
    """
    if not content or "[表格]" not in content or "[/表格]" not in content:
        return []

    rows: list[str] = []
    for block_match in _TABLE_BLOCK_RE.finditer(content):
        lines = [ln.strip() for ln in block_match.group(1).split("\n") if ln.strip()]
        if len(lines) < 2:
            # 仅表头（或空表）→ 无数据行
            continue
        header = lines[0]
        for line in lines[1:]:
            rows.append(f"表头: {header}\n{line}")
    return rows


def build_table_row_id(parent_chunk_id: str, row_index: int) -> str:
    """构造行级子切片的合成 chunk_id：``{父UUID}#r{行号}``（行号从 1 开始）

    长度 = 36 + 3 + 行号位数，远小于 Milvus chunk_id 的 VARCHAR(64) 上限，
    因此无需修改 Milvus collection schema。
    """
    return f"{parent_chunk_id}{_ROW_ID_SEP}{int(row_index)}"


def parse_table_row_id(chunk_id: str) -> tuple[str, int] | None:
    """解析行级合成 chunk_id，返回 ``(父UUID, 行号)``；非合成 ID 返回 None。

    仅当 ``#r`` 前缀部分是可解析的 UUID 且行号为正整数时才认定为合成 ID，
    以避免误伤正常 UUID / 图谱 knowledge_id / 其它含 ``#`` 的 id。
    """
    if not chunk_id or _ROW_ID_SEP not in chunk_id:
        return None
    parent, _, num = chunk_id.rpartition(_ROW_ID_SEP)
    try:
        uuid.UUID(parent)
        row_index = int(num)
    except (ValueError, TypeError, AttributeError):
        return None
    if row_index < 1:
        return None
    return parent, row_index
