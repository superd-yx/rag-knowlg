"""P1-13 数据治理中台：publish 联动（版本/效期/密级/向量/图谱/审批）+ 血缘 + 质量看板 测试"""
import uuid
from unittest.mock import MagicMock

import pytest
from sqlalchemy import select

from app.models.analytics import AuditLog
from app.models.approval import ApprovalRequest, ApprovalWorkflow
from app.models.governance import LineageRecord
from app.models.knowledge import DocumentChunk, KnowledgeItem, KnowledgeVersion

from tests.unit.test_governance_helpers import (
    FakeSession,
    fake_session,
    gov_admin_client,
    seed_knowledge_item,
    seed_tenant_kb,
)


def _make_item(status="pending", version=1, classification="internal", content="测试内容段落。",
               kb_id=None, file_path=None):
    return KnowledgeItem(
        id=uuid.uuid4(),
        kb_id=kb_id or uuid.uuid4(),
        title="治理发布测试",
        content=content,
        file_path=file_path,
        file_type="txt" if file_path else None,
        classification=classification,
        status=status,
        version=version,
        tags=["设备"],
        content_hash=None,
        vector_hash=None,
    )


# ==================== publish（4.13.6） ====================

def test_publish_records_lineage_version_and_content(fake_session):
    """publish：版本 +1、内容落库（content_hash）、状态 parsed、血缘 + 审计"""
    from app.services.governance import publish

    item = _make_item()
    fake_session.add(item)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"

    result = publish(str(item.id), run_id=run_id, quality=0.85, dispatch=False)

    assert result["status"] == "success"
    assert result["version"] == 2  # 首次发布版本 +1
    # 状态推进 pending → parsed
    assert item.status == "parsed"
    # content_hash 已写
    assert item.content_hash and len(item.content_hash) == 64
    # 快照已建
    assert any(isinstance(o, KnowledgeVersion) for o in fake_session.objects)
    # 血缘记录
    lineage = [o for o in fake_session.objects if isinstance(o, LineageRecord)]
    assert len(lineage) == 1
    assert lineage[0].run_id == run_id
    assert lineage[0].asset_id == item.id
    assert lineage[0].version == 2
    assert lineage[0].quality_score == 0.85
    assert lineage[0].paragraph_hash == item.content_hash
    # 审计
    assert any(isinstance(o, AuditLog) and o.action == "governance.publish" for o in fake_session.objects)


def test_publish_skips_double_version_when_snapshotted(fake_session):
    """上传覆盖流程已建版本快照时，publish 不重复 +1（避免双版本）"""
    from app.services.governance import publish

    item = _make_item(version=3)
    fake_session.add(item)
    # 上传覆盖时已写入 v2 快照（item.version=3）
    fake_session.add(KnowledgeVersion(
        item_id=item.id, version=2, title="旧标题", content="旧内容",
    ))

    result = publish(str(item.id), dispatch=False)
    assert result["version"] == 3  # 未再 +1
    # 仅保留原有 1 条快照
    versions = [o for o in fake_session.objects if isinstance(o, KnowledgeVersion)]
    assert len(versions) == 1


def test_publish_high_classification_triggers_approval(fake_session):
    """高密级（secret）→ publish 自动提交审批（requires_security_review）"""
    from app.services.governance import publish

    item = _make_item(classification="secret")
    fake_session.add(item)
    req = ApprovalRequest(
        id=uuid.uuid4(),
        knowledge_id=item.id,
        submitter_id=uuid.uuid4(),
        status="pending",
        current_step=1,
        request_type="knowledge_item",
        auto_check_result={"passed": True, "issues": []},
    )
    fake_session.add(req)

    result = publish(str(item.id), classification="secret", quality=0.9,
                     actor_id=str(uuid.uuid4()), dispatch=False)

    assert result["steps"]["approval"]["submitted"] is True
    assert result["steps"]["approval"]["high_classification"] is True
    assert req.auto_check_result.get("requires_security_review") is True


def test_publish_low_quality_triggers_approval(fake_session):
    """低质量（<0.6）→ publish 自动提交审批（requires_quality_review）"""
    from app.services.governance import publish

    item = _make_item(classification="internal")
    fake_session.add(item)
    req = ApprovalRequest(
        id=uuid.uuid4(),
        knowledge_id=item.id,
        submitter_id=uuid.uuid4(),
        status="pending",
        current_step=1,
        request_type="knowledge_item",
        auto_check_result={"passed": True, "issues": []},
    )
    fake_session.add(req)

    result = publish(str(item.id), quality=0.3, actor_id=str(uuid.uuid4()), dispatch=False)
    assert result["steps"]["approval"]["submitted"] is True
    assert result["steps"]["approval"]["low_quality"] is True
    assert req.auto_check_result.get("requires_quality_review") is True


def test_publish_normal_skips_approval(fake_session):
    """普通密级 + 高质量 → 无需审批"""
    from app.services.governance import publish
    item = _make_item(classification="internal")
    fake_session.add(item)
    result = publish(str(item.id), quality=0.9, dispatch=False)
    assert result["steps"]["approval"]["submitted"] is False


def test_publish_dispatches_embed_and_graph(fake_session, monkeypatch):
    """dispatch=True：触发 embed_chunks_task + graph 写入（不阻塞发布）"""
    from app.services.governance import publish

    item = _make_item()
    fake_session.add(item)
    embed_calls: list = []
    graph_calls: list = []

    class _FakeEmbedTask:
        def delay(self, kid):
            embed_calls.append(kid)

    monkeypatch.setattr("app.workers.embedding_task.embed_chunks_task", _FakeEmbedTask())
    monkeypatch.setattr("app.workers.graph_builder.trigger_graph_build", lambda kid, title, tags: graph_calls.append((kid, title, tags)))

    result = publish(str(item.id), quality=0.9, dispatch=True)
    assert result["steps"]["embed"]["dispatched"] is True
    assert result["steps"]["graph"]["dispatched"] is True
    assert embed_calls == [str(item.id)]
    assert graph_calls[0][0] == str(item.id)


def test_publish_effectivity_and_classification_written(fake_session):
    """效期/密级写入（updateItem 语义）"""
    from app.services.governance import publish
    from datetime import datetime, timedelta

    item = _make_item(classification="internal")
    fake_session.add(item)
    eff = datetime.utcnow() - timedelta(days=1)
    exp = datetime.utcnow() + timedelta(days=30)

    publish(str(item.id), classification="confidential",
            effective_at=eff.isoformat(), expire_at=exp.isoformat(), dispatch=False)
    assert item.classification == "confidential"
    assert item.effective_at == eff
    assert item.expire_at == exp


# ==================== 血缘 / 质量看板 API ====================

async def test_lineage_api(gov_admin_client, test_db):
    """GET /governance/lineage?asset_id= 按 run 返回血缘链"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    test_db.add(LineageRecord(
        run_id=run_id, source_id=item_id, source_type="document",
        asset_id=item_id, version=2, paragraph_hash="abc123", quality_score=0.88,
    ))
    await test_db.flush()

    resp = await gov_admin_client.get(f"/api/v1/governance/lineage?asset_id={item_id}")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["asset_id"] == str(item_id)
    assert data["title"] == "治理测试条目"
    chain = data["chain"]
    assert len(chain) == 1
    assert chain[0]["run_id"] == run_id
    assert chain[0]["source_type"] == "document"
    assert chain[0]["version"] == 2
    assert chain[0]["paragraph_hash"] == "abc123"
    assert chain[0]["quality_score"] == 0.88


async def test_quality_dashboard_api(gov_admin_client, test_db):
    """GET /governance/quality 质量分看板聚合"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    for score in (0.95, 0.75, 0.4, None):
        test_db.add(LineageRecord(
            run_id=f"pl-{uuid.uuid4().hex[:16]}", source_id=item_id, source_type="document",
            asset_id=item_id, version=1, quality_score=score,
        ))
    await test_db.flush()

    resp = await gov_admin_client.get("/api/v1/governance/quality")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total_runs"] == 4
    assert data["buckets"]["high_ge_0_9"] == 1
    assert data["buckets"]["medium_0_6_0_9"] == 1
    assert data["buckets"]["low_lt_0_6"] == 1
    assert data["buckets"]["none"] == 1
    assert data["avg_quality_score"] is not None


def test_publish_evaluates_quality_after_chunk_write(fake_session):
    """publish 切片落库后立即评估质量：快照不含「无切片/切片数过低」陈旧误报"""
    from app.models.governance import DocumentQuality
    from app.services.governance import publish

    item = _make_item(content="测试内容段落。" * 40)
    fake_session.add(item)

    publish(str(item.id), dispatch=False)

    dq = next(o for o in fake_session.objects if isinstance(o, DocumentQuality))
    rules = {
        i.get("rule")
        for dim in (dq.dimensions or {}).values()
        if isinstance(dim, dict)
        for i in dim.get("issues") or []
    }
    assert "chunk_count" not in rules
    assert "min_chunk_count" not in rules
    assert dq.evaluated_at is not None
