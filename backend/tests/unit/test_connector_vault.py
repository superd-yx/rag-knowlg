"""连接器凭证保险库：明文不落库/不回显 + 配置样例 测试（P0 安全）"""
import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import select

from app.governance.connectors import CONNECTOR_REGISTRY, connector_samples
from app.models.governance import ConnectorSync, DataSourceConnector, VaultCredential
from app.services import vault as vault_mod

from tests.unit.test_governance_helpers import FakeSession, gov_admin_client  # noqa: F401


@pytest.fixture
def fake_vault_session(monkeypatch):
    """用 FakeSession 替换 vault 的同步会话，使 store_secret/get_secret 走内存假库。"""
    session = FakeSession()

    @contextmanager
    def _scope():
        yield session

    monkeypatch.setattr(vault_mod, "sync_session_scope", _scope)
    return session


# ==================== store_sensitive_fields（纯逻辑，mock store_secret） ====================

def test_store_sensitive_fields_replaces_and_keeps_input(monkeypatch):
    calls: list = []

    def _fake_store(value, secret_kind="generic", name=None, tenant_id=None):
        calls.append((value, secret_kind, name, tenant_id))
        return f"{vault_mod.PREFIX}c{len(calls)}"

    monkeypatch.setattr(vault_mod, "store_secret", _fake_store)
    cfg = {
        "host": "db.internal",
        "port": 5432,
        "database": "rag",
        "password": "p@ss",
        "credentials": {"access_key": "AKIA-123", "secret_key": "SK-456"},
        "auth_config": {"username": "reader", "token": "tok-xyz"},
        "params": {"page": "1"},
        "empty_secret": "",
    }
    out = vault_mod.store_sensitive_fields(cfg, tenant_id="t1", name_prefix="生产库")

    # 非敏感 key 原样保留
    assert out["host"] == "db.internal"
    assert out["port"] == 5432
    assert out["database"] == "rag"
    assert out["params"] == {"page": "1"}
    assert out["auth_config"]["username"] == "reader"
    # 敏感 key（含嵌套 credentials / auth_config）被替换为引用
    assert out["password"].startswith(vault_mod.PREFIX)
    assert out["credentials"]["access_key"].startswith(vault_mod.PREFIX)
    assert out["credentials"]["secret_key"].startswith(vault_mod.PREFIX)
    assert out["auth_config"]["token"].startswith(vault_mod.PREFIX)
    # 空字符串不处理
    assert out["empty_secret"] == ""
    # 原入参未被修改
    assert cfg["password"] == "p@ss"
    assert cfg["credentials"]["access_key"] == "AKIA-123"
    assert cfg["auth_config"]["token"] == "tok-xyz"
    # 存储调用携带 secret_kind/name/tenant_id
    assert len(calls) == 4
    assert calls[0] == ("p@ss", "password", "生产库:password", "t1")


def test_store_sensitive_fields_idempotent(monkeypatch):
    calls: list = []

    def _fake_store(value, secret_kind="generic", name=None, tenant_id=None):
        calls.append(value)
        return f"{vault_mod.PREFIX}c{len(calls)}"

    monkeypatch.setattr(vault_mod, "store_secret", _fake_store)
    first = vault_mod.store_sensitive_fields({"token": "abc", "host": "h"})
    assert first["token"].startswith(vault_mod.PREFIX)
    assert calls == ["abc"]

    # 已是引用 → 不重复入库
    calls.clear()
    second = vault_mod.store_sensitive_fields(first)
    assert calls == []
    assert second["token"] == first["token"]


def test_is_sensitive_key_list():
    for key in ("password", "Password", "PASSWD", "pwd", "secret", "secret_key", "secretKey",
                "access_key", "accesskey", "token", "api_key", "apikey", "private_key",
                "credential", "credentials", "sasl_password", "dsn", "connection_string",
                "conn_str", "auth"):
        assert vault_mod.is_sensitive_key(key) is True, key
    for key in ("host", "port", "database", "url", "bucket", "collection", "topic", "username"):
        assert vault_mod.is_sensitive_key(key) is False, key


# ==================== mask_sensitive_fields（纯逻辑） ====================

def test_mask_sensitive_fields_keeps_readable_and_masks_sensitive():
    cfg = {
        "host": "db.internal",
        "port": 5432,
        "database": "rag",
        "url": "https://api.example.com/v1/items",
        "bucket": "knowledge-docs",
        "collection": "equipment_vectors",
        "dsn": "vault://cred/abcdef1234567890",
        "password": "p@ssword",
        "pwd": "abcd",
        "credentials": {"access_key": "AKIA12345678", "secret_key": "vault://cred/zzzzzzzzzz"},
        "params": {"page": "1"},
    }
    masked = vault_mod.mask_sensitive_fields(cfg)

    # 非敏感 key 保持可读
    assert masked["host"] == "db.internal"
    assert masked["port"] == 5432
    assert masked["database"] == "rag"
    assert masked["url"] == "https://api.example.com/v1/items"
    assert masked["bucket"] == "knowledge-docs"
    assert masked["collection"] == "equipment_vectors"
    assert masked["params"] == {"page": "1"}
    # 引用 → 掩码 + 「已加密」，不暴露完整 credential_id
    assert "已加密" in masked["dsn"]
    assert "abcdef1234567890" not in masked["dsn"]
    assert "已加密" in masked["credentials"]["secret_key"]
    # 普通敏感字符串 → 前2位 + **** + 后2位；≤4 → ****
    assert masked["password"] == "p@****rd"
    assert masked["pwd"] == "****"
    assert masked["credentials"]["access_key"] == "AK****78"
    # 原 dict 未被修改
    assert cfg["password"] == "p@ssword"
    assert cfg["dsn"] == "vault://cred/abcdef1234567890"


# ==================== 端点级：注册加密落库 / 列表脱敏回显 ====================

async def test_create_connector_encrypts_plaintext_and_no_echo(
    gov_admin_client, test_db, fake_vault_session
):
    """明文 DSN 提交 → 落库为 vault 引用、响应不含明文。"""
    plain_pwd = "pg-super-secret-pwd"
    dsn = f"mysql+pymysql://reader:{plain_pwd}@db.internal:3306/rag"
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "生产库加密",
        "connector_type": "mysql",
        "config": {
            "target_kb_id": str(uuid.uuid4()),
            "dsn": dsn,
            "sql": "SELECT 1",
            "host": "db.internal",
        },
    })
    assert resp.status_code == 200, resp.text
    body = resp.json()
    connector_id = body["data"]["id"]
    # 响应不含明文
    assert plain_pwd not in resp.text
    assert "已加密" in body["data"]["config"]["dsn"]

    row = (await test_db.execute(
        select(DataSourceConnector).where(DataSourceConnector.id == uuid.UUID(connector_id))
    )).scalar_one()
    # 落库为引用，且不含明文
    assert str(row.config["dsn"]).startswith(vault_mod.PREFIX)
    assert plain_pwd not in str(row.config)
    assert dsn not in str(row.config)
    # 非敏感字段原样落库
    assert row.config["sql"] == "SELECT 1"
    assert row.config["host"] == "db.internal"
    # 凭证已加密写入保险库
    creds = [o for o in fake_vault_session.objects if isinstance(o, VaultCredential)]
    assert len(creds) == 1
    assert vault_mod._vault_crypto.decrypt(creds[0].ciphertext) == dsn


async def test_list_connectors_masks_config(gov_admin_client, test_db, fake_vault_session):
    """列表返回的 config 已脱敏：敏感为掩码/引用，非敏感字段可读。"""
    plain_token = "tok-abcdef123456"
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "接口源",
        "connector_type": "http_api",
        "config": {
            "target_kb_id": str(uuid.uuid4()),
            "url": "https://api.example.com/v1/items",
            "auth_type": "bearer",
            "auth_config": {"token": plain_token},
        },
    })
    assert resp.status_code == 200, resp.text
    connector_id = resp.json()["data"]["id"]

    resp = await gov_admin_client.get("/api/v1/governance/connectors")
    assert resp.status_code == 200
    assert plain_token not in resp.text
    item = next(c for c in resp.json()["data"] if c["id"] == connector_id)
    cfg = item["config"]
    # 非敏感字段可读
    assert cfg["url"] == "https://api.example.com/v1/items"
    assert cfg["auth_type"] == "bearer"
    # 敏感字段已脱敏（引用形态）
    assert "已加密" in cfg["auth_config"]["token"]
    assert plain_token not in cfg["auth_config"]["token"]


# ==================== 端点级：配置样例 ====================

def _iter_kv(node):
    if isinstance(node, dict):
        for k, v in node.items():
            yield k, v
            if isinstance(v, dict | list):
                yield from _iter_kv(v)
    elif isinstance(node, list):
        for v in node:
            if isinstance(v, dict | list):
                yield from _iter_kv(v)


async def test_connector_samples_endpoint(gov_admin_client):
    resp = await gov_admin_client.get("/api/v1/governance/connectors/samples")
    assert resp.status_code == 200, resp.text
    types = resp.json()["data"]["types"]
    assert {t["connector_type"] for t in types} == set(CONNECTOR_REGISTRY)
    assert len(types) == 7

    has_sensitive = False
    for t in types:
        assert t["sample_config"], t["connector_type"]
        assert t["required_fields"], t["connector_type"]
        assert t["notes"], t["connector_type"]
        assert t["capabilities"], t["connector_type"]
        for k, v in _iter_kv(t["sample_config"]):
            # credentials 等敏感 key 可能是 dict，此时应继续下钻（子 key 由递归覆盖）
            if vault_mod.is_sensitive_key(k) and isinstance(v, str):
                has_sensitive = True
                assert v.startswith(vault_mod.PREFIX), (t["connector_type"], k)
    assert has_sensitive

    # 非敏感字段样例可读（未被占位成引用）
    by_type = {t["connector_type"]: t for t in types}
    assert by_type["http_api"]["sample_config"]["url"].startswith("https://")
    assert by_type["object_storage"]["sample_config"]["bucket"] == "knowledge-docs"
    assert by_type["kafka"]["sample_config"]["topic"] == "equipment-events"
    assert by_type["postgres"]["sample_config"]["sql"].startswith("SELECT")
    assert connector_samples()[0]["connector_type"] == "postgres"


# ==================== 回归：/test 仍把引用解析为明文 ====================

async def test_connector_test_resolves_credentials(
    gov_admin_client, test_db, fake_vault_session, monkeypatch
):
    """POST /connectors/{id}/test 传入的 config 应是已解析的明文（保留既有链路口径）。"""
    captured: dict = {}

    async def _fake_test(source_type, config):
        captured["source_type"] = source_type
        captured["config"] = config
        return {"status": "connected", "detail": "ok", "elapsed_ms": 1}

    monkeypatch.setattr(
        "app.rag.data_source_engine.data_source_engine.test", _fake_test)

    plain_pwd = "secret-pwd-123"
    dsn = f"mysql+pymysql://reader:{plain_pwd}@db.internal:3306/rag"
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "回归测试库",
        "connector_type": "mysql",
        "config": {"target_kb_id": str(uuid.uuid4()), "dsn": dsn, "sql": "SELECT 1"},
    })
    assert resp.status_code == 200, resp.text
    connector_id = resp.json()["data"]["id"]

    resp = await gov_admin_client.post(f"/api/v1/governance/connectors/{connector_id}/test")
    assert resp.status_code == 200, resp.text
    assert resp.json()["data"]["status"] == "connected"
    # 传给引擎的是明文（引用已解析），且非明文不落库
    assert captured["source_type"] == "mysql"
    assert captured["config"]["dsn"] == dsn
    assert not str(captured["config"]["dsn"]).startswith(vault_mod.PREFIX)


# ==================== H2-a：敏感键下的数组值 ====================

def test_store_sensitive_fields_encrypts_list_values(monkeypatch):
    """敏感键的值为 list 时，逐个字符串元素入库为引用（H2-a：不再跳过数组）。"""
    calls: list = []

    def _fake_store(value, secret_kind="generic", name=None, tenant_id=None):
        calls.append((value, secret_kind, tenant_id))
        return f"{vault_mod.PREFIX}c{len(calls)}"

    monkeypatch.setattr(vault_mod, "store_secret", _fake_store)
    cfg = {"tokens": ["a", "b"], "credentials": ["user", "pass"], "host": "h"}
    out = vault_mod.store_sensitive_fields(cfg, tenant_id="t1")

    assert out["host"] == "h"
    assert len(out["tokens"]) == 2
    assert all(v.startswith(vault_mod.PREFIX) for v in out["tokens"])
    assert all(v.startswith(vault_mod.PREFIX) for v in out["credentials"])
    # 每个数组元素都单独入库
    assert [c[0] for c in calls] == ["a", "b", "user", "pass"]
    # 原入参不被修改
    assert cfg["tokens"] == ["a", "b"]
    assert cfg["credentials"] == ["user", "pass"]


def test_mask_sensitive_fields_masks_list_values():
    """敏感键的值为 list 时逐个元素打码（H2-a：与加密侧对称）。"""
    cfg = {"tokens": ["abcdefgh", "xy"], "credentials": ["AKIA1234", "vault://cred/zzzzzzzz"]}
    masked = vault_mod.mask_sensitive_fields(cfg)
    assert "abcdefgh" not in str(masked)
    assert masked["tokens"][0] == "ab****gh"
    assert masked["tokens"][1] == "****"
    assert "已加密" in masked["credentials"][1]


# ==================== H2-b：白名单盲区键名 ====================

def test_h2b_keys_are_sensitive():
    for key in ("Authorization", "X-API-Key", "api-key", "X-Auth-Token", "auth_token", "bearer", "pass"):
        assert vault_mod.is_sensitive_key(key) is True, key
    # 普通字段不误伤
    for key in ("host", "port", "database", "bucket", "collection", "topic", "sql", "url",
                "method", "headers", "params", "result_path", "username"):
        assert vault_mod.is_sensitive_key(key) is False, key


def test_store_sensitive_fields_h2b_nested(monkeypatch):
    """headers.Authorization / headers.X-API-Key / auth_config.pass 均被加密（H2-b）。"""
    calls: list = []

    def _fake_store(value, secret_kind="generic", name=None, tenant_id=None):
        calls.append(value)
        return f"{vault_mod.PREFIX}c{len(calls)}"

    monkeypatch.setattr(vault_mod, "store_secret", _fake_store)
    cfg = {
        "headers": {"Authorization": "Bearer sk-xxx", "X-API-Key": "k"},
        "auth_config": {"pass": "p"},
        "url": "https://api.example.com",
    }
    out = vault_mod.store_sensitive_fields(cfg)

    assert out["url"] == "https://api.example.com"
    assert out["headers"]["Authorization"].startswith(vault_mod.PREFIX)
    assert out["headers"]["X-API-Key"].startswith(vault_mod.PREFIX)
    assert out["auth_config"]["pass"].startswith(vault_mod.PREFIX)
    assert calls == ["Bearer sk-xxx", "k", "p"]


def test_mask_sensitive_fields_h2b_nested():
    cfg = {
        "headers": {"Authorization": "Bearer sk-abcdefg", "X-API-Key": "secretkey1"},
        "auth_config": {"pass": "p@ss"},
        "url": "https://api.example.com",
    }
    masked = vault_mod.mask_sensitive_fields(cfg)
    assert masked["url"] == "https://api.example.com"
    assert "sk-abcdefg" not in str(masked)
    assert "secretkey1" not in str(masked)
    assert "p@ss" not in str(masked)


# ==================== M1：引用租户校验（越权使用防护） ====================

TENANT_A = uuid.UUID("00000000-0000-0000-0000-0000000000a1")
TENANT_B = uuid.UUID("00000000-0000-0000-0000-0000000000b2")


def _store_cred(tenant_id, plain: str = "pwd") -> tuple[str, str]:
    ref = vault_mod.store_secret(plain, secret_kind="password", tenant_id=tenant_id)
    return ref, ref[len(vault_mod.PREFIX):]


def test_get_secret_rejects_cross_tenant(fake_vault_session):
    """他租户引用 get_secret 返回 None；本租户/tenant_id=None 仍可解析。"""
    _ref, cid = _store_cred(TENANT_A, "tenantA-pwd")
    assert vault_mod.get_secret(cid, tenant_id=TENANT_A) == "tenantA-pwd"
    assert vault_mod.get_secret(cid, tenant_id=TENANT_B) is None
    assert vault_mod.get_secret(cid) == "tenantA-pwd"  # tenant_id=None 不做限制


def test_get_secret_allows_global_cred(fake_vault_session):
    """全局凭证（tenant_id=None）对任意租户可用。"""
    _ref, cid = _store_cred(None, "global-pwd")
    assert vault_mod.get_secret(cid, tenant_id=TENANT_B) == "global-pwd"


def test_resolve_credentials_rejects_cross_tenant(fake_vault_session):
    ref, _cid = _store_cred(TENANT_A, "tenantA-pwd")
    cfg = {"dsn": ref}
    assert vault_mod.resolve_credentials(cfg, tenant_id=TENANT_A)["dsn"] == "tenantA-pwd"
    assert vault_mod.resolve_credentials(cfg, tenant_id=TENANT_B)["dsn"] is None


def test_store_sensitive_fields_rejects_cross_tenant_ref(fake_vault_session):
    ref, _cid = _store_cred(TENANT_A, "tenantA-pwd")
    # 本租户引用允许（原样保留）
    out = vault_mod.store_sensitive_fields({"password": ref}, tenant_id=TENANT_A)
    assert out["password"] == ref
    # 他租户引用 → fail-closed 抛 ValueError
    with pytest.raises(ValueError):
        vault_mod.store_sensitive_fields({"password": ref}, tenant_id=TENANT_B)


def test_store_sensitive_fields_allows_global_ref(fake_vault_session):
    ref, _cid = _store_cred(None, "global-pwd")
    out = vault_mod.store_sensitive_fields({"password": ref}, tenant_id=TENANT_B)
    assert out["password"] == ref


# ==================== 端点级：/test detail 擦洗（H1） ====================

async def test_connector_test_detail_is_scrubbed(
    gov_admin_client, test_db, fake_vault_session, monkeypatch
):
    """mock test 返回含明文 DSN 的 detail → 响应已擦洗，不含明文密码（H1）。"""
    from app.rag.data_source_engine import data_source_engine

    plain_pwd = "ENDPOINT-PLAINTEXT-PWD"
    captured: dict = {}

    async def _fake_test(source_type, config):
        captured["config"] = config
        return {
            "status": "disconnected",
            "detail": f"连接失败: mysql+pymysql://reader:{plain_pwd}@db.internal:3306/rag",
            "elapsed_ms": 3,
        }

    monkeypatch.setattr(data_source_engine, "test", _fake_test)

    dsn = f"mysql+pymysql://reader:{plain_pwd}@db.internal:3306/rag"
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "端点擦洗库",
        "connector_type": "mysql",
        "config": {"target_kb_id": str(uuid.uuid4()), "dsn": dsn, "sql": "SELECT 1"},
    })
    assert resp.status_code == 200, resp.text
    connector_id = resp.json()["data"]["id"]

    resp = await gov_admin_client.post(f"/api/v1/governance/connectors/{connector_id}/test")
    assert resp.status_code == 200, resp.text
    assert plain_pwd not in resp.text
    assert "***" in resp.json()["data"]["detail"]


# ==================== 端点级：/syncs error 擦洗（M2） ====================

async def test_connector_syncs_error_is_scrubbed(gov_admin_client, test_db):
    """ConnectorSync.error 含明文 DSN 时，/syncs 回显前已擦洗（M2）。"""
    resp = await gov_admin_client.post("/api/v1/governance/connectors", json={
        "name": "同步错误擦洗库",
        "connector_type": "postgres",
        "config": {"sql": "SELECT 1", "target_kb_id": str(uuid.uuid4())},
    })
    assert resp.status_code == 200, resp.text
    connector_id = resp.json()["data"]["id"]

    plain_pwd = "SYNC-PLAINTEXT-PWD"
    test_db.add(ConnectorSync(
        connector_id=uuid.UUID(connector_id), status="failed", run_id="ing-x",
        error=f"执行失败: mysql+pymysql://u:{plain_pwd}@h/db",
    ))
    await test_db.flush()

    resp = await gov_admin_client.get(f"/api/v1/governance/connectors/{connector_id}/syncs")
    assert resp.status_code == 200, resp.text
    assert plain_pwd not in resp.text
    item = resp.json()["data"]["items"][0]
    assert "***" in item["error"]
