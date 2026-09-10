"""
管理 API：用户管理、系统设置、审计日志
"""
import csv
import io
import json
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import Text, func, or_, select
from sqlalchemy import true as sqlalchemy_true
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import settings
from app.core.security import (
    PERMISSION_LABELS,
    ROLE_LABELS,
    ROLE_PERMISSIONS,
    PermissionChecker,
    get_current_user,
    hash_password,
)
from app.models.analytics import AuditLog
from app.models.department import Department  # noqa: F401  部门组织（SQLite create_all 注册）
from app.models.integration import Integration  # noqa: F401  集成管理（SQLite create_all 注册）
from app.models.role import CustomRole  # noqa: F401  自定义角色（SQLite create_all 注册）
from app.models.tenant_config import TenantConfig, TenantQuota  # noqa: F401  确保 SQLite create_all 注册新表
from app.models.user import User
from app.schemas import ApiResponse, UserCreate, to_utc_iso

router = APIRouter()

# 角色权限自定义配置存储路径
_ROLE_PERMISSIONS_CONFIG_PATH = Path(__file__).resolve().parent.parent.parent.parent / "config" / "role_permissions.json"


def _get_tenant_scope(current_user: dict) -> uuid.UUID | None:
    """确定当前用户可操作的数据租户作用域。

    - 显式切换租户(switched_tenant_id, 平台级 X-Tenant-Id)：使用该租户
    - super_admin / admin（未切换）：返回 None（全局视角，可见所有租户）
    - 其他角色（如 tenant_admin）：限定到本租户，无租户归属直接 403
    用于管理接口的数据行级租户隔离，防止跨租户越权读取。
    """
    switched = current_user.get("switched_tenant_id")
    if switched:
        try:
            return uuid.UUID(switched)
        except (TypeError, ValueError):
            raise HTTPException(status_code=403, detail="切换租户信息无效")
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        return None
    tid = current_user.get("tenant_id")
    if not tid:
        raise HTTPException(status_code=403, detail="当前用户未关联租户，无法执行此操作")
    try:
        return uuid.UUID(tid)
    except (TypeError, ValueError):
        raise HTTPException(status_code=403, detail="当前用户租户信息无效")


# ==================== 多租户：配置 / 配额 辅助 ====================

# 租户级配置默认值（可被 tenant_configs.config 覆盖）
DEFAULT_TENANT_CONFIG = {
    "llm_model": "qwen2.5:1.5b",          # 租户级 LLM 模型
    "embedding_model": "bge-m3",           # 租户级 embedding 模型
    "max_upload_size_mb": 50,              # 租户级上传限制
    "session_timeout_seconds": 3600,       # 租户级会话超时
    "auto_approve_enabled": False,         # 租户级自动审批
    "password_min_length": 8,              # 租户级密码策略
    "allowed_extensions": ["pdf", "docx", "doc", "xlsx", "xls", "txt", "csv", "png", "jpg", "jpeg"],
}

DEFAULT_TENANT_QUOTA = {
    "max_users": 100,
    "max_knowledge_bases": 50,
    "max_knowledge_items": 10000,
    "max_storage_mb": 1024,
    "max_api_calls_per_day": 10000,
    "max_concurrent_chats": 10,
}

# 全局系统配置默认值（持久化于 system_configs 表，返回/取值时的回落默认）
DEFAULT_SYSTEM_CONFIG = {
    "app_name": "企业智能助手",
    "version": "v1.0.0",  # 版本号（登录页展示；由基础配置维护，流水线发布时动态替换）
    "max_upload_size": "50MB",
    "session_timeout": 3600,
    "auto_approve_enabled": False,
    "notification_enabled": True,
    "backup_retention_days": 30,
    "log_level": "INFO",
    "max_concurrent_executions": 5,
    # ---- 基础配置-系统信息（admin 设计稿 B5） ----
    "deployment_mode": "single",            # 部署模式：single / cluster / cloud
    "timezone": "Asia/Shanghai",            # 时区
    # ---- 基础配置-存储配置 ----
    "document_storage_path": "/data/rag-knowlg/documents",   # 文档存储路径
    # 向量库地址：收口自 settings（MILVUS_HOST/PORT），避免硬编码 localhost:19530
    "vector_db_address": f"{settings.MILVUS_HOST}:{settings.MILVUS_PORT}",
    "allowed_file_types": ["pdf", "docx", "doc", "xlsx", "xls", "pptx", "ppt", "txt", "csv", "png", "jpg", "jpeg"],  # 允许的文件类型
    # ---- 基础配置-检索配置 ----
    "default_top_k": 5,                     # 默认 top_k
    "similarity_threshold": 0.6,            # 相似度阈值
    "rerank_strategy": "rrf",               # 重排序策略：none / rrf / cross_encoder
    "vector_model": "BAAI/bge-m3",          # 向量模型
    # ---- 基础配置-对话配置 ----
    "max_context_length": 8000,             # 最大上下文长度
    "temperature": 0.7,                     # 温度
    "history_rounds": 10,                   # 历史轮次
    "stream_output": True,                  # 流式输出
}

# 安全策略默认值（持久化于 system_configs.config["security"]，可通过 /admin/security-policy 读取与保存）
DEFAULT_SECURITY_POLICY = {
    # 密码策略
    "password_min_length": 8,               # 密码最小长度
    "password_expire_days": 90,             # 密码有效期天数（0 = 永不过期）
    "password_complexity": "medium",        # 密码复杂度：low / medium / high
    "password_history_check": 5,            # 历史密码检查条数（0 = 不检查）
    "password_complexity_requirements": ["lowercase", "digit"],  # 复杂度要求 checkbox：uppercase/lowercase/digit/special/forbid_weak
    "forbid_weak_passwords": True,          # 禁止弱密码
    # 登录策略
    "max_login_failures": 5,                # 最大失败次数（0 = 不锁定）
    "lock_duration_minutes": 30,            # 锁定时长（分钟）
    "session_timeout": 3600,                # 会话超时（秒）
    "max_concurrent_sessions": 1,           # 并发会话数上限
    "allow_concurrent_login": False,        # 允许并发登录 toggle（True 时覆盖 max_concurrent_sessions=0）
    # 密级策略
    "default_classification": "internal",   # 默认密级：public / internal / confidential / secret
    "classification_change_approval": True, # 密级变更是否需要审批
    "classification_label_colors": {        # 密级标签颜色（4 色展示）
        "public": "green",
        "internal": "blue",
        "confidential": "orange",
        "secret": "red",
    },
    # 审计策略
    "audit_log_retention_days": 180,        # 审计日志保留天数
    "login_log_retention_days": 90,         # 登录日志保留天数（设计稿 B6 新增）
    "sensitive_operations": ["user:delete", "tenant:delete", "export", "config:change"],  # 敏感操作列表
}


async def _get_or_create_system_config(db: AsyncSession):
    """获取全局系统配置行（单行 id='global'），不存在则初始化默认"""
    from app.models.system_config import SystemConfig
    result = await db.execute(select(SystemConfig).where(SystemConfig.id == "global"))
    cfg = result.scalar_one_or_none()
    if cfg is None:
        cfg = SystemConfig(id="global", config=dict(DEFAULT_SYSTEM_CONFIG))
        db.add(cfg)
        await db.flush()
    return cfg


async def _get_or_create_tenant_config(db: AsyncSession, tenant_id: uuid.UUID):
    """获取租户配置，不存在则创建默认配置（用于租户初始化）"""
    result = await db.execute(select(TenantConfig).where(TenantConfig.tenant_id == tenant_id))
    cfg = result.scalar_one_or_none()
    if cfg is None:
        cfg = TenantConfig(
            tenant_id=tenant_id,
            config=dict(DEFAULT_TENANT_CONFIG),
        )
        db.add(cfg)
        await db.flush()
    return cfg


async def _get_or_create_tenant_quota(db: AsyncSession, tenant_id: uuid.UUID):
    """获取租户配额，不存在则创建默认配额（用于租户初始化）"""
    result = await db.execute(select(TenantQuota).where(TenantQuota.tenant_id == tenant_id))
    quota = result.scalar_one_or_none()
    if quota is None:
        quota = TenantQuota(tenant_id=tenant_id, **DEFAULT_TENANT_QUOTA)
        db.add(quota)
        await db.flush()
    return quota


def _ensure_tenant_access(scope_tid: uuid.UUID | None, tenant_id: uuid.UUID):
    """租户作用域校验：租户管理员只能访问本租户的资源"""
    if scope_tid is not None and scope_tid != tenant_id:
        raise HTTPException(status_code=403, detail="无权访问其他租户的配置")


def _ensure_admin_tenant_access(current_user: dict, tenant_id: uuid.UUID):
    """管理员端租户管理作用域：全局管理员/超管可管理任意租户（不受切换租户作用域限制），
    仅租户管理员等受限角色按本租户作用域校验。用于租户管理（列表以外）的详情/成员/配置/配额等操作，
    避免前端携带 X-Tenant-Id 切换租户头时，跨租户的租户管理操作被误拦截返回 403。"""
    if current_user.get("role") in ("super_admin", "admin"):
        return
    _ensure_admin_tenant_access(current_user, tenant_id)


def _load_role_permissions_overrides() -> dict:
    """加载自定义角色权限覆盖"""
    if not _ROLE_PERMISSIONS_CONFIG_PATH.exists():
        return {}
    try:
        with open(_ROLE_PERMISSIONS_CONFIG_PATH, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_role_permissions_overrides(overrides: dict):
    """保存自定义角色权限覆盖"""
    _ROLE_PERMISSIONS_CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with open(_ROLE_PERMISSIONS_CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(overrides, f, ensure_ascii=False, indent=2)


def _get_effective_roles():
    """获取合并了自定义覆盖的有效角色权限"""
    overrides = _load_role_permissions_overrides()
    result = {}
    for role, default_perms in ROLE_PERMISSIONS.items():
        perms = overrides.get(role, default_perms)
        result[role] = perms
    return result


# ==================== 用户管理 ====================

@router.get("/users", response_model=ApiResponse)
async def list_users(
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    role: str | None = None,
    status: str | None = None,
    department: str | None = Query(None, description="按部门名称筛选"),
    keyword: str | None = None,
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取用户列表（租户作用域隔离：非全局管理员仅可见本租户用户）

    设计稿增强：支持部门筛选；返回项补充 department 与 is_online（最近 5 分钟有活跃会话即在线）。
    """
    query = select(User)
    count_query = select(func.count()).select_from(User)

    scope_tid = _get_tenant_scope(current_user)
    if scope_tid is not None:
        query = query.where(User.tenant_id == scope_tid)
        count_query = count_query.where(User.tenant_id == scope_tid)

    if role:
        query = query.where(User.role == role)
        count_query = count_query.where(User.role == role)
    if status:
        query = query.where(User.status == status)
        count_query = count_query.where(User.status == status)
    if department:
        query = query.where(User.department == department)
        count_query = count_query.where(User.department == department)
    if keyword:
        kw = f"%{keyword}%"
        query = query.where(or_(
            User.username.ilike(kw),
            User.display_name.ilike(kw),
            User.email.ilike(kw),
            User.employee_no.ilike(kw),
        ))
        count_query = count_query.where(or_(
            User.username.ilike(kw),
            User.display_name.ilike(kw),
            User.email.ilike(kw),
            User.employee_no.ilike(kw),
        ))

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(User.created_at.desc())
    )
    users = result.scalars().all()

    # 批量计算在线状态：最近 5 分钟内有活跃且未吊销会话的用户视为在线
    from app.models.user import UserSession
    online_ids: set[uuid.UUID] = set()
    if users:
        recent = (await db.execute(
            select(UserSession.user_id).where(
                UserSession.user_id.in_([u.id for u in users]),
                UserSession.is_revoked == False,  # noqa: E712
                UserSession.last_active_at >= datetime.utcnow() - timedelta(minutes=5),
            ).distinct()
        )).scalars().all()
        online_ids = set(recent)

    return ApiResponse(data={
        "items": [{
            "id": str(u.id),
            "username": u.username,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "display_name": u.display_name,
            "employee_no": u.employee_no,
            "department": u.department,
            "is_online": u.id in online_ids,
            "tenant_id": str(u.tenant_id) if u.tenant_id else None,
            "last_login_at": to_utc_iso(u.last_login_at),
            "created_at": to_utc_iso(u.created_at),
        } for u in users],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.get("/users/stats", response_model=ApiResponse)
async def get_user_stats(
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """用户统计：总用户 / 总启用 / 今日在线 / 今日新增 / 本月活跃（租户作用域隔离）"""
    scope_tid = _get_tenant_scope(current_user)
    cond = (User.tenant_id == scope_tid) if scope_tid is not None else sqlalchemy_true()

    now = datetime.utcnow()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    month_start = today_start.replace(day=1)

    base = select(func.count(User.id)).where(cond)
    total = (await db.execute(base)).scalar() or 0
    total_active = (await db.execute(
        select(func.count(User.id)).where(cond, User.status == "active")
    )).scalar() or 0
    online_today = (await db.execute(
        select(func.count(User.id)).where(cond, User.last_login_at >= today_start)
    )).scalar() or 0
    today_new = (await db.execute(
        select(func.count(User.id)).where(cond, User.created_at >= today_start)
    )).scalar() or 0
    month_active = (await db.execute(
        select(func.count(User.id)).where(cond, User.last_login_at >= month_start)
    )).scalar() or 0

    online_pct = round(online_today * 100 / total, 1) if total else 0
    return ApiResponse(data={
        "total_users": total,
        "total_active": total_active,
        "online_today": online_today,
        "online_pct": online_pct,
        "today_new": today_new,
        "month_active": month_active,
    })


@router.post("/users", response_model=ApiResponse)
async def create_user(
    data: UserCreate,
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """创建用户（租户管理员创建的用户自动归入本租户）"""
    result = await db.execute(select(User).where(User.username == data.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="用户名已存在")

    # 多租户：租户管理员只能在本租户内创建，且不能跨租户指定；全局管理员可显式指定租户
    scope_tid = _get_tenant_scope(current_user)
    effective_tenant_id = scope_tid
    provided_tenant_id = getattr(data, "tenant_id", None)
    if scope_tid is None and provided_tenant_id:
        from app.models.user import Tenant
        tenant = (await db.execute(select(Tenant).where(Tenant.id == provided_tenant_id))).scalar_one_or_none()
        if not tenant:
            raise HTTPException(status_code=404, detail="租户不存在")
        effective_tenant_id = provided_tenant_id

    # 配额校验：租户用户数上限（0 表示不限制）
    if effective_tenant_id is not None:
        quota = await _get_or_create_tenant_quota(db, effective_tenant_id)
        if quota.max_users > 0:
            cur = (await db.execute(
                select(func.count(User.id)).where(User.tenant_id == effective_tenant_id)
            )).scalar() or 0
            if cur >= quota.max_users:
                raise HTTPException(status_code=400, detail="已达该租户用户数上限，请联系系统管理员调整配额")

    user = User(
        username=data.username,
        email=data.email,
        hashed_password=hash_password(data.password),
        role=data.role,
        employee_no=data.employee_no,
        tenant_id=effective_tenant_id,
    )
    db.add(user)
    await db.flush()
    return ApiResponse(message="用户创建成功", data={"user_id": str(user.id)})


@router.get("/users/simple", response_model=ApiResponse)
async def list_users_simple(
    keyword: str | None = Query(None, description="模糊搜索 username/display_name/employee_no"),
    role: str | None = Query(None),
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["knowledge:view", "tenant:user:manage"], any_of=True)),  # 权限放宽到 knowledge:view，供 KB 成员管理使用
    db: AsyncSession = Depends(get_db),
):
    """简化用户列表（供转审/KB成员管理搜索用户），按租户作用域隔离"""
    query = select(User).where(User.status == "active")
    scope_tid = _get_tenant_scope(current_user)
    if scope_tid is not None:
        query = query.where(User.tenant_id == scope_tid)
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
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """编辑用户（角色/状态/邮箱/工号/显示名称/密码/所属租户），租户管理员仅限操作本租户用户"""
    scope_tid = _get_tenant_scope(current_user)
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    # 租户管理员只能管理本租户用户
    if scope_tid is not None and user.tenant_id != scope_tid:
        raise HTTPException(status_code=403, detail="无权操作其他租户的用户")

    updatable = {"role", "status", "email", "employee_no", "display_name"}
    for field in updatable:
        if field in data and data[field] is not None:
            setattr(user, field, data[field])

    # 部门：支持设置与清空（留空表示无部门）
    if "department" in data:
        user.department = data["department"] or None

    # 所属租户：支持显式设置（含清空）。租户管理员不能跨租户移动本租户用户
    if "tenant_id" in data:
        tid = data["tenant_id"]
        if scope_tid is not None and tid != str(scope_tid):
            raise HTTPException(status_code=403, detail="租户管理员不能将用户移出本租户")
        if tid:
            from app.models.user import Tenant
            tenant = (await db.execute(select(Tenant).where(Tenant.id == tid))).scalar_one_or_none()
            if not tenant:
                raise HTTPException(status_code=404, detail="租户不存在")
            if tenant.status != "active":
                raise HTTPException(status_code=400, detail="租户已停用，无法分配用户")
            user.tenant_id = tid
        else:
            if scope_tid is not None:
                raise HTTPException(status_code=403, detail="租户管理员不能将用户移出本租户")
            user.tenant_id = None

    # 如果提供了新密码，单独处理
    if data.get("password"):
        user.hashed_password = hash_password(data["password"])

    await db.flush()
    # M6: 用户全局角色/状态/租户变更后失效其 KB 访问缓存（角色参与检索权限指纹）
    from app.services.permission_cache import invalidate_user_kb_access
    await invalidate_user_kb_access(user_id)
    return ApiResponse(message="用户已更新")


@router.delete("/users/{user_id}", response_model=ApiResponse)
async def delete_user(
    user_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """删除用户（租户管理员仅限删除本租户用户）"""
    scope_tid = _get_tenant_scope(current_user)
    result = await db.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if scope_tid is not None and user.tenant_id != scope_tid:
        raise HTTPException(status_code=403, detail="无权操作其他租户的用户")
    await db.delete(user)
    return ApiResponse(message="用户已删除")


class UserBatchAction(BaseModel):
    user_ids: list[str]
    action: str  # reset_password / disable / enable
    password: str | None = None


@router.post("/users/batch-action", response_model=ApiResponse)
async def batch_user_action(
    body: UserBatchAction,
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """用户批量操作：重置密码 / 批量停用 / 批量启用（设计稿用户管理-批量操作条）"""
    scope_tid = _get_tenant_scope(current_user)
    if not body.user_ids:
        raise HTTPException(status_code=400, detail="未选择用户")
    ids: list[uuid.UUID] = []
    for raw in body.user_ids:
        try:
            ids.append(uuid.UUID(raw))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"无效的用户ID: {raw}")
    rows = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    found = {u.id for u in rows}
    if not found:
        raise HTTPException(status_code=404, detail="未找到任何用户")
    # 租户管理员不能越权操作其他租户用户
    for u in rows:
        if scope_tid is not None and u.tenant_id != scope_tid:
            raise HTTPException(status_code=403, detail="无权操作其他租户的用户")

    if body.action == "disable":
        for u in rows:
            u.status = "disabled"
        message = f"已停用 {len(rows)} 个用户"
    elif body.action == "enable":
        for u in rows:
            u.status = "active"
        message = f"已启用 {len(rows)} 个用户"
    elif body.action == "reset_password":
        password = body.password or f"Reset@{datetime.now().strftime('%Y%m%d')}"
        for u in rows:
            u.hashed_password = hash_password(password)
        message = f"已重置 {len(rows)} 个用户的密码"
    else:
        raise HTTPException(status_code=400, detail=f"不支持的操作: {body.action}")

    await db.flush()
    return ApiResponse(message=message, data={"affected": len(rows), "action": body.action})


@router.post("/users/{user_id}/reset-password", response_model=ApiResponse)
async def reset_user_password(
    user_id: uuid.UUID,
    data: dict = Body(default={}),
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """重置用户密码：提供 password 时使用指定密码，否则生成随机临时密码并返回"""
    scope_tid = _get_tenant_scope(current_user)
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if scope_tid is not None and user.tenant_id != scope_tid:
        raise HTTPException(status_code=403, detail="无权操作其他租户的用户")

    password = (data or {}).get("password")
    if not password:
        import secrets
        import string as _string
        alphabet = _string.ascii_letters + _string.digits
        password = "".join(secrets.choice(alphabet) for _ in range(10))
        generated = True
    else:
        generated = False
    user.hashed_password = hash_password(password)
    await db.flush()
    return ApiResponse(
        message=f"密码已重置{'(临时密码: ' + password + ')' if generated else ''}",
        data={"user_id": str(user.id), "temporary_password": password if generated else None},
    )


# ==================== 多租户授权（用户可访问租户） ====================

@router.get("/users/{user_id}/tenant-access", response_model=ApiResponse)
async def get_user_tenant_access(
    user_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """获取用户被授权的可访问租户 id 列表（不含默认归属租户）"""
    from app.models.user import UserTenantAccess
    if not (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none():
        raise HTTPException(status_code=404, detail="用户不存在")
    ids = (await db.execute(
        select(UserTenantAccess.tenant_id).where(UserTenantAccess.user_id == user_id)
    )).scalars().all()
    return ApiResponse(data={"tenant_ids": [str(i) for i in ids]})


@router.post("/users/{user_id}/tenant-access", response_model=ApiResponse)
async def set_user_tenant_access(
    user_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """设置用户可访问的租户授权（覆盖式替换，全局管理员维护）"""
    from app.models.user import Tenant, UserTenantAccess
    if not (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none():
        raise HTTPException(status_code=404, detail="用户不存在")
    target_ids = data.get("tenant_ids") or []
    if isinstance(target_ids, str):
        target_ids = [target_ids]
    # 校验租户存在且启用
    valid: list[uuid.UUID] = []
    for raw in target_ids:
        try:
            tid = uuid.UUID(raw)
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail=f"无效的租户ID: {raw}")
        t = (await db.execute(select(Tenant).where(Tenant.id == tid))).scalar_one_or_none()
        if not t:
            raise HTTPException(status_code=404, detail=f"租户不存在: {raw}")
        if t.status != "active":
            raise HTTPException(status_code=400, detail=f"租户已停用: {t.name}")
        valid.append(tid)
    # 覆盖式替换
    old = (await db.execute(select(UserTenantAccess).where(UserTenantAccess.user_id == user_id))).scalars().all()
    for row in old:
        await db.delete(row)
    for tid in valid:
        db.add(UserTenantAccess(user_id=user_id, tenant_id=tid))
    await db.flush()
    return ApiResponse(message=f"已设置 {len(valid)} 个租户的访问授权", data={"tenant_ids": [str(i) for i in valid]})


# ==================== 租户访问权限申请（切换器申请 → 审批工作台） ====================

async def _tenant_admin_ids(db: AsyncSession, tenant_id: uuid.UUID) -> list[uuid.UUID]:
    """目标租户的全部租户管理员 user_id：role=tenant_admin 且（主租户=目标 或 user_tenant_access 授权该租户）"""
    from app.models.user import UserTenantAccess
    ids: set[uuid.UUID] = set()
    q1 = (await db.execute(
        select(User.id).where(User.role == "tenant_admin", User.status == "active", User.tenant_id == tenant_id)
    )).scalars().all()
    ids.update(q1)
    q2 = (await db.execute(
        select(User.id).join(UserTenantAccess, UserTenantAccess.user_id == User.id)
        .where(UserTenantAccess.tenant_id == tenant_id, User.role == "tenant_admin", User.status == "active")
    )).scalars().all()
    ids.update(q2)
    return list(ids)


@router.post("/tenant-applications", response_model=ApiResponse)
async def apply_tenant_access(
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """提交租户访问申请（单级：由目标租户任一租户管理员审批）"""
    from app.models.tenant_config import TenantAccessApplication
    from app.models.user import Tenant
    requester_id = uuid.UUID(current_user["user_id"])
    try:
        tenant_id = uuid.UUID(data.get("tenant_id"))
    except (ValueError, TypeError):
        raise HTTPException(status_code=400, detail="无效的租户ID")
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    if not await _tenant_admin_ids(db, tenant_id):
        raise HTTPException(status_code=400, detail="该租户暂无租户管理员，无法提交申请")
    dup = (await db.execute(select(TenantAccessApplication).where(
        TenantAccessApplication.requester_id == requester_id,
        TenantAccessApplication.tenant_id == tenant_id,
        TenantAccessApplication.status == "pending",
    ))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=400, detail="该租户已有待审批的申请，请耐心等待")
    app = TenantAccessApplication(
        tenant_id=tenant_id,
        requester_id=requester_id,
        requester_reason=(data.get("reason") or "").strip() or None,
    )
    db.add(app)
    await db.flush()
    return ApiResponse(message="租户申请已提交，等待该租户管理员审批", data={"application_id": str(app.id)})


@router.get("/tenant-applications", response_model=ApiResponse)
async def list_tenant_applications(
    status: str | None = Query(None, description="pending/approved/rejected"),
    scope: str | None = Query("all", description="all: 审批视图; mine: 我的申请"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """租户申请列表：scope=all 仅租户管理员（可审租户）/super_admin 可见；scope=mine 看我的申请"""
    from app.models.tenant_config import TenantAccessApplication
    from app.models.user import Tenant, UserTenantAccess
    query = select(TenantAccessApplication)
    count_query = select(func.count()).select_from(TenantAccessApplication)
    role = current_user.get("role")
    if scope == "mine":
        query = query.where(TenantAccessApplication.requester_id == uuid.UUID(current_user["user_id"]))
        count_query = count_query.where(TenantAccessApplication.requester_id == uuid.UUID(current_user["user_id"]))
    elif role != "super_admin":
        # 审批视图：仅能看到自己可审批的租户主租户 + 授权租户（且自己是 tenant_admin）
        uid = uuid.UUID(current_user["user_id"])
        allowed_tids: set[uuid.UUID] = set()
        if current_user.get("tenant_id"):
            allowed_tids.add(uuid.UUID(current_user["tenant_id"]))
        acc = (await db.execute(
            select(UserTenantAccess.tenant_id).where(UserTenantAccess.user_id == uid)
        )).scalars().all()
        allowed_tids.update(acc)
        if allowed_tids:
            query = query.where(TenantAccessApplication.tenant_id.in_(allowed_tids))
            count_query = count_query.where(TenantAccessApplication.tenant_id.in_(allowed_tids))
        else:
            query = query.where(False)
            count_query = count_query.where(False)
    if status:
        query = query.where(TenantAccessApplication.status == status)
        count_query = count_query.where(TenantAccessApplication.status == status)

    total = (await db.execute(count_query)).scalar() or 0
    rows = (await db.execute(
        query.offset((page - 1) * page_size).limit(page_size)
        .order_by(TenantAccessApplication.created_at.desc())
    )).scalars().all()

    requester_ids = {r.requester_id for r in rows}
    tenant_ids = {r.tenant_id for r in rows}
    names: dict[str, str] = {}
    if requester_ids:
        us = (await db.execute(select(User.id, User.username, User.display_name).where(User.id.in_(requester_ids)))).all()
        names = {str(uid): (un or um) for uid, um, un in us}
    tnames: dict[str, str] = {}
    if tenant_ids:
        ts = (await db.execute(select(Tenant.id, Tenant.name).where(Tenant.id.in_(tenant_ids)))).all()
        tnames = {str(tid): tn for tid, tn in ts}

    return ApiResponse(data={
        "items": [{
            "id": str(r.id),
            "tenant_id": str(r.tenant_id),
            "tenant_name": tnames.get(str(r.tenant_id), ""),
            "requester_id": str(r.requester_id),
            "requester_name": names.get(str(r.requester_id), ""),
            "requester_reason": r.requester_reason,
            "status": r.status,
            "approver_comment": r.approver_comment,
            "created_at": to_utc_iso(r.created_at),
            "reviewed_at": to_utc_iso(r.reviewed_at),
        } for r in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/tenant-applications/{app_id}/approve", response_model=ApiResponse)
async def approve_tenant_application(
    app_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """通过租户申请：写 user_tenant_access 授权（单级，目标租户任一租户管理员即可）"""
    from app.models.tenant_config import TenantAccessApplication
    from app.models.user import UserTenantAccess
    app = (await db.execute(select(TenantAccessApplication).where(TenantAccessApplication.id == app_id))).scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="申请不存在")
    if app.status != "pending":
        raise HTTPException(status_code=400, detail="该申请已处理")
    admin_ids = await _tenant_admin_ids(db, app.tenant_id)
    uid = uuid.UUID(current_user["user_id"])
    if current_user.get("role") != "super_admin" and uid not in admin_ids:
        raise HTTPException(status_code=403, detail="仅目标租户管理员可审批该申请")
    existing = (await db.execute(select(UserTenantAccess).where(
        UserTenantAccess.user_id == app.requester_id,
        UserTenantAccess.tenant_id == app.tenant_id,
    ))).scalar_one_or_none()
    if existing is None:
        db.add(UserTenantAccess(user_id=app.requester_id, tenant_id=app.tenant_id))
    app.status = "approved"
    app.approver_id = uid
    app.approver_comment = (data.get("comment") or "").strip() or None
    app.reviewed_at = datetime.utcnow()
    await db.flush()
    return ApiResponse(message="已通过该租户申请，用户获得该租户访问权限")


@router.post("/tenant-applications/{app_id}/reject", response_model=ApiResponse)
async def reject_tenant_application(
    app_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """驳回租户申请"""
    from app.models.tenant_config import TenantAccessApplication
    app = (await db.execute(select(TenantAccessApplication).where(TenantAccessApplication.id == app_id))).scalar_one_or_none()
    if not app:
        raise HTTPException(status_code=404, detail="申请不存在")
    if app.status != "pending":
        raise HTTPException(status_code=400, detail="该申请已处理")
    admin_ids = await _tenant_admin_ids(db, app.tenant_id)
    uid = uuid.UUID(current_user["user_id"])
    if current_user.get("role") != "super_admin" and uid not in admin_ids:
        raise HTTPException(status_code=403, detail="仅目标租户管理员可审批该申请")
    app.status = "rejected"
    app.approver_id = uid
    app.approver_comment = (data.get("comment") or "").strip() or None
    app.reviewed_at = datetime.utcnow()
    await db.flush()
    return ApiResponse(message="已驳回该租户申请")


@router.post("/tenant-applications/batch", response_model=ApiResponse)
async def batch_tenant_application_action(
    data: dict,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """批量通过/驳回租户申请（对齐设计稿单表 checkbox 批量审批）。
    body: {app_ids: [...], action: "approve" | "reject", comment?: str}
    仅处理 status=pending 的申请；跳过无权限/已处理的项。
    """
    from app.models.tenant_config import TenantAccessApplication
    from app.models.user import UserTenantAccess
    ids_str = data.get("app_ids") or []
    action = data.get("action")
    if action not in ("approve", "reject"):
        raise HTTPException(status_code=400, detail="action 仅支持 approve/reject")
    if not ids_str:
        raise HTTPException(status_code=400, detail="app_ids 不能为空")
    try:
        app_ids = [uuid.UUID(str(i)) for i in ids_str]
    except ValueError:
        raise HTTPException(status_code=400, detail="app_ids 包含非法 ID")

    apps = (await db.execute(select(TenantAccessApplication).where(
        TenantAccessApplication.id.in_(app_ids)
    ))).scalars().all()
    uid = uuid.UUID(current_user["user_id"])
    is_super = current_user.get("role") == "super_admin"

    # 预取审批人可审批的租户集合（super_admin 不限）
    allowed_tids: set[uuid.UUID] = set()
    if not is_super:
        if current_user.get("tenant_id"):
            allowed_tids.add(uuid.UUID(current_user["tenant_id"]))
        acc = (await db.execute(select(UserTenantAccess.tenant_id).where(UserTenantAccess.user_id == uid))).scalars().all()
        allowed_tids.update(acc)

    approved = skipped = failed = 0
    for app in apps:
        if app.status != "pending":
            skipped += 1
            continue
        if not is_super and app.tenant_id not in allowed_tids:
            skipped += 1
            continue
        if action == "approve":
            existing = (await db.execute(select(UserTenantAccess).where(
                UserTenantAccess.user_id == app.requester_id,
                UserTenantAccess.tenant_id == app.tenant_id,
            ))).scalar_one_or_none()
            if existing is None:
                db.add(UserTenantAccess(user_id=app.requester_id, tenant_id=app.tenant_id))
            app.status = "approved"
            approved += 1
        else:
            app.status = "rejected"
            approved += 1
        app.approver_id = uid
        app.approver_comment = (data.get("comment") or "").strip() or None
        app.reviewed_at = datetime.utcnow()
        try:
            await db.flush()
        except Exception:
            failed += 1
            continue
    return ApiResponse(message=f"批量处理完成：成功 {approved}、跳过 {skipped}" + (f"、失败 {failed}" if failed else ""))


# ==================== 用户批量导入/导出 ====================

@router.get("/users/export")
async def export_users(
    keyword: str | None = Query(None),
    role: str | None = Query(None),
    status: str | None = Query(None),
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """导出用户列表为 Excel（CSV 格式），按租户作用域隔离"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    query = select(User)
    scope_tid = _get_tenant_scope(current_user)
    if scope_tid is not None:
        query = query.where(User.tenant_id == scope_tid)
    if role:
        query = query.where(User.role == role)
    if status:
        query = query.where(User.status == status)
    if keyword:
        kw = f"%{keyword}%"
        query = query.where(or_(
            User.username.ilike(kw),
            User.display_name.ilike(kw),
            User.email.ilike(kw),
            User.employee_no.ilike(kw),
        ))
    query = query.order_by(User.created_at.desc())
    result = await db.execute(query)
    users = result.scalars().all()

    wb = Workbook()
    ws = wb.active
    ws.title = "用户列表"

    header_font = Font(bold=True, size=12, color="FFFFFF")
    header_fill = PatternFill(start_color="4472C4", end_color="4472C4", fill_type="solid")
    header_alignment = Alignment(horizontal="center", vertical="center")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    headers = ["用户名", "显示名称", "工号", "邮箱", "角色", "状态", "最后登录", "创建时间"]
    for col_idx, h in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col_idx, value=h)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = header_alignment
        cell.border = thin_border

    role_labels = {
        "super_admin": "超级管理员", "admin": "管理员",
        "knowledge_manager": "知识管理员", "approver": "审批人",
        "editor": "编辑者", "viewer": "只读用户", "api_user": "API用户",
    }
    status_labels = {"active": "活跃", "disabled": "禁用"}

    for row_idx, u in enumerate(users, 2):
        row_data = [
            u.username,
            u.display_name or "",
            u.employee_no or "",
            u.email or "",
            role_labels.get(u.role, u.role),
            status_labels.get(u.status, u.status),
            u.last_login_at.strftime("%Y-%m-%d %H:%M:%S") if u.last_login_at else "",
            u.created_at.strftime("%Y-%m-%d %H:%M:%S") if u.created_at else "",
        ]
        for col_idx, val in enumerate(row_data, 1):
            cell = ws.cell(row=row_idx, column=col_idx, value=val)
            cell.border = thin_border
            cell.alignment = Alignment(vertical="center")

    ws.column_dimensions["A"].width = 16
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 14
    ws.column_dimensions["D"].width = 24
    ws.column_dimensions["E"].width = 14
    ws.column_dimensions["F"].width = 10
    ws.column_dimensions["G"].width = 20
    ws.column_dimensions["H"].width = 20

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    filename = f"users_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return StreamingResponse(
        output,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/users/import", response_model=ApiResponse)
async def import_users(
    file: UploadFile = File(...),
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """批量导入用户（支持 Excel .xlsx 和 CSV）

    文件格式要求：
    - 第一行为表头，必须包含：用户名, 密码, 角色
    - 可选列：显示名称, 工号, 邮箱
    - 角色取值：super_admin, admin, knowledge_manager, approver, editor, viewer, api_user, tenant_admin
    多租户：非全局管理员导入的用户自动归入当前租户；全局管理员(super_admin/admin)
    归集的用户不指定租户（可通过后续"分配用户到租户"操作归属）。
    """
    valid_roles = {"super_admin", "admin", "knowledge_manager", "approver", "editor", "viewer", "api_user", "tenant_admin"}

    # 读取文件内容
    content = await file.read()
    filename = file.filename or ""

    rows = []
    if filename.lower().endswith(".csv"):
        # CSV 格式
        text = content.decode("utf-8-sig")
        reader = csv.DictReader(io.StringIO(text))
        for row in reader:
            rows.append(row)
    else:
        # Excel 格式
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(content), read_only=True)
        ws = wb.active
        headers = None
        for row_idx, row in enumerate(ws.iter_rows(values_only=True)):
            if row_idx == 0:
                headers = [str(c).strip() if c else "" for c in row]
                continue
            if headers:
                row_dict = {}
                for i, h in enumerate(headers):
                    if i < len(row) and row[i] is not None:
                        row_dict[h] = str(row[i]).strip()
                if row_dict:
                    rows.append(row_dict)
        wb.close()

    if not rows:
        raise HTTPException(status_code=400, detail="文件中没有数据")

    created = 0
    skipped = 0
    errors = []

    # 多租户：租户管理员导入的用户归入其本租户；全局管理员可为空（后续再分配）
    import_tenant_id = _get_tenant_scope(current_user)

    for i, row in enumerate(rows, 2):  # 行号从 2 开始（第 1 行是表头）
        username = row.get("用户名", "").strip()
        password = row.get("密码", "").strip()
        role = row.get("角色", "").strip()

        if not username:
            errors.append(f"第 {i} 行：用户名为空")
            skipped += 1
            continue
        if not password:
            errors.append(f"第 {i} 行：密码为空")
            skipped += 1
            continue
        if role not in valid_roles:
            errors.append(f"第 {i} 行：无效的角色 '{role}'")
            skipped += 1
            continue

        # 检查用户名是否已存在
        existing = await db.execute(select(User).where(User.username == username))
        if existing.scalar_one_or_none():
            errors.append(f"第 {i} 行：用户名 '{username}' 已存在")
            skipped += 1
            continue

        user = User(
            username=username,
            hashed_password=hash_password(password),
            role=role,
            tenant_id=import_tenant_id,
            display_name=row.get("显示名称", "").strip() or None,
            employee_no=row.get("工号", "").strip() or None,
            email=row.get("邮箱", "").strip() or None,
        )
        db.add(user)
        created += 1

    await db.flush()

    return ApiResponse(
        message=f"导入完成：成功 {created} 个，跳过 {skipped} 个",
        data={
            "created": created,
            "skipped": skipped,
            "errors": errors[:20],  # 最多返回 20 条错误
        },
    )


# ==================== 角色管理 ====================

class RolePermissionsUpdate(BaseModel):
    permissions: list[str]


class RoleCreate(BaseModel):
    name: str
    code: str | None = None
    description: str | None = None
    permissions: list[str] = []
    copy_from: str | None = None  # 复制源角色（内置或自定义）


def _role_code(name: str, existing_codes: set[str]) -> str:
    """由中文名生成唯一 role code：custom_<pinyin/ascii> 兜底"""
    base = "".join(ch for ch in name if ch.isalnum() and ord(ch) < 128).lower() or "custom_role"
    code = f"custom_{base}"
    n = 1
    while code in existing_codes:
        code = f"custom_{base}_{n}"
        n += 1
    return code


@router.get("/roles", response_model=ApiResponse)
async def list_roles(
    status: str | None = Query(None, description="active/disabled，为空返回全部"),
    current_user: dict = Depends(PermissionChecker(["user:manage"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取角色列表（内置角色 + 自定义角色），含权限/中文说明/状态/描述（设计稿角色权限区）"""
    effective = _get_effective_roles()
    items = []
    for role, perms in effective.items():
        if status and status not in ("active",):
            continue
        items.append({
            "role": role,
            "role_label": ROLE_LABELS.get(role, role),
            "description": _builtin_role_desc(role),
            "permissions": perms,
            "permissions_label": [PERMISSION_LABELS.get(p, p) for p in perms],
            "status": "active",
            "is_custom": False,
            "is_customized": role in _load_role_permissions_overrides(),
        })
    # 自定义角色（DB 持久化）
    custom_rows = (await db.execute(select(CustomRole).order_by(CustomRole.created_at.asc()))).scalars().all()
    for cr in custom_rows:
        if status and cr.status != status:
            continue
        items.append({
            "role": cr.code,
            "role_label": cr.name,
            "description": cr.description,
            "permissions": cr.permissions or [],
            "permissions_label": [PERMISSION_LABELS.get(p, p) for p in (cr.permissions or [])],
            "status": cr.status,
            "is_custom": True,
            "is_customized": True,
        })
    return ApiResponse(data=items)


def _builtin_role_desc(role: str) -> str:
    """内置角色说明（设计稿角色行说明文字）"""
    return {
        "super_admin": "系统全权，含全部模块管理与数据导出",
        "admin": "平台管理，覆盖知识/技能/Agent/审批/看板",
        "editor": "知识资产维护，发布与编辑知识内容",
        "viewer": "只读访问，浏览知识库与看板",
        "tenant_admin": "租户管理员，管理本租户资源与成员",
        "approver": "审批合规，负责知识发布与权限申请审批",
    }.get(role, "")


@router.get("/roles/permissions", response_model=ApiResponse)
async def list_all_permissions(current_user: dict = Depends(PermissionChecker(["user:manage"]))):
    """获取所有可用权限列表"""
    return ApiResponse(data=[
        {"code": code, "label": label}
        for code, label in PERMISSION_LABELS.items()
    ])


@router.post("/roles", response_model=ApiResponse)
async def create_role(
    body: RoleCreate,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """新建角色（设计稿角色权限-新建角色）"""
    # 权限码校验
    perms = body.permissions or []
    invalid = [p for p in perms if p not in PERMISSION_LABELS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"无效的权限码: {', '.join(invalid)}")

    existing_codes = set((await db.execute(select(CustomRole.code))).scalars().all())
    code = body.code.strip() if body.code else None
    if code:
        if code in existing_codes or code in ROLE_PERMISSIONS:
            raise HTTPException(status_code=400, detail=f"角色编码已存在: {code}")
    else:
        code = _role_code(body.name, existing_codes | set(ROLE_PERMISSIONS.keys()))

    role = CustomRole(
        code=code,
        name=body.name,
        description=body.description,
        permissions=perms,
        status="active",
        created_by=uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None,
    )
    db.add(role)
    await db.flush()
    return ApiResponse(message=f"角色「{body.name}」已创建", data={
        "role": code,
        "role_label": body.name,
        "description": body.description,
        "permissions": perms,
        "status": "active",
        "is_custom": True,
    })


@router.post("/roles/{role}/copy", response_model=ApiResponse)
async def copy_role(
    role: str,
    body: dict = Body(default={}),
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """复制角色：从内置角色或自定义角色复制权限，生成新自定义角色（设计稿-复制角色）"""
    # 找到源角色权限
    if role in ROLE_PERMISSIONS:
        src_perms = _get_effective_roles().get(role, [])
        src_label = ROLE_LABELS.get(role, role)
    else:
        src = (await db.execute(select(CustomRole).where(CustomRole.code == role))).scalar_one_or_none()
        if not src:
            raise HTTPException(status_code=404, detail=f"源角色 {role} 不存在")
        src_perms = src.permissions or []
        src_label = src.name

    new_name = (body or {}).get("name") or f"{src_label}（副本）"
    existing_codes = set((await db.execute(select(CustomRole.code))).scalars().all())
    code = (body or {}).get("code") or _role_code(new_name, existing_codes | set(ROLE_PERMISSIONS.keys()))
    if code in existing_codes or code in ROLE_PERMISSIONS:
        raise HTTPException(status_code=400, detail=f"角色编码已存在: {code}")

    cr = CustomRole(
        code=code,
        name=new_name,
        description=(body or {}).get("description") or f"复制自 {src_label}",
        permissions=list(src_perms),
        status="active",
        created_by=uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None,
    )
    db.add(cr)
    await db.flush()
    return ApiResponse(message=f"已复制为新角色「{new_name}」", data={
        "role": code,
        "role_label": new_name,
        "permissions": list(src_perms),
        "status": "active",
        "is_custom": True,
    })


@router.put("/roles/{role}/status", response_model=ApiResponse)
async def update_role_status(
    role: str,
    body: dict,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """角色启停（仅自定义角色可启停；内置角色固定启用）"""
    cr = (await db.execute(select(CustomRole).where(CustomRole.code == role))).scalar_one_or_none()
    if not cr:
        raise HTTPException(status_code=400, detail="内置角色不支持启停，仅自定义角色可操作")
    status = (body or {}).get("status")
    if status not in ("active", "disabled"):
        raise HTTPException(status_code=400, detail="status 必须为 active / disabled")
    cr.status = status
    await db.flush()
    return ApiResponse(message=f"角色已{'启用' if status == 'active' else '停用'}", data={"role": role, "status": status})


@router.delete("/roles/{role}", response_model=ApiResponse)
async def delete_role(
    role: str,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """删除自定义角色（内置角色不可删除）"""
    cr = (await db.execute(select(CustomRole).where(CustomRole.code == role))).scalar_one_or_none()
    if not cr:
        raise HTTPException(status_code=400, detail="内置角色不可删除，仅自定义角色可删除")
    await db.delete(cr)
    return ApiResponse(message=f"角色「{cr.name}」已删除")


@router.put("/roles/{role}", response_model=ApiResponse)
async def update_role_permissions(
    role: str,
    body: RolePermissionsUpdate,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新角色权限配置（内置角色走覆盖文件；自定义角色写 DB）"""
    invalid = [p for p in body.permissions if p not in PERMISSION_LABELS]
    if invalid:
        raise HTTPException(status_code=400, detail=f"无效的权限码: {', '.join(invalid)}")

    cr = (await db.execute(select(CustomRole).where(CustomRole.code == role))).scalar_one_or_none()
    if cr:
        cr.permissions = body.permissions
        await db.flush()
        return ApiResponse(data={"role": role, "permissions": body.permissions, "is_custom": True})

    if role not in ROLE_PERMISSIONS:
        raise HTTPException(status_code=404, detail=f"角色 {role} 不存在")

    overrides = _load_role_permissions_overrides()
    overrides[role] = body.permissions
    _save_role_permissions_overrides(overrides)

    # 更新运行时的 ROLE_PERMISSIONS
    ROLE_PERMISSIONS[role] = body.permissions

    return ApiResponse(data={"role": role, "permissions": body.permissions})


# ==================== 审计日志 ====================

@router.get("/audit-logs", response_model=ApiResponse)
async def list_audit_logs(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    action: str | None = None,
    keyword: str | None = Query(None, description="搜索操作人/资源类型/对象ID/详情"),
    user_id: str | None = Query(None, description="按操作人过滤"),
    since: str | None = Query(None, description="开始时间（ISO 8601）"),
    until: str | None = Query(None, description="结束时间（ISO 8601）"),
    current_user: dict = Depends(PermissionChecker(["audit:view", "tenant:analytics:view"], any_of=True)),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """获取全局审计日志（租户作用域隔离：非全局管理员仅可见本租户）

    全局维度：操作人/操作类型/对象/详情/IP/时间，支持关键词/操作人/类型/时间范围过滤，
    登录日志已并入（action='login' 过滤即得登录日志）。
    """
    user_join = User
    query = select(AuditLog, User).join(user_join, AuditLog.user_id == User.id, isouter=True)
    count_query = select(func.count(AuditLog.id)).join(user_join, AuditLog.user_id == User.id, isouter=True)

    scope_tid = _get_tenant_scope(current_user)
    if scope_tid is not None:
        query = query.where(AuditLog.tenant_id == scope_tid)
        count_query = count_query.where(AuditLog.tenant_id == scope_tid)

    if action:
        query = query.where(AuditLog.action == action)
        count_query = count_query.where(AuditLog.action == action)

    if user_id:
        try:
            uid = uuid.UUID(user_id)
            query = query.where(AuditLog.user_id == uid)
            count_query = count_query.where(AuditLog.user_id == uid)
        except (TypeError, ValueError):
            pass

    if keyword:
        kw = f"%{keyword.strip()}%"
        cond = or_(
            User.username.ilike(kw),
            User.display_name.ilike(kw),
            User.employee_no.ilike(kw),
            AuditLog.resource_type.ilike(kw),
            AuditLog.resource_id.cast(Text).ilike(kw),
            AuditLog.detail.cast(Text).ilike(kw),
        )
        query = query.where(cond)
        count_query = count_query.where(cond)

    if since:
        try:
            from datetime import datetime as _dt
            query = query.where(AuditLog.created_at >= _dt.fromisoformat(since.replace("Z", "+00:00")))
            count_query = count_query.where(AuditLog.created_at >= _dt.fromisoformat(since.replace("Z", "+00:00")))
        except ValueError:
            pass

    if until:
        try:
            from datetime import datetime as _dt
            query = query.where(AuditLog.created_at <= _dt.fromisoformat(until.replace("Z", "+00:00")))
            count_query = count_query.where(AuditLog.created_at <= _dt.fromisoformat(until.replace("Z", "+00:00")))
        except ValueError:
            pass

    total = (await db.execute(count_query)).scalar()
    result = await db.execute(
        query.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )
    rows = result.all()

    return ApiResponse(data={
        "items": [{
            "id": str(log.id),
            "user_id": str(log.user_id) if log.user_id else None,
            "username": usr.username if usr else None,
            "display_name": usr.display_name if usr else None,
            "action": log.action,
            "resource_type": log.resource_type,
            "resource_id": str(log.resource_id) if log.resource_id else None,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": to_utc_iso(log.created_at),
        } for log, usr in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


# ==================== 部门组织 ====================

class DepartmentCreate(BaseModel):
    name: str
    parent_id: str | None = None
    leader_id: str | None = None
    description: str | None = None
    sort_order: int = 0


class DepartmentUpdate(BaseModel):
    name: str | None = None
    parent_id: str | None = None
    leader_id: str | None = None
    description: str | None = None
    sort_order: int | None = None


class DepartmentMemberAssign(BaseModel):
    user_ids: list[str] = Field(default_factory=list, description="要分配到该部门的用户 ID 列表")


def _dept_payload(d: Department, counts: dict) -> dict:
    return {
        "id": str(d.id),
        "name": d.name,
        "parent_id": str(d.parent_id) if d.parent_id else None,
        "leader_id": str(d.leader_id) if d.leader_id else None,
        "description": d.description,
        "sort_order": d.sort_order,
        "member_count": counts.get(d.name, 0),
        "created_at": to_utc_iso(d.created_at),
    }


async def _dept_member_counts(db: AsyncSession) -> dict:
    """部门成员计数：按 User.department 名称匹配（存量用户为字符串字段）"""
    rows = await db.execute(
        select(User.department, func.count(User.id))
        .where(User.department.isnot(None))
        .group_by(User.department)
    )
    return {name: cnt for name, cnt in rows.all()}


@router.get("/departments", response_model=ApiResponse)
async def list_departments(
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """部门组织列表（扁平 + member_count，前端构建层级树）"""
    # 部门为全局共享组织架构（无租户归属），有权限(用户管理/租户用户管理)即返回完整列表，
    # 保证租户管理员新建部门后前端能正常展示。明文权限在白名单之内，无需租户隔离。
    depts = (await db.execute(select(Department).order_by(Department.sort_order, Department.name))).scalars().all()
    counts = await _dept_member_counts(db)
    items = [_dept_payload(d, counts) for d in depts]
    return ApiResponse(data={"items": items, "tenant_scoped": False})


@router.post("/departments", response_model=ApiResponse)
async def create_department(
    body: DepartmentCreate,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """新建部门"""
    name = body.name.strip()
    if not name:
        raise HTTPException(status_code=400, detail="部门名称不能为空")
    exists = (await db.execute(select(Department).where(Department.name == name))).scalar_one_or_none()
    if exists:
        raise HTTPException(status_code=400, detail=f"部门「{name}」已存在")
    parent_id = uuid.UUID(body.parent_id) if body.parent_id else None
    if parent_id:
        parent = (await db.execute(select(Department).where(Department.id == parent_id))).scalar_one_or_none()
        if not parent:
            raise HTTPException(status_code=400, detail="上级部门不存在")
    dept = Department(
        name=name,
        parent_id=parent_id,
        leader_id=uuid.UUID(body.leader_id) if body.leader_id else None,
        description=body.description,
        sort_order=body.sort_order or 0,
    )
    db.add(dept)
    await db.flush()
    counts = await _dept_member_counts(db)
    return ApiResponse(message="部门已创建", data=_dept_payload(dept, counts))


@router.put("/departments/{dept_id}", response_model=ApiResponse)
async def update_department(
    dept_id: str,
    body: DepartmentUpdate,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新部门（重命名/调整上级/负责人/描述/排序）"""
    try:
        did = uuid.UUID(dept_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门 ID 无效")
    dept = (await db.execute(select(Department).where(Department.id == did))).scalar_one_or_none()
    if not dept:
        raise HTTPException(status_code=404, detail="部门不存在")
    if body.name is not None:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="部门名称不能为空")
        dup = (await db.execute(select(Department).where(Department.name == name, Department.id != did))).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=400, detail=f"部门「{name}」已存在")
        dept.name = name
    if body.parent_id is not None:
        parent_id = uuid.UUID(body.parent_id) if body.parent_id else None
        if parent_id == dept.id:
            raise HTTPException(status_code=400, detail="上级部门不能是自身")
        if parent_id:
            parent = (await db.execute(select(Department).where(Department.id == parent_id))).scalar_one_or_none()
            if not parent:
                raise HTTPException(status_code=400, detail="上级部门不存在")
            # 防止形成环：上级不能是自己的子孙
            cur = parent
            seen = {did}
            while cur and cur.parent_id:
                if cur.parent_id in seen:
                    raise HTTPException(status_code=400, detail="不能移动到自己的子孙部门下")
                seen.add(cur.parent_id)
                cur = (await db.execute(select(Department).where(Department.id == cur.parent_id))).scalar_one_or_none()
        dept.parent_id = parent_id
    if body.leader_id is not None:
        dept.leader_id = uuid.UUID(body.leader_id) if body.leader_id else None
    if body.description is not None:
        dept.description = body.description
    if body.sort_order is not None:
        dept.sort_order = body.sort_order
    await db.flush()
    counts = await _dept_member_counts(db)
    return ApiResponse(message="部门已更新", data=_dept_payload(dept, counts))


@router.delete("/departments/{dept_id}", response_model=ApiResponse)
async def delete_department(
    dept_id: str,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """删除部门（存在子部门时拒绝）"""
    try:
        did = uuid.UUID(dept_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门 ID 无效")
    dept = (await db.execute(select(Department).where(Department.id == did))).scalar_one_or_none()
    if not dept:
        raise HTTPException(status_code=404, detail="部门不存在")
    children = (await db.execute(select(Department).where(Department.parent_id == did))).scalars().all()
    if children:
        raise HTTPException(status_code=400, detail="该部门下存在子部门，请先删除或移动子部门")
    await db.delete(dept)
    await db.flush()
    return ApiResponse(message="部门已删除")


@router.get("/departments/{dept_id}/members", response_model=ApiResponse)
async def list_department_members(
    dept_id: str,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(PermissionChecker(["user:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """部门成员列表（按 User.department == 部门名 匹配）"""
    try:
        did = uuid.UUID(dept_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门 ID 无效")
    dept = (await db.execute(select(Department).where(Department.id == did))).scalar_one_or_none()
    if not dept:
        raise HTTPException(status_code=404, detail="部门不存在")
    query = select(User).where(User.department == dept.name)
    count_q = select(func.count(User.id)).where(User.department == dept.name)
    total = (await db.execute(count_q)).scalar()
    users = (await db.execute(
        query.order_by(User.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    )).scalars().all()
    return ApiResponse(data={
        "department": dept.name,
        "items": [{
            "id": str(u.id),
            "username": u.username,
            "display_name": u.display_name,
            "employee_no": u.employee_no,
            "email": u.email,
            "role": u.role,
            "status": u.status,
        } for u in users],
        "total": total,
        "page": page,
        "page_size": page_size,
    })


@router.post("/departments/{dept_id}/members", response_model=ApiResponse)
async def assign_department_members(
    dept_id: str,
    body: DepartmentMemberAssign,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """添加部门成员：将指定用户的 department 置为部门名（部门成员按 User.department 名称匹配）"""
    try:
        did = uuid.UUID(dept_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门 ID 无效")
    dept = (await db.execute(select(Department).where(Department.id == did))).scalar_one_or_none()
    if not dept:
        raise HTTPException(status_code=404, detail="部门不存在")
    if not body.user_ids:
        raise HTTPException(status_code=400, detail="未选择用户")

    ids: list[uuid.UUID] = []
    for raw in body.user_ids:
        try:
            ids.append(uuid.UUID(raw))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail=f"无效的用户ID: {raw}")
    users = (await db.execute(select(User).where(User.id.in_(ids)))).scalars().all()
    found = {u.id for u in users}
    missing = [str(i) for i in ids if i not in found]
    if missing:
        raise HTTPException(status_code=404, detail=f"用户不存在: {', '.join(missing)}")

    for u in users:
        u.department = dept.name
    await db.flush()
    counts = await _dept_member_counts(db)
    return ApiResponse(
        message=f"已将 {len(users)} 位用户加入部门「{dept.name}」",
        data={"assigned": len(users), "department": _dept_payload(dept, counts)},
    )


@router.delete("/departments/{dept_id}/members/{user_id}", response_model=ApiResponse)
async def remove_department_member(
    dept_id: str,
    user_id: str,
    current_user: dict = Depends(PermissionChecker(["user:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """移除部门成员：将该用户的 department 置空"""
    try:
        did = uuid.UUID(dept_id)
        uid = uuid.UUID(user_id)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="部门 ID 或用户 ID 无效")
    dept = (await db.execute(select(Department).where(Department.id == did))).scalar_one_or_none()
    if not dept:
        raise HTTPException(status_code=404, detail="部门不存在")
    user = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.department == dept.name:
        user.department = None
        await db.flush()
    counts = await _dept_member_counts(db)
    return ApiResponse(
        message=f"已将用户「{user.username}」移出部门「{dept.name}」",
        data={"removed": True, "department": _dept_payload(dept, counts)},
    )


# ==================== 安全策略 ====================

@router.get("/security-policy", response_model=ApiResponse)
async def get_security_policy(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """获取安全策略（密码/登录/密级/审计），持久化于 system_configs.config['security']"""
    cfg = await _get_or_create_system_config(db)
    merged = dict(DEFAULT_SECURITY_POLICY)
    merged.update((cfg.config or {}).get("security", {}) or {})
    return ApiResponse(data=merged)


@router.put("/security-policy", response_model=ApiResponse)
async def update_security_policy(
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """保存安全策略"""
    cfg = await _get_or_create_system_config(db)
    merged_cfg = dict(DEFAULT_SYSTEM_CONFIG)
    merged_cfg.update(cfg.config or {})
    policy = dict(DEFAULT_SECURITY_POLICY)
    policy.update((cfg.config or {}).get("security", {}) or {})
    for k, v in data.items():
        if k in DEFAULT_SECURITY_POLICY:
            policy[k] = v
    merged_cfg["security"] = policy
    cfg.config = merged_cfg
    cfg.updated_by = uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None
    await db.flush()
    return ApiResponse(message="安全策略已保存", data=policy)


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
    keyword: str | None = Query(None, description="按名称/编码模糊搜索"),
    status: str | None = Query(None, description="active/disabled"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """获取租户列表（含成员数/知识库数统计）"""
    from app.models.knowledge import KnowledgeBase
    from app.models.user import Tenant

    count_query = select(func.count()).select_from(Tenant)
    query = select(Tenant)
    if keyword:
        kw = f"%{keyword}%"
        query = query.where(or_(Tenant.name.ilike(kw), Tenant.code.ilike(kw)))
        count_query = count_query.where(or_(Tenant.name.ilike(kw), Tenant.code.ilike(kw)))
    if status:
        query = query.where(Tenant.status == status)
        count_query = count_query.where(Tenant.status == status)

    total = (await db.execute(count_query)).scalar() or 0
    result = await db.execute(
        query.offset((page - 1) * page_size).limit(page_size).order_by(Tenant.created_at.desc())
    )
    tenants = result.scalars().all()

    # 批量统计用户数 / 知识库数
    user_counts: dict = {}
    kb_counts: dict = {}
    if tenants:
        tids = [t.id for t in tenants]
        uc = (await db.execute(
            select(User.tenant_id, func.count(User.id)).where(User.tenant_id.in_(tids)).group_by(User.tenant_id)
        )).all()
        user_counts = {str(tid): c for tid, c in uc}
        kc = (await db.execute(
            select(KnowledgeBase.tenant_id, func.count(KnowledgeBase.id)).where(KnowledgeBase.tenant_id.in_(tids)).group_by(KnowledgeBase.tenant_id)
        )).all()
        kb_counts = {str(tid): c for tid, c in kc}

    return ApiResponse(data={
        "items": [{
            "id": str(t.id),
            "name": t.name,
            "code": t.code,
            "status": t.status,
            "config": t.config or {},
            "semantic_cache_threshold": t.semantic_cache_threshold,  # A3: NULL 表示用全局默认
            "user_count": user_counts.get(str(t.id), 0),
            "knowledge_base_count": kb_counts.get(str(t.id), 0),
            "created_at": to_utc_iso(t.created_at),
        } for t in tenants],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/tenants", response_model=ApiResponse)
async def create_tenant(
    data: dict,
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """创建租户（name/code 必填，code 全局唯一）"""
    from app.models.user import Tenant
    name = (data.get("name") or "").strip()
    code = (data.get("code") or "").strip()
    if not name or not code:
        raise HTTPException(status_code=400, detail="租户名称和编码不能为空")

    dup = (await db.execute(select(Tenant).where(Tenant.code == code))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=400, detail="租户编码已存在")

    tenant = Tenant(
        name=name,
        code=code,
        status=data.get("status") or "active",
        config=data.get("config") or {},
    )
    if data.get("semantic_cache_threshold") is not None:
        threshold = float(data["semantic_cache_threshold"])
        if not (0.0 <= threshold <= 1.0):
            raise HTTPException(status_code=400, detail="semantic_cache_threshold 取值范围 0.0~1.0")
        tenant.semantic_cache_threshold = threshold

    db.add(tenant)
    await db.flush()
    # 自动初始化默认配置与配额
    try:
        await _get_or_create_tenant_config(db, tenant.id)
        await _get_or_create_tenant_quota(db, tenant.id)
    except Exception:
        raise HTTPException(status_code=500, detail="租户初始化失败")
    return ApiResponse(message="租户创建成功", data={"tenant_id": str(tenant.id)})


@router.get("/tenants/{tenant_id}", response_model=ApiResponse)
async def get_tenant(
    tenant_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """租户详情"""
    from app.models.knowledge import KnowledgeBase
    from app.models.skill import Skill
    from app.models.user import Tenant

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    t = result.scalar_one_or_none()
    if not t:
        raise HTTPException(status_code=404, detail="租户不存在")

    user_count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == tenant_id)
    )).scalar() or 0
    kb_count = (await db.execute(
        select(func.count(KnowledgeBase.id)).where(KnowledgeBase.tenant_id == tenant_id)
    )).scalar() or 0
    skill_count = (await db.execute(
        select(func.count(Skill.id)).where(Skill.tenant_id == tenant_id)
    )).scalar() or 0

    return ApiResponse(data={
        "id": str(t.id),
        "name": t.name,
        "code": t.code,
        "status": t.status,
        "config": t.config or {},
        "semantic_cache_threshold": t.semantic_cache_threshold,
        "user_count": user_count,
        "knowledge_base_count": kb_count,
        "skill_count": skill_count,
        "created_at": to_utc_iso(t.created_at),
    })


@router.put("/tenants/{tenant_id}", response_model=ApiResponse)
async def update_tenant(
    tenant_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新租户配置

    支持字段：
    - name / status / config：租户基础信息
    - semantic_cache_threshold：A3 租户级语义缓存阈值（NULL 用全局默认，0.0~1.0）
    更新后自动失效 Redis 中的租户阈值缓存（key: tenant:cache_threshold:{tid}），下次请求重新加载
    """
    from app.core.security import get_redis
    from app.models.user import Tenant

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    if data.get("name"):
        tenant.name = data["name"].strip()
    if data.get("status") in ("active", "disabled"):
        tenant.status = data["status"]
    if isinstance(data.get("config"), dict):
        tenant.config = data["config"]

    # A3: semantic_cache_threshold 字段（白名单）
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


@router.delete("/tenants/{tenant_id}", response_model=ApiResponse)
async def disable_tenant(
    tenant_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """停用租户（软删除：有数据时改为 disabled，不物理删除）"""
    from app.models.user import Tenant

    result = await db.execute(select(Tenant).where(Tenant.id == tenant_id))
    tenant = result.scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    user_count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == tenant_id)
    )).scalar() or 0
    if user_count > 0:
        tenant.status = "disabled"
        await db.flush()
        return ApiResponse(message="租户存在关联用户，已改为停用状态")

    await db.delete(tenant)
    return ApiResponse(message="租户已删除")


# ==================== 租户成员管理 ====================

@router.get("/tenants/{tenant_id}/users", response_model=ApiResponse)
async def list_tenant_users(
    tenant_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["tenant:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """租户成员列表（租户管理员仅可查看本租户）"""
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)

    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    count_query = select(func.count()).select_from(User).where(User.tenant_id == tenant_id)
    total = (await db.execute(count_query)).scalar() or 0
    result = await db.execute(
        select(User).where(User.tenant_id == tenant_id)
        .offset((page - 1) * page_size).limit(page_size).order_by(User.created_at.desc())
    )
    users = result.scalars().all()

    return ApiResponse(data={
        "items": [{
            "id": str(u.id),
            "username": u.username,
            "display_name": u.display_name,
            "email": u.email,
            "role": u.role,
            "status": u.status,
            "employee_no": u.employee_no,
            "created_at": to_utc_iso(u.created_at),
        } for u in users],
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, (total + page_size - 1) // page_size),
    })


@router.post("/tenants/{tenant_id}/users", response_model=ApiResponse)
async def assign_tenant_user(
    tenant_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["tenant:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """分配用户到租户（支持单个 user_id 或批量 user_ids），租户管理员仅可分配无租户的全局用户"""
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)

    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    if tenant.status != "active":
        raise HTTPException(status_code=400, detail="租户已停用，无法分配用户")

    user_ids = data.get("user_ids") or ([data["user_id"]] if data.get("user_id") else [])
    if not user_ids:
        raise HTTPException(status_code=400, detail="请指定要分配的用户")

    assigned = 0
    for uid in user_ids:
        user = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
        if user:
            user.tenant_id = tenant_id
            assigned += 1
    await db.flush()
    return ApiResponse(message=f"已分配 {assigned} 个用户到租户")


@router.delete("/tenants/{tenant_id}/users/{user_id}", response_model=ApiResponse)
async def remove_tenant_user(
    tenant_id: uuid.UUID,
    user_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:manage", "tenant:user:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """将用户移出租户（租户管理员仅可操作本租户）"""
    _ensure_admin_tenant_access(current_user, tenant_id)
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.tenant_id != tenant_id:
        raise HTTPException(status_code=400, detail="该用户不属于此租户")
    user.tenant_id = None
    await db.flush()
    return ApiResponse(message="用户已移出租户")


# ==================== 租户数据洞察 ====================

@router.get("/tenants/{tenant_id}/stats", response_model=ApiResponse)
async def get_tenant_stats(
    tenant_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:manage", "tenant:analytics:view"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """租户数据洞察：用户/知识库/知识条目/技能/审批工作流 规模统计（租户管理员仅可查看本租户）"""
    from app.models.approval import ApprovalWorkflow
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.models.skill import Skill
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)

    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    user_count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == tenant_id)
    )).scalar() or 0
    kb_count = (await db.execute(
        select(func.count(KnowledgeBase.id)).where(KnowledgeBase.tenant_id == tenant_id)
    )).scalar() or 0
    item_count = (await db.execute(
        select(func.count(KnowledgeItem.id)).where(KnowledgeItem.kb_id.in_(
            select(KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
        ))
    )).scalar() or 0
    skill_count = (await db.execute(
        select(func.count(Skill.id)).where(Skill.tenant_id == tenant_id)
    )).scalar() or 0
    approval_count = (await db.execute(
        select(func.count(ApprovalWorkflow.id)).where(ApprovalWorkflow.tenant_id == tenant_id)
    )).scalar() or 0

    return ApiResponse(data={
        "tenant_id": str(tenant_id),
        "tenant_name": tenant.name,
        "user_count": user_count,
        "knowledge_base_count": kb_count,
        "knowledge_item_count": item_count,
        "skill_count": skill_count,
        "approval_count": approval_count,
    })


# ==================== 多租户：配置中心 / 资源配额 ====================

@router.get("/tenants/{tenant_id}/config", response_model=ApiResponse)
async def get_tenant_config(
    tenant_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:config:view", "tenant:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """获取租户级配置（租户管理员仅可查看本租户）"""
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")
    cfg = await _get_or_create_tenant_config(db, tenant_id)
    # 合并默认值，保证前端总能拿到完整字段
    merged = dict(DEFAULT_TENANT_CONFIG)
    merged.update(cfg.config or {})
    return ApiResponse(data={
        "tenant_id": str(tenant_id),
        "config": merged,
        "semantic_cache_threshold": cfg.semantic_cache_threshold,
        "updated_at": to_utc_iso(cfg.updated_at),
    })


@router.put("/tenants/{tenant_id}/config", response_model=ApiResponse)
async def update_tenant_config(
    tenant_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["tenant:config:edit", "tenant:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """更新租户级配置（白名单字段，防止注入任意键）"""
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    cfg = await _get_or_create_tenant_config(db, tenant_id)
    allowlist = set(DEFAULT_TENANT_CONFIG.keys()) | {"semantic_cache_threshold"}
    incoming = data.get("config")
    if isinstance(incoming, dict):
        merged = dict(DEFAULT_TENANT_CONFIG)
        merged.update(cfg.config or {})
        for k, v in incoming.items():
            if k in allowlist:
                merged[k] = v
        cfg.config = merged

    if "semantic_cache_threshold" in data:
        thr = data["semantic_cache_threshold"]
        if thr is not None:
            try:
                thr = float(thr)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="semantic_cache_threshold 必须为数字或 null")
            if not (0.0 <= thr <= 1.0):
                raise HTTPException(status_code=400, detail="semantic_cache_threshold 取值范围 0.0~1.0")
        cfg.semantic_cache_threshold = thr

    cfg.updated_by = uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None
    await db.flush()
    return ApiResponse(message="租户配置已更新", data={
        "tenant_id": str(tenant_id),
        "config": cfg.config,
        "semantic_cache_threshold": cfg.semantic_cache_threshold,
    })


@router.get("/tenants/{tenant_id}/quota", response_model=ApiResponse)
async def get_tenant_quota(
    tenant_id: uuid.UUID,
    current_user: dict = Depends(PermissionChecker(["tenant:manage", "tenant:analytics:view"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """获取租户资源配额及当前使用量（租户管理员仅可查看本租户）"""
    from app.models.knowledge import KnowledgeBase, KnowledgeItem
    from app.models.user import Tenant
    _ensure_admin_tenant_access(current_user, tenant_id)
    tenant = (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none()
    if not tenant:
        raise HTTPException(status_code=404, detail="租户不存在")

    quota = await _get_or_create_tenant_quota(db, tenant_id)
    user_count = (await db.execute(
        select(func.count(User.id)).where(User.tenant_id == tenant_id)
    )).scalar() or 0
    kb_count = (await db.execute(
        select(func.count(KnowledgeBase.id)).where(KnowledgeBase.tenant_id == tenant_id)
    )).scalar() or 0
    kb_ids = select(KnowledgeBase.id).where(KnowledgeBase.tenant_id == tenant_id)
    item_count = (await db.execute(
        select(func.count(KnowledgeItem.id)).where(KnowledgeItem.kb_id.in_(kb_ids))
    )).scalar() or 0

    # 设计稿增强：补存储 / 技能 / Agent / 对话用量（配额进度条）
    storage_bytes = (await db.execute(
        select(func.coalesce(func.sum(KnowledgeItem.file_size), 0)).where(KnowledgeItem.kb_id.in_(kb_ids))
    )).scalar() or 0
    storage_mb = round((storage_bytes or 0) / (1024 * 1024), 2)

    from app.models.agent import AgentTemplate
    from app.models.chat import ChatSession
    from app.models.skill import Skill
    skill_count = (await db.execute(
        select(func.count(Skill.id)).where(Skill.tenant_id == tenant_id)
    )).scalar() or 0
    agent_count = (await db.execute(
        select(func.count(AgentTemplate.id)).where(AgentTemplate.tenant_id == tenant_id)
    )).scalar() or 0
    chat_count = (await db.execute(
        select(func.count(ChatSession.id)).where(ChatSession.tenant_id == tenant_id)
    )).scalar() or 0
    today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    chat_today = (await db.execute(
        select(func.count(ChatSession.id)).where(ChatSession.tenant_id == tenant_id, ChatSession.created_at >= today_start)
    )).scalar() or 0

    return ApiResponse(data={
        "tenant_id": str(tenant_id),
        "quota": {
            "max_users": quota.max_users,
            "max_knowledge_bases": quota.max_knowledge_bases,
            "max_knowledge_items": quota.max_knowledge_items,
            "max_storage_mb": quota.max_storage_mb,
            "max_api_calls_per_day": quota.max_api_calls_per_day,
            "max_concurrent_chats": quota.max_concurrent_chats,
        },
        "usage": {
            "users": user_count,
            "knowledge_bases": kb_count,
            "knowledge_items": item_count,
            "storage_mb": storage_mb,
            "skills": skill_count,
            "agents": agent_count,
            "chats": chat_count,
            "chats_today": chat_today,
        },
        "updated_at": to_utc_iso(quota.updated_at),
    })


@router.put("/tenants/{tenant_id}/quota", response_model=ApiResponse)
async def update_tenant_quota(
    tenant_id: uuid.UUID,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["tenant:manage"])),
    db: AsyncSession = Depends(get_db),
):
    """更新租户资源配额（仅全局管理员可操作；数值 < 0 视为 0 表示不限制）"""
    from app.models.user import Tenant
    if not (await db.execute(select(Tenant).where(Tenant.id == tenant_id))).scalar_one_or_none():
        raise HTTPException(status_code=404, detail="租户不存在")
    quota = await _get_or_create_tenant_quota(db, tenant_id)
    fields = {"max_users", "max_knowledge_bases", "max_knowledge_items", "max_storage_mb", "max_api_calls_per_day", "max_concurrent_chats"}
    for f in fields:
        if f in data:
            try:
                v = int(data[f])
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail=f"{f} 必须为整数")
            setattr(quota, f, max(0, v))
    quota.updated_by = uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None
    await db.flush()
    return ApiResponse(message="租户配额已更新，下次创建资源时生效")


# ==================== 对话配置：热门问题 ====================

def _resolve_tenant_id(current_user: dict) -> uuid.UUID | None:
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
    from app.services.hot_questions import invalidate_cache, replace_manual_config, set_count, set_strategy

    tenant_id = _resolve_tenant_id(current_user)
    strategy = data.get("strategy")
    manual_questions = data.get("manual_questions")
    count = data.get("count")

    if strategy is None and manual_questions is None and count is None:
        raise HTTPException(status_code=400, detail="至少需要传入 strategy 或 manual_questions 或 count")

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

    # 3.1 保存自动模式展示数量（影响首页自动列表条数）
    if count is not None:
        if not isinstance(count, int) or isinstance(count, bool) or not (1 <= count <= 12):
            raise HTTPException(status_code=400, detail="count 必须为 1~12 的整数")
        await set_count(tenant_id, count)

    # 4. 兜底清空缓存（replace_manual_config / set_strategy / set_count 内部已清过，这里幂等）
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
    data: dict = Body(default={}),
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # S-3: 管理接口强制授权
    db: AsyncSession = Depends(get_db),
):
    """手动触发自动排名刷新（异步执行，立即返回 task_id）

    场景：管理员从 manual 切到 auto 后，希望立即看到统计结果，无需等待 Celery beat 整点触发
    可携带 count 指定展示条数，并同步刷新首页热门问题数量
    """
    from app.services.hot_questions import set_count, set_strategy, trigger_auto_refresh
    tenant_id = _resolve_tenant_id(current_user)

    # 切换/保持 auto 策略（管理员手动触发意味着希望走自动排名）
    await set_strategy(tenant_id, "auto")

    # 保存展示数量（可选，影响首页自动列表条数，设置(count)会清空结果缓存）
    count = data.get("count") if isinstance(data, dict) else None
    if count is not None:
        if not isinstance(count, int) or isinstance(count, bool) or not (1 <= count <= 12):
            raise HTTPException(status_code=400, detail="count 必须为 1~12 的整数")
        await set_count(tenant_id, count)

    # 触发自动排名刷新（异步执行，写库后会清空缓存，首页下次请求即为最新）
    task_id = await trigger_auto_refresh(tenant_id)
    return ApiResponse(
        message="已立即生效，自动排名刷新任务已提交" if task_id else "立即生效失败（请检查 Celery worker）",
        data={"task_id": task_id, "tenant_id": str(tenant_id) if tenant_id else None},
    )


# ==================== 索引重建（A6） ====================

@router.post("/rebuild-embeddings", response_model=ApiResponse)
async def rebuild_embeddings(
    kb_id: str | None = Query(None, description="指定知识库 ID；为空时全量重建"),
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


@router.post("/rebuild-graphs", response_model=ApiResponse)
async def rebuild_graphs(
    current_user: dict = Depends(PermissionChecker(["system:config"])),  # 仅 super_admin / admin
):
    """全量重建知识图谱（Neo4j 数据丢失/清空后一键重建）

    遍历所有已入库（indexed/approved/parsed）知识条目，批量重建实体关系到 Neo4j。
    异步执行，立即返回任务信息；实际建图由各 build_graph_task 完成。

    权限：仅 super_admin / admin 可触发。
    """
    from app.workers.graph_builder import rebuild_all_graphs_task
    try:
        result = rebuild_all_graphs_task.delay()
        return ApiResponse(
            message="全量重建知识图谱任务已提交",
            data={
                "task_id": result.id,
                "note": "任务异步执行，将遍历所有已入库知识条目重建实体关系。可在对话时通过图谱检索验证效果。",
            },
        )
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"任务提交失败: {e}")


# ========== P2-34: 用户活动日志 ==========
@router.get("/users/{user_id}/activity", response_model=ApiResponse)
async def get_user_activity(
    user_id: uuid.UUID,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(PermissionChecker(["system:view"])),
    db: AsyncSession = Depends(get_db),
):
    """获取指定用户的操作活动日志"""
    from app.models.analytics import AuditLog

    count_q = select(func.count(AuditLog.id)).where(AuditLog.user_id == user_id)
    total = (await db.execute(count_q)).scalar() or 0

    items_q = (
        select(AuditLog)
        .where(AuditLog.user_id == user_id)
        .order_by(AuditLog.created_at.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    result = await db.execute(items_q)
    logs = result.scalars().all()

    items = [
        {
            "id": str(log.id),
            "action_type": log.action,
            "resource_type": log.resource_type,
            "resource_id": str(log.resource_id) if log.resource_id else None,
            "detail": log.detail,
            "ip_address": log.ip_address,
            "user_agent": log.user_agent,
            "created_at": log.created_at.isoformat() if log.created_at else None,
        }
        for log in logs
    ]

    return ApiResponse(data={"items": items, "total": total, "page": page, "page_size": page_size})


# ========== P2-35: 系统配置管理（全局默认，持久化于 system_configs 表） ==========
@router.get("/config", response_model=ApiResponse)
async def get_system_config(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """获取系统配置（全局默认），返回 DB 持久化值 + settings 只读展示字段"""
    from app.core.config import settings as app_settings
    cfg = await _get_or_create_system_config(db)
    merged = dict(DEFAULT_SYSTEM_CONFIG)
    merged.update(cfg.config or {})
    return ApiResponse(data={
        "app_name": merged.get("app_name", "企业知识库Agent"),
        "version": merged.get("version", "v1.0.0"),
        "deployment_mode": merged["deployment_mode"],
        "timezone": merged["timezone"],
        "max_upload_size": merged["max_upload_size"],
        "allowed_extensions": merged["allowed_file_types"] or list(app_settings.ALLOWED_EXTENSIONS),
        "llm_model": app_settings.LLM_MODEL,
        "embedding_model": app_settings.EMBEDDING_MODEL,
        "session_timeout": merged["session_timeout"],
        "auto_approve_enabled": merged["auto_approve_enabled"],
        "notification_enabled": merged["notification_enabled"],
        "backup_retention_days": merged["backup_retention_days"],
        "log_level": merged["log_level"],
        "max_concurrent_executions": merged["max_concurrent_executions"],
        # ---- 基础配置扩展字段（设计稿 B5） ----
        "document_storage_path": merged["document_storage_path"],
        "vector_db_address": merged["vector_db_address"],
        "allowed_file_types": merged["allowed_file_types"],
        "default_top_k": merged["default_top_k"],
        "similarity_threshold": merged["similarity_threshold"],
        "rerank_strategy": merged["rerank_strategy"],
        "vector_model": merged["vector_model"],
        "max_context_length": merged["max_context_length"],
        "temperature": merged["temperature"],
        "history_rounds": merged["history_rounds"],
        "stream_output": merged["stream_output"],
    })


@router.put("/config", response_model=ApiResponse)
async def update_system_config(
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config"])),
    db: AsyncSession = Depends(get_db),
):
    """更新系统配置（全局默认），持久化到 system_configs，供租户配置回落取用"""
    allowed_keys = set(DEFAULT_SYSTEM_CONFIG.keys())
    cfg = await _get_or_create_system_config(db)
    merged = dict(DEFAULT_SYSTEM_CONFIG)
    merged.update(cfg.config or {})
    for k, v in data.items():
        if k in allowed_keys:
            merged[k] = v
    cfg.config = merged
    cfg.updated_by = uuid.UUID(current_user["user_id"]) if current_user.get("user_id") else None
    await db.flush()
    return ApiResponse(message="配置已更新（全局默认，已持久化）", data=merged)


# ==================== 集成管理（设计稿 B7 / C） ====================

# 预置集成清单（与设计稿 admin.html「集成管理」区对齐）
INTEGRATION_PRESETS = [
    {"type": "wecom", "name": "企业微信", "description": "企业微信组织架构与消息同步，支持应用消息推送与通讯录导入。"},
    {"type": "dingtalk", "name": "钉钉", "description": "钉钉组织架构同步与工作通知，支持免登与机器人消息。"},
    {"type": "sso", "name": "SSO 单点登录", "description": "基于 OIDC/SAML 的统一身份认证，支持企业自有账号体系对接。"},
    {"type": "mail", "name": "邮件服务", "description": "SMTP 邮件网关，用于审批通知、报表订阅与密码找回邮件。"},
    {"type": "object_storage", "name": "对象存储", "description": "对接 S3 兼容对象存储，用于文档附件与备份文件的持久化存储。"},
    {"type": "vector_db", "name": "向量数据库", "description": "向量检索服务配置，管理 Milvus/Qdrant 连接与集合信息。"},
]
INTEGRATION_TYPE_LABELS = {p["type"]: p["name"] for p in INTEGRATION_PRESETS}


def _integration_payload(db_row: Integration | None, ptype: str) -> dict:
    preset = next((p for p in INTEGRATION_PRESETS if p["type"] == ptype), {})
    if not db_row:
        return {
            "type": preset["type"],
            "name": preset["name"],
            "description": preset.get("description", ""),
            "status": "disconnected",
            "configured": False,
            "config": {},
            "last_sync_at": None,
        }
    return {
        "type": db_row.type,
        "name": db_row.name or INTEGRATION_TYPE_LABELS.get(db_row.type, db_row.type),
        "description": db_row.description or preset.get("description", ""),
        "status": db_row.status,
        "configured": bool(db_row.config),
        "config": db_row.config or {},
        "last_sync_at": to_utc_iso(db_row.last_sync_at),
    }


@router.get("/integrations", response_model=ApiResponse)
async def list_integrations(
    current_user: dict = Depends(PermissionChecker(["system:config", "integration:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """获取集成列表（预置 6 项 + DB 已配置状态/最近同步）"""
    rows = (await db.execute(select(Integration))).scalars().all()
    by_type = {r.type: r for r in rows}
    items = [_integration_payload(by_type.get(p["type"]), p["type"]) for p in INTEGRATION_PRESETS]
    return ApiResponse(data={"items": items, "presets": INTEGRATION_PRESETS})


@router.put("/integrations/{itype}", response_model=ApiResponse)
async def update_integration(
    itype: str,
    data: dict,
    current_user: dict = Depends(PermissionChecker(["system:config", "integration:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """保存集成配置：写入 config 并将状态置为 connected（连通性校验后置）"""
    if itype not in INTEGRATION_TYPE_LABELS:
        raise HTTPException(status_code=404, detail=f"不支持的集成类型: {itype}")
    row = (await db.execute(select(Integration).where(Integration.type == itype))).scalar_one_or_none()
    if row is None:
        row = Integration(
            type=itype,
            name=data.get("name") or INTEGRATION_TYPE_LABELS[itype],
            description=data.get("description"),
            config={},
            status="disconnected",
        )
        db.add(row)
    if data.get("name"):
        row.name = data["name"]
    if "description" in data:
        row.description = data["description"]
    row.config = data.get("config") or row.config or {}
    if "status" in data and data["status"] in ("connected", "disconnected"):
        row.status = data["status"]
    elif data.get("config"):
        row.status = "connected"
    await db.flush()
    return ApiResponse(message=f"{INTEGRATION_TYPE_LABELS[itype]} 配置已保存", data=_integration_payload(row, row.type))


@router.post("/integrations/{itype}/disconnect", response_model=ApiResponse)
async def disconnect_integration(
    itype: str,
    current_user: dict = Depends(PermissionChecker(["system:config", "integration:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """断开集成连接"""
    if itype not in INTEGRATION_TYPE_LABELS:
        raise HTTPException(status_code=404, detail=f"不支持的集成类型: {itype}")
    row = (await db.execute(select(Integration).where(Integration.type == itype))).scalar_one_or_none()
    if row is None:
        row = Integration(type=itype, name=INTEGRATION_TYPE_LABELS[itype], status="disconnected")
        db.add(row)
    row.status = "disconnected"
    await db.flush()
    return ApiResponse(message=f"{INTEGRATION_TYPE_LABELS[itype]} 已断开", data=_integration_payload(row, row.type))


@router.post("/integrations/{itype}/sync", response_model=ApiResponse)
async def sync_integration(
    itype: str,
    current_user: dict = Depends(PermissionChecker(["system:config", "integration:manage"], any_of=True)),
    db: AsyncSession = Depends(get_db),
):
    """手动触发集成同步（更新最近同步时间）"""
    if itype not in INTEGRATION_TYPE_LABELS:
        raise HTTPException(status_code=404, detail=f"不支持的集成类型: {itype}")
    row = (await db.execute(select(Integration).where(Integration.type == itype))).scalar_one_or_none()
    if row is None:
        row = Integration(type=itype, name=INTEGRATION_TYPE_LABELS[itype], status="connected")
        db.add(row)
    if row.status != "connected":
        raise HTTPException(status_code=400, detail="集成未连接，请先配置并连接")
    row.last_sync_at = datetime.utcnow()
    await db.flush()
    return ApiResponse(message=f"{INTEGRATION_TYPE_LABELS[itype]} 同步成功", data=_integration_payload(row, row.type))


# ==================== 向量索引重建：进度 / 暂停 / 历史（设计稿 B8） ====================

@router.get("/rebuild-embeddings/status", response_model=ApiResponse)
async def get_rebuild_embeddings_status(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """获取向量索引重建进度（轮询）"""
    from app.services import rebuild_state
    return ApiResponse(data=rebuild_state.snapshot())


@router.post("/rebuild-embeddings/pause", response_model=ApiResponse)
async def pause_rebuild_embeddings(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """暂停向量索引重建（阻止新任务派发）"""
    from app.services import rebuild_state
    rebuild_state.pause()
    return ApiResponse(message="重建已暂停", data=rebuild_state.snapshot())


@router.post("/rebuild-embeddings/resume", response_model=ApiResponse)
async def resume_rebuild_embeddings(
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """恢复向量索引重建"""
    from app.services import rebuild_state
    rebuild_state.resume()
    return ApiResponse(message="重建已恢复", data=rebuild_state.snapshot())


@router.get("/rebuild-embeddings/history", response_model=ApiResponse)
async def list_rebuild_embeddings_history(
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """向量索引重建历史"""
    from app.services import rebuild_state
    return ApiResponse(data={"items": rebuild_state.list_history(kind="embeddings", limit=limit)})


@router.get("/rebuild-graphs/history", response_model=ApiResponse)
async def list_rebuild_graphs_history(
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(PermissionChecker(["system:config"])),
):
    """知识图谱重建历史"""
    from app.services import rebuild_state
    return ApiResponse(data={"items": rebuild_state.list_history(kind="graphs", limit=limit)})
