"""
认证 API 接口
"""
import os
import uuid
import aiofiles
from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.core.database import get_db
from app.core.security import (
    hash_password, verify_password, create_access_token,
    create_refresh_token, decode_token, get_current_user
)
from app.models.user import User, Tenant
from app.schemas import (
    UserCreate, UserLogin, TokenResponse, RefreshTokenRequest, UserResponse,
    ChangePasswordRequest, UpdateProfileRequest, ApiResponse
)

router = APIRouter()


@router.post("/register", response_model=ApiResponse)
async def register(user_data: UserCreate, db: AsyncSession = Depends(get_db)):
    """用户注册"""
    result = await db.execute(select(User).where(User.username == user_data.username))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="用户名已存在")

    user = User(
        username=user_data.username,
        hashed_password=hash_password(user_data.password),
        email=user_data.email,
        role=user_data.role,
    )
    db.add(user)
    await db.flush()

    return ApiResponse(message="注册成功", data={"user_id": str(user.id)})


@router.post("/login", response_model=ApiResponse)
async def login(login_data: UserLogin, db: AsyncSession = Depends(get_db)):
    """用户登录"""
    result = await db.execute(select(User).where(User.username == login_data.username))
    user = result.scalar_one_or_none()

    if not user or not verify_password(login_data.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="用户名或密码错误")

    if user.status != "active":
        raise HTTPException(status_code=403, detail="账号已被禁用")

    # 更新最后登录时间
    from datetime import datetime, timezone
    user.last_login_at = datetime.now(timezone.utc)

    token_data = {"sub": str(user.id), "tenant_id": str(user.tenant_id) if user.tenant_id else None, "role": user.role}
    access_token = create_access_token(token_data)
    refresh_token = create_refresh_token(token_data)

    return ApiResponse(
        message="登录成功",
        data={
            "access_token": access_token,
            "refresh_token": refresh_token,
            "token_type": "bearer",
            "user": {
                "id": str(user.id),
                "username": user.username,
                "email": user.email,
                "role": user.role,
                "display_name": user.display_name,
                "avatar": user.avatar,
            }
        }
    )


@router.post("/refresh", response_model=ApiResponse)
async def refresh_token(request: RefreshTokenRequest):
    """刷新令牌"""
    payload = decode_token(request.refresh_token)
    if payload.get("type") != "refresh":
        raise HTTPException(status_code=401, detail="无效的刷新令牌")

    token_data = {"sub": payload["sub"], "tenant_id": payload.get("tenant_id"), "role": payload.get("role")}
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

    return ApiResponse(data={
        "id": str(user.id),
        "username": user.username,
        "email": user.email,
        "role": user.role,
        "status": user.status,
        "display_name": user.display_name,
        "avatar": user.avatar,
        "created_at": user.created_at.isoformat() if user.created_at else None,
    })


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

    await db.commit()
    return ApiResponse(message="个人信息更新成功", data={
        "display_name": user.display_name,
        "email": user.email,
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
    file_ext = file.filename.rsplit(".", 1)[-1] if "." in file.filename else "png"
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
async def logout(current_user: dict = Depends(get_current_user)):
    """登出（客户端清除 token 即可）"""
    return ApiResponse(message="已登出")