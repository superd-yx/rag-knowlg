"""
生产环境密钥校验 (S-2: 防止默认/弱密钥启动)
Security: reject startup if critical secrets are missing or default placeholders.

调用方式 (建议在 main.py lifespan 中执行):
    from app.core.secrets_check import validate_secrets
    validate_secrets()

设计原则:
- 对 5 个关键密钥 (JWT_SECRET_KEY / ENCRYPTION_KEY / DB_PASSWORD / MINIO_SECRET_KEY / ELASTIC_PASSWORD)
  无论 DEBUG 是否为 True, 一旦缺失或为默认占位值即硬失败 (raise SystemExit)。
  这是按安全最佳实践 S-2 要求: 开发态可暂时弱, 但生产关键密钥绝不能用占位值启动。
"""
from urllib.parse import urlparse, unquote

from app.core.config import settings
from app.core.logging import logger


# 关键密钥的禁用值 (默认占位符), 出现这些值表示用户未替换默认配置
DEFAULT_PLACEHOLDERS: dict[str, set[str]] = {
    "JWT_SECRET_KEY": {"", "change-me-in-production", "your-secret-key-change-in-production"},
    "ENCRYPTION_KEY": {
        "",
        "change-me-32-bytes-key-here-!!",
        "your-32-byte-encryption-key-here",
    },
    "DB_PASSWORD": {"", "rag_password"},
    "MINIO_SECRET_KEY": {"", "minioadmin"},
    "ELASTIC_PASSWORD": {""},
}

# 各密钥最小长度要求
MIN_LENGTHS: dict[str, int] = {
    "JWT_SECRET_KEY": 32,
    "ENCRYPTION_KEY": 32,
}


def _parse_password_from_database_url(url: str) -> str:
    """
    从 DATABASE_URL 中解析密码段。
    支持 postgresql+asyncpg://user:password@host:port/db 这种格式。
    密码中可能包含 URL 编码字符, 使用 unquote 还原。
    """
    if not url:
        return ""
    try:
        parsed = urlparse(url)
        # urlparse: userinfo 形如 "user:password"
        if parsed.password is None:
            return ""
        return unquote(parsed.password)
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[安全] 解析 DATABASE_URL 密码失败: {exc}")
        return ""


def _check_secret(
    name: str,
    value: str,
    failures: list[str],
) -> None:
    """
    检查单个密钥是否符合要求:
    - 不能为空或默认占位符
    - 若有最小长度要求, 长度需 >= 该值
    """
    forbidden = DEFAULT_PLACEHOLDERS.get(name, set())
    if value in forbidden:
        failures.append(
            f"{name} 不能为空或使用默认占位值 (forbidden={sorted(v for v in forbidden if v)}) "
            f"/ {name} must not be empty or a default placeholder"
        )
        return
    min_len = MIN_LENGTHS.get(name)
    if min_len is not None and len(value) < min_len:
        failures.append(
            f"{name} 长度不足, 需 >= {min_len} 字符 (当前 {len(value)}) "
            f"/ {name} too short, requires >= {min_len} chars"
        )


def validate_secrets() -> None:
    """
    校验生产环境关键密钥配置。
    任何一项不通过都会以 SystemExit 退出进程, 防止以弱配置启动服务。

    注意: 按 S-2 安全要求, 这里对 5 个关键密钥始终硬失败, 不受 DEBUG 影响。
    """
    failures: list[str] = []

    # 1. JWT_SECRET_KEY
    _check_secret("JWT_SECRET_KEY", settings.JWT_SECRET_KEY, failures)

    # 2. ENCRYPTION_KEY
    _check_secret("ENCRYPTION_KEY", settings.ENCRYPTION_KEY, failures)

    # 3. DB_PASSWORD: 优先使用显式配置的 DB_PASSWORD; 若为空则回退到从 DATABASE_URL 解析
    db_password = settings.DB_PASSWORD
    if not db_password:
        db_password = _parse_password_from_database_url(settings.DATABASE_URL)
        if db_password:
            logger.info("[安全] DB_PASSWORD 为空, 已从 DATABASE_URL 解析得到密码用于校验")
    _check_secret("DB_PASSWORD", db_password, failures)

    # 4. MINIO_SECRET_KEY
    _check_secret("MINIO_SECRET_KEY", settings.MINIO_SECRET_KEY, failures)

    # 5. ELASTIC_PASSWORD
    _check_secret("ELASTIC_PASSWORD", settings.ELASTIC_PASSWORD, failures)

    if failures:
        logger.error("=" * 60)
        logger.error("[安全] 生产环境密钥校验失败, 以下密钥未通过校验:")
        for item in failures:
            logger.error(f"  - {item}")
        logger.error("请检查 .env 配置文件并替换所有 [必填-生产必须替换] 项。")
        logger.error("=" * 60)
        raise SystemExit(
            "生产环境密钥校验失败, 拒绝启动 (Production secrets validation failed, refusing to start). "
            "请检查 .env 中的密钥配置。"
        )

    logger.info("[安全] 密钥校验通过 (Secrets validation passed)")


if __name__ == "__main__":
    # 支持直接 `python -m app.core.secrets_check` 单独执行校验
    validate_secrets()
