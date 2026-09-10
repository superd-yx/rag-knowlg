"""M9 智能分级与脱敏披露 单元测试

覆盖：
- classify_suggested：规则命中 confidential/secret、普通文本 internal、置信度边界/低置信度
- 低置信度强制人工确认（POST /items 接口行为：400 提示人工确认密级）
- _build_masked_summary：实体/数字打码、空内容、密级起点参数兼容
- _post_filter_by_permission masked 分支：无权限 secret 脱敏披露保留、
  confidential 低于脱敏起点丢弃、masked 标记与审计计数
- 审计 classification_suggested（detail 含 suggested/confidence/reasons/confirmed）
"""
import contextlib
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.api.v1.knowledge import _audit_classification_suggested
from app.core.config import settings
from app.models.analytics import AuditLog
from app.models.knowledge import KnowledgeGroup, KnowledgeItem
from app.rag.retriever import HybridRetriever
from app.services.classifier import classify_suggested


@pytest.fixture
def retriever():
    return HybridRetriever()


# ==================== classify_suggested 规则引擎 ====================

def test_classify_secret_by_strong_keywords():
    """命中强敏感关键词 → secret，高置信度（>=0.6 > 0.5），非 low_confidence"""
    r = classify_suggested(
        "本文件包含核心配方与客户名单，请按绝密管理", title="绝密文件"
    )
    assert r["classification"] == "secret"
    assert r["confidence"] >= 0.6
    assert r["low_confidence"] is False
    assert any("强敏感" in reason for reason in r["reasons"])


def test_classify_confidential_by_keywords():
    """命中敏感关键词（合同/报价/供应商）→ confidential，置信度 0.65"""
    r = classify_suggested("采购合同报价单与供应商信息")
    assert r["classification"] == "confidential"
    assert r["confidence"] == 0.65
    assert r["low_confidence"] is False
    assert any("敏感关键词" in reason for reason in r["reasons"])


def test_classify_internal_for_plain_text():
    """普通制造业文本（无敏感词）→ internal，置信度低于阈值（low_confidence）"""
    r = classify_suggested("CNC 设备日常维护保养操作手册，包含开机检查与润滑步骤说明。")
    assert r["classification"] == "internal"
    assert r["low_confidence"] is True


def test_classify_empty_is_low_confidence():
    """空内容 → internal + low_confidence（无法自动定级）"""
    r = classify_suggested("", title="")
    assert r["classification"] == "internal"
    assert r["low_confidence"] is True
    assert r["confidence"] == 0.0


def test_classify_title_and_text_combined():
    """title 与 text 合并参与定级（title 命中强敏感词即可升为 secret）"""
    r = classify_suggested("", title="绝密-公司密钥管理制度")
    assert r["classification"] == "secret"
    assert r["low_confidence"] is False


def test_classify_confidence_boundary(monkeypatch):
    """置信度边界：阈值下调后普通文本不再标记 low_confidence"""
    monkeypatch.setattr(settings, "CLASSIFY_MIN_CONFIDENCE", 0.2)
    r = classify_suggested("今天下午茶活动在三楼会议室，欢迎各位同事参加。")
    # 未命中敏感词：基准置信度 0.3 >= 0.2 → 非 low_confidence
    assert r["classification"] == "internal"
    assert r["low_confidence"] is False


# ==================== M9 embedding 增强（classify_with_enhancement，异步） ====================

async def test_classify_with_enhancement_upgrades_high_similarity(
    test_db, fake_session_factory, monkeypatch
):
    """embedding 增强：规则 internal → 与 secret 样本质心相似度 >= 0.85 → 上调 secret

    conftest 已 mock embedding_manager（embed_texts/embed_query 返回 [0.1]*1024，
    样本与查询同向量 → 余弦相似度 1.0 >= 0.85）。
    """
    from app.rag.embedding import embedding_manager
    from app.services.classifier import classify_with_enhancement

    # 已标注密级样本：仅 secret（保证质心分组确定）
    test_db.add(KnowledgeItem(
        kb_id=uuid.uuid4(), title="secret-样本", content="绝密配方与客户名单",
        classification="secret", status="approved",
    ))
    await test_db.flush()
    monkeypatch.setattr(embedding_manager, "_model", MagicMock())

    r = await classify_with_enhancement(
        "下午茶活动通知：今天三点在三楼会议室举办下午茶活动，欢迎大家参加。"
    )
    assert r["classification"] == "secret"
    assert r["low_confidence"] is False
    assert r["confidence"] >= 0.65
    assert any("embedding 样本质心增强" in reason for reason in r["reasons"])


async def test_classify_with_enhancement_fallback_on_failure(
    test_db, fake_session_factory, monkeypatch
):
    """embedding 增强失败（embed_query 异常）→ 静默保持规则结果（不抛异常）"""
    from app.rag.embedding import embedding_manager
    from app.services.classifier import classify_with_enhancement

    test_db.add(KnowledgeItem(
        kb_id=uuid.uuid4(), title="secret-样本", content="绝密配方",
        classification="secret", status="approved",
    ))
    await test_db.flush()
    monkeypatch.setattr(embedding_manager, "_model", MagicMock())

    async def _boom_query(query):
        raise RuntimeError("embedding model down")

    monkeypatch.setattr(embedding_manager, "embed_query", _boom_query)

    r = await classify_with_enhancement(
        "下午茶活动通知：今天三点在三楼会议室举办下午茶活动，欢迎大家参加。"
    )
    assert r["classification"] == "internal"  # 保持规则结果
    assert r["low_confidence"] is True
    assert not any("embedding" in reason for reason in r["reasons"])


async def test_classify_with_enhancement_model_unavailable(
    test_db, fake_session_factory, monkeypatch
):
    """embedding 模型不可用（_model is None）→ 静默保持规则结果"""
    from app.rag.embedding import embedding_manager
    from app.services.classifier import classify_with_enhancement

    monkeypatch.setattr(embedding_manager, "_model", None)
    r = await classify_with_enhancement("采购合同报价单与供应商信息")
    assert r["classification"] == "confidential"  # 规则结果不受影响
    assert r["confidence"] == 0.65


# ==================== _build_masked_summary 纯函数 ====================

def test_build_masked_summary_masks_numbers_and_entities():
    """实体/数字/手机/邮箱/身份证/长串全部打码，保留句子骨架"""
    text = ("客户联系电话 13800138000，身份证 110101199003078888，"
            "邮箱 a@b.com，设备型号 CNC-2000，价格 12345 元，库存 300 件")
    summary = HybridRetriever._build_masked_summary(text, "secret")
    for token in ("13800138000", "110101199003078888", "a@b.com",
                  "CNC-2000", "12345", "300"):
        assert token not in summary
    assert "客户联系电话" in summary
    assert "价格" in summary
    assert "***" in summary


def test_build_masked_summary_empty():
    assert HybridRetriever._build_masked_summary("", "secret") == ""
    assert HybridRetriever._build_masked_summary(None, "secret") == ""


def test_build_masked_summary_level_compatible():
    """level 参数（脱敏密级起点）仅作兼容透传，不改变打码强度"""
    s1 = HybridRetriever._build_masked_summary("电话 13800138000", "secret")
    s2 = HybridRetriever._build_masked_summary("电话 13800138000", "confidential")
    assert s1 == s2 == "电话 ***"


# ==================== _post_filter_by_permission masked 分支 ====================

def test_post_filter_masked_branch_for_secret(retriever):
    """无权限 secret → 脱敏披露保留（masked/need_approval/masked_summary）；
    confidential 低于 MASK_LEVEL(secret) 起点 → 维持丢弃；public/internal 放行"""
    ctx = {
        "role": "user", "tenant_id": "t1",
        "kb_memberships": {"kb1": "member"},
        "kb_policies": {"kb1": {"allow_confidential_preview": True}},  # kb1 无 secret 直访
    }
    results = [
        {"chunk_id": "a", "classification": "secret", "knowledge_base_id": "kb1",
         "content": "绝密配方 12345678 元"},  # kb1 无 secret 直访 → masked
        {"chunk_id": "b", "classification": "secret", "knowledge_base_id": "kb2",
         "content": "客户名单 13800138000"},  # 非成员 → masked
        {"chunk_id": "c", "classification": "confidential", "knowledge_base_id": "kb3",
         "content": "合同信息"},  # 非成员 + 低于 secret 起点 → 丢弃
        {"chunk_id": "d", "classification": "internal", "content": "普通内容"},  # 放行
    ]
    out = retriever._post_filter_by_permission(results, ctx)
    ids = [r["chunk_id"] for r in out]
    assert "d" in ids
    assert "c" not in ids

    masked = [r for r in out if r.get("masked")]
    assert len(masked) == 2
    for m in masked:
        assert m["need_approval"] is True
        assert m["classification"] == "secret"  # 原密级保留（M5 输出侧防护不缩小）
        assert m["masked_summary"]
        assert "12345678" not in (m.get("content") or "")
        assert "13800138000" not in (m.get("content") or "")
        # content 已替换为脱敏摘要，杜绝原文泄漏
        assert m["content"] == m["masked_summary"]

    assert retriever.masked_count == 2
    assert retriever.permission_filtered_count == 1  # c（低于脱敏起点）被丢弃


def test_post_filter_masked_admin_unaffected(retriever):
    """admin 全可见：不触发 masked 分支"""
    ctx = {"role": "admin", "tenant_id": "t1"}
    results = [{"chunk_id": "a", "classification": "secret",
                "knowledge_base_id": "other-kb", "content": "x"}]
    out = retriever._post_filter_by_permission(results, ctx)
    assert len(out) == 1
    assert out[0].get("masked") is not True
    assert retriever.masked_count == 0


def test_mask_unpermitted_below_mask_level_returns_none(retriever, monkeypatch):
    """低于脱敏起点（confidential < secret）：返回 None（维持丢弃）"""
    monkeypatch.setattr(settings, "MASK_LEVEL", "secret")
    assert retriever._mask_unpermitted_result(
        {"content": "合同 100 万"}, "confidential"
    ) is None


# ==================== 脱敏披露审计（检索时 masked 动作） ====================

async def test_audit_masked_records_masked_count(retriever, monkeypatch):
    """检索脱敏披露审计：action=retrieve，detail 含 masked_count"""
    captured = {}

    async def _fake_audit(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr(
        "app.services.audit_classification.audit_classification_event", _fake_audit
    )
    retriever.masked_count = 3
    retriever.permission_filtered_count = 1
    await retriever._audit_masked({"user_id": "u1", "tenant_id": "t1"})
    assert captured["action"] == "retrieve"
    assert captured["detail"]["masked_count"] == 3
    assert captured["detail"]["permission_filtered_count"] == 1
    assert captured["detail"]["mask_level"] == settings.MASK_LEVEL


async def test_audit_masked_failure_silent(retriever, monkeypatch):
    """审计写入失败静默（不抛异常，不阻断检索）"""

    async def _boom(**kwargs):
        raise RuntimeError("db down")

    monkeypatch.setattr(
        "app.services.audit_classification.audit_classification_event", _boom
    )
    retriever.masked_count = 1
    await retriever._audit_masked({"user_id": "u1", "tenant_id": "t1"})  # 不抛异常即通过


# ==================== 审计 classification_suggested ====================

@pytest.fixture
def fake_session_factory(test_db, monkeypatch):
    """monkeypatch async_session_factory 指向测试会话（SQLite 内存库跨连接不可见）"""

    @contextlib.asynccontextmanager
    async def _fake_factory():
        yield test_db

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_factory)
    return test_db


async def test_audit_classification_suggested_persists(fake_session_factory, test_db):
    """classification_suggested 落审计：detail 含 suggested/confidence/reasons/confirmed"""
    await _audit_classification_suggested(
        current_user={"user_id": "00000000-0000-0000-0000-000000000501"},
        tenant_id="00000000-0000-0000-0000-000000000500",
        resource_id=uuid.uuid4(),
        suggestion={
            "classification": "secret",
            "confidence": 0.8,
            "reasons": ["命中强敏感关键词:绝密"],
        },
    )
    rows = (await test_db.execute(select(AuditLog))).scalars().all()
    assert len(rows) == 1
    log = rows[0]
    assert log.action == "classification_suggested"
    assert log.resource_type == "knowledge_item"
    assert log.detail["suggested"] == "secret"
    assert log.detail["confidence"] == 0.8
    assert log.detail["reasons"] == ["命中强敏感关键词:绝密"]
    assert log.detail["confirmed"] is True


# ==================== 接口行为：低置信度强制人工确认 ====================

async def _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="internal") -> str:
    """经 API 创建知识库，返回 kb_id"""
    from app.core.security import get_current_user
    from app.main import app
    app.dependency_overrides[get_current_user] = lambda: auth_token_tenant_user
    resp = await client.post("/api/v1/knowledge/bases", json={
        "name": f"kb-{uuid.uuid4().hex[:8]}",
        "default_classification": default_cls,
        "max_classification": max_cls,
    })
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]["id"]


async def _create_owner_group(test_db) -> str:
    g = KnowledgeGroup(name=f"测试责任岗-{uuid.uuid4().hex[:8]}")
    test_db.add(g)
    await test_db.flush()
    return str(g.id)


async def test_post_item_low_confidence_requires_manual_confirm(
    client, auth_token_tenant_user, monkeypatch
):
    """POST /items：AUTO_CLASSIFY_ENABLED + 未显式密级 + 低置信度 → 400 强制人工确认"""
    monkeypatch.setattr(settings, "AUTO_CLASSIFY_ENABLED", True)
    kb_id = await _create_kb(client, auth_token_tenant_user)
    resp = await client.post("/api/v1/knowledge/items", json={
        "kb_id": kb_id,
        "title": "下午茶活动通知",
        "content": "今天下午三点在会议室举办下午茶活动，欢迎大家参加。",
    })
    assert resp.status_code == 400
    assert "人工确认密级" in resp.json()["detail"]


async def test_post_item_auto_classify_secret_high_confidence(
    client, auth_token_tenant_user, monkeypatch, test_db, fake_session_factory
):
    """POST /items：高置信度建议（secret）自动采用 + 响应透出 suggestion + 审计落库"""
    monkeypatch.setattr(settings, "AUTO_CLASSIFY_ENABLED", True)
    kb_id = await _create_kb(client, auth_token_tenant_user, default_cls="internal", max_cls="secret")
    group_id = await _create_owner_group(test_db)
    resp = await client.post("/api/v1/knowledge/items", json={
        "kb_id": kb_id,
        "title": "绝密密钥管理制度",
        "content": "",
        "owner_group_id": group_id,
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    suggestion = data.get("classification_suggestion")
    assert suggestion is not None
    assert suggestion["classification"] == "secret"
    assert suggestion["low_confidence"] is False
    assert suggestion["confidence"] >= 0.5
    item = await test_db.get(KnowledgeItem, uuid.UUID(data["id"]))
    assert item.classification == "secret"

    # classification_suggested 审计已落库
    logs = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "classification_suggested")
    )).scalars().all()
    assert len(logs) == 1
    assert logs[0].detail["suggested"] == "secret"
    assert logs[0].detail["confirmed"] is True
