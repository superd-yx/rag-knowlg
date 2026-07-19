"""B3.1: 审批工作流多步流转与权限校验集成测试

覆盖：
- 提交审批请求（POST /approval/submit/{knowledge_id}）
- 多步审批流转（initial → secondary → published）
- 初审驳回
- 非当前审批人 403
- 转审（delegate）
- 审批记录历史

依赖：通过 DB session 直接创建 Tenant/User/KnowledgeBase/KnowledgeItem/ApprovalWorkflow 等
基础数据，再用 HTTP client 调审批 API，避免 super_admin 无 tenant_id 的限制。
"""
import uuid

import pytest
from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.approval import (
    ApprovalRequest,
    ApprovalWorkflow,
)
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User


# ============================================================
# 测试用常量与用户上下文
# ============================================================
TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000200")
SUBMITTER_ID = uuid.UUID("00000000-0000-0000-0000-000000000201")
APPROVER_A_ID = uuid.UUID("00000000-0000-0000-0000-000000000202")
APPROVER_B_ID = uuid.UUID("00000000-0000-0000-0000-000000000203")


def _ctx(user_id: uuid.UUID, role: str = "user") -> dict:
    """构造 get_current_user override 用的上下文 dict"""
    return {
        "user_id": str(user_id),
        "role": role,
        "tenant_id": str(TENANT_ID),
    }


async def _seed_base_data(test_db) -> tuple[uuid.UUID, uuid.UUID]:
    """种子基础数据：Tenant + 3 Users + KnowledgeBase + KnowledgeItem + ApprovalWorkflow

    返回 (knowledge_item_id, workflow_id)
    """
    # 租户
    test_db.add(Tenant(id=TENANT_ID, name="测试租户", code="test_tenant"))
    # 用户：提交人 + 审批人A + 审批人B
    for uid, name in [
        (SUBMITTER_ID, "submitter"),
        (APPROVER_A_ID, "approver_a"),
        (APPROVER_B_ID, "approver_b"),
    ]:
        test_db.add(User(
            id=uid,
            tenant_id=TENANT_ID,
            username=name,
            display_name=name,
            role="user",
            status="active",
            hashed_password="x",
        ))
    # 知识库 + 知识条目
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name="测试知识库",
        created_by=SUBMITTER_ID,
    )
    test_db.add(kb)
    await test_db.flush()
    item = KnowledgeItem(
        kb_id=kb.id,
        title="测试知识条目",
        content="这是一段测试内容，长度足够通过自动审核。" * 3,
        content_type="manual",
        created_by=SUBMITTER_ID,
        status="draft",
    )
    test_db.add(item)
    # 审批工作流（2 步：初审 + 复审，均指定 approver_ids）
    workflow = ApprovalWorkflow(
        tenant_id=TENANT_ID,
        name="两步审批流",
        steps=[
            {"name": "初审", "type": "manual", "approver_ids": [str(APPROVER_A_ID)]},
            {"name": "复审", "type": "manual", "approver_ids": [str(APPROVER_B_ID)]},
        ],
        auto_rules={},
        status="active",
    )
    test_db.add(workflow)
    await test_db.flush()
    return item.id, workflow.id


@pytest.mark.integration
class TestApprovalWorkflow:
    """审批工作流集成测试"""

    async def test_submit_approval_request(self, client, test_db):
        """提交审批请求 → 200，状态 pending，current_step 指向第一个 manual step"""
        item_id, _ = await _seed_base_data(test_db)
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            assert "request_id" in data
            # current_step 应为 0（第一个 manual step 索引）
            assert data["current_step"] == 0
            # auto_check 应执行
            assert "auto_check" in data
            # DB 中 request 状态应为 pending
            req = (await test_db.execute(
                select(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(data["request_id"]))
            )).scalar_one()
            assert req.status == "pending"
            assert req.current_assignee_id == APPROVER_A_ID
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_full_approval_workflow_initial_to_publish(self, client, test_db):
        """完整两步审批流转：初审通过 → 复审通过 → approved"""
        item_id, _ = await _seed_base_data(test_db)
        # 提交
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            request_id = resp.json()["data"]["request_id"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 初审通过（approver_a）
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_A_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "初审通过"},
            )
            assert resp.status_code == 200, resp.text
            d1 = resp.json()["data"]
            assert d1["status"] == "pending"  # 多步流转保持 pending
            assert d1["is_final"] is False
            assert d1["current_step"] == 1
            assert d1["current_assignee_id"] == str(APPROVER_B_ID)
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 复审通过（approver_b）
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_B_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "复审通过"},
            )
            assert resp.status_code == 200, resp.text
            d2 = resp.json()["data"]
            assert d2["status"] == "approved"
            assert d2["is_final"] is True
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 验证 KnowledgeItem 状态变为 approved
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == item_id)
        )).scalar_one()
        assert item.status == "approved"

    async def test_reject_at_initial_review(self, client, test_db):
        """初审驳回 → status=rejected，KnowledgeItem 状态未变 approved"""
        item_id, _ = await _seed_base_data(test_db)
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            request_id = resp.json()["data"]["request_id"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # approver_a 驳回
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_A_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/reject",
                json={"comment": "内容不完整"},
            )
            assert resp.status_code == 200, resp.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        req = (await test_db.execute(
            select(ApprovalRequest).where(ApprovalRequest.id == uuid.UUID(request_id))
        )).scalar_one()
        assert req.status == "rejected"
        # 知识条目状态应为 rejected（非 approved）
        item = (await test_db.execute(
            select(KnowledgeItem).where(KnowledgeItem.id == item_id)
        )).scalar_one()
        assert item.status == "rejected"

    async def test_non_current_approver_returns_403(self, client, test_db):
        """非当前审批人 approve → 403"""
        item_id, _ = await _seed_base_data(test_db)
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            request_id = resp.json()["data"]["request_id"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # approver_b（非当前步骤审批人）尝试 approve → 403
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_B_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "尝试越权审批"},
            )
            assert resp.status_code == 403, resp.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_delegate_approval(self, client, test_db):
        """转审：approver_a 转给 approver_b → approver_a 403，approver_b 200"""
        item_id, _ = await _seed_base_data(test_db)
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            request_id = resp.json()["data"]["request_id"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # approver_a 转审给 approver_b
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_A_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/delegate",
                json={"delegate_to_id": str(APPROVER_B_ID), "reason": "出差转交"},
            )
            assert resp.status_code == 200, resp.text
            assert resp.json()["data"]["current_assignee_id"] == str(APPROVER_B_ID)
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 转审后 approver_a 不再有权 → 403
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_A_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "尝试再次审批"},
            )
            assert resp.status_code == 403, resp.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # approver_b（被转交人）可以 approve → 200
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_B_ID)
        try:
            resp = await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "转交后由我审批"},
            )
            assert resp.status_code == 200, resp.text
        finally:
            app.dependency_overrides.pop(get_current_user, None)

    async def test_get_approval_records_history(self, client, test_db):
        """完成审批后 GET /records 返回完整流转记录"""
        item_id, _ = await _seed_base_data(test_db)
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.post(f"/api/v1/approval/submit/{item_id}")
            request_id = resp.json()["data"]["request_id"]
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 初审通过
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_A_ID)
        try:
            await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "初审通过"},
            )
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 复审通过
        app.dependency_overrides[get_current_user] = lambda: _ctx(APPROVER_B_ID)
        try:
            await client.post(
                f"/api/v1/approval/{request_id}/approve",
                json={"comment": "复审通过"},
            )
        finally:
            app.dependency_overrides.pop(get_current_user, None)

        # 查询审批记录
        app.dependency_overrides[get_current_user] = lambda: _ctx(SUBMITTER_ID)
        try:
            resp = await client.get(f"/api/v1/approval/{request_id}/records")
            assert resp.status_code == 200, resp.text
            data = resp.json()["data"]
            # 至少 2 条 approve 记录
            assert data["total"] >= 2
            actions = [item["action"] for item in data["items"]]
            assert actions.count("approve") >= 2
            # 验证记录包含审批人姓名
            approver_names = [item["approver_name"] for item in data["items"]]
            assert all(name for name in approver_names)
        finally:
            app.dependency_overrides.pop(get_current_user, None)
