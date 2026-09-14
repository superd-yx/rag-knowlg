"""统一连接器能力抽象（P0-P3）：vault / 注册表 / 增量游标 单元测试"""
import uuid

import pytest

from app.governance import connectors as conn_mod
from app.governance.connectors import (
    CONNECTOR_REGISTRY,
    _compute_new_cursor,
    default_capabilities,
)
from app.governance.registry import (
    capabilities_of,
    normalize_item,
    registry_items,
    status_of,
)
from app.models.agent import AgentDataSource
from app.models.governance import DataSourceConnector
from app.services import vault as vault_mod


# ==================== vault（无 DB：加解密/脱敏/引用解析） ====================

def test_vault_crypto_roundtrip():
    plain = "postgres://user:secret@host:5432/db"
    enc = vault_mod._vault_crypto.encrypt(plain)
    assert enc != plain
    assert vault_mod._vault_crypto.decrypt(enc) == plain


def test_vault_plain_fallback():
    # 密钥不可用时应以 PLAIN 前缀保底，且可还原
    assert vault_mod._vault_crypto.decrypt("PLAIN:" + pytest.importorskip("base64").b64encode(b"abc").decode()) == "abc"


def test_vault_mask_config():
    cfg = {"sql": "SELECT 1", "token": "supersecret", "nested": {"password": "p@ss"}}
    masked = vault_mod.mask_config(cfg)
    assert "supersecret" not in str(masked)
    assert "p@ss" not in str(masked)
    # 原始 dict 不被修改（返回副本）
    assert cfg["token"] == "supersecret"


def test_vault_resolve_no_ref_is_noop():
    cfg = {"sql": "SELECT 1", "params": {"a": "b"}}
    resolved = vault_mod.resolve_credentials(cfg)
    assert resolved == cfg
    assert resolved is not cfg


def test_vault_is_ref_and_mask_ref():
    assert vault_mod.is_ref("vault://cred/abc") is True
    assert vault_mod.is_ref("postgres://...") is False
    masked = vault_mod.mask_value("vault://cred/0000000000000000")
    assert "已加密" in masked
    assert "0000000000000000" not in masked.replace("…", "") or len(masked) <= 20


# ==================== 注册表（纯逻辑） ====================

def test_capabilities_of_data_source():
    assert capabilities_of("data_source", object()) == ["query"]


def test_capabilities_of_connector_default():
    c = DataSourceConnector(connector_type="postgres", capabilities=[])
    assert set(capabilities_of("connector", c)) == {"ingest", "query"}


def test_capabilities_of_connector_explicit():
    c = DataSourceConnector(connector_type="object_storage", capabilities=["query", "ingest"])
    assert set(capabilities_of("connector", c)) == {"query", "ingest"}


def test_default_capabilities_by_type():
    assert set(default_capabilities("object_storage")) == {"ingest", "query"}
    assert default_capabilities("kafka") == ["ingest"]
    assert default_capabilities("postgres") == ["ingest"]
    assert default_capabilities("nope") == ["ingest"]


def test_registry_items_dedup_by_credential():
    c1 = DataSourceConnector(
        id=uuid.uuid4(), name="对象存储", connector_type="object_storage",
        capabilities=["ingest", "query"], credential_ref="vault://cred/abc",
    )
    ds = AgentDataSource(
        id=uuid.uuid4(), name="同源数据源", source_type="object_storage", config={},
    )
    ds.credential_ref = "vault://cred/abc"
    items = registry_items([("connector", c1), ("data_source", ds)])
    assert len(items) == 1
    # 能力归并：ingest + query
    assert set(items[0]["capabilities"]) == {"ingest", "query"}


def test_registry_items_capability_filter_shape():
    c = DataSourceConnector(
        id=uuid.uuid4(), name="Kafka", connector_type="kafka", capabilities=["ingest"],
    )
    items = registry_items([("connector", c)])
    assert {"query"} & set(items[0]["capabilities"]) == set()


def test_status_of_connector_uses_last_test():
    active = DataSourceConnector(connector_type="postgres", last_test_status="connected")
    assert status_of("connector", active) == "connected"
    disabled = DataSourceConnector(connector_type="postgres", enabled=False)
    assert status_of("connector", disabled) == "disabled"


# ==================== 增量游标（T6） ====================

def test_compute_cursor_offset():
    data = {"rows": [{"offset": 5}, {"offset": 9}, {"offset": 7}]}
    assert _compute_new_cursor(data, {"incremental": {"mode": "offset"}}, None) == 10
    data2 = {"rows": []}
    assert _compute_new_cursor(data2, {"incremental": {"mode": "offset"}}, "3") == "3"


def test_compute_cursor_watermark():
    data = {"rows": [{"ts": 100}, {"ts": 300}, {"ts": 200}]}
    cfg = {"incremental": {"mode": "watermark", "cursor_field": "ts"}}
    assert _compute_new_cursor(data, cfg, None) == "300"


def test_cursor_template_resolution():
    cfg = {"sql": "SELECT * FROM t WHERE id > {{cursor}}", "last_cursor": 42}
    resolved = conn_mod._resolve_cursor_template(dict(cfg), 42)
    assert "WHERE id > 42" in resolved["sql"]


def test_new_types_registered():
    for t in ("object_storage", "vector_db", "kafka", "dw_http"):
        assert t in CONNECTOR_REGISTRY