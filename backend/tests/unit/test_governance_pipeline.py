"""P1-13 数据治理中台：管线任务 / 低置信确认 / 上传切换 单元+集成测试"""
import uuid

import pytest
from sqlalchemy import select

from app.api.v1 import governance as gov_api
from app.models.governance import LineageRecord
from app.models.knowledge import KnowledgeItem, QAPair
from app.models.pipeline import PipelineRun

from tests.unit.test_governance_helpers import gov_admin_client, seed_knowledge_item, seed_tenant_kb


async def test_pipelines_unauthorized(client):
    """无 token 访问治理管线 → 401"""
    resp = await client.get("/api/v1/governance/pipelines/pl-abc")
    assert resp.status_code == 401


async def test_create_and_get_pipeline(gov_admin_client, test_db, monkeypatch):
    """POST /pipelines 创建任务并返回 run_id；GET /pipelines/{run_id} 可查状态"""
    dispatched: list = []
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline", lambda sid, st, cfg, rid: dispatched.append(rid))

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, status="approved")

    resp = await gov_admin_client.post("/api/v1/governance/pipelines", json={
        "source_id": str(item_id),
        "source_type": "document",
        "config": {"rules_source": "db"},
    })
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["data"]["run_id"]
    assert run_id.startswith("pl-")
    assert dispatched == [run_id]

    # DB 中 PipelineRun 已落库（链路模板回填）
    run = (await test_db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one()
    assert run.source_id == item_id
    assert run.status == "pending"
    assert run.pipeline_template == "document"
    assert run.total_steps == 5  # document 模板节点数（含 publish 派生节点）

    # GET 查询（响应含 pipeline_template）
    resp = await gov_admin_client.get(f"/api/v1/governance/pipelines/{run_id}")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["run_id"] == run_id
    assert data["status"] == "pending"
    assert data["source_id"] == str(item_id)
    assert data["pipeline_template"] == "document"


async def test_create_pipeline_qa_import_backfills_template(gov_admin_client, test_db, monkeypatch):
    """qa_import 来源创建 → pipeline_template=qa_import + total_steps=4"""
    dispatched: list = []
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline", lambda sid, st, cfg, rid: dispatched.append(rid))

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, status="approved")

    resp = await gov_admin_client.post("/api/v1/governance/pipelines", json={
        "source_id": str(item_id),
        "source_type": "qa_import",
        "config": {"qa_pairs": [{"question": "Q", "answer": "A"}]},
    })
    assert resp.status_code == 200, resp.text
    run_id = resp.json()["data"]["run_id"]
    run = (await test_db.execute(
        select(PipelineRun).where(PipelineRun.run_id == run_id)
    )).scalar_one()
    assert run.pipeline_template == "qa_import"
    assert run.total_steps == 4


# ==================== 链路模板 / QA 统计 / 血缘扩展（信息架构重构阶段 A） ====================

async def test_pipeline_templates_endpoint(gov_admin_client):
    """GET /pipeline-templates 返回 3 种模板定义（key/label/steps[key,label,group]）"""
    resp = await gov_admin_client.get("/api/v1/governance/pipeline-templates")
    assert resp.status_code == 200, resp.text
    templates = resp.json()["data"]["templates"]
    assert {t["key"] for t in templates} == {"document", "qa_generate", "qa_import"}
    by_key = {t["key"]: t for t in templates}
    # document: 解析→清洗→切片→向量化→发布
    assert [s["key"] for s in by_key["document"]["steps"]] == ["parse", "clean", "chunk", "embed", "publish"]
    assert [s["key"] for s in by_key["qa_generate"]["steps"]] == [
        "parse", "clean", "extract", "generate_qa", "validate", "embed", "publish",
    ]
    assert [s["key"] for s in by_key["qa_import"]["steps"]] == ["import", "validate", "embed", "publish"]
    for t in templates:
        assert t["label"]
        for s in t["steps"]:
            assert s["key"] and s["label"] and s["group"] in ("加工", "质检", "发布")


async def test_qa_stats_endpoint(gov_admin_client, test_db):
    """GET /qa/stats：总数/待确认/低置信/已通过/来源分布"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    test_db.add_all([
        QAPair(knowledge_id=item_id, question="智能问题A", answer="答案A",
               qa_type="factual", quality_score=0.8, status="pending_review"),
        QAPair(knowledge_id=item_id, question="智能问题B", answer="答案B",
               qa_type="reasoning", quality_score=0.4, status="pending_review"),
        QAPair(knowledge_id=item_id, question="手动问题", answer="手动答案",
               qa_type="manual", quality_score=0.5, status="pending_review"),
        QAPair(knowledge_id=item_id, question="图谱确认", answer="待确认实体",
               qa_type="graph_confirm", quality_score=0.3, status="pending_review"),
        QAPair(knowledge_id=item_id, question="已通过问题", answer="已通过答案",
               qa_type="factual", quality_score=0.9, status="approved"),
    ])
    await test_db.flush()

    resp = await gov_admin_client.get("/api/v1/governance/qa/stats")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 5
    assert data["pending_review"] == 4
    assert data["approved"] == 1
    # 低置信：pending_review 且 quality_score < 默认 0.70（或无分数）→ 0.4/0.5/0.3 三条
    assert data["low_confidence"] == 3
    assert data["low_confidence_threshold"] == 0.7
    assert data["by_source"] == {"auto": 2, "manual": 1, "graph": 1}


async def test_lineage_extended_query_keys(gov_admin_client, test_db):
    """GET /lineage 扩展：run_id 反查 / title 候选列表 / 查询键互斥"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, title="液压系统操作规程")
    test_db.add(LineageRecord(
        run_id="pl-ln-0001", source_id=item_id, source_type="document",
        asset_id=item_id, version=2, paragraph_hash="h1", quality_score=0.85,
    ))
    await test_db.flush()

    # 原行为：按 asset_id
    resp = await gov_admin_client.get(f"/api/v1/governance/lineage?asset_id={item_id}")
    assert resp.status_code == 200
    assert len(resp.json()["data"]["chain"]) == 1

    # run_id 反查：返回该批次产出的资产血缘链 + matched_run_id
    resp = await gov_admin_client.get("/api/v1/governance/lineage?run_id=pl-ln-0001")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["matched_run_id"] == "pl-ln-0001"
    assert data["asset_id"] == str(item_id)
    assert len(data["chain"]) == 1
    assert data["chain"][0]["run_id"] == "pl-ln-0001"

    # title 唯一命中 → 直接返回血缘链
    resp = await gov_admin_client.get("/api/v1/governance/lineage?title=液压系统操作规程")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["asset_id"] == str(item_id)
    assert len(data["chain"]) == 1

    # title 未命中 → 候选列表为空
    resp = await gov_admin_client.get("/api/v1/governance/lineage?title=不存在的标题")
    assert resp.status_code == 200
    assert resp.json()["data"]["candidates"] == []

    # run_id 无血缘记录 → 404
    resp = await gov_admin_client.get("/api/v1/governance/lineage?run_id=pl-ln-missing")
    assert resp.status_code == 404

    # 查询键互斥 → 400
    resp = await gov_admin_client.get(f"/api/v1/governance/lineage?asset_id={item_id}&run_id=pl-ln-0001")
    assert resp.status_code == 400

    # 未提供查询键 → 400
    resp = await gov_admin_client.get("/api/v1/governance/lineage")
    assert resp.status_code == 400


async def test_get_pipeline_not_found(gov_admin_client):
    resp = await gov_admin_client.get("/api/v1/governance/pipelines/pl-not-exist")
    assert resp.status_code == 404


async def test_low_confidence_and_confirm(gov_admin_client, test_db, monkeypatch):
    """GET /jobs/{run_id}/low-confidence 返回 pending_review；POST confirm 置 approved + 触发向量化"""
    enqueued: list = []
    monkeypatch.setattr(gov_api, "_enqueue_qa_embed", lambda kid, qids: enqueued.append((str(kid), qids)))

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    test_db.add(PipelineRun(run_id=run_id, source_id=item_id, source_type="document", status="success"))
    test_db.add(QAPair(
        knowledge_id=item_id, question="图谱确认：实体『泵』（类型 设备）是否入库？",
        answer="待确认实体：泵（类型：设备）。", qa_type="graph_confirm", quality_score=0.5,
        status="pending_review",
    ))
    test_db.add(QAPair(
        knowledge_id=item_id, question="设备维护周期是多少？",
        answer="每季度一次。", qa_type="factual", quality_score=0.7,
        status="pending_review",
    ))
    await test_db.flush()
    qa_ids = list((await test_db.execute(select(QAPair.id))).scalars().all())

    resp = await gov_admin_client.get(f"/api/v1/governance/jobs/{run_id}/low-confidence?include_all=true")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 2
    types = {it["qa_type"] for it in data["items"]}
    assert types == {"graph_confirm", "factual"}
    assert all(it["qa_type"] in ("graph_confirm", "factual") for it in data["items"])

    # 确认通过（graph_confirm 写图谱 mock 掉异步写，仅验证状态流转 + 向量化触发）
    async def _fake_write_graph(db, pair, kid):
        return False

    monkeypatch.setattr(gov_api, "_write_graph_confirm", _fake_write_graph)
    resp = await gov_admin_client.post(f"/api/v1/governance/jobs/{run_id}/confirm", json={
        "qa_ids": [str(qa_ids[0]), str(qa_ids[1])],
        "action": "approve",
        "write_graph": True,
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["processed"] == 2
    assert len(resp.json()["data"]["qa_ids"]) == 2

    pairs = (await test_db.execute(select(QAPair))).scalars().all()
    assert all(p.status == "approved" for p in pairs)
    assert len(enqueued) == 1  # 触发一次 QA 向量化

    # 驳回路径
    test_db.add(QAPair(
        knowledge_id=item_id, question="待驳回问题？",
        answer="待驳回答案。", qa_type="factual", quality_score=0.4,
        status="pending_review",
    ))
    await test_db.flush()
    reject_id = list((await test_db.execute(
        select(QAPair).where(QAPair.question == "待驳回问题？")
    )).scalars().all())[0].id
    resp = await gov_admin_client.post(f"/api/v1/governance/jobs/{run_id}/confirm", json={
        "qa_ids": [str(reject_id)],
        "action": "reject",
    })
    assert resp.status_code == 200
    qa = (await test_db.execute(select(QAPair).where(QAPair.id == reject_id))).scalar_one()
    assert qa.status == "rejected"


# ==================== 上传/建库入口切换（Step3：run_pipeline → publish 全链路 mock） ====================

async def test_upload_governance_mode(gov_admin_client, test_db, monkeypatch):
    """GOVERNANCE_ENABLE=true：上传走治理链路，返回 run_id + mode=governance"""
    from app.core.config import settings
    import app.api.v1.knowledge as knowledge_api

    monkeypatch.setattr(settings, "GOVERNANCE_ENABLE", True)
    dispatched: list = []
    from app.services.governance import dispatch_pipeline_publish

    async def _fake_dispatch(db, source_id, source_type="document", config=None,
                             classification=None, effective_at=None, expire_at=None, actor_id=None):
        # 与真实 dispatch_pipeline_publish 行为一致：预建 PipelineRun
        run_id = f"pl-{uuid.uuid4().hex[:16]}"
        dispatched.append((str(source_id), run_id))
        from app.models.pipeline import PipelineRun
        db.add(PipelineRun(
            run_id=run_id, source_id=uuid.UUID(str(source_id)),
            source_type=source_type, status="pending", total_steps=7,
        ))
        await db.flush()
        return run_id

    monkeypatch.setattr("app.services.governance.dispatch_pipeline_publish", _fake_dispatch)
    # upload 端点的上传大小限制读取走真实 asyncpg 引擎（system_config_service），测试中 mock 掉
    async def _fake_upload_limit(tenant_id=None):
        return 50 * 1024 * 1024

    monkeypatch.setattr("app.services.system_config_service.get_upload_limit_bytes", _fake_upload_limit)

    kb_id = await seed_tenant_kb(test_db)
    upload_content = "第 1 页 共 10 页\n设备操作规程\n维护周期为每季度一次。".encode("utf-8")
    resp = await gov_admin_client.post(
        f"/api/v1/knowledge/bases/{kb_id}/upload",
        files={"file": ("测试文档.txt", upload_content, "text/plain")},
        data={"classification": "internal"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["mode"] == "governance"
    assert data["run_id"].startswith("pl-")
    assert data["task_id"] == data["run_id"]
    assert len(dispatched) == 1

    # DB：条目 + PipelineRun 落库
    item = (await test_db.execute(select(KnowledgeItem).order_by(KnowledgeItem.created_at.desc()))).scalars().first()
    assert item is not None
    run = (await test_db.execute(select(PipelineRun).where(PipelineRun.run_id == data["run_id"]))).scalar_one()
    assert run.source_id == item.id


async def test_upload_legacy_mode(gov_admin_client, test_db, monkeypatch):
    """GOVERNANCE_ENABLE=false：回退旧路径 parse_document_task，返回 mode=legacy"""
    from app.core.config import settings
    monkeypatch.setattr(settings, "GOVERNANCE_ENABLE", False)

    class _FakeTask:
        id = "task-legacy-1"

        def delay(self, *args, **kwargs):
            calls.append(args)
            return self

    calls: list = []
    import app.workers.document_parser as dp
    monkeypatch.setattr(dp, "parse_document_task", _FakeTask())

    async def _fake_upload_limit(tenant_id=None):
        return 50 * 1024 * 1024

    monkeypatch.setattr("app.services.system_config_service.get_upload_limit_bytes", _fake_upload_limit)

    kb_id = await seed_tenant_kb(test_db)
    upload_content = "旧路径内容测试。".encode("utf-8")
    resp = await gov_admin_client.post(
        f"/api/v1/knowledge/bases/{kb_id}/upload",
        files={"file": ("旧路径文档.txt", upload_content, "text/plain")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["mode"] == "legacy"
    assert data["task_id"] == "task-legacy-1"
    assert len(calls) == 1


async def test_create_knowledge_item_dispatches_governance(gov_admin_client, test_db, monkeypatch):
    """建库入口（POST /knowledge/items 带内容）在治理模式下异步派发 pipeline.publish"""
    from app.core.config import settings
    monkeypatch.setattr(settings, "GOVERNANCE_ENABLE", True)
    dispatched: list = []
    from app.services.governance import dispatch_pipeline_publish

    async def _fake_dispatch(db, source_id, **kwargs):
        run_id = f"pl-{uuid.uuid4().hex[:16]}"
        dispatched.append(str(source_id))
        return run_id

    monkeypatch.setattr("app.services.governance.dispatch_pipeline_publish", _fake_dispatch)

    kb_id = await seed_tenant_kb(test_db)
    resp = await gov_admin_client.post("/api/v1/knowledge/items", json={
        "kb_id": str(kb_id),
        "title": "手工条目",
        "content": "手工录入的治理加工内容。",
        "content_type": "manual",
    })
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["run_id"].startswith("pl-")
    assert len(dispatched) == 1
