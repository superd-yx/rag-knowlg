"""
系统/租户配置三级回落取值服务

统一取值规则：租户配置(tenant_configs) → 全局DB配置(system_configs) → settings 环境变量默认。
业务侧（上传大小、自动审批等）通过本服务取值，不再直接读 settings 静态默认，从而让
"全局默认 + 租户覆盖"真正生效。
"""
import re
import uuid
from typing import Optional

from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select

from app.core.config import settings
from app.core.database import async_session_factory


def _parse_mb(value) -> int:
    """将 "<N>MB" / "100" / 100 解析为 MB 整数；无法解析返回 None"""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return int(value)
    s = str(value).strip().upper()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(MB|M)?", s)
    if m:
        return int(float(m.group(1)))
    return None


async def _fetch_tenant_cfg(tenant_id: Optional[uuid.UUID]) -> Optional[dict]:
    """读租户配置 dict；无租户或不存在返回 None"""
    if not tenant_id:
        return None
    from app.models.tenant_config import TenantConfig
    async with async_session_factory() as db:
        row = (await db.execute(select(TenantConfig).where(TenantConfig.tenant_id == tenant_id))).scalar_one_or_none()
        return row.config if row and row.config else {}


async def _fetch_global_cfg() -> Optional[dict]:
    """读全局 system_configs 配置 dict"""
    from app.models.system_config import SystemConfig
    async with async_session_factory() as db:
        row = (await db.execute(select(SystemConfig).where(SystemConfig.id == "global"))).scalar_one_or_none()
        return row.config if row and row.config else None


async def get_upload_limit_bytes(tenant_id: Optional[uuid.UUID] = None) -> int:
    """获取生效的上传大小字节上限

    优先级：租户 max_upload_size_mb → 全局 max_upload_size → settings.MAX_UPLOAD_SIZE
    """
    if tenant_id:
        tcfg = await _fetch_tenant_cfg(tenant_id)
        if tcfg:
            mb = _parse_mb(tcfg.get("max_upload_size_mb"))
            if mb and mb > 0:
                return mb * 1024 * 1024
    gcfg = await _fetch_global_cfg()
    if gcfg:
        mb = _parse_mb(gcfg.get("max_upload_size"))
        if mb and mb > 0:
            return mb * 1024 * 1024
    return int(settings.MAX_UPLOAD_SIZE)


async def get_auto_approve_default(tenant_id: Optional[uuid.UUID] = None) -> bool:
    """获取生效的自动审批默认开关

    优先级：租户 auto_approve_enabled → 全局 auto_approve_enabled → False
    """
    if tenant_id:
        tcfg = await _fetch_tenant_cfg(tenant_id)
        if tcfg and isinstance(tcfg.get("auto_approve_enabled"), bool):
            return tcfg["auto_approve_enabled"]
    gcfg = await _fetch_global_cfg()
    if gcfg and isinstance(gcfg.get("auto_approve_enabled"), bool):
        return gcfg["auto_approve_enabled"]
    return False


async def get_session_timeout(tenant_id: Optional[uuid.UUID] = None) -> int:
    """获取生效的会话超时（秒）

    优先级：租户 session_timeout_seconds → 全局 session_timeout → 默认 3600
    """
    if tenant_id:
        tcfg = await _fetch_tenant_cfg(tenant_id)
        if tcfg and isinstance(tcfg.get("session_timeout_seconds"), (int, float)):
            return int(tcfg["session_timeout_seconds"])
    gcfg = await _fetch_global_cfg()
    if gcfg and isinstance(gcfg.get("session_timeout"), (int, float)):
        return int(gcfg["session_timeout"])
    return 3600