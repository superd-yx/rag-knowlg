"""文档级质量评估服务单元测试（治理工作台 Task 1.4）

覆盖：
- 五维度计算与权重合成
- 分档边界（恰好在阈值上下）
- 问题项可定位（dimension/idx/severity/location 等）
- 未解析正文 → pending 且不计入合格率分母
- dimensions JSON 与 services.review_queue 读取逻辑兼容
"""
import uuid
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.services.doc_quality import (
    DIMENSION_LABELS,
    DIMENSIONS,
    DIMENSION_WEIGHTS,
    compute_document_quality,
    document_quality_pass_rate,
    evaluate_document_quality_async,
)
from app.services.thresholds import DEFAULT_THRESHOLDS

from tests.unit.test_governance_helpers import seed_knowledge_item, seed_tenant_kb


NOW = datetime.utcnow()


def _item(**overrides):
    base = dict(
        id=uuid.uuid4(),
        title="测试文档",
        content="",
        content_type="manual",
        classification="internal",
        effective_at=NOW - timedelta(days=1),
        expire_at=NOW + timedelta(days=365),
        next_review_at=NOW + timedelta(days=90),
        review_interval_days=90,
        status="indexed",
        content_hash="content-hash-1",
        vector_hash="content-hash-1",
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _chunk(text: str, idx: int = 0, embedding_id: str | None = None):
    return SimpleNamespace(
        content=text, chunk_index=idx,
        embedding_id=embedding_id if embedding_id is not None else f"emb-{idx}",
    )


def _long_text(n: int = 120) -> str:
    return "这是一段足够长且完整的正文内容，用于文档级质量评估。" * 4 + "补充" * max(0, n - 100)


# ==================== 五维度计算与权重合成 ====================

def test_dimension_weights_sum_to_one_and_labels_complete():
    """默认权重合计为 1，五维度均有中文标签"""
    assert round(sum(DIMENSION_WEIGHTS.values()), 6) == 1.0
    assert set(DIMENSION_WEIGHTS) == set(DIMENSIONS)
    assert set(DIMENSION_LABELS) == set(DIMENSIONS)


def test_all_good_document_scores_one_and_high():
    """各维度无问题 → 每维 1.0，总分 1.0，分档 high"""
    item = _item()
    chunks = [_chunk(_long_text(), 0)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    assert res["pending"] is False
    assert res["total_score"] == 1.0
    assert res["grade"] == "high"
    assert res["issue_count"] == 0
    for dim in DIMENSIONS:
        assert res["dimensions"][dim]["score"] == 1.0
        assert res["dimensions"][dim]["issues"] == []


def test_weighted_composition_matches_manual_calc():
    """总分 = Σ(权重 × 维度分)，可用手算校验"""
    item = _item()
    chunks = [_chunk("足够长的正文内容，用于可检索性检查与完整度评估，确保长度达标，避免扣分。" * 2, 0)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    manual = round(
        sum(DIMENSION_WEIGHTS[d] * res["dimensions"][d]["score"] for d in DIMENSIONS), 4
    )
    assert res["total_score"] == manual


def test_multi_dimension_issues_reduce_score():
    """多维度问题叠加：总分显著下降且维度分被扣减"""
    item = _item(classification=None, effective_at=None, expire_at=None)
    chunks = [_chunk("太短", 0, embedding_id=None)]  # 未向量化 + 过短 + 正文字数过低
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    assert res["total_score"] < 1.0
    assert res["dimensions"]["standardness"]["score"] < 1.0  # 密级/效期缺失
    assert res["dimensions"]["completeness"]["score"] < 1.0  # 正文过短
    assert res["dimensions"]["retrievability"]["score"] < 1.0  # 未向量化/过短
    assert res["issue_count"] > 0


# ==================== 分档边界 ====================

def test_grade_boundary_at_and_below_thresholds():
    """恰好在阈值上/下：>= 为高/中，略低于则降档"""
    item = _item(classification=None, expire_at=None)  # 制造扣分使总分落在中间区间
    chunks = [_chunk(_long_text(), 0)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    t = res["total_score"]
    assert 0.0 < t < 1.0

    # 高阈值恰等于 t → high；略高于 t → medium（仍高于中阈值）
    th_high = dict(DEFAULT_THRESHOLDS, quality_high_threshold=t, quality_medium_threshold=0.10)
    assert compute_document_quality(item, chunks, thresholds=th_high)["grade"] == "high"
    th_below = dict(DEFAULT_THRESHOLDS, quality_high_threshold=round(t + 0.001, 4),
                    quality_medium_threshold=0.10)
    assert compute_document_quality(item, chunks, thresholds=th_below)["grade"] == "medium"

    # 中阈值恰等于 t → medium；略高于 t → low
    th_med = dict(DEFAULT_THRESHOLDS, quality_high_threshold=0.99, quality_medium_threshold=t)
    assert compute_document_quality(item, chunks, thresholds=th_med)["grade"] == "medium"
    th_low = dict(DEFAULT_THRESHOLDS, quality_high_threshold=0.99,
                  quality_medium_threshold=round(t + 0.001, 4))
    assert compute_document_quality(item, chunks, thresholds=th_low)["grade"] == "low"


def test_pass_threshold_is_separate_from_grade():
    """合格判定用 doc_quality_pass_threshold，与分档边界独立"""
    rows = [{"total_score": 0.80}, {"total_score": 0.70}]
    th = dict(DEFAULT_THRESHOLDS, doc_quality_pass_threshold=0.75)
    assert document_quality_pass_rate(rows, th)["passed"] == 1


# ==================== 问题项可定位 ====================

def test_issues_are_locatable_and_structured():
    """问题项含维度/序号/严重级/描述/扣分/定位，且未处置项不带 status"""
    item = _item(classification=None, expire_at=NOW - timedelta(days=1))
    chunks = [_chunk("含未统一术语：耐压强度 与 太短", 0)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    dims = res["dimensions"]
    all_issues = [i for d in DIMENSIONS for i in dims[d]["issues"]]
    assert all_issues, "应产生问题项"
    for iss in all_issues:
        assert iss["dimension"] in DIMENSIONS
        assert isinstance(iss["idx"], int)
        assert iss["severity"] in ("high", "medium", "low")
        assert iss["description"]
        assert "deduction" in iss
        assert "location" in iss
        assert "status" not in iss  # 未处置
    # 至少一个问题项可定位到段落或规则名
    assert any(i["paragraph_index"] is not None or i["rule"] for i in all_issues)
    # 过期文档的时效性问题
    tim = dims["timeliness"]["issues"]
    assert any("失效日期" in i["description"] for i in tim)
    # 术语一致性问题定位到具体规则
    cons = dims["consistency"]["issues"]
    assert any(i["rule"] == "term_unify" for i in cons)


def test_issue_idx_matches_list_position():
    """问题项 idx 即列表下标（review_queue 依赖该定位）"""
    item = _item(classification=None)
    chunks = [_chunk("含未统一术语：百分数 应改为百分比。", 0)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    for dim in DIMENSIONS:
        for i, iss in enumerate(res["dimensions"][dim]["issues"]):
            assert iss["idx"] == i


# ==================== pending 与合格率分母 ====================

def test_no_content_returns_pending():
    """无正文（无切片且内容为空）→ pending，总分空，不计问题"""
    res = compute_document_quality(_item(content=""), [], thresholds=DEFAULT_THRESHOLDS)
    assert res["pending"] is True
    assert res["grade"] == "pending"
    assert res["total_score"] is None
    assert res["issue_count"] == 0
    assert res["dimensions"] == {}


def test_blank_chunks_return_pending():
    """切片内容全为空白 → 视为未解析正文 → pending"""
    res = compute_document_quality(
        _item(content=""), [_chunk("   ", 0)], thresholds=DEFAULT_THRESHOLDS
    )
    assert res["pending"] is True
    assert res["total_score"] is None


def test_pass_rate_excludes_pending():
    """合格率分母排除 pending（total_score 为空）"""
    rows = [
        {"total_score": 0.90},   # 合格
        {"total_score": 0.80},   # 合格
        {"total_score": 0.50},   # 不合格
        {"total_score": None},   # pending，不计分母
    ]
    th = dict(DEFAULT_THRESHOLDS, doc_quality_pass_threshold=0.75)
    out = document_quality_pass_rate(rows, th)
    assert out["total"] == 4
    assert out["evaluated"] == 3
    assert out["passed"] == 2
    assert out["pending"] == 1
    assert out["pass_rate"] == pytest.approx(2 / 3, abs=0.001)


def test_pass_rate_none_when_no_evaluated():
    """全部 pending → 合格率为 None（分母为 0）"""
    out = document_quality_pass_rate([{"total_score": None}], DEFAULT_THRESHOLDS)
    assert out["pass_rate"] is None
    assert out["evaluated"] == 0


# ==================== 与 review_queue 读取逻辑兼容 ====================

def test_dimensions_compatible_with_review_queue():
    """生成的 dimensions 能被 review_queue 的问题项解析函数读出并定位"""
    from app.services.review_queue import _unresolved_issues, parse_queue_item_id

    item = _item(classification=None, effective_at=None, expire_at=None)
    chunks = [_chunk("短", 0, embedding_id=None)]
    res = compute_document_quality(item, chunks, thresholds=DEFAULT_THRESHOLDS)
    dims = res["dimensions"]

    unresolved = _unresolved_issues(dims)
    assert res["issue_count"] == len(unresolved)
    assert unresolved
    for iss in unresolved:
        assert iss["_dim"] in dims
        assert iss["idx"] == iss["_idx"]
        assert iss["description"]
        # 复合队列项 ID 可被解析（docissue:{kid}:{dim}:{idx}）
        itype, uid, dim, idx = parse_queue_item_id(
            f"docissue:{item.id}:{iss['_dim']}:{iss['_idx']}"
        )
        assert itype == "docissue"
        assert dim == iss["_dim"]
        assert idx == iss["_idx"]

    # 模拟 review_queue._mark_issue 处置后：已处置项不再出现在未处置列表
    first_dim = DIMENSIONS[0]
    dims[first_dim]["issues"][0]["status"] = "resolved"
    after = _unresolved_issues(dims)
    assert len(after) == len(unresolved) - 1


# ==================== 异步落库（upsert） ====================

async def test_evaluate_async_persists_pending(test_db):
    """无正文文档：异步评估落 DocumentQuality（grade=pending、total_score 为空）"""
    from app.models.governance import DocumentQuality

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, content="")

    res = await evaluate_document_quality_async(item_id, run_id="run-pending", db=test_db)
    assert res["status"] == "success"
    assert res["grade"] == "pending"
    assert res["total_score"] is None

    dq = (await test_db.execute(
        select(DocumentQuality).where(DocumentQuality.knowledge_id == item_id)
    )).scalar_one()
    assert dq.grade == "pending"
    assert dq.total_score is None
    assert dq.run_id == "run-pending"


async def test_evaluate_async_upsert_computes_score(test_db):
    """有正文+切片文档：异步评估落库并 upsert（重复评估不新增行）"""
    from app.models.governance import DocumentQuality
    from app.models.knowledge import DocumentChunk

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, content="")
    from app.models.knowledge import KnowledgeItem
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == item_id)
    )).scalar_one()
    item.classification = "internal"
    item.content_type = "manual"
    item.effective_at = NOW - timedelta(days=1)
    item.expire_at = NOW + timedelta(days=365)
    for i in range(2):
        test_db.add(DocumentChunk(
            knowledge_id=item_id, chunk_index=i,
            content="这是一段足够长的正文内容，用于文档级质量评估的可检索性检查。",
            embedding_id=f"emb-{i}",
        ))
    await test_db.flush()

    res = await evaluate_document_quality_async(item_id, run_id="run-1", db=test_db)
    assert res["status"] == "success"
    assert res["total_score"] is not None
    assert res["grade"] in ("high", "medium")
    # 重复评估 → 仍只有一行（upsert）
    res2 = await evaluate_document_quality_async(item_id, db=test_db)
    assert res2["status"] == "success"
    rows = (await test_db.execute(
        select(DocumentQuality).where(DocumentQuality.knowledge_id == item_id)
    )).scalars().all()
    assert len(rows) == 1
    assert rows[0].total_score is not None
