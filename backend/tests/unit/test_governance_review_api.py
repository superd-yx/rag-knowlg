"""治理工作台接线验收测试（Task 1.1-1.7）

覆盖：
- 统一确认队列：聚合/筛选 / 批量动作逐条成败 / 权限拒绝
- 处置留痕读取
- 流水线续跑端点（成功/404/无需续跑）
- 文档质量与生命周期：列表 / 详情 / 统计 / 批量处置
- 治理成效度量：指标计算与空数据
- 图谱探查：explore depth / entity 降级 / health / 关系转确认队列
- 审批兜底接线：常规项不建审批、高风险项建审批
"""
import json
import uuid
from contextlib import contextmanager
from datetime import datetime

from sqlalchemy import select

from app.api.v1 import governance as gov_api
from app.core.security import get_current_user
from app.main import app
from app.models.approval import ApprovalRequest
from app.models.governance import (
    DocumentQuality,
    ReviewActionRecord,
)
from app.models.knowledge import KnowledgeItem, QAPair
from app.models.pipeline import PipelineRun
from app.services.thresholds import DEFAULT_THRESHOLDS

from tests.unit.test_governance_helpers import (
    TENANT_ID,
    TENANT_USER,
    FakeSession,
    gov_admin_client,
    seed_knowledge_item,
    seed_tenant_kb,
)


# ==================== 统一加工确认队列（Task 1.1） ====================

async def _seed_queue(test_db):
    """种子：1 QA、1 图谱确认、1 文档问题项"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    test_db.add(QAPair(
        knowledge_id=item_id, question="设备维护周期是多少？", answer="每季度一次。",
        qa_type="factual", quality_score=0.72, status="pending_review",
    ))
    test_db.add(QAPair(
        knowledge_id=item_id, question="图谱确认：实体『泵』（类型 设备）是否入库？",
        answer="待确认实体：泵（类型：设备）。", qa_type="graph_confirm",
        quality_score=0.5, status="pending_review",
    ))
    test_db.add(DocumentQuality(
        knowledge_id=item_id, total_score=0.6, grade="low", issue_count=1,
        dimensions={"completeness": {
            "score": 0.6, "weight": 0.25, "label": "完整性",
            "issues": [{
                "dimension": "completeness", "severity": "medium",
                "description": "正文字数过低", "location": "整篇",
            }],
        }},
    ))
    await test_db.flush()
    return kb_id, item_id


async def test_review_queue_aggregate_and_filter(gov_admin_client, test_db):
    kb_id, item_id = await _seed_queue(test_db)

    resp = await gov_admin_client.get("/api/v1/governance/review-queue")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 3
    assert data["counts"] == {"qa": 1, "graph": 1, "docissue": 1}
    assert data["low_confidence_threshold"] == DEFAULT_THRESHOLDS["low_confidence_threshold"]

    # 来源过滤：qa
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?source_type=qa")
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["item_type"] == "qa"

    # document 等价 docissue
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?source_type=document")
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["item_type"] == "docissue"
    assert data["items"][0]["id"].startswith("docissue:")

    # 置信区间过滤：conf_max=0.5 → 只剩图谱确认（0.5）
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?conf_max=0.5")
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["item_type"] == "graph"

    # 分页
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?page=2&page_size=1")
    data = resp.json()["data"]
    assert data["page"] == 2 and len(data["items"]) == 1


async def test_review_queue_to_approval_filter(gov_admin_client, test_db):
    """to_approval 服务端过滤：缺省不过滤，true/false 同步收敛 total 与 counts（覆盖两类来源）"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    approved_id = uuid.uuid4()
    # 2 条 QA：1 条已转审批、1 条未转审批
    test_db.add(QAPair(
        knowledge_id=item_id, question="已转审批 QA", answer="a",
        qa_type="factual", quality_score=0.7, status="pending_review",
        approval_request_id=approved_id, created_at=datetime(2026, 1, 2),
    ))
    test_db.add(QAPair(
        knowledge_id=item_id, question="未转审批 QA", answer="a",
        qa_type="factual", quality_score=0.7, status="pending_review",
        created_at=datetime(2026, 1, 1),
    ))
    # 文档问题项永不转审批
    test_db.add(DocumentQuality(
        knowledge_id=item_id, total_score=0.6, grade="low", issue_count=1,
        dimensions={"completeness": {"issues": [{"description": "正文字数过低"}]}},
    ))
    await test_db.flush()

    # 缺省：不过滤，两类来源全量
    resp = await gov_admin_client.get("/api/v1/governance/review-queue")
    data = resp.json()["data"]
    assert data["total"] == 3
    assert data["counts"] == {"qa": 2, "graph": 0, "docissue": 1}

    # to_approval=true：仅已转审批的 QA
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?to_approval=true")
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["counts"] == {"qa": 1, "graph": 0, "docissue": 0}
    assert data["items"][0]["question"] == "已转审批 QA"
    assert data["items"][0]["to_approval"] is True
    assert data["items"][0]["approval_request_id"] == str(approved_id)

    # to_approval=false：未转审批的 QA + 文档问题项
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?to_approval=false")
    data = resp.json()["data"]
    assert data["total"] == 2
    assert data["counts"] == {"qa": 1, "graph": 0, "docissue": 1}
    assert all(it["to_approval"] is False for it in data["items"])


async def test_review_queue_to_approval_server_side_pagination(gov_admin_client, test_db):
    """已转审批项分散在第 2 页：to_approval=true 先筛后分页，total 与分页口径正确"""
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    # 3 条未转审批（入队更晚）+ 2 条已转审批（入队更早）
    for i in range(3):
        test_db.add(QAPair(
            knowledge_id=item_id, question=f"未转审批-{i}", answer="a",
            qa_type="factual", quality_score=0.7, status="pending_review",
            created_at=datetime(2026, 1, 10 + i),
        ))
    for i in range(2):
        test_db.add(QAPair(
            knowledge_id=item_id, question=f"已转审批-{i}", answer="a",
            qa_type="factual", quality_score=0.7, status="pending_review",
            approval_request_id=uuid.uuid4(), created_at=datetime(2026, 1, 1 + i),
        ))
    await test_db.flush()

    # 未过滤：按入队时间倒序，page_size=3 时已转审批项落在第 2 页
    resp = await gov_admin_client.get("/api/v1/governance/review-queue?page=1&page_size=3")
    page1 = resp.json()["data"]
    assert page1["total"] == 5
    assert all(it["to_approval"] is False for it in page1["items"])

    resp = await gov_admin_client.get("/api/v1/governance/review-queue?page=2&page_size=3")
    page2 = resp.json()["data"]
    assert page2["total"] == 5
    assert all(it["to_approval"] is True for it in page2["items"])

    # 服务端过滤：已转审批项回到第 1 页，total 收敛为 2（证明非前端当页过滤）
    resp = await gov_admin_client.get(
        "/api/v1/governance/review-queue?to_approval=true&page=1&page_size=3")
    data = resp.json()["data"]
    assert data["total"] == 2
    assert len(data["items"]) == 2
    assert all(it["to_approval"] is True for it in data["items"])

    # 过滤后分页仍正确：page_size=1 时第 2 页剩 1 条
    resp = await gov_admin_client.get(
        "/api/v1/governance/review-queue?to_approval=true&page=2&page_size=1")
    data = resp.json()["data"]
    assert data["total"] == 2 and len(data["items"]) == 1


async def test_review_queue_actions_partial_failure(gov_admin_client, test_db, monkeypatch):
    enqueued: list = []
    monkeypatch.setattr(gov_api, "_enqueue_qa_embed", lambda kid, qids: enqueued.append(qids))

    kb_id, item_id = await _seed_queue(test_db)
    real_id = (await test_db.execute(
        select(QAPair.id).where(QAPair.qa_type == "factual")
    )).scalar_one()

    resp = await gov_admin_client.post("/api/v1/governance/review-queue/actions", json={
        "action": "approve",
        "items": [
            {"id": f"qa:{real_id}"},
            {"id": "qa:00000000-0000-0000-0000-000000000099"},
            {"id": "bad-format"},
        ],
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["processed"] == 1
    assert len(data["failed"]) == 2
    assert len(data["results"]) == 3
    assert any(r["success"] for r in data["results"])
    assert all("id" in r for r in data["results"])

    qa = (await test_db.execute(select(QAPair).where(QAPair.id == real_id))).scalar_one()
    assert qa.status == "approved"


async def test_review_queue_requires_governance_role(client, test_db):
    app.dependency_overrides[get_current_user] = lambda: TENANT_USER
    try:
        resp = await client.get("/api/v1/governance/review-queue")
        assert resp.status_code == 403
        resp = await client.post("/api/v1/governance/review-queue/actions", json={
            "action": "approve", "items": [{"id": "qa:00000000-0000-0000-0000-000000000000"}],
        })
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ==================== 处置留痕读取（Task 0.3.2） ====================

async def test_review_actions_read(gov_admin_client, test_db):
    obj_id = uuid.uuid4()
    test_db.add(ReviewActionRecord(
        tenant_id=TENANT_ID, item_type="qa", item_id=obj_id,
        action="approve", note="人工确认通过",
    ))
    await test_db.flush()

    resp = await gov_admin_client.get("/api/v1/governance/review-actions")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 1
    assert data["items"][0]["action"] == "approve"
    assert data["items"][0]["item_id"] == str(obj_id)

    resp = await gov_admin_client.get("/api/v1/governance/review-actions?action=reject")
    assert resp.json()["data"]["total"] == 0

    resp = await gov_admin_client.get(f"/api/v1/governance/review-actions?object_id={obj_id}")
    assert resp.json()["data"]["total"] == 1


# ==================== 流水线续跑（Task 1.3） ====================

async def test_resume_pipeline_not_found(gov_admin_client):
    resp = await gov_admin_client.post("/api/v1/governance/pipelines/pl-not-exist/resume")
    assert resp.status_code == 404


async def test_resume_pipeline_success_no_need(gov_admin_client, test_db):
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    test_db.add(PipelineRun(run_id=run_id, source_id=item_id, status="success", total_steps=6))
    await test_db.flush()

    resp = await gov_admin_client.post(f"/api/v1/governance/pipelines/{run_id}/resume")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["resumed"] is False
    assert "无需续跑" in resp.json()["message"]


async def test_resume_pipeline_dispatches(gov_admin_client, test_db, monkeypatch):
    dispatched: list = []
    monkeypatch.setattr(gov_api, "_enqueue_resume_pipeline",
                        lambda rid, actor=None: dispatched.append(rid))

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    run_id = f"pl-{uuid.uuid4().hex[:16]}"
    test_db.add(PipelineRun(run_id=run_id, source_id=item_id, status="failed", total_steps=6))
    await test_db.flush()

    resp = await gov_admin_client.post(f"/api/v1/governance/pipelines/{run_id}/resume")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["resumed"] is True and data["dispatched"] is True
    assert dispatched == [run_id]

    # awaiting_review 不支持步骤续跑
    test_db.add(PipelineRun(
        run_id="pl-await", source_id=item_id, status="awaiting_review", total_steps=6))
    await test_db.flush()
    resp = await gov_admin_client.post("/api/v1/governance/pipelines/pl-await/resume")
    assert resp.json()["data"]["resumed"] is False


# ==================== 文档质量与生命周期（Task 1.4 / 1.5） ====================

async def test_documents_list_detail_stats(gov_admin_client, test_db):
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id, title="质量合格文档")
    pending_id = await seed_knowledge_item(test_db, kb_id, title="待加工文档")
    test_db.add(DocumentQuality(
        knowledge_id=item_id, total_score=0.95, grade="high", issue_count=1,
        dimensions={"consistency": {
            "score": 0.8, "weight": 0.15, "label": "一致性",
            "issues": [{
                "dimension": "consistency", "severity": "low",
                "description": "术语未统一", "location": "术语统一",
            }],
        }},
    ))
    await test_db.flush()

    # 列表
    resp = await gov_admin_client.get("/api/v1/governance/documents")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 2
    row = next(i for i in data["items"] if i["knowledge_id"] == str(item_id))
    assert row["grade"] == "high"
    assert row["lifecycle_stage"] == "admission"
    assert row["passed"] is True
    assert row["issue_tags"][0]["description"] == "术语未统一"

    # 历史别名生命周期阶段过滤仍命中权威值
    resp = await gov_admin_client.get("/api/v1/governance/documents?lifecycle_stage=onboarding")
    assert resp.json()["data"]["total"] == 2

    # grade=pending（无 DocumentQuality 行）
    resp = await gov_admin_client.get("/api/v1/governance/documents?grade=pending")
    items = resp.json()["data"]["items"]
    assert {i["knowledge_id"] for i in items} == {str(pending_id)}

    # 详情
    resp = await gov_admin_client.get(f"/api/v1/governance/documents/{item_id}")
    assert resp.status_code == 200, resp.text
    detail = resp.json()["data"]
    assert detail["total_score"] == 0.95
    assert "consistency" in detail["dimensions"]
    assert detail["issues"][0]["description"] == "术语未统一"
    assert detail["lineage"] == []

    # 统计（合格率分母排除 pending）
    resp = await gov_admin_client.get("/api/v1/governance/documents/stats")
    stats = resp.json()["data"]
    assert stats["total"] == 2
    assert stats["pass_rate"] == 1.0
    assert stats["pass_evaluated"] == 1
    assert stats["quality_distribution"]["high"] == 1
    assert stats["quality_distribution"]["pending"] == 1
    assert stats["stage_distribution"]["admission"] == 2


async def test_documents_detail_not_found(gov_admin_client):
    resp = await gov_admin_client.get(f"/api/v1/governance/documents/{uuid.uuid4()}")
    assert resp.status_code == 404


async def test_documents_review_status_filter_and_label(gov_admin_client, test_db):
    """review_status 口径：筛选按历史值归一命中，label 返回中文而非英文原值"""
    kb_id = await seed_tenant_kb(test_db)
    none_id = await seed_knowledge_item(test_db, kb_id, title="未评估文档")
    pending_id = await seed_knowledge_item(test_db, kb_id, title="待复核文档")
    overdue_id = await seed_knowledge_item(test_db, kb_id, title="逾期文档")
    for kid, rs in ((none_id, "none"), (pending_id, "pending"), (overdue_id, "overdue")):
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == kid)
        )).scalar_one()
        item.review_status = rs
    await test_db.flush()

    # ok 应命中历史 none/pending 两行（二者语义均非逾期）
    resp = await gov_admin_client.get("/api/v1/governance/documents?review_status=ok")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["total"] == 2
    labels = {i["knowledge_id"]: i["review_status_label"] for i in data["items"]}
    assert labels[str(none_id)] == "正常"
    assert labels[str(pending_id)] == "正常"
    # 界面不再出现英文原值
    assert all(v not in ("none", "pending") for v in labels.values())

    # overdue 精确命中，label 为中文
    resp = await gov_admin_client.get("/api/v1/governance/documents?review_status=overdue")
    items = resp.json()["data"]["items"]
    assert len(items) == 1
    assert items[0]["knowledge_id"] == str(overdue_id)
    assert items[0]["review_status_label"] == "逾期"

    # 详情 label 同样基于归一值
    resp = await gov_admin_client.get(f"/api/v1/governance/documents/{none_id}")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["review_status_label"] == "正常"


async def test_documents_batch_actions(gov_admin_client, test_db, monkeypatch):
    dispatched: list = []
    monkeypatch.setattr(gov_api, "_enqueue_run_pipeline",
                        lambda sid, st, cfg, rid: dispatched.append(rid))

    kb_id = await seed_tenant_kb(test_db)
    reprocess_id = await seed_knowledge_item(test_db, kb_id, title="重新加工")
    review_id = await seed_knowledge_item(test_db, kb_id, title="复核中")
    item = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == review_id)
    )).scalar_one()
    item.lifecycle_stage = "reviewing"
    await test_db.flush()

    resp = await gov_admin_client.post("/api/v1/governance/documents/actions", json={
        "action": "reprocess",
        "knowledge_ids": [str(reprocess_id), "not-a-uuid"],
    })
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["processed"] == 1
    assert any(not r["success"] for r in data["results"])
    assert len(dispatched) == 1

    resp = await gov_admin_client.post("/api/v1/governance/documents/actions", json={
        "action": "mark_reviewed", "knowledge_ids": [str(review_id)],
    })
    assert resp.status_code == 200
    updated = (await test_db.execute(
        select(KnowledgeItem).where(KnowledgeItem.id == review_id)
    )).scalar_one()
    assert updated.review_status == "ok"
    assert updated.lifecycle_stage == "published"

    # 处置留痕已写入
    records = (await test_db.execute(
        select(ReviewActionRecord).where(ReviewActionRecord.item_id == review_id)
    )).scalars().all()
    assert records and records[0].action == "mark_reviewed"


# ==================== 治理成效度量（Task 1.6） ====================

async def test_metrics_with_data_and_targets(gov_admin_client, test_db):
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    test_db.add(QAPair(knowledge_id=item_id, question="q-high", answer="a",
                       qa_type="factual", quality_score=0.9, status="pending_review"))
    test_db.add(QAPair(knowledge_id=item_id, question="q-low", answer="a",
                       qa_type="factual", quality_score=0.3, status="pending_review"))
    await test_db.flush()

    targets = json.dumps({"automation_rate": 0.8})
    resp = await gov_admin_client.get("/api/v1/governance/metrics", params={"targets": targets})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["metrics"]) == 8
    values = data["values"]
    assert values["automation_rate"] == 0.5
    assert values["low_confidence_interception_rate"] == 0.5
    # 节省工时 = 自动通过项数(1) × 基线(15 分钟) ÷ 60
    assert values["manual_hours_saved"] == 0.25
    assert data["baseline"]["manual_review_minutes_per_item"] == DEFAULT_THRESHOLDS["manual_review_minutes_per_item"]
    # 目标对比
    m = next(x for x in data["metrics"] if x["key"] == "automation_rate")
    assert m["target"] == 0.8
    assert m["description"]
    assert "trend" in m


async def test_metrics_empty_data(gov_admin_client):
    resp = await gov_admin_client.get("/api/v1/governance/metrics")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data["metrics"]) == 8
    assert data["values"]["automation_rate"] is None
    assert data["values"]["doc_quality_pass_rate"] is None


# ==================== 图谱探查（Task 1.7） ====================

class _FakeRes:
    def __init__(self, rows):
        self._rows = rows

    def __aiter__(self):
        async def _gen():
            for r in self._rows:
                yield r
        return _gen()

    async def single(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, sink):
        self._sink = sink

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def run(self, cypher, params=None):
        self._sink.append(cypher)
        return _FakeRes([])


class _FakeDriver:
    def __init__(self, sink):
        self._sink = sink

    def session(self):
        return _FakeSession(self._sink)


async def test_graph_explore_depth(gov_admin_client, monkeypatch):
    from app.rag.graph_client import graph_client
    sink: list = []
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: True)
    monkeypatch.setattr(graph_client, "_driver", _FakeDriver(sink))

    resp = await gov_admin_client.get(
        "/api/v1/knowledge/graph/explore",
        params={"entity": "泵", "depth": 3, "relation_type": "RELATES"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["available"] is True
    assert data["depth"] == 3
    assert data["relation_types"] == ["RELATES"]
    assert "stats" in data
    # depth 真正拼入变长关系（1..3）
    assert any("*1..3" in c for c in sink)


class _RecordingRes:
    """返回固定行集合的假结果集"""

    def __init__(self, rows):
        self._rows = rows

    def __aiter__(self):
        async def _gen():
            for r in self._rows:
                yield r
        return _gen()


class _RecordingSession:
    """记录 Cypher 与绑定参数的假 session"""

    def __init__(self, cyphers, params, rows):
        self._cyphers = cyphers
        self._params = params
        self._rows = rows

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def run(self, cypher, params=None):
        self._cyphers.append(cypher)
        self._params.append(params)
        return _RecordingRes(self._rows)


class _RecordingDriver:
    def __init__(self, cyphers, params, rows):
        self._cyphers = cyphers
        self._params = params
        self._rows = rows

    def session(self):
        return _RecordingSession(self._cyphers, self._params, self._rows)


def test_build_graph_explore_cypher_is_pure():
    """Cypher 构造纯函数：hops 受控字面量、关系过滤参数化、必带 LIMIT"""
    cypher = gov_api._build_graph_explore_cypher(3, False)
    assert "*1..3" in cypher
    assert "$rel_types" not in cypher
    assert "LIMIT $limit" in cypher

    cypher = gov_api._build_graph_explore_cypher(2, True)
    assert "*1..2" in cypher
    assert "$rel_types" in cypher


async def test_graph_explore_returns_hop_and_stats(gov_admin_client, monkeypatch):
    """多跳邻域：每个邻居返回最小跳距 hop；stats 汇总节点/边/最大跳距；depth 与关系过滤生效"""
    from app.rag.graph_client import graph_client
    cyphers: list = []
    params: list = []
    rows = [
        {"nid": "n-1", "nname": "阀门", "ntitle": None, "nlabels": ["Entity"],
         "hop": 1, "rtype": "RELATED_TO", "rconf": 0.9, "rkb": "kb-1"},
        {"nid": "n-2", "nname": "管道", "ntitle": None, "nlabels": ["Entity"],
         "hop": 2, "rtype": "RELATED_TO", "rconf": 0.8, "rkb": "kb-1"},
    ]
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: True)
    monkeypatch.setattr(graph_client, "_driver", _RecordingDriver(cyphers, params, rows))

    async def _fake_search(entities, top_k=10):
        return [{"entity": "泵", "item_id": "k-1", "title": "泵手册", "score": 0.9}]

    monkeypatch.setattr(graph_client, "search_by_entities", _fake_search)

    resp = await gov_admin_client.get(
        "/api/v1/knowledge/graph/explore",
        params={"entity": "泵", "depth": 2, "relation_type": "RELATED_TO,MENTIONS"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["available"] is True
    assert data["depth"] == 2
    assert data["relation_types"] == ["RELATED_TO", "MENTIONS"]
    assert {nb["name"]: nb["hop"] for nb in data["neighbors"]} == {"阀门": 1, "管道": 2}
    assert data["stats"] == {"node_count": 3, "edge_count": 2, "max_hop": 2}
    assert len(data["mentions"]) == 1
    # depth 生效 + 关系类型参数化（避免注入）+ 必带 LIMIT
    assert "*1..2" in cyphers[0]
    assert "LIMIT $limit" in cyphers[0]
    assert params[0]["rel_types"] == ["RELATED_TO", "MENTIONS"]
    assert params[0]["entity"] == "泵"


async def test_graph_explore_without_relation_filter(gov_admin_client, monkeypatch):
    """缺省 relation_type：Cypher 不注入过滤子句、绑定参数不含 rel_types（向后兼容）"""
    from app.rag.graph_client import graph_client
    cyphers: list = []
    params: list = []
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: True)
    monkeypatch.setattr(graph_client, "_driver", _RecordingDriver(cyphers, params, []))

    async def _fake_search(entities, top_k=10):
        return []

    monkeypatch.setattr(graph_client, "search_by_entities", _fake_search)

    resp = await gov_admin_client.get(
        "/api/v1/knowledge/graph/explore", params={"entity": "泵"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["depth"] == 1
    assert data["neighbors"] == []
    assert "*1..1" in cyphers[0]
    assert "$rel_types" not in cyphers[0]
    assert "rel_types" not in params[0]


async def test_graph_explore_depth_validation(gov_admin_client):
    """depth 越界（0 / 4）由 Query 校验拒绝，不进入图谱查询"""
    for bad in (0, 4):
        resp = await gov_admin_client.get(
            "/api/v1/knowledge/graph/explore", params={"entity": "泵", "depth": bad})
        assert resp.status_code == 422, resp.text


async def test_graph_explore_degrade(gov_admin_client, monkeypatch):
    from app.rag.graph_client import graph_client
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: False)
    resp = await gov_admin_client.get(
        "/api/v1/knowledge/graph/explore", params={"entity": "泵"})
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["available"] is False and data["error"]


async def test_graph_entity_detail(gov_admin_client, monkeypatch):
    from app.rag.graph_client import graph_client
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: True)
    monkeypatch.setattr(graph_client, "_driver", _FakeDriver([]))
    resp = await gov_admin_client.get(
        "/api/v1/knowledge/graph/entity", params={"entity": "泵"})
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["available"] is True
    assert data["found"] is False


async def test_graph_health_pending_confirms(gov_admin_client, test_db, monkeypatch):
    from app.rag.graph_client import graph_client
    monkeypatch.setattr(graph_client, "_ensure_driver", lambda: False)

    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    test_db.add(QAPair(knowledge_id=item_id, question="图谱确认：X", answer="待确认实体：X（类型：T）。",
                       qa_type="graph_confirm", quality_score=0.4, status="pending_review"))
    await test_db.flush()

    resp = await gov_admin_client.get("/api/v1/knowledge/graph/health")
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["pending_graph_confirms"] == 1
    assert data["available"] is False


async def test_graph_relations_enqueue_review(gov_admin_client, test_db):
    kb_id = await seed_tenant_kb(test_db)
    item_id = await seed_knowledge_item(test_db, kb_id)
    body = {
        "knowledge_id": str(item_id),
        "relations": [{"subject": "泵", "predicate": "位于", "object": "泵房", "confidence": 0.4}],
    }
    resp = await gov_admin_client.post("/api/v1/knowledge/graph/relations/enqueue-review", json=body)
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["created"] == 1
    assert data["results"][0]["duplicate"] is False

    # 幂等：重复入队不新增
    resp = await gov_admin_client.post("/api/v1/knowledge/graph/relations/enqueue-review", json=body)
    data = resp.json()["data"]
    assert data["created"] == 0
    assert data["results"][0]["duplicate"] is True

    rows = (await test_db.execute(
        select(QAPair).where(QAPair.qa_type == "graph_confirm", QAPair.knowledge_id == item_id)
    )).scalars().all()
    assert len(rows) == 1


# ==================== 审批兜底接线（Task 1.2） ====================

@contextmanager
def _fake_scope(session):
    yield session


def _seed_fallback_objects(item_id, kb_id, scores):
    from app.models.knowledge import KnowledgeBase
    item = KnowledgeItem(id=item_id, kb_id=kb_id, title="t", content="c", classification="internal")
    kb = KnowledgeBase(id=kb_id, name="兜底知识库")
    pairs = [
        QAPair(id=uuid.uuid4(), knowledge_id=item_id, question=f"q{i}", answer="a",
               quality_score=score, status="pending_review", created_at=datetime.utcnow())
        for i, score in enumerate(scores)
    ]
    return item, kb, pairs


def test_risk_fallback_skips_regular_items(monkeypatch):
    import app.workers.pipeline_tasks as pt
    item_id, kb_id = uuid.uuid4(), uuid.uuid4()
    item, kb, pairs = _seed_fallback_objects(item_id, kb_id, [0.95])
    fake = FakeSession()
    fake.objects = [item, kb, *pairs]
    monkeypatch.setattr(pt, "sync_session_scope", lambda: _fake_scope(fake))
    monkeypatch.setattr("app.services.thresholds.get_thresholds_sync",
                        lambda *a, **k: dict(DEFAULT_THRESHOLDS))

    pt._maybe_create_risk_approval("pl-1", item_id, [])
    assert [o for o in fake.objects if isinstance(o, ApprovalRequest)] == []
    assert pairs[0].approval_request_id is None


def test_risk_fallback_creates_approval_for_low_confidence(monkeypatch):
    import app.workers.pipeline_tasks as pt
    item_id, kb_id = uuid.uuid4(), uuid.uuid4()
    item, kb, pairs = _seed_fallback_objects(item_id, kb_id, [0.95, 0.4])
    fake = FakeSession()
    fake.objects = [item, kb, *pairs]
    monkeypatch.setattr(pt, "sync_session_scope", lambda: _fake_scope(fake))
    monkeypatch.setattr("app.services.thresholds.get_thresholds_sync",
                        lambda *a, **k: dict(DEFAULT_THRESHOLDS))

    pt._maybe_create_risk_approval("pl-1", item_id, [])
    reqs = [o for o in fake.objects if isinstance(o, ApprovalRequest)]
    assert len(reqs) == 1
    assert pairs[1].approval_request_id == reqs[0].id
    assert pairs[0].approval_request_id is None  # 常规项不转审批


def test_risk_fallback_disabled(monkeypatch):
    import app.workers.pipeline_tasks as pt
    from app.core.config import settings
    monkeypatch.setattr(settings, "GOVERNANCE_RISK_FALLBACK_ENABLED", False)

    item_id, kb_id = uuid.uuid4(), uuid.uuid4()
    item, kb, pairs = _seed_fallback_objects(item_id, kb_id, [0.3])
    fake = FakeSession()
    fake.objects = [item, kb, *pairs]
    monkeypatch.setattr(pt, "sync_session_scope", lambda: _fake_scope(fake))
    monkeypatch.setattr("app.services.thresholds.get_thresholds_sync",
                        lambda *a, **k: dict(DEFAULT_THRESHOLDS))

    pt._maybe_create_risk_approval("pl-1", item_id, [])
    assert [o for o in fake.objects if isinstance(o, ApprovalRequest)] == []
