"""
认证 API 接口
"""
import os
import uuid

import aiofiles
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.logging import logger
from app.core.security import (
    blacklist_token,
    check_account_lockout,
    clear_login_failures,
    create_access_token,
    # Part A: 文件访问短期 token
    create_file_access_token,
    # Task 15: MFA
    create_mfa_token,
    create_refresh_token,
    decode_token,
    generate_sp_metadata_xml,
    generate_totp_qrcode_data_uri,
    generate_totp_secret,
    generate_totp_uri,
    get_current_user,
    hash_password,
    # Task 17: LDAP
    ldap_authenticate,
    parse_saml_response,
    record_login_failure,
    # Task 16: SSO
    sso_is_configured,
    validate_password_strength,
    verify_password,
    verify_totp,
)
from app.models.user import Tenant, User, UserSession
from app.schemas import (
    ApiResponse,
    ChangePasswordRequest,
    MFALoginRequest,
    # Task 15 / 16
    MFAVerifyRequest,
    RefreshTokenRequest,
    SSOCallbackRequest,
    UpdateProfileRequest,
    UserCreate,
    UserLogin,
    to_utc_iso,
)

router = APIRouter()


def _user_public_dict(user: User) -> dict:
    """构造对外的用户信息 dict (避免泄露密码 hash)"""
    return {
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "display_name": user.display_name,
        "avatar": user.avatar,
        "mfa_enabled": bool(user.mfa_enabled),
        "employee_no": user.employee_no,
        "department": getattr(user, "department", None),
        "phone": getattr(user, "phone", None),
        "position": getattr(user, "position", None),
    }


def _issue_tokens(user: User, sid: str | None = None) -> dict:
    """为用户签发 access_token + refresh_token"""
    token_data = {
        "sub": str(user.id),
        "tenant_id": str(user.tenant_id) if user.tenant_id else None,
        "role": user.role,
    }
    if sid:
        token_data["sid"] = sid
    return {
        "access_token": create_access_token(token_data),
        "refresh_token": create_refresh_token(token_data),
        "token_type": "bearer",
    }


async def _record_session(request: Request, db: AsyncSession, user: User) -> str:
    """登录时记录一条设备会话，返回 sid（随 token 签发）"""
    from uuid import uuid4
    sid = str(uuid4())
    ua = request.headers.get("user-agent", "")
    # 简易设备名：取 UA 中的浏览器/系统片段
    device_name = _guess_device_name(ua)
    db.add(UserSession(
        user_id=user.id,
        sid=sid,
        device_name=device_name,
        ip_address=request.client.host if request.client else None,
        user_agent=ua[:300],
    ))
    await db.commit()
    return sid


def _guess_device_name(ua: str) -> str:
    ua = ua or ""
    lower = ua.lower()
    if "edg" in lower:
        browser = "Edge"
    elif "firefox" in lower:
        browser = "Firefox"
    elif "chrome" in lower:
        browser = "Chrome"
    elif "safari" in lower:
        browser = "Safari"
    else:
        browser = "浏览器"
    if "windows" in lower:
        os = "Windows"
    elif "mac os" in lower:
        os = "macOS"
    elif "android" in lower:
        os = "Android"
    elif "iphone" in lower or "ios" in lower:
        os = "iOS"
    else:
        os = "设备"
    return f"{browser} · {os}"


async def _resolve_default_tenant_id(db: AsyncSession) -> uuid.UUID | None:
    """服务端决定新注册用户的归属租户：优先启用状态且 code='default' 的租户，
    否则取最早创建的启用租户；系统无启用租户时返回 None（用户暂不归属租户）。"""
    default_tenant = (await db.execute(
        select(Tenant).where(Tenant.status == "active", Tenant.code == "default")
    )).scalar_one_or_none()
    if default_tenant:
        return default_tenant.id
    first = (await db.execute(
        select(Tenant).where(Tenant.status == "active").order_by(Tenant.created_at.asc()).limit(1)
    )).scalars().first()
    if first:
        return first.id
    logger.info("[注册] 系统无启用租户，新注册用户暂不归属租户")
    return None


@router.post("/register", response_model=ApiResponse)
async def register(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    """用户注册"""
    result = await db.execute(select(User).where(User.username == user_data.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="用户名已存在")

    validate_password_strength(user_data.password)  # S-9: 密码强度校验

    # 安全修复：注册接口忽略客户端传入的 role/tenant_id（防止自注册提权为 super_admin
    # 或注入他人租户），角色强制为 viewer，租户由服务端默认租户机制决定。
    user = User(
        username=user_data.username,
        hashed_password=hash_password(user_data.password),
        email=user_data.email,
        role="viewer",
        tenant_id=await _resolve_default_tenant_id(db),
    )
    db.add(user)
    await db.flush()

    return ApiResponse(message="注册成功", data={"user_id": str(user.id), "role": "viewer"})


@router.post("/login", response_model=ApiResponse)
async def login(login_data: UserLogin, request: Request, db: AsyncSession = Depends(get_db)):
    """
    用户登录
    - Task 17: 支持 auth_type=local (默认) / ldap (AD 域账号)
    - Task 15: 若用户已启用 MFA, 返回 mfa_required + mfa_token, 由 /auth/login/mfa 完成登录
    """
    auth_type = (login_data.auth_type or "local").lower()

    # S-9: 登录前检查账号是否已被锁定
    await check_account_lockout(login_data.username)

    if auth_type == "ldap":
        # ===== Task 17: LDAP / AD 域账号登录 =====
        if not settings.LDAP_ENABLED:
            raise HTTPException(status_code=400, detail="LDAP 域认证未启用")
        ldap_info = ldap_authenticate(login_data.username, login_data.password)
        if not ldap_info:
            await record_login_failure(login_data.username)
            raise HTTPException(status_code=401, detail="域账号认证失败")
        # 查找/创建本地用户
        result = await db.execute(select(User).where(User.username == login_data.username))
        user = result.scalar_one_or_none()
        if not user:
            user = User(
                username=login_data.username,
                hashed_password=None,  # LDAP 用户不在本地存密码
                email=ldap_info.get("email"),
                display_name=ldap_info.get("display_name") or login_data.username,
                role=settings.LDAP_DEFAULT_ROLE,
                status="active",
            )
            db.add(user)
            await db.flush()
        if user.status != "active":
            raise HTTPException(status_code=403, detail="账号已被禁用")
        await clear_login_failures(login_data.username)
        from datetime import datetime
        user.last_login_at = datetime.utcnow()
        await db.commit()
        # LDAP 用户默认不走 MFA (域账号已有第二因子策略)
        sid = await _record_session(request, db, user)
        tokens = _issue_tokens(user, sid)
        return ApiResponse(
            message="域账号登录成功",
            data={**tokens, "user": _user_public_dict(user), "auth_type": "ldap"},
        )

    # ===== Task 17: 本地账号登录 =====
    result = await db.execute(select(User).where(User.username == login_data.username))
    user = result.scalar_one_or_none()

    if not user or not user.hashed_password or not verify_password(login_data.password, user.hashed_password):
        # S-9: 密码错误时记录失败次数
        await record_login_failure(login_data.username)
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    if user.status != "active":
        raise HTTPException(status_code=403, detail="账号已被禁用")

    # S-9: 登录成功后清除失败计数
    await clear_login_failures(login_data.username)

    # Task 15: 若用户启用 MFA, 不直接下发 access_token, 改发短期 mfa_token
    if user.mfa_enabled and user.mfa_secret:
        mfa_token = create_mfa_token({
            "sub": str(user.id),
            "tenant_id": str(user.tenant_id) if user.tenant_id else None,
            "role": user.role,
            "purpose": "mfa_login",
        })
        return ApiResponse(
            message="需要 MFA 二步验证",
            data={
                "mfa_required": True,
                "mfa_token": mfa_token,
                "username": user.username,
            },
        )

    # 更新最后登录时间 (数据库字段为 TIMESTAMP WITHOUT TIME ZONE, 须用 naive datetime)
    from datetime import datetime
    user.last_login_at = datetime.utcnow()
    await db.commit()

    sid = await _record_session(request, db, user)
    tokens = _issue_tokens(user, sid)
    return ApiResponse(
        message="登录成功",
        data={**tokens, "user": _user_public_dict(user), "auth_type": "local"},
    )


@router.post("/login/mfa", response_model=ApiResponse)
async def login_with_mfa(data: MFALoginRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """Task 15: MFA 二步登录 - 用 mfa_token + totp_code 完成登录"""
    payload = decode_token(data.mfa_token)
    if payload.get("type") != "mfa":
        raise HTTPException(status_code=401, detail="无效的 MFA 令牌")
    if payload.get("purpose") != "mfa_login":
        raise HTTPException(status_code=401, detail="MFA 令牌用途不正确")

    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=401, detail="MFA 令牌缺少用户信息")

    try:
        user_uuid = uuid.UUID(user_id)
    except (ValueError, TypeError):
        raise HTTPException(status_code=401, detail="MFA 令牌用户信息无效")

    result = await db.execute(select(User).where(User.id == user_uuid))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    if user.status != "active":
        raise HTTPException(status_code=403, detail="账号已被禁用")
    if not user.mfa_enabled or not user.mfa_secret:
        raise HTTPException(status_code=400, detail="用户未启用 MFA")

    if not verify_totp(data.totp_code, user.mfa_secret):
        raise HTTPException(status_code=401, detail="MFA 验证码不正确")

    from datetime import datetime
    user.last_login_at = datetime.utcnow()
    await db.commit()

    sid = await _record_session(request, db, user)
    tokens = _issue_tokens(user, sid)
    return ApiResponse(
        message="登录成功",
        data={**tokens, "user": _user_public_dict(user), "auth_type": "local"},
    )


@router.post("/refresh", response_model=ApiResponse)
async def refresh_token(request: RefreshTokenRequest, db: AsyncSession = Depends(get_db)):
    """刷新令牌（校验设备会话未撤销，实现"踢出"）"""
    payload = decode_token(request.refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="无效的刷新令牌")

    sid = payload.get("sid")
    if sid:
        sid_row = (await db.execute(
            select(UserSession).where(UserSession.sid == sid)
        )).scalar_one_or_none()
        if not sid_row:
            raise HTTPException(status_code=401, detail="会话不存在，请重新登录")
        if sid_row.is_revoked:
            raise HTTPException(status_code=401, detail="该设备会话已下线，请重新登录")
        from datetime import datetime
        sid_row.last_active_at = datetime.utcnow()
        await db.commit()

    token_data = {"sub": payload["sub"], "tenant_id": payload.get("tenant_id"), "role": payload.get("role")}
    if sid:
        token_data["sid"] = sid
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)

    return ApiResponse(
        message="令牌刷新成功",
        data={"access_token": access_token, "refresh_token": refresh_token, "token_type": "bearer"}
    )


@router.get("/me", response_model=ApiResponse)
async def get_me(current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """获取当前用户信息"""
    result = await db.execute(select(User).where(User.id == current_user["user_id"]))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    # 多租户：返回用户租户归属（供前端租户管理员自服务面板定位本租户）
    tenant_name = tenant_code = None
    if user.tenant_id:
        from app.models.user import Tenant
        t = (await db.execute(select(Tenant).where(Tenant.id == user.tenant_id))).scalar_one_or_none()
        if t:
            tenant_name = t.name
            tenant_code = t.code

    return ApiResponse(data={
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "display_name": user.display_name,
        "avatar": user.avatar,
        "tenant_id": str(user.tenant_id) if user.tenant_id else None,
        "tenant_name": tenant_name,
        "tenant_code": tenant_code,
        "created_at": to_utc_iso(user.created_at),
    })


@router.get("/me/tenants", response_model=ApiResponse)
async def my_accessible_tenants(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """当前用户可访问的租户列表（平台级租户切换器数据源）

    - super_admin / admin：全部启用租户
    - 其他用户：默认归属租户 + user_tenant_access 授权的租户
    """
    from app.models.user import UserTenantAccess
    role = current_user.get("role")
    if role in ("super_admin", "admin"):
        rows = (await db.execute(
            select(Tenant).where(Tenant.status == "active").order_by(Tenant.name)
        )).scalars().all()
        return ApiResponse(data=[{"id": str(t.id), "name": t.name, "code": t.code} for t in rows])

    tenant_map: dict = {}
    own = current_user.get("tenant_id")
    if own:
        t = (await db.execute(select(Tenant).where(Tenant.id == uuid.UUID(own)))).scalar_one_or_none()
        if t and t.status == "active":
            tenant_map[str(t.id)] = t
    acc_tids = (await db.execute(
        select(UserTenantAccess.tenant_id).where(UserTenantAccess.user_id == uuid.UUID(current_user["user_id"]))
    )).scalars().all()
    if acc_tids:
        rows = (await db.execute(
            select(Tenant).where(Tenant.id.in_(acc_tids), Tenant.status == "active").order_by(Tenant.name)
        )).scalars().all()
        for t in rows:
            tenant_map[str(t.id)] = t

    # 首次登录但无任何租户权限：默认落到系统默认租户（code='default'，否则取第一个启用租户），
    # 保证租户切换器长驻展示并有可访问内容。
    if not tenant_map:
        default_tenant = (await db.execute(
            select(Tenant).where(Tenant.status == "active", Tenant.code == "default")
        )).scalar_one_or_none()
        if default_tenant:
            tenant_map[str(default_tenant.id)] = default_tenant
        else:
            first = (await db.execute(
                select(Tenant).where(Tenant.status == "active").order_by(Tenant.created_at.asc()).limit(1)
            )).scalars().first()
            if first:
                tenant_map[str(first.id)] = first

    return ApiResponse(data=[{"id": str(t.id), "name": t.name, "code": t.code} for t in tenant_map.values()])


@router.get("/app-info", response_model=ApiResponse)
async def public_app_info(db: AsyncSession = Depends(get_db)):
    """公开应用信息（登录/注册页无需登录即可读取版本号）"""
    from app.api.v1.admin import DEFAULT_SYSTEM_CONFIG, _get_or_create_system_config
    cfg = await _get_or_create_system_config(db)
    merged = dict(DEFAULT_SYSTEM_CONFIG)
    merged.update(cfg.config or {})
    return ApiResponse(data={
        "app_name": merged.get("app_name", "企业智能助手"),
        "version": merged.get("version", "v1.0.0"),
    })


@router.get("/tenant-options", response_model=ApiResponse)
async def tenant_options(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """全部启用租户（供租户切换器"申请租户"选择），标注当前用户是否已可访问"""
    from app.models.user import UserTenantAccess
    rows = (await db.execute(
        select(Tenant).where(Tenant.status == "active").order_by(Tenant.name)
    )).scalars().all()
    role = current_user.get("role")
    accessible_ids: set = set()
    if role in ("super_admin", "admin"):
        accessible_ids = {str(t.id) for t in rows}
    else:
        own = current_user.get("tenant_id")
        if own:
            accessible_ids.add(str(own))
        acc = (await db.execute(
            select(UserTenantAccess.tenant_id).where(UserTenantAccess.user_id == uuid.UUID(current_user["user_id"]))
        )).scalars().all()
        accessible_ids.update(str(x) for x in acc)
    return ApiResponse(data=[
        {"id": str(t.id), "name": t.name, "code": t.code, "accessible": str(t.id) in accessible_ids}
        for t in rows
    ])


@router.put("/me/password", response_model=ApiResponse)
async def change_password(
    data: ChangePasswordRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """修改密码"""
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if not user.hashed_password or not verify_password(data.old_password, user.hashed_password):
        raise HTTPException(status_code=400, detail="原密码不正确")

    validate_password_strength(data.new_password)  # S-9: 新密码强度校验

    user.hashed_password = hash_password(data.new_password)
    await db.commit()
    return ApiResponse(message="密码修改成功")


@router.put("/me/profile", response_model=ApiResponse)
async def update_profile(
    data: UpdateProfileRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """更新个人信息"""
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if data.display_name is not None:
        user.display_name = data.display_name
    if data.email is not None:
        user.email = data.email
    if data.phone is not None:
        user.phone = data.phone or None
    if data.department is not None:
        user.department = data.department or None
    if data.position is not None:
        user.position = data.position or None

    await db.commit()
    return ApiResponse(message="个人信息更新成功", data={
        "display_name": user.display_name,
        "email": user.email,
        "phone": user.phone,
        "department": user.department,
        "position": user.position,
        "employee_no": user.employee_no,
    })


@router.post("/me/avatar", response_model=ApiResponse)
async def upload_avatar(
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """上传头像"""
    # 验证文件类型
    allowed_types = {"image/jpeg", "image/png", "image/gif", "image/webp"}
    if file.content_type not in allowed_types:
        raise HTTPException(status_code=400, detail="仅支持 JPG/PNG/GIF/WebP 格式")

    # 验证文件大小 (5MB)
    content = await file.read()
    if len(content) > 5 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="文件大小不能超过5MB")

    # 保存文件
    upload_dir = "data/avatars"
    os.makedirs(upload_dir, exist_ok=True)
    EXT_BY_CONTENT_TYPE = {"image/jpeg": "jpg", "image/png": "png", "image/gif": "gif", "image/webp": "webp"}
    file_ext = EXT_BY_CONTENT_TYPE.get(file.content_type, "png")  # S-13: 扩展名由 content_type 决定，忽略用户 filename
    file_path = f"{upload_dir}/{current_user['user_id']}.{file_ext}"

    async with aiofiles.open(file_path, "wb") as f:
        await f.write(content)

    # 更新用户头像路径
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if user:
        user.avatar = f"/{file_path}"
        await db.commit()

    return ApiResponse(message="头像上传成功", data={"avatar": f"/{file_path}"})


@router.post("/logout")
async def logout(request: Request, current_user: dict = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """登出：将当前 access token 加入黑名单使其失效 (S-10)，并撤销对应设备会话"""
    token = request.headers.get("Authorization", "").replace("Bearer ", "")
    payload = decode_token(token) if token else {}
    jti = payload.get("jti")
    exp = payload.get("exp")
    await blacklist_token(jti, exp)  # S-10: 注销令牌加入黑名单

    sid = payload.get("sid")
    if sid:
        sid_row = (await db.execute(
            select(UserSession).where(UserSession.sid == sid)
        )).scalar_one_or_none()
        if sid_row:
            sid_row.is_revoked = True
            await db.commit()
    return ApiResponse(message="已登出")


@router.get("/me/sessions", response_model=ApiResponse)
async def list_my_sessions(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """安全设置：当前用户的设备会话列表"""
    current_sid = current_user.get("sid")
    rows = (await db.execute(
        select(UserSession)
        .where(UserSession.user_id == uuid.UUID(current_user["user_id"]))
        .order_by(UserSession.last_active_at.desc())
    )).scalars().all()
    return ApiResponse(data=[{
        "id": str(s.id),
        "sid": s.sid,
        "device_name": s.device_name,
        "ip_address": s.ip_address,
        "user_agent": s.user_agent,
        "created_at": to_utc_iso(s.created_at),
        "last_active_at": to_utc_iso(s.last_active_at),
        "is_revoked": s.is_revoked,
        "is_current": bool(current_sid) and s.sid == current_sid,
    } for s in rows])


@router.post("/me/sessions/{session_id}/revoke", response_model=ApiResponse)
async def revoke_session(
    session_id: str,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """安全设置：下线（撤销）指定设备会话"""
    row = (await db.execute(
        select(UserSession).where(
            UserSession.id == uuid.UUID(session_id),
            UserSession.user_id == uuid.UUID(current_user["user_id"]),
        )
    )).scalar_one_or_none()
    if not row:
        raise HTTPException(status_code=404, detail="会话不存在")
    if row.sid == current_user.get("sid"):
        raise HTTPException(status_code=400, detail="不能下线当前设备，请使用退出登录")
    row.is_revoked = True
    await db.commit()
    return ApiResponse(message="已下线该设备会话")


@router.post("/file-token", response_model=ApiResponse)
async def get_file_access_token(
    item_id: uuid.UUID | None = Query(None, description="可选：绑定目标知识条目，防止 token 复用下载任意文件"),
    current_user: dict = Depends(get_current_user),
):
    """Part A: 签发 5 分钟有效文件访问 token，供 GET /knowledge/items/{id}/file 通过 ?token= 鉴权
    - 传入 item_id 时 token 绑定该条目（下载端点校验 item_id 一致）
    - 不传 item_id 的通用 token 仍会受下载端点条目级密级/KB 成员权限校验约束
    """
    token = create_file_access_token(current_user["user_id"], str(item_id) if item_id else None)
    return ApiResponse(data={"token": token, "expires_in": 300})


# ========== Task 15: MFA 多因子认证管理 ==========
@router.post("/mfa/setup", response_model=ApiResponse)
async def mfa_setup(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Task 15: MFA 启用第一步 - 生成 TOTP secret 并保存 (未启用状态), 返回 QR code data URI。
    用户需用 Authenticator 扫码, 再调用 /auth/mfa/verify 输入 6 位码完成启用。
    """
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA 已启用, 无需重复设置")

    secret = generate_totp_secret()
    user.mfa_secret = secret  # 保存但 mfa_enabled 仍为 False, 验证通过后才启用
    await db.commit()

    try:
        qr_data_uri = generate_totp_qrcode_data_uri(
            secret=secret,
            username=user.username,
            issuer=settings.MFA_ISSUER_NAME,
        )
    except HTTPException:
        # qrcode 未安装时降级返回 otpauth URI, 由前端自行生成二维码
        qr_data_uri = None
    otpauth_uri = generate_totp_uri(
        secret=secret,
        username=user.username,
        issuer=settings.MFA_ISSUER_NAME,
    )

    return ApiResponse(
        message="MFA 设置已初始化, 请扫码并输入验证码完成启用",
        data={
            "secret": secret,
            "qr_code": qr_data_uri,
            "otpauth_uri": otpauth_uri,
            "mfa_enabled": False,
        },
    )


@router.post("/mfa/verify", response_model=ApiResponse)
async def mfa_verify(
    data: MFAVerifyRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 15: MFA 启用第二步 - 验证 TOTP 码, 验证成功后置 mfa_enabled=True"""
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA 已启用")

    if not user.mfa_secret:
        raise HTTPException(status_code=400, detail="请先调用 /auth/mfa/setup 生成 MFA 密钥")

    if not verify_totp(data.code, user.mfa_secret):
        raise HTTPException(status_code=401, detail="验证码不正确")

    user.mfa_enabled = True
    await db.commit()

    return ApiResponse(message="MFA 已成功启用", data={"mfa_enabled": True})


@router.post("/mfa/disable", response_model=ApiResponse)
async def mfa_disable(
    data: MFAVerifyRequest,
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 15: 禁用 MFA - 需再次验证 TOTP 码, 验证成功后清空 mfa_secret"""
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")

    if not user.mfa_enabled:
        raise HTTPException(status_code=400, detail="MFA 未启用")

    if not user.mfa_secret or not verify_totp(data.code, user.mfa_secret):
        raise HTTPException(status_code=401, detail="验证码不正确")

    user.mfa_enabled = False
    user.mfa_secret = None
    await db.commit()

    return ApiResponse(message="MFA 已禁用", data={"mfa_enabled": False})


@router.get("/mfa/status", response_model=ApiResponse)
async def mfa_status(
    current_user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Task 15: 查询当前用户 MFA 启用状态 (供个人设置页展示)"""
    result = await db.execute(select(User).where(User.id == uuid.UUID(current_user["user_id"])))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return ApiResponse(data={"mfa_enabled": bool(user.mfa_enabled)})


# ========== Task 16: SSO 单点登录 (SAML 2.0) ==========
@router.get("/sso/config", response_model=ApiResponse)
async def sso_config():
    """Task 16: 返回 SSO 启用状态, 供前端决定是否显示 SSO 登录按钮"""
    return ApiResponse(data={
        "enabled": bool(settings.SSO_ENABLED),
        "configured": sso_is_configured(),
        "providers": ["saml"] if settings.SSO_ENABLED else [],
    })


@router.get("/sso/metadata")
async def sso_metadata():
    """Task 16: 返回 SP 元数据 XML, 供 IdP 导入"""
    if not sso_is_configured():
        raise HTTPException(status_code=503, detail="SSO 未配置, 无法生成元数据")
    xml = generate_sp_metadata_xml()
    return Response(content=xml, media_type="application/xml")


@router.get("/sso/{provider}")
async def sso_login(provider: str, request: Request):
    """
    Task 16: 发起 SAML 登录, 重定向到 IdP。
    本框架未实现 AuthnRequest 签名生成, 需 IdP 配置时返回 redirect_url 供前端跳转。
    未配置或未安装 pysaml2 时返回 503。
    """
    if not sso_is_configured():
        raise HTTPException(status_code=503, detail="SSO 未配置或不可用")
    try:
        from saml2 import BINDING_HTTP_REDIRECT  # type: ignore
        from saml2.client import Saml2Client  # type: ignore
        from saml2.config import Config as Saml2Config  # type: ignore
    except ImportError:
        raise HTTPException(status_code=503, detail="SSO 依赖 pysaml2 未安装")

    try:
        config = {
            "entityid": settings.SSO_SP_ENTITY_ID,
            "metadata": {
                "remote": [{
                    "entityid": settings.SSO_IDP_ENTITY_ID,
                    "name": "IdP",
                    "single_sign_on_service": {
                        (settings.SSO_IDP_SSO_URL, BINDING_HTTP_REDIRECT),
                    },
                }],
            },
            "service": {
                "sp": {
                    "endpoints": {
                        "assertion_consumer_service": [
                            (settings.SSO_SP_ACS_URL, BINDING_HTTP_REDIRECT),
                        ],
                    },
                    "allow_unsolicited": True,
                },
            },
        }
        sp_config = Saml2Config()
        sp_config.load(config)
        client = Saml2Client(config=sp_config)
        req_id, info = client.prepare_for_authenticate(relay_state=provider)
        redirect_url = info.get("headers", [])[0][1] if info.get("headers") else None
        if not redirect_url:
            raise HTTPException(status_code=500, detail="无法生成 SAML AuthnRequest")
        from fastapi.responses import RedirectResponse
        return RedirectResponse(url=redirect_url)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[SSO] 发起 SAML 登录失败: {exc}")
        raise HTTPException(status_code=503, detail="SSO 登录暂不可用")


@router.post("/sso/callback", response_model=ApiResponse)
async def sso_callback(data: SSOCallbackRequest, request: Request, db: AsyncSession = Depends(get_db)):
    """
    Task 16: SAML ACS 端点 - 解析 SAML Response, 查找/创建用户并签发 JWT。
    未配置/未安装 pysaml2/解析失败时返回 503。
    """
    if not sso_is_configured():
        raise HTTPException(status_code=503, detail="SSO 未配置")

    saml_info = parse_saml_response(data.SAMLResponse)
    if not saml_info:
        raise HTTPException(status_code=401, detail="SAML Response 解析失败或 SSO 不可用")

    name_id = saml_info.get("name_id") or ""
    attrs = saml_info.get("attributes") or {}
    if not name_id:
        raise HTTPException(status_code=401, detail="SAML Response 缺少用户标识")

    # 以 name_id 作为 username (若为邮箱则取本地名), 也可取 attrs 中的 uid
    username = name_id.split("@")[0] if "@" in name_id else name_id
    email = attrs.get("email") or attrs.get("mail") or (name_id if "@" in name_id else None)
    if isinstance(email, list):
        email = email[0] if email else None
    display_name = attrs.get("displayName") or attrs.get("cn") or username
    if isinstance(display_name, list):
        display_name = display_name[0] if display_name else None

    result = await db.execute(select(User).where(User.username == username))
    user = result.scalar_one_or_none()
    if not user:
        user = User(
            username=username,
            hashed_password=None,  # SSO 用户不在本地存密码
            email=email if isinstance(email, str) else None,
            display_name=display_name if isinstance(display_name, str) else username,
            role="viewer",
            status="active",
        )
        db.add(user)
        await db.flush()
    if user.status != "active":
        raise HTTPException(status_code=403, detail="账号已被禁用")

    from datetime import datetime
    user.last_login_at = datetime.utcnow()
    await db.commit()

    sid = await _record_session(request, db, user)
    tokens = _issue_tokens(user, sid)
    return ApiResponse(
        message="SSO 登录成功",
        data={**tokens, "user": _user_public_dict(user), "auth_type": "sso"},
    )
