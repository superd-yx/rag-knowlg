"""
安全认证模块：JWT Token、密码哈希、权限校验
"""
from datetime import datetime, timedelta, timezone
from typing import Optional, List
from jose import JWTError, jwt
from passlib.context import CryptContext
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access"})
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh"})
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
    return {"user_id": user_id, "tenant_id": payload.get("tenant_id"), "role": payload.get("role")}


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