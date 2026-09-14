"""M10 端到端血缘与生态对接 单元测试

覆盖：
- source_chain 组装（build_source_chain）与 QARecord payload 携带/落库（含幂等更新）
- 回溯查询 get_question_lineage（用户→会话→片段→条目）
- directory sync：email→user、department→knowledge_group 映射 + 缓存失效（mock）+ 审计
- OA 回调：approved（状态更新 + 令牌生成）、rejected（状态驳回）、token 校验失败 401
- dlp-report 落审计
"""
import contextlib
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.api.v1.chat import _build_qa_record_payload, _write_qa_record_async
from app.core.security import get_current_user
from app.main import app
from app.models.analytics import AuditLog, QARecord
from app.models.approval import ApprovalRequest
from app.models.chat import ChatSession
from app.models.knowledge import (
    DocumentAccessToken,
    KnowledgeBase,
    KnowledgeGroup,
    KnowledgeGroupMember,
    KnowledgeItem,
)
from app.models.user import Tenant, User
from app.services.integrations import apply_oa_approval, record_dlp_report, sync_directory_members
from app.services.lineage import build_source_chain, get_question_lineage

SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000500")
USER_ID = uuid.UUID("00000000-0000-0000-0000-000000000501")
SESSION_ID = uuid.UUID("00000000-0000-0000-0000-000000000502")


@contextlib.asynccontextmanager
async def _fake_factory():
    yield None  # 占位，实际由 _fake_session_factory 生成


def _fake_session_factory(test_db):
    """构造 async_session_factory 的可调用替身：调用时 yield 同一测试会话，
    保证 SQLite 内存库跨连接可见已 seed 数据（对齐 test_qa_record_audit.py 模式）"""

    @contextlib.asynccontextmanager
    async def _factory():
        yield test_db

    return _factory


def _sample_sources():
    return [
        {
            "title": "SMT 贴片机维护规程",
            "chunk_id": "chunk-a",
            "content": "维护步骤一：断电……",
            "chunk_index": 0,
            "relevance_score": 0.92,
            "start_line": 1,
            "end_line": 12,
            "source": "vector",
            "item_id": "item-1",
            "version": 5,
            "knowledge_base_id": "kb-1",
            "classification": "internal",
        },
        {
            "title": "SMT 贴片机维护规程",
            "chunk_id": "chunk-b",
            "content": "维护步骤二：润滑……",
            "chunk_index": 1,
            "relevance_score": 0.80,
            "start_line": 13,
            "end_line": 24,
            "source": "keyword",
            "item_id": "item-1",
            "version": 5,
            "knowledge_base_id": "kb-1",
            "classification": "internal",
        },
    ]


def _sample_chain_trace():
    return {
        "question": "SMT 怎么维护",
        "route": "hybrid",
        "recall": [{"source": "vector", "count": 2, "status": "success", "duration_ms": 30}],
        "fusion": "rrf",
        "rerank": {"enabled": False, "count": 0, "status": "skipped"},
        "generation": {"model": "gpt-4", "duration_ms": 800, "status": "success"},
    }


# ==================== 1. source_chain 组装与落库 ====================

def test_build_source_chain_structure():
    """组装函数：hits 携带 chunk_id/item_id/kb_id/classification/version/source/relevance_score，generated 取自检索链"""
    chain = build_source_chain(
        question="SMT 怎么维护",
        session_id=SESSION_ID,
        sources=_sample_sources(),
        chain_trace=_sample_chain_trace(),
    )
    assert chain["question"] == "SMT 怎么维护"
    assert chain["session_id"] == str(SESSION_ID)
    assert len(chain["hits"]) == 2
    hit = chain["hits"][0]
    assert hit["chunk_id"] == "chunk-a"
    assert hit["item_id"] == "item-1"
    assert hit["kb_id"] == "kb-1"
    assert hit["classification"] == "internal"
    assert hit["version"] == 5
    assert hit["source"] == "vector"
    assert hit["relevance_score"] == 0.92
    assert chain["generated"] == {"model": "gpt-4", "duration_ms": 800, "status": "success"}


def test_build_source_chain_empty_sources_and_no_generation():
    """无召回/无生成时 hits 为空、generated 为 None（血缘仍可记录"提问"层级）"""
    chain = build_source_chain(question="问题", session_id=None, sources=[], chain_trace=None)
    assert chain["session_id"] is None
    assert chain["hits"] == []
    assert chain["generated"] is None


def test_build_qa_record_payload_includes_source_chain():
    """P0-04 payload 携带 M10 source_chain（与 chain_trace 同源组装）"""
    payload = _build_qa_record_payload(
        session_id=SESSION_ID,
        message_id="00000000-0000-0000-0000-000000000099",
        tenant_id=TENANT_ID,
        user_id=str(USER_ID),
        question="SMT 怎么维护",
        intent_route="knowledge_qa",
        answer="按规程断电后润滑",
        sources=_sample_sources(),
        chain_trace=_sample_chain_trace(),
    )
    sc = payload["source_chain"]
    assert sc["question"] == "SMT 怎么维护"
    assert len(sc["hits"]) == 2
    assert sc["hits"][0]["kb_id"] == "kb-1"
    assert sc["generated"]["status"] == "success"


@pytest.mark.integration
async def test_write_qa_record_async_persists_and_idempotent(test_db, monkeypatch):
    """落库 source_chain + 幂等：同一 message_id 二次写入仅更新不重复插入"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户", code="m10_t"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="m10_user",
                     display_name="M10用户", role="user", status="active",
                     email="m10@example.com", hashed_password="x"))
    await test_db.commit()

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))
    payload = _build_qa_record_payload(
        session_id=SESSION_ID,
        message_id="00000000-0000-0000-0000-000000000099",
        tenant_id=TENANT_ID,
        user_id=str(USER_ID),
        question="SMT 怎么维护",
        intent_route="knowledge_qa",
        answer="第一版回答",
        sources=_sample_sources(),
        chain_trace=_sample_chain_trace(),
    )
    await _write_qa_record_async(payload)
    rows = (await test_db.execute(select(QARecord))).scalars().all()
    assert len(rows) == 1
    rec = rows[0]
    assert rec.source_chain["question"] == "SMT 怎么维护"
    assert rec.source_chain["hits"][0]["chunk_id"] == "chunk-a"
    assert rec.chain_trace["route"] == "hybrid"

    # 幂等：同 message_id 再次写入（如重试）→ 更新而非新增
    payload2 = dict(payload)
    payload2["answer"] = "第二版回答"
    payload2["source_chain"]["generated"] = {"model": "gpt-4", "duration_ms": 900, "status": "success"}
    await _write_qa_record_async(payload2)
    rows = (await test_db.execute(select(QARecord))).scalars().all()
    assert len(rows) == 1
    assert rows[0].answer == "第二版回答"
    assert rows[0].source_chain["generated"]["duration_ms"] == 900


# ==================== 2. 回溯查询 ====================

@pytest.mark.integration
async def test_get_question_lineage_returns_source_chain(test_db, monkeypatch):
    """回溯查询：用户→会话→问题 命中并取回 source_chain"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户2", code="m10_t2"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="m10_user2",
                     display_name="M10用户2", role="user", status="active", hashed_password="x"))
    rec = QARecord(
        tenant_id=TENANT_ID, user_id=USER_ID, user_name="M10用户2",
        session_id=SESSION_ID, question="SMT 怎么维护", intent_route="knowledge_qa",
        answer="按规程断电后润滑",
        hit_documents=[{"item_id": "item-1", "title": "SMT 贴片机维护规程", "version": 5}],
        hit_chunks=[{"chunk_id": "chunk-a", "paragraph": "维护步骤", "start_line": 1,
                     "end_line": 12, "source": "vector", "relevance_score": 0.92}],
        citations=[{"chunk_id": "chunk-a", "title": "SMT 贴片机维护规程", "start_line": 1,
                    "end_line": 12, "source": "vector", "relevance_score": 0.92, "version": 5}],
        chain_trace=_sample_chain_trace(),
        source_chain=build_source_chain(
            question="SMT 怎么维护", session_id=SESSION_ID,
            sources=_sample_sources(), chain_trace=_sample_chain_trace(),
        ),
    )
    test_db.add(rec)
    await test_db.commit()

    lineage = await get_question_lineage(
        test_db, user_id=str(USER_ID), session_id=SESSION_ID, question="SMT 怎么维护"
    )
    assert lineage is not None
    assert lineage["session_id"] == str(SESSION_ID)
    assert len(lineage["hits"]) == 2
    assert lineage["hits"][0]["item_id"] == "item-1"

    # 无匹配记录 → None
    miss = await get_question_lineage(
        test_db, user_id=str(USER_ID), session_id=SESSION_ID, question="不存在的提问"
    )
    assert miss is None


@pytest.mark.integration
async def test_get_question_lineage_fallback_for_legacy_record(test_db):
    """历史数据（无 source_chain）从 hit_chunks/chain_trace 兜底组装，保证可回溯"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户3", code="m10_t3"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="m10_user3",
                     display_name="M10用户3", role="user", status="active", hashed_password="x"))
    rec = QARecord(
        tenant_id=TENANT_ID, user_id=USER_ID, user_name="M10用户3",
        session_id=SESSION_ID, question="旧数据提问", intent_route="knowledge_qa",
        answer="旧回答",
        hit_documents=[{"item_id": "item-1", "title": "SMT 贴片机维护规程", "version": 5}],
        hit_chunks=[{"chunk_id": "chunk-a", "paragraph": "维护步骤", "start_line": 1,
                     "end_line": 12, "source": "vector", "relevance_score": 0.92}],
        citations=[], chain_trace=_sample_chain_trace(), source_chain=None,
    )
    test_db.add(rec)
    await test_db.commit()

    lineage = await get_question_lineage(
        test_db, user_id=str(USER_ID), session_id=SESSION_ID, question="旧数据提问"
    )
    assert lineage is not None
    assert lineage["hits"][0]["chunk_id"] == "chunk-a"
    assert lineage["generated"]["status"] == "success"


# ==================== 2.1 证据链泛化：database 证据 ====================

def test_build_source_chain_chunk_hits_have_evidence_type():
    """证据链泛化：文档命中命中项补 evidence_type=chunk"""
    chain = build_source_chain(
        question="Q", session_id=SESSION_ID, sources=_sample_sources(),
        chain_trace=_sample_chain_trace(),
    )
    assert all(h["evidence_type"] == "chunk" for h in chain["hits"])


def test_build_source_chain_includes_database_evidence():
    """证据链泛化：database 证据并入 hits（透传数据字段，不回退文档字段）"""
    db_ev = {
        "evidence_id": "ev_db_1",
        "evidence_type": "database",
        "data_source_id": "ds-1",
        "data_source_name": "生产台账",
        "schema_table": "public.work_orders",
        "sql": "SELECT id FROM public.work_orders",
        "columns": ["id"],
        "row_count": 137,
        "rows_sample": [{"id": 1}],
        "executed_at": "2026-09-10T10:00:00Z",
    }
    chain = build_source_chain(
        question="Q", session_id=SESSION_ID, sources=_sample_sources(),
        chain_trace=None, database_evidence=db_ev,
    )
    db_hit = [h for h in chain["hits"] if h["evidence_type"] == "database"]
    assert len(db_hit) == 1
    hit = db_hit[0]
    assert hit["data_source_name"] == "生产台账"
    assert hit["schema_table"] == "public.work_orders"
    assert hit["sql"].startswith("SELECT id")
    assert hit["row_count"] == 137
    assert hit["rows_sample"] == [{"id": 1}]
    assert "status" not in hit  # success 证据不写 status


def test_build_source_chain_database_failed():
    """证据链泛化：失败的 database 证据带 status/status=reason"""
    db_ev = {
        "evidence_type": "database",
        "data_source_name": "台账", "schema_table": "public.work_orders",
        "sql": "SELECT * FROM public.work_orders", "columns": [],
        "row_count": 0, "rows_sample": [],
        "status": "failed", "reason": "ds_exec_failed",
    }
    chain = build_source_chain(
        question="Q", session_id=SESSION_ID, sources=[],
        chain_trace=None, database_evidence=db_ev,
    )
    db_hit = [h for h in chain["hits"] if h["evidence_type"] == "database"][0]
    assert db_hit["status"] == "failed"
    assert db_hit["reason"] == "ds_exec_failed"


@pytest.mark.integration
async def test_get_question_lineage_fallback_reconstructs_from_recall(test_db):
    """兜底：无 source_chain 时从 chain_trace.recall['database'] 重建数据库证据"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户db1", code="m10_db1"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="m10_db_user1",
                     display_name="DB用户1", role="user", status="active", hashed_password="x"))
    data_recall_chain = {
        "question": "本月工单数",
        "route": "data",
        "recall": [
            {"source": "database", "data_source": "生产台账",
             "schema_table": "public.work_orders", "sql": "SELECT count(*) FROM public.work_orders",
             "row_count": 137, "rows_sample": [{"count": 137}], "status": "success"},
        ],
        "rerank": {"enabled": False, "count": 0, "status": "skipped"},
        "generation": {"model": "gpt-4", "duration_ms": 500, "status": "success"},
    }
    test_db.add(QARecord(
        tenant_id=TENANT_ID, user_id=USER_ID, user_name="DB用户1",
        session_id=SESSION_ID, question="本月工单数", intent_route="data_query",
        answer="137", hit_documents=[], hit_chunks=[], citations=[],
        chain_trace=data_recall_chain, source_chain=None,
    ))
    await test_db.commit()

    lineage = await get_question_lineage(
        test_db, user_id=str(USER_ID), session_id=SESSION_ID, question="本月工单数"
    )
    assert lineage is not None
    db_hit = [h for h in lineage["hits"] if h["evidence_type"] == "database"]
    assert len(db_hit) == 1
    assert db_hit[0]["data_source_name"] == "生产台账"
    assert db_hit[0]["row_count"] == 137
    assert db_hit[0]["rows_sample"] == [{"count": 137}]


@pytest.mark.integration
async def test_get_question_lineage_fallback_from_data_result(test_db):
    """兜底第二层：无 recall database 时按 message_id 从 ChatMessage.data_result 重建"""
    from app.models.chat import ChatMessage
    test_db.add(Tenant(id=TENANT_ID, name="M10租户db2", code="m10_db2"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="m10_db_user2",
                     display_name="DB用户2", role="user", status="active", hashed_password="x"))
    sess = ChatSession(id=SESSION_ID, user_id=USER_ID, tenant_id=TENANT_ID, title="DB会话")
    test_db.add(sess)
    await test_db.commit()
    msg = ChatMessage(
        id=uuid.uuid4(), session_id=SESSION_ID, role="assistant", content="137",
        sources=[], intent="data_query",
        data_result={
            "table": {"columns": ["count"], "rows": [{"count": 137}]},
            "sql": "SELECT count(*) FROM public.work_orders",
            "table_name": "public.work_orders",
            "data_source": "生产台账",
            "row_count": 137,
        },
    )
    test_db.add(msg)
    # 无 recall database、无 source_chain 的旧记录
    test_db.add(QARecord(
        tenant_id=TENANT_ID, user_id=USER_ID, user_name="DB用户2",
        session_id=SESSION_ID, message_id=msg.id, question="本月工单数",
        intent_route="data_query", answer="137", hit_documents=[], hit_chunks=[],
        citations=[], chain_trace=None, source_chain=None,
    ))
    await test_db.commit()

    lineage = await get_question_lineage(
        test_db, user_id=str(USER_ID), session_id=SESSION_ID, question="本月工单数"
    )
    assert lineage is not None
    db_hit = [h for h in lineage["hits"] if h["evidence_type"] == "database"]
    assert len(db_hit) == 1
    assert db_hit[0]["data_source_name"] == "生产台账"
    assert db_hit[0]["sql"].startswith("SELECT count(*)")
    assert db_hit[0]["rows_sample"] == [{"count": 137}]


# ==================== 3. AD/通讯录成员同步 ====================

@pytest.mark.integration
async def test_sync_directory_members_maps_email_and_department(test_db, monkeypatch):
    """email→user（大小写不敏感）、department→knowledge_group（自动创建+入组）、
    部门属性回写、缓存失效触发（mock）、审计落库"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户4", code="m10_t4"))
    user = User(id=USER_ID, tenant_id=TENANT_ID, username="zhang_san",
                display_name="张三", role="user", status="active",
                email="ZHANG@Example.com", hashed_password="x")
    test_db.add(user)
    await test_db.commit()

    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))
    invalidate_mock = AsyncMock()
    monkeypatch.setattr("app.services.permission_cache.invalidate_user_kb_access", invalidate_mock)

    result = await sync_directory_members(test_db, [
        {"external_id": "E-1001", "name": "张三", "email": "zhang@example.com", "department": "工艺部"},
        {"external_id": "E-1002", "name": "李四", "email": "li@example.com", "department": "工艺部"},
    ])
    assert len(result["mapped"]) == 1
    assert result["mapped"][0]["email"] == "zhang@example.com"
    assert result["mapped"][0]["department"] == "工艺部"
    assert result["mapped"][0]["group_id"] is not None
    assert len(result["failed"]) == 1
    assert result["failed"][0]["reason"] == "user_not_found"

    # 部门属性回写
    await test_db.refresh(user)
    assert user.department == "工艺部"

    # knowledge_group 自动创建 + 用户入组
    group = (await test_db.execute(select(KnowledgeGroup).where(KnowledgeGroup.name == "工艺部"))).scalars().first()
    assert group is not None
    member = (await test_db.execute(
        select(KnowledgeGroupMember).where(KnowledgeGroupMember.group_id == group.id)
    )).scalars().first()
    assert member is not None and member.user_id == USER_ID

    # M6: 缓存失效被触发
    invalidate_mock.assert_awaited_once_with(USER_ID)

    # 审计落库（action=directory_sync）
    audit = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "directory_sync")
    )).scalars().first()
    assert audit is not None
    assert audit.detail["mapped"] == 1
    assert audit.detail["failed"] == 1


@pytest.mark.integration
async def test_sync_directory_members_existing_group_reuses(test_db, monkeypatch):
    """部门已有同名 knowledge_group 时复用而非重复创建；重复同步幂等"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户5", code="m10_t5"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="wang_wu",
                     display_name="王五", role="user", status="active",
                     email="wang@example.com", hashed_password="x"))
    group = KnowledgeGroup(name="设备部", description="已有组")
    test_db.add(group)
    await test_db.commit()
    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))
    invalidate_mock = AsyncMock()
    monkeypatch.setattr("app.services.permission_cache.invalidate_user_kb_access", invalidate_mock)

    for _ in range(2):  # 连续同步两次
        result = await sync_directory_members(test_db, [
            {"external_id": "E-2001", "name": "王五", "email": "wang@example.com", "department": "设备部"},
        ])
        assert len(result["mapped"]) == 1

    groups = (await test_db.execute(select(KnowledgeGroup).where(KnowledgeGroup.name == "设备部"))).scalars().all()
    assert len(groups) == 1  # 未重复创建
    members = (await test_db.execute(select(KnowledgeGroupMember))).scalars().all()
    assert len(members) == 1  # 未重复入组
    assert invalidate_mock.await_count == 2


# ==================== 4. OA 审批回调 ====================

async def _seed_approval_request(test_db, *, request_type="document_access") -> tuple[ApprovalRequest, KnowledgeItem]:
    test_db.add(Tenant(id=TENANT_ID, name="M10租户6", code="m10_t6"))
    user = User(id=USER_ID, tenant_id=TENANT_ID, username="liu_liu",
                display_name="刘六", role="user", status="active",
                email="liu@example.com", hashed_password="x")
    test_db.add(user)
    kb = KnowledgeBase(tenant_id=TENANT_ID, name="M10审批库", created_by=USER_ID)
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(kb_id=kb.id, title="SMT 贴片机维护规程", content="内容",
                         version=5, classification="confidential")
    test_db.add(item)
    await test_db.flush()
    req = ApprovalRequest(
        knowledge_id=item.id, submitter_id=USER_ID, status="pending",
        request_type=request_type, current_step=0,
        auto_check_result={"access_type": "preview", "classification": "confidential", "kb_id": str(kb.id)},
    )
    test_db.add(req)
    await test_db.commit()
    return req, item


@pytest.mark.integration
async def test_oa_approval_approved_generates_token(test_db, monkeypatch):
    """OA approved：document_access → 状态置 approved + 生成 30 分钟访问令牌 + token_issued/oa_approval 审计"""
    req, _item = await _seed_approval_request(test_db, request_type="document_access")
    test_db.add(User(id=uuid.UUID("00000000-0000-0000-0000-000000000601"), tenant_id=TENANT_ID,
                     username="super_admin_m10", display_name="超管", role="super_admin",
                     status="active", hashed_password="x"))
    await test_db.commit()
    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))

    result = await apply_oa_approval(
        test_db, approval_request_id=req.id, result="approved",
        approver="张三", comment="同意",
    )
    assert result["result"] == "approved"
    await test_db.refresh(req)
    assert req.status == "approved"
    assert req.completed_at is not None

    token = (await test_db.execute(
        select(DocumentAccessToken).where(DocumentAccessToken.request_id == req.id)
    )).scalars().first()
    assert token is not None
    assert token.user_id == USER_ID
    assert token.status == "active"
    assert token.access_type == "preview"

    audits = (await test_db.execute(
        select(AuditLog).where(AuditLog.action.in_(["token_issued", "oa_approval"]))
    )).scalars().all()
    actions = {a.action for a in audits}
    assert {"token_issued", "oa_approval"} <= actions


@pytest.mark.integration
async def test_oa_approval_rejected_updates_status(test_db, monkeypatch):
    """OA rejected：状态置 rejected + 完成时间 + 落审计"""
    req, _item = await _seed_approval_request(test_db, request_type="knowledge_item")
    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))

    result = await apply_oa_approval(
        test_db, approval_request_id=req.id, result="rejected",
        approver="张三", comment="内容不符",
    )
    assert result["result"] == "rejected"
    await test_db.refresh(req)
    assert req.status == "rejected"
    assert req.completed_at is not None

    audit = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "oa_approval")
    )).scalars().first()
    assert audit is not None
    assert audit.detail["result"] == "rejected"
    assert audit.detail["comment"] == "内容不符"


@pytest.mark.integration
async def test_oa_approval_invalid_state_raises(test_db):
    """已终态的审批不可再次回调处理（状态合法性校验）"""
    req, _item = await _seed_approval_request(test_db, request_type="knowledge_item")
    req.status = "approved"
    await test_db.commit()
    with pytest.raises(ValueError):
        await apply_oa_approval(test_db, approval_request_id=req.id, result="approved", approver="x")


@pytest.mark.integration
async def test_oa_callback_token_validation_401(client, monkeypatch):
    """OA 回调端点：X-OA-Token 缺失/无效 → 401"""
    monkeypatch.setattr("app.core.config.settings.OA_CALLBACK_TOKEN", "oa-test-token")
    resp = await client.post(
        "/api/v1/integrations/oa-approval-callback",
        json={"approval_request_id": str(uuid.uuid4()), "result": "approved"},
    )
    assert resp.status_code == 401
    resp_bad = await client.post(
        "/api/v1/integrations/oa-approval-callback",
        headers={"X-OA-Token": "wrong-token"},
        json={"approval_request_id": str(uuid.uuid4()), "result": "approved"},
    )
    assert resp_bad.status_code == 401


@pytest.mark.integration
async def test_oa_callback_valid_token_request_not_found_404(client, monkeypatch):
    """OA 回调端点：token 正确但审批请求不存在 → 404"""
    monkeypatch.setattr("app.core.config.settings.OA_CALLBACK_TOKEN", "oa-test-token")
    resp = await client.post(
        "/api/v1/integrations/oa-approval-callback",
        headers={"X-OA-Token": "oa-test-token"},
        json={"approval_request_id": str(uuid.uuid4()), "result": "approved"},
    )
    assert resp.status_code == 404


# ==================== 5. DLP 上报 ====================

@pytest.mark.integration
async def test_dlp_report_records_audit(client, test_db, monkeypatch):
    """dlp-report 端点：接收 JSON 落审计（action=dlp_report）"""
    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))
    resp = await client.post(
        "/api/v1/integrations/dlp-report",
        json={"user": "u001", "action": "copy_to_usb", "object": "secret_doc.pdf",
              "severity": "critical", "detail": {"terminal": "PC-001"}},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["recorded"] is True

    audit = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "dlp_report")
    )).scalars().first()
    assert audit is not None
    assert audit.detail["user"] == "u001"
    assert audit.detail["action"] == "copy_to_usb"
    assert audit.detail["object"] == "secret_doc.pdf"
    assert audit.detail["severity"] == "critical"
    assert audit.detail["terminal"] == "PC-001"


# ==================== 6. 通讯录同步端点 ====================

@pytest.mark.integration
async def test_directory_sync_endpoint_auth_and_disabled(client, monkeypatch):
    """directory-sync 端点：未启用 403 / 令牌缺失 401 / 非管理员 403"""
    monkeypatch.setattr("app.core.config.settings.DIRECTORY_SYNC_ENABLED", False)
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.post(
            "/api/v1/integrations/directory-sync",
            headers={"X-Sync-Token": "sync-token"},
            json={"entries": [{"email": "a@example.com", "department": "工艺部"}]},
        )
        assert resp.status_code == 403  # 未启用
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    monkeypatch.setattr("app.core.config.settings.DIRECTORY_SYNC_ENABLED", True)
    monkeypatch.setattr("app.core.config.settings.SYNC_TOKEN", "sync-test-token")
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.post(
            "/api/v1/integrations/directory-sync",
            json={"entries": [{"email": "a@example.com", "department": "工艺部"}]},
        )
        assert resp.status_code == 401  # 令牌缺失
        resp_bad = await client.post(
            "/api/v1/integrations/directory-sync",
            headers={"X-Sync-Token": "wrong"},
            json={"entries": [{"email": "a@example.com", "department": "工艺部"}]},
        )
        assert resp_bad.status_code == 401
        # 非管理员（普通租户用户）即使令牌正确也 403
        app.dependency_overrides[get_current_user] = lambda: {
            "user_id": "00000000-0000-0000-0000-000000000002",
            "role": "user", "tenant_id": str(TENANT_ID),
        }
        resp_forbidden = await client.post(
            "/api/v1/integrations/directory-sync",
            headers={"X-Sync-Token": "sync-test-token"},
            json={"entries": [{"email": "a@example.com", "department": "工艺部"}]},
        )
        assert resp_forbidden.status_code == 403
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.integration
async def test_directory_sync_endpoint_ok(client, test_db, monkeypatch):
    """directory-sync 端点：admin + 正确令牌 → 200 且映射/审计落库"""
    test_db.add(Tenant(id=TENANT_ID, name="M10租户7", code="m10_t7"))
    test_db.add(User(id=USER_ID, tenant_id=TENANT_ID, username="zhao_zhao",
                     display_name="赵赵", role="user", status="active",
                     email="zhao@example.com", hashed_password="x"))
    await test_db.commit()
    monkeypatch.setattr("app.core.database.async_session_factory", _fake_session_factory(test_db))
    monkeypatch.setattr("app.core.config.settings.DIRECTORY_SYNC_ENABLED", True)
    monkeypatch.setattr("app.core.config.settings.SYNC_TOKEN", "sync-test-token")
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    try:
        resp = await client.post(
            "/api/v1/integrations/directory-sync",
            headers={"X-Sync-Token": "sync-test-token"},
            json={"entries": [{"external_id": "E-1", "name": "赵赵",
                               "email": "zhao@example.com", "department": "质量部"}]},
        )
        assert resp.status_code == 200, resp.text
        data = resp.json()["data"]
        assert data["mapped"][0]["email"] == "zhao@example.com"
        assert data["mapped"][0]["department"] == "质量部"
        assert data["mapped"][0]["group_id"] is not None
    finally:
        app.dependency_overrides.pop(get_current_user, None)

    audit = (await test_db.execute(
        select(AuditLog).where(AuditLog.action == "directory_sync")
    )).scalars().first()
    assert audit is not None
    assert audit.detail["mapped"] == 1
