"""Celery worker 同步 DB 会话工具

Celery worker 是同步进程，无法直接使用 app.core.database 的 async_session_factory。
此处基于 settings.DATABASE_URL 构建同步 engine：
  - postgresql+asyncpg:// -> postgresql+psycopg2://
  - sqlite+aiosqlite://    -> sqlite:///
"""
from contextlib import contextmanager

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker, Session

from app.core.config import settings


def _get_sync_url() -> str:
    url = settings.DATABASE_URL
    if url.startswith("postgresql+asyncpg://"):
        return url.replace("postgresql+asyncpg://", "postgresql+psycopg2://", 1)
    if url.startswith("sqlite+aiosqlite://"):
        return url.replace("sqlite+aiosqlite://", "sqlite:///", 1)
    return url


_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
_engine_kwargs = {"echo": False, "future": True}
if not _is_sqlite:
    _engine_kwargs.update({"pool_size": 10, "max_overflow": 5, "pool_pre_ping": True})

sync_engine = create_engine(_get_sync_url(), **_engine_kwargs)
SyncSessionLocal = sessionmaker(
    bind=sync_engine, class_=Session, expire_on_commit=False, future=True
)


@contextmanager
def sync_session_scope() -> Session:
    """同步事务上下文：自动 commit/rollback/close"""
    session = SyncSessionLocal()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
