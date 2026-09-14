"""统一凭证保险库服务（P0）

将连接载体（数据源/连接器/集成）的敏感信息（DSN/token/password/OAuth secret）
加密落库，config 中只存引用（vault://cred/<id>），读取时解析、日志/API 返回时脱敏。

- AES-256-GCM 加密（密文格式与 app.core.data_security 一致：
  base64(nonce(12B) + ciphertext + tag(16B))）
- 密钥取 settings.CONNECTOR_VAULT_KEY，未配置回退 ENCRYPTION_KEY；
  均不可用或加密失败时降级为透传（PLAIN 前缀），保证业务连续性（与项目降级约定一致）。
- 向后兼容：历史明文 config（无 credential_ref）仍可正常运行。
"""
from __future__ import annotations

import base64
import hashlib
import os
import re
import threading
import uuid
from typing import Any

from app.core.config import settings
from app.core.logging import logger
from app.workers.db import sync_session_scope

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CRYPTO_AVAILABLE = False
    AESGCM = None

# 引用前缀：config 中敏感字段的占位
PREFIX = "vault://cred/"
# 明文降级前缀
_PLAIN_PREFIX = "PLAIN:"
_NONCE_LEN = 12

# 敏感字段 key 白名单（大小写不敏感、命中即视为凭证；值为 dict/list 时继续下钻）
# 含 H2 加固补充：pass / authorization / x-api-key / api-key / x-auth-token / auth_token / bearer
_SENSITIVE_KEYS: frozenset[str] = frozenset({
    "password", "passwd", "pwd", "pass", "secret", "secret_key", "secretkey",
    "access_key", "accesskey", "token", "api_key", "apikey", "private_key",
    "credential", "credentials", "sasl_password", "dsn",
    "connection_string", "conn_str", "auth",
    "authorization", "x-api-key", "api-key", "x-auth-token", "auth_token", "bearer",
})

# 敏感 key 的归一化片段（去掉 -_ 空格后小写再做子串判定），用于兜住白名单未穷举的变形键名。
# 取舍：宁可过度打码也不放过凭证；故只用「明显属于凭证词根」的片段，避免把 host/port/database/
# bucket/collection/topic/sql/url/method/headers/params/result_path 等普通字段误判为敏感。
_SENSITIVE_KEY_FRAGMENTS: tuple[str, ...] = (
    "password", "passwd", "pwd", "secret", "token", "apikey", "accesskey",
    "privatekey", "credential", "dsn", "connstr", "connectionstring", "authorization",
)
_KEY_NORM_RE = re.compile(r"[-_\s]")


class _VaultCrypto:
    """AES-256-GCM 加解密（线程安全单例）"""

    _instance: "_VaultCrypto | None" = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self) -> None:
        if getattr(self, "_initialized", False):
            return
        self._aesgcm: AESGCM | None = None
        self._load_key()
        self._initialized = True

    def _load_key(self) -> None:
        raw = getattr(settings, "CONNECTOR_VAULT_KEY", None) or getattr(
            settings, "ENCRYPTION_KEY", None
        )
        if not raw:
            logger.warning(
                "[vault] CONNECTOR_VAULT_KEY/ENCRYPTION_KEY 未配置，加密降级为明明文透传。"
            )
            return
        try:
            # ENCRYPTION_KEY 是 32 字符即可用；任意 key 通过 sha256 归一为 32 字节
            key_bytes = hashlib.sha256(raw.encode("utf-8")).digest()
        except Exception as exc:  # pragma: no cover
            logger.warning(f"[vault] 密钥解析失败，降级透传: {exc}")
            return
        if not _CRYPTO_AVAILABLE:
            logger.warning("[vault] cryptography 库未安装，加密降级为透传。")
            return
        self._aesgcm = AESGCM(key_bytes)
        logger.info("[vault] AES-256-GCM 凭证加密已就绪。")

    def encrypt(self, plaintext: str) -> str:
        raw = plaintext.encode("utf-8")
        if self._aesgcm is None:
            return _PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")
        try:
            nonce = os.urandom(_NONCE_LEN)
            combined = nonce + self._aesgcm.encrypt(nonce, raw, None)
            return base64.b64encode(combined).decode("ascii")
        except Exception as exc:  # pragma: no cover
            logger.warning(f"[vault] 加密失败，降级透传: {exc}")
            return _PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")

    def decrypt(self, ciphertext: str) -> str:
        if ciphertext.startswith(_PLAIN_PREFIX):
            try:
                raw = base64.b64decode(ciphertext[len(_PLAIN_PREFIX):])
                return raw.decode("utf-8", errors="replace")
            except Exception:
                return ciphertext
        if self._aesgcm is None:
            logger.warning("[vault] 密文存在但密钥未配置，无法解密。")
            return ciphertext
        try:
            combined = base64.b64decode(ciphertext)
            if len(combined) < _NONCE_LEN + 16:
                return ciphertext
            nonce = combined[:_NONCE_LEN]
            return self._aesgcm.decrypt(nonce, combined[_NONCE_LEN:], None).decode("utf-8", errors="replace")
        except Exception as exc:
            logger.warning(f"[vault] 解密失败: {exc}")
            return ciphertext


_vault_crypto = _VaultCrypto()


def is_ref(value: Any) -> bool:
    return isinstance(value, str) and value.startswith(PREFIX)


def is_sensitive_key(key: Any) -> bool:
    """判断字段名是否为敏感 key（H2 加固）。

    判定 = 「精确白名单」OR「归一化片段包含」：
    - 先按 key.strip().lower() 命中 _SENSITIVE_KEYS（含 pass/authorization/x-api-key 等补充项）；
    - 再把 key 去掉 ``-``/``_``/空白后小写，若包含 _SENSITIVE_KEY_FRAGMENTS 中任一片段
      （password/secret/token/apikey/accesskey/privatekey/credential/dsn/connstr/...）即视为敏感，
      兜住 ``x-api-key``/``authToken``/``db_password`` 等白名单未穷举的变形键名。

    取舍（docstring 声明）：**宁可过度打码也不放过凭证**，故 ``passenger``/``secretary`` 之类
    含凭证词根的普通字段也会被判为敏感；但 host/port/database/bucket/collection/topic/sql/url/
    method/headers/params/result_path 等不含凭证词根的字段不受影响。
    """
    if not isinstance(key, str):
        return False
    raw = key.strip().lower()
    if raw in _SENSITIVE_KEYS:
        return True
    norm = _KEY_NORM_RE.sub("", raw)
    return any(frag in norm for frag in _SENSITIVE_KEY_FRAGMENTS)


def make_ref(credential_id) -> str:
    return f"{PREFIX}{str(credential_id)}"


def store_secret(value: str, secret_kind: str = "generic", name: str | None = None,
                 tenant_id=None) -> str:
    """加密并落库一条凭证，返回 credential_ref（vault://cred/<id>）。"""
    from app.models.governance import VaultCredential
    if value is None:
        raise ValueError("[vault] 无法存储空凭证")
    ciphertext = _vault_crypto.encrypt(str(value))
    with sync_session_scope() as db:
        rec = VaultCredential(
            name=name or f"cred-{uuid.uuid4().hex[:12]}",
            secret_kind=secret_kind,
            ciphertext=ciphertext,
            tenant_id=tenant_id,
        )
        db.add(rec)
        db.flush()
        return make_ref(rec.id)


def _warn_plain_fallback(state: dict, key: Any) -> None:
    """加密密钥不可用时，首次命中敏感字段记一条 warning（避免静默把明文当密文存储）。"""
    if _vault_crypto._aesgcm is None and not state["warned"]:
        logger.warning(
            f"[vault] 加密密钥不可用，敏感字段 {key} 将以 PLAIN 透传降级存储（未真正加密）。"
        )
        state["warned"] = True


def _assert_ref_owned(ref_value: str, tenant_id) -> None:
    """校验「已是引用」的凭证归属（M1 越权使用防护）。

    防的是「越权使用」而非明文泄露：租户 A 在 config 里填租户 B 的 ``vault://cred/<id>``，
    若不做归属校验，后续 test/sync 会借用他人凭证。
    规则：仅允许「全局引用（凭证 tenant_id IS NULL）」或「等于传入 tenant_id 的引用」，
    否则抛 ValueError（fail-closed，注册接口据此返回 4xx）。
    非 UUID 形态的引用（如样例占位 ``vault://cred/<credential_id>``）无法归属校验，跳过。
    """
    from app.models.governance import VaultCredential
    try:
        cid = uuid.UUID(str(ref_value[len(PREFIX):]))
    except (ValueError, TypeError):
        return
    with sync_session_scope() as db:
        rec = db.get(VaultCredential, cid)
    if rec is None:
        raise ValueError("[vault] 引用的凭证不存在，已拒绝绑定")
    if rec.tenant_id is not None and (tenant_id is None or str(rec.tenant_id) != str(tenant_id)):
        raise ValueError("[vault] 拒绝绑定他租户凭证引用（越权使用防护）")


def store_sensitive_fields(config: dict, tenant_id=None, name_prefix: str = "connector") -> dict:
    """深遍历 config，把敏感字段的明文值加密落库并替换为 vault://cred/<id> 引用。

    规则（H2 加固后）：
    - 敏感 key 判定见 is_sensitive_key（精确白名单 + 归一化片段，大小写不敏感）。
    - 敏感 key 的值为**非空字符串**且尚不是引用 → store_secret(...) 入库并替换引用。
    - 敏感 key 的值为**list** → 对其中每个字符串元素**逐个**入库/替换（H2-a：不再跳过数组）；
      list 内的 dict/list 元素继续下钻。
    - 敏感 key 的值为 dict → 继续下钻（如 credentials / auth_config 按子 key 判定）。
    - 非敏感 key 的值原样保留（可读）。
    - 已是 vault://cred/ 引用 → 保留（幂等），但先经 _assert_ref_owned 做归属校验（M1）。
    - 返回新 dict，不修改入参。
    - 加密依赖不可用（未配置 CONNECTOR_VAULT_KEY/ENCRYPTION_KEY 或缺 cryptography）时，_VaultCrypto
      会降级为明文透传（PLAIN: 前缀），此时首次命中敏感字段会记录一条 warning，提示「未真正加密」。
    """
    state = {"warned": False}

    def _store_str(v: Any, k: Any) -> str:
        _warn_plain_fallback(state, k)
        return store_secret(
            v, secret_kind=str(k).strip().lower(),
            name=f"{name_prefix}:{k}", tenant_id=tenant_id,
        )

    def _handle_sensitive(k: Any, v: Any) -> Any:
        # 敏感 key：str 逐个入库；dict/list 下钻/逐元素处理；已引用则校验归属后保留
        if isinstance(v, dict):
            return _walk(v)
        if isinstance(v, list):
            return [_handle_item(k, item) for item in v]
        if isinstance(v, str) and v.strip():
            if is_ref(v):
                _assert_ref_owned(v, tenant_id)
                return v
            return _store_str(v, k)
        return v

    def _handle_item(k: Any, item: Any) -> Any:
        if isinstance(item, dict | list):
            return _walk(item)
        if isinstance(item, str) and item.strip():
            if is_ref(item):
                _assert_ref_owned(item, tenant_id)
                return item
            return _store_str(item, k)
        return item

    def _walk(node):
        if isinstance(node, dict):
            out: dict = {}
            for k, v in node.items():
                if is_sensitive_key(k):
                    out[k] = _handle_sensitive(k, v)
                elif isinstance(v, dict | list):
                    out[k] = _walk(v)
                else:
                    out[k] = v
            return out
        if isinstance(node, list):
            return [_walk(item) for item in node]
        return node

    return _walk(config)


def get_secret(credential_id, tenant_id=None) -> str | None:
    """按 credential_id 解密返回明文；未找到返回 None。

    tenant_id 非空时做归属校验（M1 越权使用防护）：凭证 tenant_id 非空且不等于传入 tenant_id 时
    拒绝解析（返回 None 并记 warning，不抛异常打断主流程）；凭证 tenant_id 为 None（全局）允许。
    tenant_id=None（内部/超管调用）不做限制。
    """
    from app.models.governance import VaultCredential
    try:
        cid = uuid.UUID(str(credential_id))
    except (ValueError, TypeError):
        return None
    with sync_session_scope() as db:
        rec = db.get(VaultCredential, cid)
        if rec is None:
            return None
        if tenant_id is not None and rec.tenant_id is not None and str(rec.tenant_id) != str(tenant_id):
            logger.warning(f"[vault] 拒绝跨租户解析凭证 ref={credential_id}（越权使用防护）")
            return None
        return _vault_crypto.decrypt(rec.ciphertext)


def resolve_value(value: Any, tenant_id=None) -> Any:
    """将单值解析：若为 vault://cred/<id> 引用则返回解密明文，否则原样返回。

    解析引用时透传 tenant_id 做归属校验（M1）。
    """
    if is_ref(value):
        return get_secret(value[len(PREFIX):], tenant_id)
    return value


def resolve_credentials(config: dict, tenant_id=None) -> dict:
    """深遍历 config，将 credential_ref 引用替换为明文（返回新 dict，不改原对象）。

    tenant_id 透传至 get_secret 做归属校验（M1 越权使用防护）。
    兼容两种形态：
    - 顶层映射 {"secret_a": "vault://cred/<id>", ...}（credential_ref 模式）
    - 内嵌任意层级，复杂结构（dict/list）串值中若整体等于引用也一并解析。
    """
    resolved = _resolve_node(config, tenant_id)
    return resolved


def _resolve_node(node, tenant_id=None):
    if isinstance(node, dict):
        return {k: _resolve_node(v, tenant_id) for k, v in node.items()}
    if isinstance(node, list):
        return [_resolve_node(v, tenant_id) for v in node]
    return resolve_value(node, tenant_id)


def mask_value(value: Any) -> Any:
    """对单值脱敏：引用 → 显示实际 credential_id 掩码；字面敏感字段 → 掩码。"""
    if is_ref(value):
        uid = value[len(PREFIX):]
        return f"vault://cred/{uid[:8]}…（已加密）"
    if isinstance(value, str) and value:
        # 对形如 token/password/secret 的值打码
        if len(value) <= 4:
            return "****"
        return value[:2] + "****" + value[-2:]
    return value


def mask_config(config: dict) -> dict:
    """返回可用于日志/API 输出的脱敏副本。

    引用保留说明但不暴露密文；字面字符串截断打码。
    """
    return _mask_node(config)


def _mask_node(node):
    if isinstance(node, dict):
        return {k: _mask_node(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_mask_node(v) for v in node]
    return mask_value(node)


def mask_sensitive_fields(config: dict) -> dict:
    """按 key 判定的脱敏副本（API 输出专用），返回新 dict。

    - 敏感 key（见 is_sensitive_key）：vault 引用 → vault://cred/<前8位>…（已加密）；
      普通字符串 → 前2位 + **** + 后2位（长度 ≤4 显示 ****）。
    - 敏感 key 的值为 list（H2-a）→ 对每个元素**逐个**打码（不再整体下钻导致漏打码）。
    - 非敏感 key（URL / host / port / database / bucket / collection / topic / 表名等）原样保留，
      便于用户核对「配了什么」。
    - dict/list 嵌套继续下钻（credentials / auth_config 等按子 key 判定）。
    与 store_sensitive_fields 对称（一个加密、一个打码），保持幂等。
    与 mask_config 的区别：mask_config 对任意字符串无差别打码，会打掉 URL/表名等可读信息，
    故 API 展示统一使用本函数。
    """

    def _mask_sensitive_value(v: Any) -> Any:
        if isinstance(v, dict):
            return _walk(v)
        if isinstance(v, list):
            return [_mask_sensitive_value(item) for item in v]
        return mask_value(v)

    def _walk(node):
        if isinstance(node, dict):
            out: dict = {}
            for k, v in node.items():
                if is_sensitive_key(k):
                    out[k] = _mask_sensitive_value(v)
                elif isinstance(v, dict | list):
                    out[k] = _walk(v)
                else:
                    out[k] = v
            return out
        if isinstance(node, list):
            return [_walk(item) for item in node]
        return node

    return _walk(config)