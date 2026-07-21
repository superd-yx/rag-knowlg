"""
管理 API：用户管理、系统设置、审计日志
"""
import uuid
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from app.core.database import get_db
from app.core.security import get_current_user, hash_password, PermissionChecker
from app.models.user import User
from app.models.analytics import AuditLog
from app.schemas import UserCreate, UserResponse, ApiResponse

router = APIRouter()


# ==================== 用户管理 ====================

@router.get("/users", response_model=ApiResponse)
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    role: Optional[str] = None,
    status: Optional[str] = None,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取用户列表"""
    query = select(User)
    count_query = select(func.count()).select_from(User)

    if role:
        query = query.where(User.role == role)
        count_query = count_query.where(User.role == role)
    if status:
        query = query.where(User.status == status)
        count_query = count_query.where(User.status == status)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(User.created_at.desc())
    )
    users = result.scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(u.id),
            "username": u.username,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "display_name": u.display_name,
            "employee_no": u.employee_no,
            "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            "created_at": u.created_at.isoformat() if u.created_at else None,
        } for u in users],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/users", response_model=ApiResponse)
async def create_user(
    data: UserCreate,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """创建用户"""
    result = await db.execute(select(User).where(User.username == data.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="用户名已存在")

    user = User(
        username=data.username,
        email=data.email,
        hashed_password=hash_password(data.password),
        role=data.role,
        employee_no=data.employee_no,
    )
    db.add(user)
    await db.flush()
    return ApiResponse(message="用户创建成功", data={"user_id": str(user.id)})


@router.get("/users/simple", response_model=ApiResponse)
async def list_users_simple(
    keyword: Optional[str] = Query(None, description="模糊搜索 username/display_name/employee_no"),
    role: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["knowledge:view"])),  # 权限放宽到 knowledge:view，供 KB 成员管理使用
    db: AsyncSession = Depends(get_db),
):
    """简化用户列表（供转审/KB成员管理搜索用户），权限放宽到 knowledge:view"""
    query = select(User).where(User.status == "active")
    if keyword:
        query = query.where(
            or_(
                User.username.ilike(f"%{keyword}%"),
                User.display_name.ilike(f"%{keyword}%"),
                User.employee_no.ilike(f"%{keyword}%"),
            )
        )
    if role:
        query = query.where(User.role == role)
    query = query.limit(limit)
    result = await db.execute(query)
    users = result.scalars().all()
    return ApiResponse(data=[{
        "id": str(u.id),
        "username": u.username,
        "employee_no": u.employee_no,
        "display_name": u.display_name,
        "role": u.role,
    } for u in users])


@router.put("/users/{user_id}", response_model=ApiResponse)
async def update_user(
    user_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """更新用户"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    for key, value in data.items():
        if key == "password":
            setattr(user, "hashed_password", hash_password(value))
        elif hasattr(user, key):
            setattr(user, key, value)
    await db.flush()
    return ApiResponse(message="用户更新成功")


@router.delete("/users/{user_id}", response_model=ApiResponse)
async def delete_user(
    user_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """删除用户"""
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    await db.delete(user)
    return ApiResponse(message="用户已删除")


# ==================== 角色管理 ====================

@router.get("/roles", response_model=ApiResponse)
async def list_roles(current_user: dict = Depends(PermissionChecker(["user:manage"]))):  # S-3: 管理接口强制授权
    """获取角色列表（含权限/角色中文说明）"""
    from app.core.security import ROLE_PERMISSIONS, PERMISSION_LABELS, ROLE_LABELS
    return ApiResponse(data=[
        {
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "permissions": perms,
            "permissions_label": [PERMISSION_LABELS.get(p, p) for p in perms],
        }
        for role, perms in ROLE_PERMISSIONS.items()
    ])


# ==================== 审计日志 ====================

@router.get("/audit-logs", response_model=ApiResponse)
async def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    action: Optional[str] = None,
    current_user: dict = Depends(PermissionChecker(["audit:view"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取审计日志"""
    query = select(AuditLog)
    count_query = select(func.count()).select_from(AuditLog)

    if action:
        query = query.where(AuditLog.action == action)
        count_query = count_query.where(AuditLog.action == action)

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    logs = result.scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(log.id),
            "user_id": str(log.user_id) if log.user_id else None,
            "action": log.action,
            "resource_type": log.resource_type,
            "resource_id": str(log.resource_id) if log.resource_id else None,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        } for log in logs],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 系统设置 ====================

@router.get("/settings", response_model=ApiResponse)
async def get_settings(current_user: dict = Depends(PermissionChecker(["system:config"]))):  # S-3: 管理接口强制授权
    """获取系统配置"""
    return ApiResponse(data={
        "app_name": "制造业知识库Agent",
        "version": "1.0.0",
        "max_upload_size": "50MB",
        "allowed_extensions": ["pdf", "docx", "doc", "xlsx", "xls", "txt", "csv", "png", "jpg", "jpeg"],
    })


@router.put("/settings", response_model=ApiResponse)
async def update_settings(
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
):
    """更新系统配置"""
    return ApiResponse(message="配置更新成功", data=data)


# ==================== 租户管理 ====================

@router.get("/tenants", response_model=ApiResponse)
async def list_tenants(
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取租户列表（含语义缓存阈值配置）"""
    from app.models.user import Tenant
    result = await db.execute(select(Tenant).order_by(Tenant.created_at.desc()))
    tenants = result.scalars().all()
    return ApiResponse(data=[{
        "id": str(t.id),
        "name": t.name,
        "code": t.code,
        "status": t.status,
        "semantic_cache_threshold": t.semantic_cache_threshold,  # A3: NULL 表示用全局默认
        "created_at": t.created_at.isoformat() if t.created_at else None,
    } for t in tenants])


@router.put("/tenants/{tenant_id}", response_model=ApiResponse)
async def update_tenant(
    tenant_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """更新租户配置

    A3: 支持 semantic_cache_threshold 字段更新（NULL 表示用全局默认 settings.SEMANTIC_CACHE_THRESHOLD）
    允许的取值范围：0.0 ~ 1.0，建议 0.85 ~ 0.99
    更新后自动失效 Redis 中的租户阈值缓存（key: tenant:cache_threshold:{tid}），下次请求重新加载
    """
    from app.models.user import Tenant
    from app.core.security import get_redis

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    # A3: 仅允许更新 semantic_cache_threshold 字段（白名单）
    if "semantic_cache_threshold" in data:
        threshold = data["semantic_cache_threshold"]
        if threshold is not None:
            try:
                threshold = float(threshold)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="semantic_cache_threshold 必须为数字或 null")
            if not (0.0 <= threshold <= 1.0):
                raise HTTPException(status_code=400, detail="semantic_cache_threshold 取值范围 0.0~1.0")
        tenant.semantic_cache_threshold = threshold

    await db.flush()

    # 失效 Redis 中的租户阈值缓存，下次请求重新加载
    try:
        redis = await get_redis()
        await redis.delete(f"tenant:cache_threshold:{tenant_id}")
    except Exception:
        pass  # Redis 失败不影响 DB 更新

    return ApiResponse(message="租户配置更新成功", data={
        "id": str(tenant.id),
        "semantic_cache_threshold": tenant.semantic_cache_threshold,
    })