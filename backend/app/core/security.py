"""
安全认证模块：JWT Token、密码哈希、权限校验
"""
import re
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from app.core.config import settings
from app.core.logging import logger

# S-10: Redis 黑名单/锁定依赖, 容错导入以保证缺少 redis 库时模块仍可 import
try:
    import redis.asyncio as redis_async
except ImportError:  # pragma: no cover
    redis_async = None

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

# S-10 / S-9: 懒加载的异步 Redis 客户端
_redis_client = None


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access", "jti": str(uuid.uuid4())})  # S-10: 加 jti 以支持黑名单
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh", "jti": str(uuid.uuid4())})  # S-10: 加 jti 以支持黑名单
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的认证令牌")


async def get_current_user(token: str = Depends(oauth2_scheme)) -> dict:
    payload = decode_token(token)
    if payload.get("type") != "access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的令牌类型")
    user_id = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌中缺少用户信息")

    # S-10: 校验令牌是否已加入黑名单 (登出后失效)
    # 安全策略: 失败-关闭 (fail-closed)。若 Redis 不可用导致校验异常, 直接拒绝认证,
    # 避免在依赖服务降级时放过已注销令牌。
    jti = payload.get("jti")
    if jti:
        try:
            if await is_token_blacklisted(jti):
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="令牌已失效")
        except HTTPException:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[安全] 令牌黑名单校验异常, 失败-关闭拒绝认证: {exc}")
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="认证服务不可用")

    return {"user_id": user_id, "tenant_id": payload.get("tenant_id"), "role": payload.get("role")}


# ========== S-9 / S-10: Redis 安全辅助函数 ==========
async def get_redis():
    """S-10: 懒加载的异步 Redis 客户端, 供黑名单/登录锁定使用"""
    global _redis_client
    if redis_async is None:  # pragma: no cover
        raise RuntimeError("redis 库未安装, 无法使用黑名单/账号锁定功能")
    if _redis_client is None:
        _redis_client = redis_async.from_url(settings.REDIS_URL, decode_responses=True)
    return _redis_client


def validate_password_strength(password: str) -> None:
    """
    S-9: 密码强度校验。
    - 长度 >= settings.PASSWORD_MIN_LENGTH
    - 必须同时包含字母与数字
    不满足则抛 422。
    """
    if not isinstance(password, str) or len(password) < settings.PASSWORD_MIN_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"密码长度不足, 至少需要 {settings.PASSWORD_MIN_LENGTH} 个字符",
        )
    if not re.search(r"[A-Za-z]", password) or not re.search(r"[0-9]", password):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="密码必须同时包含字母和数字",
        )


async def check_account_lockout(username: str) -> None:
    """S-9: 登录前检查账号锁定状态, 失败次数达上限则拒绝登录"""
    redis = await get_redis()
    key = f"login_fail:{username}"
    count = await redis.get(key)
    if count is not None and int(count) >= settings.LOGIN_MAX_FAILURES:
        raise HTTPException(
            status_code=423,
            detail="账号已锁定，请稍后再试",
        )


async def record_login_failure(username: str) -> None:
    """S-9: 记录一次登录失败, 首次失败时设置 TTL 锁定窗口"""
    redis = await get_redis()
    key = f"login_fail:{username}"
    pipe = redis.pipeline()
    pipe.incr(key)
    pipe.expire(key, settings.LOGIN_LOCK_MINUTES * 60)
    await pipe.execute()


async def clear_login_failures(username: str) -> None:
    """S-9: 登录成功后清除失败计数"""
    redis = await get_redis()
    await redis.delete(f"login_fail:{username}")


async def blacklist_token(jti: str, exp: int) -> None:
    """S-10: 将令牌 jti 加入黑名单, TTL = exp - now; 若已过期则跳过"""
    if not jti or not exp:
        return
    now = int(time.time())
    ttl = exp - now
    if ttl <= 0:
        return  # 令牌已过期, 无需加入黑名单
    redis = await get_redis()
    await redis.set(f"jwt_blacklist:{jti}", "1", ex=ttl)


async def is_token_blacklisted(jti: str) -> bool:
    """S-10: 判断令牌 jti 是否在黑名单中"""
    if not jti:
        return False
    redis = await get_redis()
    return bool(await redis.exists(f"jwt_blacklist:{jti}"))


class PermissionChecker:
    """权限校验器"""

    def __init__(self, required_permissions: List[str]):
        self.required_permissions = required_permissions

    async def __call__(self, current_user: dict = Depends(get_current_user)):
        # 简化实现：基于角色校验
        role = current_user.get("role", "viewer")
        role_permissions = ROLE_PERMISSIONS.get(role, [])
        for perm in self.required_permissions:
            if perm not in role_permissions:
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"权限不足: {perm}")
        return current_user


# 角色权限映射
ROLE_PERMISSIONS = {
    "super_admin": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "chat:export",
        "user:manage", "system:config", "audit:view", "analytics:view",
    ],
    "admin": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "chat:export",
        "user:manage", "audit:view", "analytics:view",
    ],
    "knowledge_manager": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "analytics:view",
    ],
    "approver": [
        "knowledge:view", "knowledge:approve",
        "chat:use",
    ],
    "editor": [
        "knowledge:view", "knowledge:create", "knowledge:edit",
        "chat:use",
    ],
    "viewer": [
        "knowledge:view",
        "chat:use",
    ],
    "api_user": [
        "knowledge:view",
        "chat:use",
    ],
}