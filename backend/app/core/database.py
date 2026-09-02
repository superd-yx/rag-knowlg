"""
数据库连接管理
"""
import os

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings
from app.core.logging import logger

# SQLite 不支持的参数
is_sqlite = settings.DATABASE_URL.startswith("sqlite")
engine_kwargs = {"echo": settings.DEBUG}
if not is_sqlite:
    engine_kwargs.update({"pool_size": 20, "max_overflow": 10, "pool_pre_ping": True})

# 确保 data 目录存在
if is_sqlite:
    db_path = settings.DATABASE_URL.replace("sqlite+aiosqlite:///", "")
    os.makedirs(os.path.dirname(db_path) or ".", exist_ok=True)

engine = create_async_engine(settings.DATABASE_URL, **engine_kwargs)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:
    async with async_session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


async def init_db():
    """初始化数据库 schema (S-相关: 使用 Alembic 迁移替代 create_all)

    生产环境通过 alembic upgrade head 管理 schema；
    DEBUG 且为 SQLite 时回退到 create_all 便于本地开发。
    """
    if settings.DEBUG and settings.DATABASE_URL.startswith("sqlite"):
        # 本地开发 SQLite 回退
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        logger.info("SQLite 开发模式：使用 create_all 初始化表")
        return

    # 生产环境：执行 Alembic 迁移
    import subprocess
    import sys
    backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    # migrations 目录在 backend/ 下，alembic.ini 在 backend/ 下
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=backend_dir,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        logger.error(f"Alembic 迁移失败: {result.stderr}")
        raise RuntimeError(f"数据库迁移失败: {result.stderr}")
    logger.info(f"Alembic 迁移完成: {result.stdout}")
