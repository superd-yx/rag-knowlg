"""P1-13 数据治理中台：连接器框架（注册/调度/同步/健康监控）+ cron 匹配 测试"""
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

from app.api.v1 import governance as gov_api
from app.governance.connectors import (
    CONNECTOR_REGISTRY,
    BaseConnector,
    HttpApiConnector,
    MySQLConnector,
    PostgresConnector,
    _cron_match,
    _polling_due,
    due_connector_ids,
)
from app.models.governance import ConnectorSync, DataSourceConnector

from tests.unit.test_governance_helpers import gov_admin_client, seed_tenant_kb


# ==================== cron / 轮询匹配 ====================

def test_cron_match_star():
    assert _cron_match("* * * * *", datetime(2026, 9, 8, 10, 30)) is True


def test_cron_match_step():
    assert _cron_match("*/5 * * * *", datetime(2026, 9, 8, 10, 30)) is True
    assert _cron_match("*/5 * * * *", datetime(2026, 9, 8, 10, 31)) is False


def test_cron_match_exact_and_range():
    assert _cron_match("30 10 * * *", datetime(2026, 9, 8, 10, 30)) is True
    assert _cron_match("30 10 * * *", datetime(2026, 9, 8, 11, 30)) is False
    assert _cron_match("0 9-18 * * 1-5", datetime(2026, 9, 8, 10, 0)) is True  # 周二 10:00


def test_polling_due():
    now = datetime.utcnow()
    assert _polling_due({"polling_seconds": 300}, None, now) is True
    assert _polling_due({"polling_seconds": 300}, now - timedelta(seconds=600), now) is True
    assert _polling_due({"polling_seconds": 300}, now - timedelta(seconds=60), now) is False
    assert _polling_due({}, now - timedelta(days=1), now) is False


def test_connector_registry():
    assert set(CONNECTOR_REGISTRY) == {
        "postgres", "mysql", "http_api",
        "object_storage", "vector_db", "kafka", "dw_http",
    }
    assert issubclass(PostgresConnector, BaseConnector)
    assert issubclass(MySQLConnector, BaseConnector)
    assert issubclass(HttpApiConnector, BaseConnector)
    assert CONNECTOR_REGISTRY["postgres"].connector_type == "postgres"


def test_build_content_markdown():
    data = {"columns": ["id", "name"], "rows": [{"id": 1, "name": "泵A"}]}
    content = PostgresConnector().build_content(data, {})
    assert "| id | name |" in content
    assert "| 1 | 泵A |" in content


def test_build_content_json():
    data = {"columns": ["id"], "rows": [{"id": 1}]}
    content = MySQLConnector().build_content(data, {"format": "json"})
    assert '"id": 1' in content


# ==================== 连接器 API ====================

async def test_connectors_unauthorized(client):
    resp = await client.get("/api/v1/governance/connectors")
    assert resp.status_code == 401


async def test_connector_crud_and_sync(gov_admin_client, test_db, monkeypatch):
    """连接器注册 → 调度配置 → 手动同步（mock 派发）→ 同步历史查询"""
    enqueued: list = []
    monkeypatch.setattr(gov_api, "_enqueue_connector_sync", lambda sid: enqueued.append(sid))

    # 注册
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "生产库",
        "connector_type": "postgres",
        "config": {"sql": "SELECT 1", "target_kb_id": str(uuid.uuid4())},
    })
    assert resp.status_code == 200, resp.text
    connector_id = resp.json()["data"]["id"]

    # 列表
    resp = await gov_admin_client.get("/api/v1/governance/connectors")
    assert resp.status_code == 200
    assert any(c["name"] == "生产库" for c in resp.json()["data"])

    # 调度配置（cron）
    resp = await gov_admin_client.put(f"/api/v1/governance/connectors/{connector_id}/schedule", json={
        "cron": "*/5 * * * *",
        "enabled": True,
    })
    assert resp.status_code == 200
    assert resp.json()["data"]["schedule"]["cron"] == "*/5 * * * *"

    # 手动触发同步（需 target_kb_id）
    resp = await gov_admin_client.post(f"/api/v1/governance/connectors/{connector_id}/sync")
    assert resp.status_code == 200, resp.text
    sync_id = resp.json()["data"]["sync_id"]
    assert enqueued == [sync_id]

    # 同步历史（健康监控）
    test_db.add(ConnectorSync(
        connector_id=uuid.UUID(connector_id), status="running", heartbeat_at=datetime.utcnow(),
    ))
    await test_db.flush()
    resp = await gov_admin_client.get(f"/api/v1/governance/connectors/{connector_id}/syncs")
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["total"] >= 1
    assert any(s["sync_id"] == sync_id for s in data["items"])


async def test_connector_sync_requires_target_kb(gov_admin_client, test_db):
    """缺少 target_kb_id 时手动同步 → 400"""
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "无目标库连接器",
        "connector_type": "http_api",
        "config": {"url": "http://example.com/api"},
    })
    connector_id = resp.json()["data"]["id"]
    resp = await gov_admin_client.post(f"/api/v1/governance/connectors/{connector_id}/sync")
    assert resp.status_code == 400


async def test_connector_not_found(gov_admin_client):
    resp = await gov_admin_client.get("/api/v1/governance/connectors/00000000-0000-0000-0000-000000000999/syncs")
    assert resp.status_code == 404


# ==================== 连接器同步执行（服务层，fetch mock） ====================

class _FakeQuery:
    def __init__(self, session, model):
        self.session = session
        self.model = model

    def filter(self, *a, **k):
        return self

    def order_by(self, *a):
        return self

    def first(self):
        return next((o for o in self.session.objects if isinstance(o, self.model)), None)

    def all(self):
        return [o for o in self.session.objects if isinstance(o, self.model)]


class _FakeSession:
    def __init__(self):
        self.objects = []

    def add(self, obj):
        self.objects.append(obj)

    def flush(self):
        for o in self.objects:
            if getattr(o, "id", None) is None and hasattr(o, "id"):
                o.id = uuid.uuid4()

    def commit(self):
        pass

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


def test_run_connector_sync_happy_path(monkeypatch):
    """run_connector_sync：fetch → 建 KnowledgeItem → run_pipeline → publish → 状态 success"""
    import app.governance.connectors as conn_mod
    import app.services.governance as gov_mod

    session = _FakeSession()
    connector_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    sync_id = uuid.uuid4()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(conn_mod, "sync_session_scope", _scope)

    async def _fake_read(st, config):
        return {"columns": ["id", "name"],
                "rows": [{"id": 1, "name": "泵A"}, {"id": 2, "name": "阀B"}],
                "row_count": 2}

    monkeypatch.setattr(conn_mod, "_read_via_engine", _fake_read)
    monkeypatch.setattr(gov_mod, "run_pipeline", lambda sid, st="document", config=None, run_id=None: {
        "status": "success", "run_id": run_id or "pl-x", "quality_score": 0.92,
    })
    monkeypatch.setattr(gov_mod, "publish", lambda *a, **k: {"status": "success"})

    from app.models.knowledge import KnowledgeBase
    from app.models.governance import ConnectorSync, DataSourceConnector
    session.add(DataSourceConnector(
        id=connector_id, name="生产库", connector_type="postgres",
        config={"sql": "SELECT 1", "target_kb_id": str(kb_id)},
        enabled=True,
    ))
    session.add(KnowledgeBase(id=kb_id, tenant_id=uuid.uuid4(), name="目标库"))
    session.add(ConnectorSync(id=sync_id, connector_id=connector_id, status="running"))

    result = conn_mod.run_connector_sync(str(sync_id), dispatch=False)

    assert result["status"] == "success"
    assert result["rows_synced"] == 2
    # 同步记录更新为 success + run_id
    sync_rec = session.get(ConnectorSync, sync_id)
    assert sync_rec.status == "success"
    assert sync_rec.run_id
    assert sync_rec.rows_synced == 2
    # 生成 KnowledgeItem（离线入库快照）
    from app.models.knowledge import KnowledgeItem
    items = [o for o in session.objects if isinstance(o, KnowledgeItem)]
    assert len(items) == 1
    assert items[0].content_type == "sync"
    # 连接器 last_sync_at 已刷新
    connector = session.get(DataSourceConnector, connector_id)
    assert connector.last_sync_at is not None


def test_run_connector_sync_failure(monkeypatch):
    """fetch 抛错 → 同步记录 failed + error"""
    import app.governance.connectors as conn_mod
    session = _FakeSession()
    connector_id = uuid.uuid4()
    kb_id = uuid.uuid4()
    sync_id = uuid.uuid4()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(conn_mod, "sync_session_scope", _scope)

    async def _fake_read_fail(st, config):
        raise RuntimeError("连接失败")

    monkeypatch.setattr(conn_mod, "_read_via_engine", _fake_read_fail)

    from app.models.knowledge import KnowledgeBase
    from app.models.governance import ConnectorSync, DataSourceConnector
    session.add(DataSourceConnector(
        id=connector_id, name="坏库", connector_type="postgres",
        config={"sql": "SELECT 1", "target_kb_id": str(kb_id)},
        enabled=True,
    ))
    session.add(KnowledgeBase(id=kb_id, tenant_id=uuid.uuid4(), name="目标库"))
    session.add(ConnectorSync(id=sync_id, connector_id=connector_id, status="running"))

    result = conn_mod.run_connector_sync(str(sync_id), dispatch=False)
    assert result["status"] == "error"
    assert "连接失败" in result["error"]
    sync_rec = session.get(ConnectorSync, sync_id)
    assert sync_rec.status == "failed"
    assert "连接失败" in sync_rec.error


def test_due_connector_ids(monkeypatch):
    """due_connector_ids：cron 到期 / 轮询到期 的连接器被选中"""
    import app.governance.connectors as conn_mod
    session = _FakeSession()
    now = datetime(2026, 9, 8, 10, 30)
    c1, c2, c3 = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(conn_mod, "sync_session_scope", _scope)
    from app.models.governance import DataSourceConnector
    session.add(DataSourceConnector(id=c1, name="cron到期", connector_type="postgres",
                                    schedule={"cron": "*/5 * * * *"}, enabled=True))
    session.add(DataSourceConnector(id=c2, name="轮询到期", connector_type="mysql",
                                    schedule={"polling_seconds": 300},
                                    last_sync_at=now - timedelta(seconds=600), enabled=True))
    session.add(DataSourceConnector(id=c3, name="未到期", connector_type="http_api",
                                    schedule={"polling_seconds": 300},
                                    last_sync_at=now - timedelta(seconds=60), enabled=True))

    due = conn_mod.due_connector_ids(now)
    assert set(due) == {str(c1), str(c2)}
