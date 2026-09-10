"""
安全认证模块：JWT Token、密码哈希、权限校验
"""
import re
import time
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import Depends, Header, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from passlib.context import CryptContext

from app.core.config import settings
from app.core.logging import logger

# Task 15/17: 懒加载可选依赖 (pyotp/qrcode/ldap3), 未安装时 MFA/LDAP 接口友好降级
try:
    import pyotp  # type: ignore
except ImportError:  # pragma: no cover
    pyotp = None  # type: ignore

try:
    import qrcode  # type: ignore
    import qrcode.image.pil  # noqa: F401  # type: ignore
    _QRCODE_AVAILABLE = True
except ImportError:  # pragma: no cover
    qrcode = None  # type: ignore
    _QRCODE_AVAILABLE = False

try:
    import ldap3  # type: ignore
except ImportError:  # pragma: no cover
    ldap3 = None  # type: ignore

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


def create_access_token(data: dict, expires_delta: timedelta | None = None) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    to_encode.update({"exp": expire, "type": "access", "jti": str(uuid.uuid4())})  # S-10: 加 jti 以支持黑名单
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    to_encode.update({"exp": expire, "type": "refresh", "jti": str(uuid.uuid4())})  # S-10: 加 jti 以支持黑名单
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_token(token: str) -> dict:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        return payload
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="无效的认证令牌")


# ========== Part A: 文件访问短期 token ==========
def create_file_access_token(user_id: str, item_id: str | None = None) -> str:
    """
    Part A: 签发 5 分钟有效文件访问 token。
    - claim type="file_access", 复用 JWT_SECRET_KEY 与 JWT_ALGORITHM
    - item_id 可选绑定：传入时写入 item_id claim，防止"拿一个 token 下载任意文件"
      （文件下载端点会校验 token 的 item_id 与请求条目一致）
    - 仅供 GET /api/v1/knowledge/items/{id}/file 通过 ?token= 鉴权使用
    """
    to_encode = {
        "sub": str(user_id),
        "type": "file_access",
        "jti": str(uuid.uuid4()),
    }
    if item_id is not None:
        to_encode["item_id"] = str(item_id)
    expire = datetime.now(UTC) + timedelta(minutes=5)
    to_encode["exp"] = expire
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def verify_file_access_token(token: str, expected_item_id: str | None = None) -> str:
    """
    Part A: 校验文件访问 token。
    - 校验签名 + 过期 + type == "file_access"
    - expected_item_id 非空时校验 token 携带的 item_id：
      - token 携带 item_id 且与期望值不一致 → 401（防 token 复用下载其他条目文件）
      - 未携带 item_id 的旧/通用 token 仅校验签名（文件下载端点仍会做条目级权限校验兜底）
    - 成功返回 user_id (sub claim); 失败抛 HTTPException(401, "文件访问 token 已过期")
    """
    try:
        payload = jwt.decode(token, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
    except JWTError:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="文件访问 token 已过期")
    if payload.get("type") != "file_access":
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="文件访问 token 已过期")
    user_id = payload.get("sub")
    if not user_id:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="文件访问 token 已过期")
    if expected_item_id is not None:
        token_item_id = payload.get("item_id")
        if token_item_id is not None and str(token_item_id) != str(expected_item_id):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="文件访问 token 已过期")
    return str(user_id)


# ========== Task 15: MFA / TOTP ==========
def create_mfa_token(data: dict) -> str:
    """
    Task 15: 生成短期 MFA 令牌 (默认 5 分钟), 用于登录二步验证。
    令牌 type="mfa", 仅可用于 POST /auth/login/mfa 完成登录, 不能作为 access token 使用。
    """
    to_encode = data.copy()
    expire = datetime.now(UTC) + timedelta(minutes=settings.MFA_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "type": "mfa", "jti": str(uuid.uuid4())})
    return jwt.encode(to_encode, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def generate_totp_secret() -> str:
    """Task 15: 生成 base32 编码的随机 TOTP secret"""
    if pyotp is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MFA 依赖 pyotp 未安装")
    return pyotp.random_base32()


def generate_totp_uri(secret: str, username: str, issuer: str | None = None) -> str:
    """Task 15: 生成 otpauth:// URI, 供二维码扫描导入 Authenticator 应用"""
    if pyotp is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MFA 依赖 pyotp 未安装")
    issuer_name = issuer or settings.MFA_ISSUER_NAME
    return pyotp.TOTP(secret).provisioning_uri(name=username, issuer_name=issuer_name)


def generate_totp_qrcode_data_uri(secret: str, username: str, issuer: str | None = None) -> str:
    """Task 15: 用 qrcode 生成 PNG 二维码, 返回 data URI (base64)"""
    if not _QRCODE_AVAILABLE:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MFA 依赖 qrcode 未安装")
    import base64
    import io

    uri = generate_totp_uri(secret, username, issuer)
    img = qrcode.make(uri)  # type: ignore[union-attr]
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"


def verify_totp(code: str, secret: str) -> bool:
    """Task 15: 校验 6 位 TOTP 码, valid_window=1 允许前后 30 秒时钟漂移"""
    if pyotp is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="MFA 依赖 pyotp 未安装")
    if not code or not secret:
        return False
    try:
        return bool(pyotp.TOTP(secret).verify(code, valid_window=1))
    except Exception:  # noqa: BLE001
        return False


# ========== Task 17: LDAP / AD 域认证 ==========
def ldap_authenticate(username: str, password: str) -> dict | None:
    """
    Task 17: 使用 ldap3 连接 LDAP 服务器验证用户身份。
    - 用 LDAP_USER_DN_TEMPLATE.format(username=...) 构造用户 DN
    - bind 成功即视为认证通过, 返回用户属性 dict
    - LDAP 未启用 / 不可达 / 未配置时返回 None
    - 可选: 若配置了 LDAP_BIND_DN, 先管理员 bind 再搜索用户属性 (department/email/displayName)
    返回 dict 字段: {username, email, display_name, department}
    """
    if not settings.LDAP_ENABLED:
        return None
    if ldap3 is None:
        logger.warning("[LDAP] ldap3 库未安装, 无法进行 LDAP 认证")
        return None
    if not settings.LDAP_SERVER or not settings.LDAP_USER_DN_TEMPLATE:
        logger.warning("[LDAP] LDAP_SERVER 或 LDAP_USER_DN_TEMPLATE 未配置")
        return None
    if not username or not password:
        return None

    try:
        server = ldap3.Server(
            settings.LDAP_SERVER,
            use_ssl=settings.LDAP_USE_SSL,
            get_info=ldap3.ALL,  # type: ignore[union-attr]
        )
        user_dn = settings.LDAP_USER_DN_TEMPLATE.format(username=username)

        # 1) 用户 bind 验证身份
        conn = ldap3.Connection(  # type: ignore[union-attr]
            server, user=user_dn, password=password, auto_bind=True, read_only=True
        )
        try:
            if not conn.bind():
                logger.info(f"[LDAP] 用户 bind 失败: {username}")
                return None
        except Exception as exc:  # noqa: BLE001
            logger.info(f"[LDAP] 用户 bind 异常 (凭据错误?): {username}: {exc}")
            return None

        # 2) 可选: 管理员 bind 搜索用户属性
        attrs: dict = {"username": username, "email": None, "display_name": None, "department": None}
        if settings.LDAP_BIND_DN and settings.LDAP_USER_SEARCH_BASE:
            try:
                admin_conn = ldap3.Connection(  # type: ignore[union-attr]
                    server,
                    user=settings.LDAP_BIND_DN,
                    password=settings.LDAP_BIND_PASSWORD,
                    auto_bind=True,
                    read_only=True,
                )
                try:
                    search_filter = f"(uid={username})"
                    admin_conn.search(
                        search_base=settings.LDAP_USER_SEARCH_BASE,
                        search_filter=search_filter,
                        attributes=["mail", "displayName", "department", "cn"],
                    )
                    if admin_conn.entries:
                        entry = admin_conn.entries[0]
                        attrs["email"] = _ldap_attr(entry, "mail")
                        attrs["display_name"] = _ldap_attr(entry, "displayName") or _ldap_attr(entry, "cn")
                        attrs["department"] = _ldap_attr(entry, "department")
                finally:
                    admin_conn.unbind()
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[LDAP] 管理员搜索用户属性失败, 跳过属性查询: {exc}")

        try:
            conn.unbind()
        except Exception:  # noqa: BLE001
            pass
        logger.info(f"[LDAP] 用户认证成功: {username}")
        return attrs
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[LDAP] 认证过程异常: {username}: {exc}")
        return None


def _ldap_attr(entry, attr_name: str) -> str | None:
    """Task 17: 从 ldap3 entry 安全读取属性首值"""
    try:
        val = entry[attr_name].value
        if isinstance(val, bytes):
            return val.decode("utf-8", errors="ignore")
        return str(val) if val is not None else None
    except Exception:  # noqa: BLE001
        return None


# ========== Task 16: SSO (SAML 2.0) 辅助 ==========
def sso_is_configured() -> bool:
    """Task 16: 判断 SSO 是否已正确配置 (启用 + IdP/SP 关键参数齐全)"""
    return bool(
        settings.SSO_ENABLED
        and settings.SSO_IDP_SSO_URL
        and settings.SSO_IDP_ENTITY_ID
        and settings.SSO_SP_ACS_URL
    )


def generate_sp_metadata_xml() -> str:
    """
    Task 16: 生成 SP 元数据 XML。
    本框架不依赖 pysaml2, 直接拼装最小可用 SP 元数据, 供 IdP 导入。
    完整签名/密钥需在生产环境配合 pysaml2 + xmlsec1 使用。
    """
    from xml.sax.saxutils import escape

    entity_id = escape(settings.SSO_SP_ENTITY_ID or "rag-knowlg-sp")
    acs_url = escape(settings.SSO_SP_ACS_URL or "")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<md:EntityDescriptor xmlns:md="urn:oasis:names:tc:SAML:2.0:metadata" '
        f'entityID="{entity_id}">'
        '<md:SPSSODescriptor protocolSupportEnumeration="urn:oasis:names:tc:SAML:2.0:protocol">'
        '<md:NameIDFormat>urn:oasis:names:tc:SAML:1.1:nameid-format:emailAddress</md:NameIDFormat>'
        f'<md:AssertionConsumerService Binding="urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST" '
        f'Location="{acs_url}" index="0" isDefault="true"/>'
        '</md:SPSSODescriptor>'
        '</md:EntityDescriptor>'
    )


def parse_saml_response(saml_response_b64: str) -> dict | None:
    """
    Task 16: 解析 SAML Response, 提取用户身份信息。
    使用 pysaml2 lazy import; 未安装或解析失败返回 None。
    返回 dict: {name_id, attributes}
    生产环境需校验签名 + 防重放, 本框架仅做最小实现。
    """
    if not sso_is_configured():
        return None
    try:
        import base64

        from saml2 import BINDING_HTTP_POST  # type: ignore
        from saml2.client import Saml2Client  # type: ignore
        from saml2.config import Config as Saml2Config  # type: ignore
    except ImportError:
        logger.warning("[SSO] pysaml2 未安装, 无法解析 SAML Response")
        return None

    try:
        config = {
            "entityid": settings.SSO_SP_ENTITY_ID,
            "metadata": {
                "remote": [{
                    "entityid": settings.SSO_IDP_ENTITY_ID,
                    "name": "IdP",
                    "single_sign_on_service": {
                        (settings.SSO_IDP_SSO_URL, BINDING_HTTP_POST),
                    },
                }],
            },
            "service": {
                "sp": {
                    "endpoints": {
                        "assertion_consumer_service": [
                            (settings.SSO_SP_ACS_URL, BINDING_HTTP_POST),
                        ],
                    },
                    "allow_unsolicited": True,
                },
            },
        }
        if settings.SSO_X509_CERT:
            config["key_file"] = settings.SSO_X509_CERT
        sp_config = Saml2Config()
        sp_config.load(config)
        client = Saml2Client(config=sp_config)
        saml_xml = base64.b64decode(saml_response_b64)
        authn_response = client.parse_authn_request_response(
            saml_xml, BINDING_HTTP_POST
        )
        if not authn_response or not authn_response.name_id:
            return None
        attrs = {}
        try:
            attrs = dict(authn_response.ava) if hasattr(authn_response, "ava") and authn_response.ava else {}
        except Exception:  # noqa: BLE001
            attrs = {}
        return {
            "name_id": authn_response.name_id.text,
            "attributes": attrs,
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"[SSO] SAML Response 解析失败: {exc}")
        return None


async def get_current_user(
    token: str = Depends(oauth2_scheme),
    x_tenant: str | None = Header(None, alias="X-Tenant-Id"),
) -> dict:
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

    role = payload.get("role")
    tenant_id = payload.get("tenant_id")
    # 平台级租户切换：可切换到"当前用户可访问的租户"。
    # 规则 —— super_admin/admin 可切换所有启用租户；其他用户可切换其被授权(user_tenant_access)
    # 或本身份租户的租户（多租户用户）。无权/停用则拒绝（before 亦不回退为）
    # switched_tenant_id 标记显式切换，供各模块作用域辅助识别。
    switched_tenant_id = None
    if isinstance(x_tenant, str) and x_tenant:
        try:
            requested = uuid.UUID(x_tenant)
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(status_code=400, detail="无效的租户ID")
        if str(requested) != (tenant_id or ""):
            if not await _tenant_switch_allowed(user_id, role, requested):
                raise HTTPException(status_code=400, detail="无权访问该租户或租户已停用")
        switched_tenant_id = str(requested)
        tenant_id = switched_tenant_id

    return {
        "user_id": user_id,
        "tenant_id": tenant_id,
        "role": role,
        "switched_tenant_id": switched_tenant_id,
        # 设备会话：来自 access token 负载，用于安全设置"当前设备"标记与下线
        "sid": payload.get("sid"),
    }


async def _tenant_is_active(tid: uuid.UUID) -> bool:
    """校验租户是否存在且启用"""
    from sqlalchemy import select

    from app.core.database import async_session_factory
    from app.models.user import Tenant
    try:
        async with async_session_factory() as db:
            row = (await db.execute(select(Tenant).where(Tenant.id == tid))).scalar_one_or_none()
            return bool(row and row.status == "active")
    except Exception:  # noqa: BLE001
        return False


async def _tenant_switch_allowed(user_id: str, role: str | None, tid: uuid.UUID) -> bool:
    """判断用户是否可以切换到目标租户。

    - super_admin / admin：任意启用租户
    - 其他用户：须在 user_tenant_access 授权表中被授予该租户访问权
    """
    if role in ("super_admin", "admin"):
        return await _tenant_is_active(tid)
    from sqlalchemy import select

    from app.core.database import async_session_factory
    from app.models.user import UserTenantAccess
    try:
        async with async_session_factory() as db:
            row = (await db.execute(
                select(UserTenantAccess).where(
                    UserTenantAccess.user_id == uuid.UUID(user_id),
                    UserTenantAccess.tenant_id == tid,
                )
            )).scalar_one_or_none()
            return row is not None
    except Exception:  # noqa: BLE001
        return False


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
    """权限校验器

    any_of=False 时要求具备全部 required_permissions；
    any_of=True 时满足任一即通过（用于"全局管理员 或 租户管理员"这类场景）。
    """

    def __init__(self, required_permissions: list[str], any_of: bool = False):
        self.required_permissions = required_permissions
        self.any_of = any_of

    async def __call__(self, current_user: dict = Depends(get_current_user)):
        # 简化实现：基于角色校验
        role = current_user.get("role", "viewer")
        role_permissions = ROLE_PERMISSIONS.get(role, [])
        if self.any_of:
            if not any(perm in role_permissions for perm in self.required_permissions):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"权限不足: {', '.join(self.required_permissions)}",
                )
        else:
            for perm in self.required_permissions:
                if perm not in role_permissions:
                    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=f"权限不足: {perm}")
        return current_user


# 角色权限映射
ROLE_PERMISSIONS = {
    "super_admin": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "chat:export",
        "user:manage", "system:config", "system:view", "audit:view", "analytics:view",
        "ops:view", "ops:config", "ops:deploy", "ops:manage", "tenant:manage",
        "integration:manage",
    ],
    "admin": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "chat:export",
        "user:manage", "system:view", "audit:view", "analytics:view",
        "ops:view", "ops:config", "ops:deploy", "ops:manage", "tenant:manage",
        "integration:manage",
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
    # 多租户：租户管理员。权限范围限定在本租户内（由租户过滤中间件/辅助函数保证），
    # 可管理本租户用户、查看/编辑本租户配置、查看本租户数据看板，不可跨租户操作。
    "tenant_admin": [
        "knowledge:view", "knowledge:create", "knowledge:edit", "knowledge:delete", "knowledge:approve",
        "chat:use", "chat:history:view", "chat:export",
        "tenant:user:manage",
        "tenant:config:view", "tenant:config:edit",
        "tenant:analytics:view",
        "analytics:view",
    ],
}


# 权限码 → 中文说明（用于权限矩阵展示）
PERMISSION_LABELS = {
    "knowledge:view": "知识条目查看",
    "knowledge:create": "知识条目创建",
    "knowledge:edit": "知识条目编辑",
    "knowledge:delete": "知识条目删除",
    "knowledge:approve": "知识审批",
    "chat:use": "智能对话使用",
    "chat:history:view": "对话历史查看",
    "chat:export": "对话导出",
    "user:manage": "用户与角色管理",
    "system:config": "系统配置",
    "integration:manage": "集成管理",
    "audit:view": "审计日志查看",
    "analytics:view": "数据看板查看",
    "ops:view": "运维监控查看",
    "ops:config": "运维参数配置",
    "ops:deploy": "触发部署",
    "ops:manage": "运维管理操作",
    "system:view": "系统信息查看",
    "tenant:manage": "租户管理",
    "tenant:user:manage": "管理本租户用户",
    "tenant:config:view": "查看本租户配置",
    "tenant:config:edit": "编辑本租户配置",
    "tenant:analytics:view": "查看本租户数据看板",
}

# 角色码 → 中文名称
ROLE_LABELS = {
    "super_admin": "超级管理员",
    "admin": "管理员",
    "knowledge_manager": "知识管理员",
    "approver": "审批人",
    "editor": "编辑者",
    "viewer": "只读用户",
    "api_user": "API用户",
    "tenant_admin": "租户管理员",
}
