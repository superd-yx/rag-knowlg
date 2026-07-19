"""core/config.py 单元测试

覆盖：
- Settings 默认值加载（关键配置项）
- A6 新增 SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES 配置项
- 语义缓存配置项完整性
- CORS_ALLOWED_ORIGINS 解析为列表
- secrets_check 弱密钥抛 SystemExit
"""
import pytest

from app.core.config import settings


def test_settings_default_values():
    """关键配置项默认值正确"""
    assert settings.APP_NAME  # 非空
    assert settings.ACCESS_TOKEN_EXPIRE_MINUTES > 0
    assert settings.REFRESH_TOKEN_EXPIRE_DAYS > 0
    assert settings.JWT_ALGORITHM == "HS256"
    assert settings.JWT_SECRET_KEY  # 必须配置


def test_semantic_cache_config_completeness():
    """A3/A6: 语义缓存配置项完整"""
    assert hasattr(settings, "CHAT_ANSWER_CACHE_ENABLED")
    assert hasattr(settings, "CHAT_ANSWER_CACHE_TTL")
    assert hasattr(settings, "SEMANTIC_CACHE_ENABLED")
    assert hasattr(settings, "SEMANTIC_CACHE_THRESHOLD")
    assert hasattr(settings, "SEMANTIC_CACHE_MAX_ENTRIES")
    # A6 新增
    assert hasattr(settings, "SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES")
    assert settings.SEMANTIC_CACHE_THRESHOLD == 0.95
    assert settings.SEMANTIC_CACHE_MAX_ENTRIES == 10000
    assert settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES == 20000
    # 全局配额应大于单 fingerprint 配额
    assert settings.SEMANTIC_CACHE_GLOBAL_MAX_ENTRIES > settings.SEMANTIC_CACHE_MAX_ENTRIES


def test_cors_allowed_origins_is_list():
    """CORS_ALLOWED_ORIGINS 解析为 list"""
    cors = settings.CORS_ALLOWED_ORIGINS
    assert isinstance(cors, (list, tuple)), f"CORS_ALLOWED_ORIGINS 应为 list，实际为 {type(cors)}"
    # 不应包含 "*"（与 allow_credentials=True 冲突）
    if cors:
        assert "*" not in cors, "CORS_ALLOWED_ORIGINS 不应包含通配符 *"


def test_validate_secrets_rejects_weak_keys(monkeypatch):
    """secrets_check.validate_secrets 对弱密钥抛 SystemExit"""
    from app.core import secrets_check

    # 用 monkeypatch 替换关键密钥为默认占位符
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "change-me-in-production")
    monkeypatch.setattr(settings, "ENCRYPTION_KEY", "change-me-32-bytes-key-here-!!")
    monkeypatch.setattr(settings, "DB_PASSWORD", "")
    monkeypatch.setattr(settings, "MINIO_SECRET_KEY", "minioadmin")
    monkeypatch.setattr(settings, "ELASTIC_PASSWORD", "")

    with pytest.raises(SystemExit) as exc_info:
        secrets_check.validate_secrets()
    assert "密钥校验失败" in str(exc_info.value) or "validation failed" in str(exc_info.value)


def test_validate_secrets_accepts_strong_keys(monkeypatch):
    """secrets_check.validate_secrets 对强密钥正常通过"""
    from app.core import secrets_check

    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "strong-jwt-secret-key-32-bytes-or-more")
    monkeypatch.setattr(settings, "ENCRYPTION_KEY", "strong-encryption-key-32-bytes-or-more")
    monkeypatch.setattr(settings, "DB_PASSWORD", "strong-db-password")
    monkeypatch.setattr(settings, "MINIO_SECRET_KEY", "strong-minio-secret")
    monkeypatch.setattr(settings, "ELASTIC_PASSWORD", "strong-es-password")

    # 不抛异常即通过
    secrets_check.validate_secrets()
