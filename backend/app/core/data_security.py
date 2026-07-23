"""
数据安全管理 (Task 18: DataSecurityManager)
==========================================
提供三方面能力, 均设计为失败降级以保证业务连续性:

1. AES-256-GCM 加密/解密 (字段级敏感数据保护)
   - 密文格式: base64( nonce(12B) + ciphertext + tag(16B) ), 便于以字符串存储
   - 密钥未配置 / 加密失败时降级为 "PLAIN:" + base64(明文), 解密时识别前缀还原
2. 敏感数据脱敏 (手机号 / 身份证号 / 邮箱 / 银行卡号)
3. 审计日志 (同步 + 异步, 写入 audit_logs 表, 失败降级为 logger.warning)
"""
from __future__ import annotations

import base64
import os
import re
import threading
import uuid
from typing import Optional

from app.core.config import settings
from app.core.logging import logger

# cryptography 为可选依赖, 缺失时加密降级
try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    _CRYPTO_AVAILABLE = True
except ImportError:  # pragma: no cover
    _CRYPTO_AVAILABLE = False
    AESGCM = None

# 明文降级前缀
_PLAIN_PREFIX = "PLAIN:"
# AES-GCM 推荐 nonce 长度 (96-bit)
_NONCE_LEN = 12


class DataSecurityManager:
    """数据安全管理器 (单例)

    线程安全; 首次实例化时读取 settings.DATA_ENCRYPTION_KEY 并初始化 AESGCM。
    """

    _instance: Optional["DataSecurityManager"] = None
    _lock = threading.Lock()

    def __new__(cls):
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        # 单例: 仅首次初始化
        if getattr(self, "_initialized", False):
            return
        self._key: Optional[bytes] = None
        self._aesgcm: Optional[AESGCM] = None
        # 同步审计用的 engine / sessionmaker 懒加载缓存
        self._sync_engine = None
        self._sync_session_factory = None
        self._sync_engine_lock = threading.Lock()
        self._load_key()
        self._initialized = True

    # ========== 密钥加载 ==========
    def _load_key(self) -> None:
        raw = getattr(settings, "DATA_ENCRYPTION_KEY", None)
        if not raw:
            logger.warning(
                "[数据安全] DATA_ENCRYPTION_KEY 未配置, 加密功能将降级为明文存储(带 PLAIN: 前缀)。"
                "请配置 base64 编码的 32 字节密钥, 例如: "
                "python -c \"import os,base64;print(base64.b64encode(os.urandom(32)).decode())\""
            )
            return
        try:
            key_bytes = base64.b64decode(raw)
        except Exception as exc:
            logger.warning(f"[数据安全] DATA_ENCRYPTION_KEY base64 解析失败, 加密功能降级: {exc}")
            return
        if len(key_bytes) != 32:
            logger.warning(
                f"[数据安全] DATA_ENCRYPTION_KEY 长度异常: 期望 32 字节, 实际 {len(key_bytes)} 字节, 加密功能降级。"
            )
            return
        if not _CRYPTO_AVAILABLE:
            logger.warning("[数据安全] cryptography 库未安装, 加密功能降级为明文存储。")
            return
        self._key = key_bytes
        self._aesgcm = AESGCM(key_bytes)
        logger.info("[数据安全] AES-256-GCM 加密已就绪。")

    @property
    def encryption_enabled(self) -> bool:
        return self._aesgcm is not None

    # ========== 加密 / 解密 ==========
    def encrypt_sensitive_data(self, plaintext: str | bytes, aad: bytes = None) -> str:
        """加密敏感数据。

        - 返回 base64(nonce + ciphertext + tag) 字符串, 便于存储。
        - 若密钥未配置或加密失败, 降级返回 "PLAIN:" + base64(明文)。
        """
        raw = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
        if self._aesgcm is None:
            return _PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")
        try:
            nonce = os.urandom(_NONCE_LEN)
            # AESGCM.encrypt 返回 ciphertext + tag (tag 为末尾 16 字节)
            ciphertext = self._aesgcm.encrypt(nonce, raw, aad)
            combined = nonce + ciphertext
            return base64.b64encode(combined).decode("ascii")
        except Exception as exc:
            logger.warning(f"[数据安全] 加密失败, 降级为明文存储: {exc}")
            return _PLAIN_PREFIX + base64.b64encode(raw).decode("ascii")

    def decrypt_sensitive_data(self, ciphertext: str, aad: bytes = None) -> str:
        """解密敏感数据。

        - 识别 "PLAIN:" 前缀直接还原明文。
        - 否则 base64 解码后用 AESGCM 解密。
        - 解密失败时返回原始字符串 (best-effort), 不抛异常。
        """
        if ciphertext is None:
            return None
        if isinstance(ciphertext, bytes):
            ciphertext = ciphertext.decode("utf-8", errors="replace")
        if not isinstance(ciphertext, str):
            ciphertext = str(ciphertext)

        if ciphertext.startswith(_PLAIN_PREFIX):
            try:
                raw = base64.b64decode(ciphertext[len(_PLAIN_PREFIX):])
                return raw.decode("utf-8", errors="replace")
            except Exception as exc:
                logger.warning(f"[数据安全] PLAIN 明文还原失败, 返回原始字符串: {exc}")
                return ciphertext

        if self._aesgcm is None:
            logger.warning("[数据安全] 密文存在但密钥未配置, 无法解密, 返回原始字符串。")
            return ciphertext
        try:
            combined = base64.b64decode(ciphertext)
            if len(combined) < _NONCE_LEN + 16:  # nonce + 至少 tag
                logger.warning("[数据安全] 密文长度异常, 返回原始字符串。")
                return ciphertext
            nonce = combined[:_NONCE_LEN]
            ct = combined[_NONCE_LEN:]
            plaintext = self._aesgcm.decrypt(nonce, ct, aad)
            return plaintext.decode("utf-8", errors="replace")
        except Exception as exc:
            logger.warning(f"[数据安全] 解密失败, 返回原始字符串: {exc}")
            return ciphertext

    def encrypt_dict(self, dict_data: dict, fields: list[str]) -> dict:
        """对 dict 中指定字段进行加密 (返回新 dict, 不修改原对象)。"""
        if not dict_data:
            return dict_data
        result = dict(dict_data)
        for f in fields:
            if f in result and result[f] is not None:
                val = result[f]
                if not isinstance(val, str):
                    val = str(val)
                result[f] = self.encrypt_sensitive_data(val)
        return result

    def decrypt_dict(self, dict_data: dict, fields: list[str]) -> dict:
        """对 dict 中指定字段进行解密 (返回新 dict, 不修改原对象)。"""
        if not dict_data:
            return dict_data
        result = dict(dict_data)
        for f in fields:
            if f in result and isinstance(result[f], str):
                try:
                    result[f] = self.decrypt_sensitive_data(result[f])
                except Exception as exc:
                    logger.warning(f"[数据安全] 字段 {f} 解密失败: {exc}")
        return result

    # ========== 脱敏 ==========
    # 正则 (带边界 lookaround, 避免匹配更长数字串的子串)
    _RE_PHONE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
    _RE_ID_CARD = re.compile(
        r"(?<!\d)[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx](?!\d)"
    )
    _RE_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
    _RE_BANK_CARD = re.compile(r"(?<!\d)\d{16,19}(?!\d)")

    def mask_phone(self, phone: str) -> str:
        s = str(phone)
        if len(s) < 7:
            return s
        return s[:3] + "****" + s[-4:]

    def mask_id_card(self, id_card: str) -> str:
        s = str(id_card)
        if len(s) < 7:
            return s
        return s[:3] + "*" * (len(s) - 7) + s[-4:]

    def mask_email(self, email: str) -> str:
        s = str(email)
        if "@" not in s:
            return s
        user, _, domain = s.partition("@")
        if not user:
            return s
        return user[0] + "***@" + domain

    def mask_bank_card(self, bank_card: str) -> str:
        s = str(bank_card)
        if len(s) < 8:
            return s
        return s[:4] + "*" * (len(s) - 8) + s[-4:]

    def mask_sensitive_data(self, data: str, data_type: str = "auto") -> str:
        """按指定类型脱敏; auto 时按优先级自动检测单一类型字符串。"""
        if data is None:
            return None
        s = str(data)
        if data_type == "phone":
            return self.mask_phone(s)
        if data_type == "id_card":
            return self.mask_id_card(s)
        if data_type == "email":
            return self.mask_email(s)
        if data_type == "bank_card":
            return self.mask_bank_card(s)
        # auto: 单值场景按优先级匹配 (身份证 > 手机 > 银行卡 > 邮箱)
        if self._RE_ID_CARD.fullmatch(s):
            return self.mask_id_card(s)
        if self._RE_PHONE.fullmatch(s):
            return self.mask_phone(s)
        if self._RE_BANK_CARD.fullmatch(s):
            return self.mask_bank_card(s)
        if self._RE_EMAIL.fullmatch(s):
            return self.mask_email(s)
        return s

    def mask_text(self, text: str) -> str:
        """对一段文本中所有敏感信息脱敏 (正则替换)。

        替换顺序: 身份证 -> 手机 -> 邮箱 -> 银行卡, 避免短模式吃进长模式。
        """
        if not text:
            return text
        s = str(text)
        s = self._RE_ID_CARD.sub(lambda m: self.mask_id_card(m.group(0)), s)
        s = self._RE_PHONE.sub(lambda m: self.mask_phone(m.group(0)), s)
        s = self._RE_EMAIL.sub(lambda m: self.mask_email(m.group(0)), s)
        s = self._RE_BANK_CARD.sub(lambda m: self.mask_bank_card(m.group(0)), s)
        return s

    # ========== 审计日志 ==========
    def audit_log(
        self,
        operator_id,
        action: str,
        resource_type: str = None,
        resource_id=None,
        detail: dict = None,
        ip: str = None,
    ) -> None:
        """同步写入审计日志。失败降级为 logger.warning, 不抛异常。"""
        if not self._audit_enabled():
            return
        try:
            self._write_audit_sync(operator_id, action, resource_type, resource_id, detail, ip)
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[数据安全] 同步审计日志写入失败, 降级跳过: {exc}")

    async def audit_log_async(
        self,
        operator_id,
        action: str,
        resource_type: str = None,
        resource_id=None,
        detail: dict = None,
        ip: str = None,
        session=None,
    ) -> None:
        """异步写入审计日志。失败降级为 logger.warning, 不抛异常。

        - 传入已有 AsyncSession 时, 由调用方负责 commit。
        - 不传 session 时, 内部新建一个 session 并 commit。
        """
        if not self._audit_enabled():
            return
        try:
            if session is not None:
                await self._write_audit_async(
                    session, operator_id, action, resource_type, resource_id, detail, ip
                )
                return
            # 内部新建 session
            from app.core.database import async_session_factory

            async with async_session_factory() as s:
                await self._write_audit_async(
                    s, operator_id, action, resource_type, resource_id, detail, ip
                )
                await s.commit()
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"[数据安全] 异步审计日志写入失败, 降级跳过: {exc}")

    def _audit_enabled(self) -> bool:
        try:
            return bool(getattr(settings, "AUDIT_LOG_ENABLED", True))
        except Exception:
            return True

    @staticmethod
    def _to_uuid(val):
        """转 UUID, 失败返回 None (AuditLog 中 user_id / resource_id 均可为空)。"""
        if val is None:
            return None
        if isinstance(val, uuid.UUID):
            return val
        try:
            return uuid.UUID(str(val))
        except Exception:
            return None

    def _write_audit_sync(
        self, operator_id, action, resource_type, resource_id, detail, ip
    ) -> None:
        from app.models.analytics import AuditLog

        session = self._get_sync_session()
        log = AuditLog(
            user_id=self._to_uuid(operator_id),
            action=str(action or ""),
            resource_type=resource_type,
            resource_id=self._to_uuid(resource_id),
            detail=detail or {},
            ip_address=ip,
        )
        try:
            session.add(log)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    async def _write_audit_async(
        self, session, operator_id, action, resource_type, resource_id, detail, ip
    ) -> None:
        from app.models.analytics import AuditLog

        log = AuditLog(
            user_id=self._to_uuid(operator_id),
            action=str(action or ""),
            resource_type=resource_type,
            resource_id=self._to_uuid(resource_id),
            detail=detail or {},
            ip_address=ip,
        )
        session.add(log)
        # commit 由调用方 / audit_log_async 内部决定

    # ----- 同步 session (懒加载) -----
    def _get_sync_session(self):
        """获取同步 session。engine 懒加载并缓存。"""
        if self._sync_session_factory is None:
            with self._sync_engine_lock:
                if self._sync_session_factory is None:
                    from sqlalchemy import create_engine
                    from sqlalchemy.orm import sessionmaker

                    sync_url = self._sync_db_url(settings.DATABASE_URL)
                    self._sync_engine = create_engine(sync_url, future=True)
                    self._sync_session_factory = sessionmaker(
                        bind=self._sync_engine, expire_on_commit=False
                    )
        return self._sync_session_factory()

    @staticmethod
    def _sync_db_url(async_url: str) -> str:
        """将异步 DATABASE_URL 转为同步驱动 URL。"""
        url = async_url or ""
        if "+asyncpg" in url:
            return url.replace("+asyncpg", "+psycopg2")
        if "+aiosqlite" in url:
            return url.replace("+aiosqlite", "")
        return url


# 模块级单例, 供业务代码直接 import 使用
data_security = DataSecurityManager()
