"""
管理 API：用户管理、系统设置、审计日志
"""
import uuid
from datetime import datetime
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, or_
from app.core.database import get_db
from app.core.security import get_current_user, hash_password, PermissionChecker
from app.models.user import User
from app.models.analytics import AuditLog
from app.schemas import UserCreate, UserResponse, ApiResponse, to_utc_iso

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
            "last_login_at": to_utc_iso(u.last_login_at),
            "created_at": to_utc_iso(u.created_at),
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
            "created_at": to_utc_iso(log.created_at),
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
        "app_name": "企业知识库Agent",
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
        "created_at": to_utc_iso(t.created_at),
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


# ==================== 对话配置：热门问题 ====================

def _resolve_tenant_id(current_user: dict) -> Optional[uuid.UUID]:
    """super_admin 走全局视角（None）；其他用户取 tenant_id"""
    if current_user.get("role") == "super_admin":
        return None
    tid = current_user.get("tenant_id")
    return uuid.UUID(tid) if tid else None


@router.get("/chat-config/hot-questions", response_model=ApiResponse)
async def get_hot_questions_config(
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取热门问题配置

    返回：
    - strategy: 当前策略 (manual / auto)
    - manual: 手动配置列表（最多 6 条，DB 无数据时返回硬编码默认）
    - auto: 自动统计列表（按 ask_count 降序，可能为空）
    - default_strategy: 默认策略
    """
    from app.services.hot_questions import list_admin_config
    tenant_id = _resolve_tenant_id(current_user)
    data = await list_admin_config(db, tenant_id)
    return ApiResponse(data=data)


@router.put("/chat-config/hot-questions", response_model=ApiResponse)
async def update_hot_questions_config(
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """更新热门问题配置

    请求体：
    {
        "strategy": "manual" | "auto",       # 可选，切换策略
        "manual_questions": [                # 可选，手动配置模式下的问题列表（覆盖）
            {"question": "...", "category": "...", "role_scope": []},
            ...
        ]
    }

    行为：
    - 仅传 strategy：切换策略，不动 manual 数据
    - 仅传 manual_questions：覆盖手动配置（必须 strategy=manual 才会展示）
    - 同时传：先覆盖 manual，再切换策略
    - 任意写操作都会清空 Redis 结果缓存，下次请求重新加载
    """
    from app.services.hot_questions import set_strategy, replace_manual_config, invalidate_cache

    tenant_id = _resolve_tenant_id(current_user)
    strategy = data.get("strategy")
    manual_questions = data.get("manual_questions")

    if strategy is None and manual_questions is None:
        raise HTTPException(status_code=400, detail="至少需要传入 strategy 或 manual_questions")

    # 1. 校验 strategy
    if strategy is not None and strategy not in ("manual", "auto"):
        raise HTTPException(status_code=400, detail="strategy 取值必须为 manual 或 auto")

    # 2. 覆盖 manual 配置（先写后切换策略，保证切换后立即生效）
    new_manual = None
    if manual_questions is not None:
        if not isinstance(manual_questions, list):
            raise HTTPException(status_code=400, detail="manual_questions 必须为数组")
        if len(manual_questions) > 6:
            raise HTTPException(status_code=400, detail="manual_questions 最多 6 条")
        try:
            new_manual = await replace_manual_config(
                db, tenant_id, manual_questions,
                updated_by=uuid.UUID(current_user["user_id"]),
            )
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    # 3. 切换策略
    if strategy is not None:
        await set_strategy(tenant_id, strategy)

    # 4. 兜底清空缓存（replace_manual_config / set_strategy 内部已清过，这里幂等）
    await invalidate_cache(tenant_id)

    return ApiResponse(
        message="热门问题配置更新成功",
        data={
            "strategy": strategy,
            "manual": new_manual,
            "updated_at": to_utc_iso(datetime.now()),
        },
    )


@router.post("/chat-config/hot-questions/refresh", response_model=ApiResponse)
async def refresh_auto_hot_questions(
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """手动触发自动排名刷新（异步执行，立即返回 task_id）

    场景：管理员从 manual 切到 auto 后，希望立即看到统计结果，无需等待 Celery beat 整点触发
    """
    from app.services.hot_questions import trigger_auto_refresh, set_strategy
    tenant_id = _resolve_tenant_id(current_user)

    # 切换到 auto 策略（管理员手动触发意味着希望走自动排名）
    await set_strategy(tenant_id, "auto")

    task_id = await trigger_auto_refresh(tenant_id)
    return ApiResponse(
        message="自动排名刷新任务已提交" if task_id else "刷新任务提交失败（请检查 Celery worker）",
        data={"task_id": task_id, "tenant_id": str(tenant_id) if tenant_id else None},
    )


# ==================== 索引重建（A6） ====================

@router.post("/rebuild-embeddings", response_model=ApiResponse)
async def rebuild_embeddings(
    kb_id: Optional[str] = Query(None, description="指定知识库 ID；为空时全量重建"),
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 仅管理员可触发
):
    """A6: 触发全量重向量任务

    场景：Milvus schema 重建后（A1），需重新写入所有已索引文档的向量数据（含 classification/tenant_id 元数据）。
    异步执行，立即返回任务信息。预计 30-60 分钟完成（BGE-M3 CPU 推理）。

    权限：仅 super_admin / admin 可触发。
    """
    from app.workers.embedding_task import rebuild_all_embeddings_task
    try:
        result = rebuild_all_embeddings_task.delay(kb_id)
        return ApiResponse(
            message="全量重向量任务已提交",
            data={
                "task_id": result.id,
                "kb_id": kb_id,
                "note": "任务异步执行，预计 30-60 分钟完成。可通过 /ops/trace 查看进度。",
            },
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"任务提交失败: {e}")