"""core/redaction.scrub_secrets 凭证擦洗单测（H1/H3/M2/L1 安全加固）

覆盖：DSN 带密码 / key=value / Authorization 头 / 独立 Bearer / vault 引用 /
幂等性 / 不误伤无关文本（host/port/普通 SQL）。
"""
from app.core.redaction import scrub_mapping, scrub_secrets


def test_scrub_dsn_password():
    out = scrub_secrets("mysql+pymysql://reader:PLAINTEXT@db.internal:3306/rag")
    assert "PLAINTEXT" not in out
    assert out == "mysql+pymysql://reader:***@db.internal:3306/rag"


def test_scrub_url_without_password_unchanged():
    assert scrub_secrets("https://api.example.com/v1/items") == "https://api.example.com/v1/items"
    assert scrub_secrets("postgres://user@host:5432/db") == "postgres://user@host:5432/db"


def test_scrub_kv_password_keeps_other_fields():
    out = scrub_secrets("连接失败 password=SuperSecret123 host=db.internal")
    assert "SuperSecret123" not in out
    assert "password=***" in out
    assert "host=db.internal" in out


def test_scrub_kv_colon_and_variants():
    assert scrub_secrets("dsn: postgres://u:p@h/db") == "dsn: ***"
    assert scrub_secrets("api_key=abcd") == "api_key=***"
    assert scrub_secrets("X-API-Key: kkkkk") == "X-API-Key: ***"
    assert scrub_secrets("pass=p") == "pass=***"


def test_scrub_authorization_header():
    assert scrub_secrets("Authorization: Bearer sk-abcdefghijklmn") == "Authorization: Bearer ***"
    assert scrub_secrets("Authorization: Basic dXNlcjpwYXNz") == "Authorization: Basic ***"


def test_scrub_standalone_bearer():
    assert scrub_secrets("token Bearer sk-abcdefghijklmnop") == "token Bearer ***"
    # 短 token（<8）不处理，避免误伤普通文本
    assert scrub_secrets("Bearer abc") == "Bearer abc"


def test_scrub_vault_ref():
    out = scrub_secrets("ref=vault://cred/12345678-1234-1234-1234-123456789abc")
    assert "12345678-1234-1234-1234-123456789abc" not in out
    assert "已加密" in out


def test_scrub_idempotent():
    samples = [
        "mysql+pymysql://reader:PLAINTEXT@db.internal:3306/rag",
        "password=SuperSecret123",
        "Authorization: Bearer sk-abcdefghijklmn",
        "Authorization: Basic dXNlcjpwYXNz",
        "Bearer sk-abcdefghijklmnop",
        "vault://cred/12345678-1234-1234-1234-123456789abc",
        "dsn=postgres://u:p@h:5432/db",
        "Cannot parse URL: postgresql://u:secret@host:5432/db",
    ]
    for s in samples:
        once = scrub_secrets(s)
        assert scrub_secrets(once) == once, s


def test_scrub_keeps_unrelated_text():
    plain = "host=db.internal port=5432 database=rag SELECT id, name FROM t WHERE created_at > '2026-01-01'"
    assert scrub_secrets(plain) == plain


def test_scrub_exception_and_none():
    out = scrub_secrets(ValueError("bad dsn mysql+pymysql://u:SECRETPW@h/db"))
    assert "SECRETPW" not in out
    assert "***" in out
    assert scrub_secrets(None) == ""


def test_scrub_mapping_recursive():
    out = scrub_mapping({"a": "pwd=abcd", "b": {"c": "Bearer sk-abcdefgh"}, "n": 5, "ok": "host=h"})
    assert out["a"] == "pwd=***"
    assert out["b"]["c"] == "Bearer ***"
    assert out["n"] == 5
    assert out["ok"] == "host=h"
