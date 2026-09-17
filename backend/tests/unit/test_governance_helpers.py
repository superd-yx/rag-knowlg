"""数据治理中台（P1-13）测试公共工具"""
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.core.security import get_current_user
from app.main import app
from app.models.knowledge import KnowledgeBase, KnowledgeItem
from app.models.user import Tenant, User

SUPER_ADMIN = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": None,
}

TENANT_USER = {
    "user_id": "00000000-0000-0000-0000-000000000002",
    "role": "user",
    "tenant_id": "00000000-0000-0000-0000-000000000100",
    "username": "tenant_user",
}

TENANT_ID = uuid.UUID("00000000-0000-0000-0000-000000000100")


async def seed_tenant_kb(test_db) -> uuid.UUID:
    """种子 Tenant + KnowledgeBase，返回 kb_id"""
    test_db.add(Tenant(id=TENANT_ID, name="治理测试租户", code="gov_test"))
    kb = KnowledgeBase(
        tenant_id=TENANT_ID,
        name="治理测试知识库",
    )
    test_db.add(kb)
    await test_db.flush()
    return kb.id


async def seed_knowledge_item(test_db, kb_id, title="治理测试条目", content="测试内容", status="draft") -> uuid.UUID:
    """种子 KnowledgeItem，返回 item_id"""
    item = KnowledgeItem(
        kb_id=kb_id,
        title=title,
        content=content,
        content_type="manual",
        status=status,
    )
    test_db.add(item)
    await test_db.flush()
    return item.id


@pytest.fixture
def gov_admin_client(client, monkeypatch):
    """super_admin 覆盖 get_current_user 的 client"""
    app.dependency_overrides[get_current_user] = lambda: SUPER_ADMIN
    yield client
    app.dependency_overrides.pop(get_current_user, None)


# ==================== FakeSession（服务层单测用，模式同 test_pipeline_state.py） ====================

class _FakeQuery:
    def __init__(self, session, model):
        self.session = session
        self.model = model

    def filter(self, *criteria, **kwargs):
        return self

    def order_by(self, *criteria):
        return self

    def limit(self, n):
        return self

    def first(self):
        return next((o for o in self.session.objects if isinstance(o, self.model)), None)

    def all(self):
        return [o for o in self.session.objects if isinstance(o, self.model)]

    def delete(self):
        before = len(self.session.objects)
        self.session.objects = [o for o in self.session.objects if not isinstance(o, self.model)]
        return before - len(self.session.objects)


class FakeSession:
    """最小同步 Session 假件：add/get/query(filter/first/all/delete) + flush 分配 id"""

    def __init__(self):
        self.objects: list = []
        self.committed = 0

    def add(self, obj):
        self.objects.append(obj)

    def flush(self):
        for o in self.objects:
            if getattr(o, "id", None) is None and hasattr(o, "id"):
                o.id = uuid.uuid4()

    def commit(self):
        self.committed += 1

    def rollback(self):
        pass

    def close(self):
        pass

    def query(self, model):
        return _FakeQuery(self, model)

    def get(self, model, pk):
        return next(
            (o for o in self.objects if isinstance(o, model) and getattr(o, "id", None) == pk),
            None,
        )


@pytest.fixture
def fake_session(monkeypatch):
    session = FakeSession()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr("app.services.governance.sync_session_scope", _scope)
    return session
