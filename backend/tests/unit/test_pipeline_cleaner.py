"""P1-06 知识加工流水线：清洗模块单元测试

覆盖：
- 去水印/页眉页脚（页码行、机密水印）
- 精确去重（content_hash）
- 语义去重（embedding 余弦阈值，异步路径）
- 单位/术语统一（℃→度、数量词 台→套）
- 规则来源：内置默认 / JSON 文件
"""
import json
import os
import tempfile

import pytest

from app.rag.pipeline.cleaner import PipelineCleaner, clean, content_hash, load_rules
from app.rag.pipeline.types import ParsedDoc

SAMPLE = """第 1 页 共 10 页
设备操作规程
---
本规程适用于 CNC加工中心 的日常维护。
---
机密
设备维护周期为每季度一次。
第 2 页 共 10 页
"""


def test_clean_removes_watermark_and_page_footer():
    """页码行 + 机密水印 + 分隔线被移除"""
    doc = ParsedDoc(source_id="d1", title="设备规程", content=SAMPLE)
    result = clean(doc)
    texts = [it.text for it in result.items]
    assert result.removed_watermarks >= 3
    assert not any("第 1 页" in t or "机密" in t or t.strip() == "---" for t in texts)
    assert any("本规程适用于" in t for t in texts)


def test_clean_exact_dedup():
    """完全相同的段落只保留一条，dedup_trace 记录 exact"""
    content = (
        "维护周期为每季度一次。\n"
        "维护周期为每季度一次。\n"
        "操作人员需佩戴防护手套。\n"
        "维护周期为每季度一次。\n"
    )
    doc = ParsedDoc(source_id="d1", title="维护规程", content=content)
    result = clean(doc)
    assert result.final_count == 2
    assert result.dedup_rate == pytest.approx(0.5, abs=0.01)
    exact = [t for t in result.dedup_trace if t.reason == "exact"]
    assert len(exact) == 2  # 2 条重复
    assert all(t.similarity == 1.0 for t in exact)


def test_clean_term_unification():
    """单位/术语统一：℃→度、数量词 台→套（不破坏名词"台架"）"""
    content = "淬火温度要求 850℃，共 3 台设备，其中 1 台配置台架。"
    doc = ParsedDoc(source_id="d1", title="热处理", content=content)
    result = clean(doc)
    joined = "\n".join(it.text for it in result.items)
    assert "850℃" not in joined
    assert "850度" in joined
    assert "3 套设备" in joined
    assert "1 套配置台架" in joined
    assert "台架" in joined   # 名词"台架"未被破坏
    assert result.unified_terms >= 3


@pytest.mark.asyncio
async def test_aclean_semantic_dedup():
    """语义去重：余弦相似度 >= 阈值（0.92）判为近似重复"""

    async def fake_embed(texts):
        # "重复内容" 标记 → 同向量；其他 → 不同向量
        vecs = []
        for t in texts:
            if "重复内容" in t:
                vecs.append([1.0, 0.0, 0.0])
            else:
                vecs.append([0.0, 1.0, 0.0])
        return vecs

    content = (
        "液压系统重复内容 A 段落说明。\n"
        "液压系统重复内容 A 段落说明（近似变体）。\n"
        "热处理工艺独立内容。\n"
    )
    doc = ParsedDoc(source_id="d1", title="系统", content=content)
    cleaner = PipelineCleaner(embed_fn=fake_embed)
    result = await cleaner.aclean(doc)
    # 前两条语义重复（同一向量，余弦=1.0），第三条不同
    assert result.final_count == 2
    semantic = [t for t in result.dedup_trace if t.reason == "semantic"]
    assert len(semantic) == 1
    assert semantic[0].similarity == pytest.approx(1.0, abs=0.001)


def test_clean_no_semantic_dedup_without_embed_fn():
    """未配置 embed_fn 时语义去重跳过，仅精确去重生效"""
    content = "A 内容相同。\nA 内容相同。\nB 内容相似。\nB 内容相似（变体）。\n"
    doc = ParsedDoc(source_id="d1", title="t", content=content)
    result = clean(doc)
    # 仅两条精确重复被去；B 变体保留（语义未启用）
    assert result.final_count == 3
    assert all(t.reason == "exact" for t in result.dedup_trace)


def test_load_rules_from_json():
    """规则来源可配置：JSON 文件覆盖默认规则"""
    with tempfile.NamedTemporaryFile(
        mode="w", suffix=".json", delete=False, encoding="utf-8"
    ) as f:
        json.dump({
            "enabled": {"watermark": False, "dedup": True, "term_unify": True},
            "term_rules": [{"mode": "replace", "pattern": "㎏", "replacement": "kg", "note": "自定义"}],
        }, f, ensure_ascii=False)
        path = f.name
    try:
        rules = load_rules(path)
        assert rules["enabled"]["watermark"] is False
        assert rules["enabled"]["dedup"] is True
        assert any(r["pattern"] == "㎏" for r in rules["term_rules"])
    finally:
        os.unlink(path)


def test_load_rules_default():
    rules = load_rules("default")
    assert rules["semantic_dedup_threshold"] == 0.92
    assert "watermark_patterns" in rules


def test_content_hash_stable():
    assert content_hash("abc") == content_hash("abc")
    assert content_hash("abc") != content_hash("abd")
