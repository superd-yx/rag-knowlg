"""
检索器模块：混合检索策略

设计要点（Phase A 优化）：
1. 并行检索：asyncio.gather 并行执行向量+关键词检索，节省 ~200ms
2. Reranker 接入：RRF 融合后调用 BGE-Reranker Cross-Encoder 重排
3. 分数归一化：Reranker 分支用 sigmoid（绝对相关度），RRF 降级分支用 min-max（相对归一化）
4. 文档位置行数：基于 chunk_index 估算 start_line/end_line
5. 链路追踪：last_trace 记录 embedding/vector_search/keyword_search/rerank 4 子步骤耗时与状态
6. [P2] 实体感知过滤：检索后检查 query 关键实体是否在 chunk 中出现，不相干内容降权
"""
import asyncio
import math
import re
import time
from datetime import datetime
import uuid
from typing import Any

from app.core.classification import cls_ge
from app.core.config import settings
from app.core.logging import logger
from app.rag.attr_normalizer import TABLE_ATTR_KEYWORDS
from app.rag.reranker import reranker
from app.rag.table_utils import parse_table_row_id, split_table_rows

# 每个 chunk 估算每行字符数（用于动态计算文档位置行号）
# 语义边界对齐后 chunk 长度不均，改为按 token_count / 32 动态估算
_CHARS_PER_LINE = 32

# 参数类问题的属性词：query 命中时对行级表格切片（source_type=table_row）在 RRF 融合中额外加权。
# 单一事实源在 app.rag.attr_normalizer.TABLE_ATTR_KEYWORDS——与"属性归一"共用同一份词典，避免两套词表漂移。
_TABLE_ATTR_KEYWORDS: tuple[str, ...] = TABLE_ATTR_KEYWORDS

# [12.2] 设备型号串：字母段 + 数字段（可含空格/连字符分隔）
# - 全大写字母段（可带分隔符）：DMU 50 / TNC 640 / SK40 / FANUC 0i / CK6140 / VMC850
# - 字母紧贴数字（无分隔符，允许小写）：dmu50 / sk40
# 前后用 alnum 否定环视锁定 token 边界，避免在更长的字母数字串（哈希/编号）中误匹配子串
_DEVICE_MODEL_RE = re.compile(
    r"(?<![A-Za-z0-9])"
    r"(?:"
    r"[A-Z]{2,10}[-\s]?\d{1,5}[A-Za-z]?"
    r"|"
    r"[A-Za-z]{2,10}\d{1,5}"
    r")"
    r"(?![A-Za-z0-9])"
)


def detect_device_models(query: str) -> list[str]:
    """[12.2] 从查询中识别"字母+数字"形态的设备型号串（去重，保持出现顺序）"""
    if not query:
        return []
    seen: set[str] = set()
    models: list[str] = []
    for m in _DEVICE_MODEL_RE.finditer(query):
        token = m.group(0).strip()
        if token and token not in seen:
            seen.add(token)
            models.append(token)
    return models


def should_use_multi_query(query: str) -> bool:
    """[12.2] 是否对该查询走 multi-query 检索（含总开关判定，唯一门控入口）

    仅"含设备型号的短查询"在总开关开启时才走 multi-query：
    - RAG_ENABLE_MULTI_QUERY=False（默认）时任何查询都不走，保证默认行为与改动前一致；
    - RAG_MULTI_QUERY_MAX_QUERY_CHARS <= 0 表示不做长度限制（只要求含设备型号）。
    """
    if not settings.RAG_ENABLE_MULTI_QUERY:
        return False
    if not query or not detect_device_models(query):
        return False
    max_chars = settings.RAG_MULTI_QUERY_MAX_QUERY_CHARS
    if max_chars > 0 and len(query) > max_chars:
        return False
    return True

# M9: 脱敏披露正则（_build_masked_summary 用，纯函数无状态）
# 身份证（17 数字 + 校验位）/ 手机号 / 邮箱 → 优先整体打码
_MASK_ID_CARD_RE = re.compile(r"\b\d{17}[\dXx]\b")
_MASK_MOBILE_RE = re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")
_MASK_EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# 长字母数字串（设备型号/编号/IP 等，>=6 位）→ 打码
_MASK_LONG_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-_.]{5,}")
# 数字（含金额/百分比/范围后缀）→ 打码
_MASK_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?(?:%|％|万|元|美元|欧元)?")
# 连续打码片段（含中间标点/空白）压缩为单个 ***
_MASK_CONSECUTIVE_RE = re.compile(r"(?:\*{3}[\s，,、；;:：.。、（）()]*)+")


class HybridRetriever:
    """混合检索器：向量检索 + 关键词检索 + Reranker 重排"""

    def __init__(self):
        self._milvus_client = None
        self._es_client = None
        # 链路追踪：最近一次 retrieve 的 4 个子步骤耗时与状态
        # 由 chat.py _TraceCollector 读取后写入 ChatTrace 表
        self.last_trace: dict[str, dict[str, Any]] = {}
        # P0-03: 推理链/检索链结构（question→route→recall→fusion→rerank→generation）
        # 由 chat.py 读取后补 generation 并随响应透出 / 落库 ChatTrace 与 QARecord
        self.chain_trace: dict[str, Any] = {}
        # P0-02: 生命周期过滤计数（retrieve 内 _reset_trace 会重置）
        self.lifecycle_filtered_count = 0
        # A5/M9: 权限过滤/脱敏披露计数（retrieve 内 _reset_trace 会重置）
        self.permission_filtered_count = 0
        self.masked_count = 0

    def _reset_trace(self):
        """重置 last_trace，开始一次新的检索追踪"""
        self.last_trace = {
            "embedding": {"status": "skipped", "duration_ms": None, "error": None},
            "vector_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "keyword_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "graph_search": {"status": "skipped", "duration_ms": None, "error": None, "count": 0},
            "rerank": {"status": "skipped", "duration_ms": None, "error": None},
        }
        # P0-03: 初始化检索链结构（recall 明细在检索完成后由 _build_chain_trace 填充）
        self.chain_trace = {
            "question": None,
            "route": "hybrid",
            "recall": [],
            "fusion": "rrf",
            "rerank": {"enabled": bool(settings.RAG_ENABLE_RERANKER), "count": 0, "status": "skipped"},
            "generation": None,
        }
        # A5: 记录权限过滤掉的 chunk 数（chat.py 用于区分"无内容"vs"无权限"兜底话术）
        self.permission_filtered_count = 0
        # P0-02: 记录生命周期（过期/未生效）过滤掉的 chunk 数（DB 级即时过滤兜底）
        self.lifecycle_filtered_count = 0
        # M9: 记录脱敏披露（masked）的 chunk 数（无权限敏感片段脱敏后保留而非丢弃）
        self.masked_count = 0

    # ==================== A4/P0-01: 密级权限过滤辅助方法 ====================

    @staticmethod
    def _extract_kb_ids(kb_memberships: Any) -> list[str]:
        """提取用户拥有的 KB id 列表（兼容 dict/set/list 多种格式）

        - dict（如 {"kb1": "member"}）：取值为真的 key
        - set/list/tuple：元素即 kb_id
        - "*"：super_admin 通配符（仅 super_admin 使用，其不进入受限分支）
        """
        if kb_memberships is None:
            return []
        if isinstance(kb_memberships, dict):
            return [str(k) for k, v in kb_memberships.items() if v]
        if isinstance(kb_memberships, str):
            # "*" 仅 super_admin 使用；其余字符串按单个 kb_id 处理
            return [] if kb_memberships == "*" else ([kb_memberships] if kb_memberships else [])
        # set/list/tuple：排序保证过滤表达式确定性（set 迭代序依赖 hash seed）
        return sorted(str(k) for k in kb_memberships)

    def _split_kb_access(self, user_context: dict[str, Any] | None) -> tuple[list[str], list[str]]:
        """阶段 A：按「成员角色 + KB 密级直访策略」拆分可访问的 KB 列表

        返回 (conf_kbs, sec_kbs)：
        - kb_admin：该库全部密级可见
        - kb_editor/kb_viewer：仅当 KB 对应 allow_*_preview 开启（策略允许直访）时可见，
          否则该库 confidential/secret 一律不可见（走文档访问审批/临时令牌提权）
        """
        if not user_context:
            return [], []
        members: dict[str, str] = user_context.get("kb_memberships") or {}
        policies: dict[str, dict] = user_context.get("kb_policies") or {}
        conf_kbs: list[str] = []
        sec_kbs: list[str] = []
        for kb_id, role in members.items():
            pol = policies.get(kb_id) or {}
            if role == "kb_admin" or pol.get("allow_confidential_preview"):
                conf_kbs.append(kb_id)
            if role == "kb_admin" or pol.get("allow_secret_preview"):
                sec_kbs.append(kb_id)
        return sorted(conf_kbs), sorted(sec_kbs)

    @staticmethod
    def _build_masked_summary(content: str, level: str | None = None) -> str:
        """M9: 生成脱敏摘要（纯函数，便于单测）

        实体/数字/长串打码为 ***，保留摘要性内容（句子骨架）：
        - 身份证（17 数字 + 校验位）/ 手机号 / 邮箱 → ***
        - 长字母数字串（设备型号/编号/IP 等，>=6 位）→ ***
        - 数字（含金额/百分比/范围后缀）→ ***
        - 连续打码片段压缩为单个 ***

        level 为脱敏密级起点（MASK_LEVEL，默认 secret）：当前按统一强度打码，
        由调用方（_mask_unpermitted_result）按密级决定是否启用脱敏披露。
        """
        if not content:
            return ""
        text = content
        text = _MASK_ID_CARD_RE.sub("***", text)
        text = _MASK_MOBILE_RE.sub("***", text)
        text = _MASK_EMAIL_RE.sub("***", text)
        text = _MASK_LONG_TOKEN_RE.sub("***", text)
        text = _MASK_NUMBER_RE.sub("***", text)
        text = _MASK_CONSECUTIVE_RE.sub("***", text)
        return text.strip()

    @staticmethod
    def _is_restricted_user(user_context: dict[str, Any] | None) -> bool:
        """受限用户：普通 user 且归属某租户（super_admin/admin 全部可见）"""
        if not user_context:
            return False
        role = user_context.get("role")
        if role in ("super_admin", "admin"):
            return False
        return bool(user_context.get("tenant_id"))

    @staticmethod
    def has_secret_results(results: list[dict[str, Any]]) -> bool:
        """M5: 判定检索结果集是否含 secret 密级片段（输出侧防护用）

        结果集任一片段 classification == "secret" 即返回 True，
        用于上层跳过语义缓存写回 / 触发组合攻击计数等。
        """
        return any((r.get("classification") or "") == "secret" for r in results)

    @staticmethod
    def has_secret_access(user_context: dict[str, Any] | None) -> bool:
        """M3: 判定用户是否具备 secret 密级访问资格（secret 索引检索开关条件）

        - kb_policies 中任一 KB allow_secret_preview=True
        - 或 kb_memberships 中任一 role == "kb_admin"（KB 管理员默认全密级可见）
        - super_admin/admin 沿用「全部可见」既有语义，视为具备 secret 访问资格，
          否则物理隔离会错误地把管理员排除在 secret 检索之外

        用于 SECRET_PHYSICAL_ISOLATION=True 时决定是否并行查询 secret collection/index。
        """
        if not user_context:
            return False
        role = user_context.get("role")
        if role in ("super_admin", "admin"):
            return True
        policies = user_context.get("kb_policies") or {}
        if any((p or {}).get("allow_secret_preview") for p in policies.values()):
            return True
        members = user_context.get("kb_memberships") or {}
        if isinstance(members, dict):
            return any(role_name == "kb_admin" for role_name in members.values())
        return False

    def _build_milvus_secret_filter(self, user_context: dict[str, Any] | None) -> str | None:
        """M3: 构造 secret collection 的 Milvus filter_expr（纵深防御）

        固定带 classification == "secret"，并按用户密级资格追加 kb_id 约束：
        - super_admin（无归属租户）：仅 classification == "secret"
        - admin / 切租户用户：tenant 隔离 + classification == "secret"
        - 普通 user：tenant + classification == "secret" and kb_id in [sec_kbs]
        """
        if not user_context:
            return None
        switched = user_context.get("switched_tenant_id")
        if switched:
            return f'tenant_id == "{switched}" and classification == "secret"'
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        if role == "super_admin" and not tenant_id:
            return 'classification == "secret"'
        if not tenant_id:
            return 'tenant_id == "__none__" and classification == "secret"'
        base = f'tenant_id == "{tenant_id}" and classification == "secret"'
        # 管理员全可见，不追加 kb_id 约束
        if role in ("super_admin", "admin"):
            return base
        _, sec_kbs = self._split_kb_access(user_context)
        if not sec_kbs:
            # 理论不可达（has_secret_access=True 时 sec_kbs 必非空），安全默认不命中任何 KB
            return f'{base} and kb_id in []'
        kb_list = ", ".join(f'"{k}"' for k in sec_kbs)
        return f'{base} and kb_id in [{kb_list}]'

    def _build_es_secret_filter(self, user_context: dict[str, Any] | None) -> dict | None:
        """M3: 构造 secret index 的 ES filters（纵深防御，固定 classification == ["secret"]）

        - super_admin（无归属租户）：仅 classification == ["secret"]
        - admin / 切租户用户：tenant 隔离 + classification == ["secret"]
        - 普通 user：tenant + classification == ["secret"] + knowledge_base_id in [sec_kbs]
        """
        if not user_context:
            return None
        switched = user_context.get("switched_tenant_id")
        if switched:
            return {"tenant_id": switched, "classification": ["secret"]}
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        if role == "super_admin" and not tenant_id:
            return {"classification": ["secret"]}
        if not tenant_id:
            return {"tenant_id": "__none__", "classification": ["secret"]}
        filters: dict[str, Any] = {"tenant_id": tenant_id, "classification": ["secret"]}
        if role in ("super_admin", "admin"):
            return filters
        _, sec_kbs = self._split_kb_access(user_context)
        if sec_kbs:
            filters["knowledge_base_id"] = sec_kbs
        return filters

    def _build_milvus_filter(self, user_context: dict[str, Any] | None) -> str | None:
        """构造 Milvus filter_expr：tenant 隔离 + 密级/KB 成员源头预过滤。

        P0-01 源头过滤策略（与 _post_filter_by_permission / knowledge.py 权限语义对齐）：
        - super_admin（无归属租户）：全局可见，不加过滤
        - admin（归属租户）：全部可见，仅 tenant 隔离，不加密级过滤
        - 普通 user：`(classification in [public, internal]) OR
          (classification in [confidential, secret] AND kb_id in [用户拥有的 KB])`，
          与 tenant 条件取 and
        _post_filter_by_permission 仍保留为兜底，拦截 legacy 无 kb_id 数据。
        """
        if not user_context:
            return None
        # 平台级切租户：super_admin/admin 切租户后也按其过滤，避免跨租户检索泄漏
        switched = user_context.get("switched_tenant_id")
        if switched:
            return f'tenant_id == "{switched}"'
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        # 租户隔离：仅平台级 super_admin（无归属租户）全局可见；admin 若归属某租户也按租户过滤，
        # 防止租户级 admin 检索到其他租户（含默认租户）的向量内容
        if role == "super_admin" and not tenant_id:
            return None
        if not tenant_id:
            # 无租户的普通用户不返回任何向量结果（安全默认）
            return 'tenant_id == "__none__"'
        tenant_expr = f'tenant_id == "{tenant_id}"'
        # admin 全部可见：仅按租户隔离，不加密级过滤
        if role in ("super_admin", "admin"):
            return tenant_expr
        # 普通 user：密级 + KB 成员/策略源头预过滤（阶段 A）
        kb_ids = self._extract_kb_ids(user_context.get("kb_memberships"))
        conf_kbs, sec_kbs = self._split_kb_access(user_context)
        if not kb_ids:
            return f'{tenant_expr} and classification in ["public", "internal"]'
        clauses = ['classification in ["public", "internal"]']
        if conf_kbs:
            kb_list = ", ".join(f'"{k}"' for k in conf_kbs)
            clauses.append(f'(classification == "confidential" and kb_id in [{kb_list}])')
        if sec_kbs:
            kb_list = ", ".join(f'"{k}"' for k in sec_kbs)
            clauses.append(f'(classification == "secret" and kb_id in [{kb_list}])')
        return f'{tenant_expr} and ({" or ".join(clauses)})'

    def _build_es_filter(self, user_context: dict[str, Any] | None) -> dict | None:
        """构造 ES filters：tenant 隔离 + 密级/KB 成员源头预过滤。

        与 Milvus 同口径：KB 成员过滤基于 ES 现有 knowledge_base_id 字段，
        普通 user 输出 kb_access 结构（由 es_client 转 bool.should）。
        """
        if not user_context:
            return None
        switched = user_context.get("switched_tenant_id")
        if switched:
            return {"tenant_id": switched}
        role = user_context.get("role")
        tenant_id = user_context.get("tenant_id")
        # 与 Milvus 同口径：平台级 super_admin 全局可见；归属租户的 admin/user 均按租户隔离
        if role == "super_admin" and not tenant_id:
            return None
        if not tenant_id:
            return {"tenant_id": "__none__"}
        base: dict[str, Any] = {"tenant_id": tenant_id}
        # admin 全部可见：仅按租户隔离，不加密级过滤
        if role in ("super_admin", "admin"):
            return base
        kb_ids = self._extract_kb_ids(user_context.get("kb_memberships"))
        conf_kbs, sec_kbs = self._split_kb_access(user_context)
        if not kb_ids:
            base["classification"] = ["public", "internal"]
            return base
        # 阶段 A：按密级拆分 kb_access（kb_editor/kb_viewer 仅在 KB 策略允许直访时可见）
        access_list: list[dict[str, Any]] = []
        if conf_kbs:
            access_list.append({"classification": "confidential", "kb_ids": conf_kbs})
        if sec_kbs:
            access_list.append({"classification": "secret", "kb_ids": sec_kbs})
        if access_list:
            base["kb_access"] = access_list
        else:
            base["classification"] = ["public", "internal"]
        return base

    def _build_blocked_milvus_count_expr(self, user_context: dict[str, Any]) -> str | None:
        """受限用户源头拦截计数的 Milvus 表达式（仅统计，不用于检索）"""
        tenant_id = user_context.get("tenant_id")
        if not tenant_id:
            return None
        expr = f'tenant_id == "{tenant_id}" and classification in ["confidential", "secret"]'
        kb_ids = self._extract_kb_ids(user_context.get("kb_memberships"))
        if kb_ids:
            kb_list = ", ".join(f'"{k}"' for k in kb_ids)
            expr += f" and kb_id not in [{kb_list}]"
        return expr

    def _build_blocked_es_count_filters(self, user_context: dict[str, Any]) -> dict | None:
        """受限用户源头拦截计数的 ES filters（仅统计，不用于检索）"""
        tenant_id = user_context.get("tenant_id")
        if not tenant_id:
            return None
        filters: dict[str, Any] = {
            "tenant_id": tenant_id,
            "classification": ["confidential", "secret"],
        }
        kb_ids = self._extract_kb_ids(user_context.get("kb_memberships"))
        if kb_ids:
            filters["knowledge_base_id_not"] = kb_ids
        return filters

    def _count_permission_blocked(self, user_context: dict[str, Any]) -> int:
        """源头拦截计数：受限用户在其租户内因密级/KB 成员被源头拦截的 chunk 数

        best-effort：Milvus query count + ES count 之和，任一侧失败静默降级为 0，
        不影响检索主流程（由上层 _count_blocked_with_timeout 的短超时保证）。
        """
        total = 0
        try:
            from app.rag.milvus_client import milvus_client
            expr = self._build_blocked_milvus_count_expr(user_context)
            if expr:
                total += milvus_client.count(expr)
        except Exception as e:
            logger.debug(f"源头拦截计数（Milvus）失败，静默降级为 0: {e}")
        try:
            from app.rag.es_client import es_client
            filters = self._build_blocked_es_count_filters(user_context)
            if filters:
                total += es_client.count(filters)
        except Exception as e:
            logger.debug(f"源头拦截计数（ES）失败，静默降级为 0: {e}")
        return total

    async def _count_blocked_with_timeout(self, user_context: dict[str, Any]) -> int:
        """受限用户源头拦截计数：后台执行 + 2s 短超时，失败返回 0（不影响检索 p99）"""
        try:
            count = await asyncio.wait_for(
                asyncio.to_thread(self._count_permission_blocked, user_context),
                timeout=2.0,
            )
            return int(count or 0)
        except Exception as e:
            logger.debug(f"源头拦截计数超时/失败，静默降级为 0: {e}")
            return 0

    def _consume_permission_count(self, count_task: asyncio.Task | None) -> None:
        """非阻塞读取源头拦截计数结果：已完成则写入 permission_filtered_count，
        未完成则取消并保留后置过滤的兜底计数（绝不阻塞检索主流程）。"""
        if count_task is None:
            return
        if count_task.done():
            try:
                self.permission_filtered_count = int(count_task.result() or 0)
            except BaseException:
                # 计数失败/任务被取消：保留后置过滤的兜底计数，不抛给检索主流程
                pass
        else:
            count_task.cancel()

    def _mask_unpermitted_result(self, r: dict[str, Any], classification: str) -> dict[str, Any] | None:
        """M9: 无权限的敏感片段 → 脱敏披露结果；低于脱敏起点返回 None（维持丢弃）

        - 密级 >= settings.MASK_LEVEL（默认 secret）：生成脱敏摘要并标记
          masked=True / masked_summary / need_approval=True，保留原 classification
          （M5 输出侧防护仍按原密级对 secret 计数，不缩小防护面）
        - 低于脱敏起点（默认 confidential）：返回 None，由调用方按无权限丢弃
        """
        if not cls_ge(classification, settings.MASK_LEVEL):
            return None
        summary = self._build_masked_summary(r.get("content") or "", settings.MASK_LEVEL)
        if not summary.strip():
            summary = f"[密级:{classification}] 存在相关密级内容，需申请访问后查看"
        masked = dict(r)
        masked["content"] = summary  # LLM/前端仅可见脱敏摘要，杜绝原文泄漏
        masked["masked"] = True
        masked["masked_summary"] = summary
        masked["need_approval"] = True
        self.masked_count = self.masked_count + 1
        return masked

    def _append_masked_or_drop(self, out: list[dict[str, Any]], r: dict[str, Any], classification: str) -> None:
        """M9: 无权限片段 → 达 MASK_LEVEL 脱敏披露保留，否则计数丢弃（低于起点）"""
        masked = self._mask_unpermitted_result(r, classification)
        if masked is not None:
            out.append(masked)
        else:
            self.permission_filtered_count = self.permission_filtered_count + 1

    async def _audit_masked(self, user_context: dict[str, Any]) -> None:
        """M9: 检索时记录脱敏披露动作（best-effort，失败静默，不阻断检索主流程）"""
        try:
            from app.services.audit_classification import audit_classification_event
            await audit_classification_event(
                action="retrieve",
                user_id=user_context.get("user_id"),
                tenant_id=user_context.get("tenant_id"),
                resource_type="rag_retrieval",
                detail={
                    "masked_count": self.masked_count,
                    "permission_filtered_count": self.permission_filtered_count,
                    "mask_level": settings.MASK_LEVEL,
                },
            )
        except Exception as e:
            logger.debug(f"M9 脱敏披露审计失败（静默跳过）: {e}")

    def _post_filter_by_permission(
        self, results: list[dict[str, Any]], user_context: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """enrichment 后按 KB 成员资格过滤 confidential/secret 结果（P0-01 起为兜底）

        权限规则（与 knowledge.py _check_document_access_permission 对齐，阶段 A 强化）：
        - public/internal：同租户可见（源头已过滤 tenant_id，此处直接放行）
        - confidential/secret：仅当用户是该 KB 成员 **且** 满足密级直访条件时可见
          （kb_admin 全可见；kb_editor/kb_viewer 需 KB allow_*_preview 开启，否则走审批提权）
        - super_admin/admin：全部可见（源头未过滤，此处也放行）

        M9 脱敏披露：无权限的 confidential/secret 片段不再一律丢弃——
        密级达到 settings.MASK_LEVEL（默认 secret）的片段脱敏后保留
        （masked/masked_summary/need_approval 标记，content 替换为脱敏摘要，
        LLM/前端仅可见摘要，杜绝原文泄漏），低于起点的密级维持丢弃语义。

        P0-01 起源头已按密级 + KB 成员预过滤，此处兜底拦截 legacy 无 kb_id 数据
        （如历史向量/图谱检索结果）。
        """
        role = user_context.get("role")
        if role in ("super_admin", "admin"):
            return results

        kb_memberships: dict[str, str] = user_context.get("kb_memberships") or {}
        kb_policies: dict[str, dict] = user_context.get("kb_policies") or {}
        conf_kbs, sec_kbs = self._split_kb_access(user_context)
        filtered: list[dict[str, Any]] = []
        for r in results:
            classification = r.get("classification") or "internal"
            if classification in ("public", "internal"):
                filtered.append(r)
                continue
            # M8: 复核到期冻结——REVIEW_OVERDUE_ACTION=freeze 时，被标记 needs_review 的
            #     密级条目按无权限处理（检索侧与 _check_document_access_permission 对齐）
            from app.core.config import settings as _s
            if _s.REVIEW_OVERDUE_ACTION == "freeze" and r.get("needs_review"):
                self._append_masked_or_drop(filtered, r, classification)
                continue
            # confidential/secret：检查 KB 成员资格 + 密级直访条件（阶段 A）
            kb_id = r.get("knowledge_base_id") or r.get("kb_id")
            if not kb_id:
                # M9: legacy 无 kb_id 数据 → 达脱敏起点则脱敏披露，否则丢弃
                self._append_masked_or_drop(filtered, r, classification)
                continue
            kb_id = str(kb_id)
            if kb_id not in kb_memberships:
                self._append_masked_or_drop(filtered, r, classification)
                continue
            if classification == "confidential":
                allowed = kb_id in conf_kbs
            elif classification == "secret":
                allowed = kb_id in sec_kbs
            else:
                allowed = False
            if allowed:
                filtered.append(r)
            else:
                # M9: 无密级直访条件 → 达脱敏起点则脱敏披露，否则丢弃
                self._append_masked_or_drop(filtered, r, classification)
        filtered_count = len(results) - len(filtered)
        if filtered_count > 0:
            self.permission_filtered_count = filtered_count
            logger.info(
                f"A4 权限过滤（后置兜底）：{filtered_count} 条 confidential/secret 结果"
                f"因用户无密级访问权限被丢弃"
            )
        return filtered

    def _filter_by_lifecycle(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """P0-02: 生命周期过滤（DB 级即时兜底，保证 100% 不召回）

        源头索引（Milvus/ES）可能滞后于 DB 效期变更，此处基于 enrichment/标题回查
        时从 PostgreSQL 取回的 effective_at/expire_at 即时过滤：
        - expire_at 已到（expire_at <= now）→ 丢弃（已过期）
        - effective_at 未到（effective_at > now）→ 丢弃（未生效）
        命中过滤会累计到 lifecycle_filtered_count 并输出日志。
        """
        now = datetime.utcnow()
        kept: list[dict[str, Any]] = []
        for r in results:
            expire_at = r.get("expire_at")
            if expire_at is not None and expire_at <= now:
                continue
            effective_at = r.get("effective_at")
            if effective_at is not None and effective_at > now:
                continue
            kept.append(r)
        dropped = len(results) - len(kept)
        if dropped > 0:
            self.lifecycle_filtered_count += dropped
            logger.info(
                f"P0-02 生命周期过滤（DB 级兜底）：{dropped}/{len(results)} 条结果"
                f"因过期/未生效被丢弃"
            )
        return kept

    async def _filter_expired_qa(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """治理整改 Task9：QA 时效过滤（DB 级即时兜底）

        QA 对拥有独立的 expire_at（可能不同于所属知识条目）。对 QA 切片
        （chunk_meta.source_type=='qa'），若其 qa_id 对应 QAPair 已过期则丢弃，
        保证过期 QA 不再被召回（即便源头向量删除滞后）。
        """
        from sqlalchemy import select

        from app.core.database import async_session_factory
        from app.models.knowledge import QAPair

        # 只关心 QA 切片
        candidates = [
            r for r in results
            if (r.get("chunk_meta") or {}).get("source_type") == "qa"
            and (r.get("chunk_meta") or {}).get("qa_id")
        ]
        if not candidates:
            return results
        now = datetime.utcnow()
        qa_id_strs = {str((c.get("chunk_meta") or {}).get("qa_id")) for c in candidates}
        expired_qa_ids: set[str] = set()
        try:
            async with async_session_factory() as session:
                rows = await session.execute(
                    select(QAPair.id).where(
                        QAPair.id.in_([uuid.UUID(v) for v in qa_id_strs]),
                        QAPair.expire_at.isnot(None),
                        QAPair.expire_at < now,
                    )
                )
                expired_qa_ids = {str(r[0]) for r in rows.all()}
                # Task7: 同时过滤已软删的 QA 对（召回不再见被删数据）
                soft_deleted_rows = await session.execute(
                    select(QAPair.id).where(
                        QAPair.id.in_([uuid.UUID(v) for v in qa_id_strs]),
                        QAPair.deleted_at.isnot(None),
                    )
                )
                expired_qa_ids |= {str(r[0]) for r in soft_deleted_rows.all()}
        except Exception as e:  # noqa: BLE001
            logger.warning(f"Task9 QA 时效过滤查询失败（跳过过滤）: {e}")
            return results
        if not expired_qa_ids:
            return results
        kept = [
            r for r in results
            if not (
                (r.get("chunk_meta") or {}).get("source_type") == "qa"
                and str((r.get("chunk_meta") or {}).get("qa_id")) in expired_qa_ids
            )
        ]
        dropped = len(results) - len(kept)
        if dropped > 0:
            self.lifecycle_filtered_count += dropped
            logger.info(f"Task9 QA 时效过滤：{dropped} 条过期 QA 切片被丢弃")
        return kept

    def _build_chain_trace(self, query: str, rerank_count: int | None = None) -> dict[str, Any]:
        """P0-03: 从 last_trace 汇总构建推理链/检索链结构

        结构：{question, route, recall: [{source, count, status, duration_ms, error}], fusion, rerank, generation}
        - recall 仅含三类召回源（vector/keyword/graph），对应 last_trace 各子步骤
        - fusion 固定 rrf；rerank.enabled 反映配置，count 为重排后保留数（未执行则为 0）
        - generation 由 chat.py 在 LLM 生成阶段补齐
        """
        recall = []
        for src, key in (
            ("vector", "vector_search"),
            ("keyword", "keyword_search"),
            ("graph", "graph_search"),
        ):
            sub = self.last_trace.get(key, {})
            recall.append({
                "source": src,
                "count": sub.get("count", 0),
                "status": sub.get("status", "skipped"),
                "duration_ms": sub.get("duration_ms"),
                "error": sub.get("error"),
            })
        rr_trace = self.last_trace.get("rerank", {})
        if rerank_count is None:
            rerank_count = 0
        return {
            "question": query,
            "route": "hybrid",
            "recall": recall,
            "fusion": "rrf",
            "rerank": {
                "enabled": bool(settings.RAG_ENABLE_RERANKER),
                "count": rerank_count,
                "status": rr_trace.get("status", "skipped"),
            },
            "generation": None,
        }

    async def retrieve(
        self,
        query: str,
        top_k: int = 10,
        use_vector: bool = True,
        use_keyword: bool = True,
        query_embedding: list[float] | None = None,
        user_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        混合检索流程：
        1. 并行执行向量检索 + 关键词检索
        2. RRF 融合
        3. Reranker 重排（若启用）
        4. 分数归一化
        5. 补齐文档位置行数

        A4: user_context 含 user_id/tenant_id/role/kb_memberships，用于密级权限过滤。
        - super_admin：无过滤
        - admin：全部可见，仅 tenant 隔离
        - 普通 user：源头按 tenant 隔离 + 密级/KB 成员预过滤（P0-01），
          enrichment 后 _post_filter_by_permission 兜底拦截 legacy 无 kb_id 数据
        """
        from app.metrics import inc_service
        inc_service("检索引擎")
        self._reset_trace()

        # A4/P0-01: 构造权限过滤条件（tenant 隔离 + 密级/KB 成员源头预过滤）
        milvus_filter_expr = self._build_milvus_filter(user_context)
        es_filters = self._build_es_filter(user_context)
        # M3: secret 物理隔离——仅具备 secret 直访资格的用户并行查询公开 + secret 两套索引；
        # 无资格用户 secret 索引物理上不参与检索（纵深防御：secret filter 固定带 classification=="secret"）
        use_secret_index = (
            settings.SECRET_PHYSICAL_ISOLATION and self.has_secret_access(user_context)
        )
        milvus_secret_filter_expr = self._build_milvus_secret_filter(user_context) if use_secret_index else None
        es_secret_filters = self._build_es_secret_filter(user_context) if use_secret_index else None

        # P0-01: 受限用户后台统计源头拦截数（best-effort，短超时，不影响检索主流程与 p99）
        permission_count_task: asyncio.Task | None = None
        if self._is_restricted_user(user_context):
            permission_count_task = asyncio.create_task(
                self._count_blocked_with_timeout(user_context)
            )

        # ===== 子步骤 1: embedding（仅在需要向量检索且无传入 embedding 时测量）=====
        emb_start = time.time()
        local_embedding = query_embedding
        if use_vector and local_embedding is None:
            try:
                from app.rag.embedding import embedding_manager
                if embedding_manager._model is None:
                    await embedding_manager.load_model()
                local_embedding = await embedding_manager.embed_query(query)
                self.last_trace["embedding"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - emb_start) * 1000),
                    "error": None,
                }
            except Exception as e:
                self.last_trace["embedding"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - emb_start) * 1000),
                    "error": str(e),
                }
                local_embedding = None
        elif use_vector and local_embedding is not None:
            # embedding 已由上游计算，标记为 skipped（耗时不计入本检索器）
            self.last_trace["embedding"] = {
                "status": "skipped",
                "duration_ms": None,
                "error": None,
            }

        # ===== 子步骤 2 & 3: 向量检索 + 关键词检索（并行）=====
        async def _vector_with_trace(filter_expr: str | None = None, collection: str | None = None):
            vs_start = time.time()
            try:
                result = await self.vector_search(
                    query, settings.RAG_RETRIEVAL_TOP_K, local_embedding,
                    filter_expr=filter_expr, collection=collection,
                )
                self.last_trace["vector_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - vs_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                self.last_trace["vector_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - vs_start) * 1000),
                    "error": str(e),
                    "count": 0,
                }
                return []

        async def _keyword_with_trace(filters: dict | None = None, index: str | None = None):
            ks_start = time.time()
            try:
                result = await self.keyword_search(
                    query, settings.RAG_RETRIEVAL_TOP_K, filters=filters, index=index,
                )
                self.last_trace["keyword_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - ks_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                self.last_trace["keyword_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - ks_start) * 1000),
                    "error": str(e),
                    "count": 0,
                }
                return []

        async def _graph_with_trace():
            gs_start = time.time()
            try:
                # 独立短超时：图谱检索故障/慢时必须快速失败并标记降级，
                # 不能阻塞 15s 外层 gather 超时把已完成的向量/关键词结果也连坐 cancel 掉
                result = await asyncio.wait_for(
                    self.graph_search(query, settings.RAG_GRAPH_TOP_K), timeout=5.0
                )
                self.last_trace["graph_search"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - gs_start) * 1000),
                    "error": None,
                    "count": len(result),
                }
                return result
            except Exception as e:
                # TimeoutError 的 str() 为空，补充可读的降级说明，便于链路追踪展示
                err = str(e).strip()
                if not err:
                    err = "知识图谱检索超时或 Neo4j 不可用，已降级跳过"
                self.last_trace["graph_search"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - gs_start) * 1000),
                    "error": err,
                    "count": 0,
                }
                logger.warning(f"知识图谱链路节点降级失败: {err}")
                return []

        tasks = []
        if use_keyword:
            tasks.append(_keyword_with_trace(filters=es_filters))
            # M3: 有 secret 资格时并行检索 secret index（纵深防御 filter）
            if use_secret_index:
                tasks.append(_keyword_with_trace(filters=es_secret_filters, index=settings.ES_INDEX_SECRET))
        if use_vector:
            tasks.append(_vector_with_trace(filter_expr=milvus_filter_expr))
            # M3: 有 secret 资格时并行检索 secret collection（纵深防御 filter）
            if use_secret_index:
                tasks.append(_vector_with_trace(
                    filter_expr=milvus_secret_filter_expr, collection=settings.MILVUS_COLLECTION_SECRET
                ))
        # 知识图谱检索（默认启用，可通过 RAG_ENABLE_GRAPH=false 关闭）
        if settings.RAG_ENABLE_GRAPH:
            tasks.append(_graph_with_trace())

        results: list[dict[str, Any]] = []
        if tasks:
            # 为检索子任务添加 15 秒超时，避免单个检索器卡住导致整个请求挂起
            try:
                gathered = await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True),
                    timeout=15.0,
                )
                for r in gathered:
                    if isinstance(r, list):
                        results.extend(r)
                    elif isinstance(r, Exception):
                        logger.warning(f"检索子任务失败: {r}")
            except TimeoutError:
                logger.warning("检索子任务超时（15s），降级返回部分结果")
                # 收集已完成的子任务 trace（gather 被 cancel 但 trace 可能已写入）
                for key in ("vector_search", "keyword_search", "graph_search"):
                    ts = self.last_trace.get(key, {})
                    if ts.get("status") == "failed":
                        logger.warning(f"  {key}: {ts.get('error', 'unknown')}")

        if not results:
            # P0-01: 无召回时也尽量带出源头拦截计数（非阻塞读取后台任务结果）
            self._consume_permission_count(permission_count_task)
            # P0-03: 无召回也要构建检索链（recall 明细保留，便于前端/审计展示"检索了但没命中"）
            self.chain_trace = self._build_chain_trace(query)
            return []

        # 向量检索结果无 content，统一回查 PostgreSQL 补充 content
        results = await self._enrich_content(results)

        # [P2] 实体感知标题回查：当 query 含关键实体时，额外通过 item title 搜索补充结果
        # 解决 chunk content 中不含设备名（如 "SMT" 仅在标题中）导致检索遗漏的问题
        title_hits = await self._title_entity_search(query)
        if title_hits:
            results.extend(title_hits)

        # P0-02: 生命周期过滤（DB 级即时兜底）：源头索引可能滞后，
        # 基于回查的 effective_at/expire_at 过滤已过期/未生效条目，保证 100% 不召回
        results = self._filter_by_lifecycle(results)
        # Task9: QA 时效过滤（DB 级即时兜底，过期 QA 不再被召回）
        results = await self._filter_expired_qa(results)

        # A4: enrichment 后按 KB 成员资格过滤 confidential/secret（P0-01 起源头已预过滤，此处兜底）
        if user_context:
            results = self._post_filter_by_permission(results, user_context)
            # M9: 脱敏披露审计（best-effort，失败静默，不阻断检索主流程）
            if self.masked_count > 0:
                await self._audit_masked(user_context)

        # P0-01: 源头拦截计数：非阻塞读取后台计数结果（已完成则覆盖后置兜底计数）
        self._consume_permission_count(permission_count_task)

        # RRF 融合排序（query 透传用于参数类问题的行级表格切片加权）
        merged = self._rrf_fusion(results, query=query)

        # [P2] 记录实体匹配的 chunk_id（Reranker 前），用于后续补回
        query_entities = self._extract_query_entities(query)
        entity_matched_ids: set[str] = set()
        if query_entities:
            for r in merged:
                content = (r.get("content") or "").lower()
                title = (r.get("title") or r.get("item_title") or "").lower()
                if any(e in content or e in title for e in query_entities):
                    entity_matched_ids.add(str(r.get("chunk_id") or r.get("id") or ""))

        # ===== 子步骤 4: Reranker 重排 =====
        rerank_count = 0  # P0-03: 重排后保留数（未执行/失败为 0），供检索链 rerank.count 使用
        merged_all = merged  # Task 10: 保留完整候选引用，实体匹配补回逻辑仍在全量候选上工作
        if settings.RAG_ENABLE_RERANKER and len(merged) > 0:
            rr_start = time.time()
            # Task 10: 限制送入重排的候选数量（RRF 融合后最多 25 条，全量重排显著增加 CPU 延迟）
            rerank_candidates = merged_all
            rerank_limit = settings.RAG_RERANK_CANDIDATE_LIMIT
            if 0 < rerank_limit < len(merged_all):
                rerank_candidates = merged_all[:rerank_limit]
                logger.info(
                    f"[P2] 重排候选截断: {len(merged_all)} → {len(rerank_candidates)} 条 "
                    f"(RAG_RERANK_CANDIDATE_LIMIT={rerank_limit})"
                )
            try:
                reranked = await reranker.rerank(query, rerank_candidates, top_k=settings.RAG_RERANK_TOP_K)
                # [P2] 补回被 Reranker top_k 截断的实体匹配 chunk（在完整候选 merged_all 上匹配）
                if entity_matched_ids:
                    reranked_ids = {str(r.get("chunk_id") or r.get("id") or "") for r in reranked}
                    dropped_entity_hits = [
                        r for r in merged_all
                        if str(r.get("chunk_id") or r.get("id") or "") in entity_matched_ids
                        and str(r.get("chunk_id") or r.get("id") or "") not in reranked_ids
                    ]
                    if dropped_entity_hits:
                        reranked.extend(dropped_entity_hits)
                        logger.info(
                            f"[P2] Reranker 后补回 {len(dropped_entity_hits)} 条实体匹配 chunk"
                        )
                merged = reranked
                self.last_trace["rerank"] = {
                    "status": "success",
                    "duration_ms": int((time.time() - rr_start) * 1000),
                    "error": None,
                }
                rerank_count = len(merged)
            except Exception as e:
                self.last_trace["rerank"] = {
                    "status": "failed",
                    "duration_ms": int((time.time() - rr_start) * 1000),
                    "error": str(e),
                }
                logger.warning(f"Reranker 失败，使用 RRF 结果: {e}")
        else:
            self.last_trace["rerank"] = {
                "status": "skipped",
                "duration_ms": None,
                "error": None,
            }

        # Task 9: 重排模型原始分阈值过滤（作用于 rerank_score，必须在归一化之前）
        # RAG_RERANK_MIN_SCORE <= 0 时完全跳过，保证默认行为不变（便于灰度）
        rerank_min_score = settings.RAG_RERANK_MIN_SCORE
        if rerank_min_score > 0 and merged:
            def _rerank_raw(r: dict[str, Any]) -> float | None:
                v = r.get("rerank_score")
                return float(v) if v is not None else None

            before_rr_filter = len(merged)
            # 无 rerank_score 的候选（重排被截断后补回的实体命中/重排未生效）不受重排阈值约束，予以保留
            kept = [
                r for r in merged
                if (raw := _rerank_raw(r)) is None or raw >= rerank_min_score
            ]
            dropped_rr = before_rr_filter - len(kept)
            if not kept:
                # 兜底：全部低于阈值时保留原始分最高的一条，避免整条链路空转返回空结果
                best = max(merged, key=lambda r: _rerank_raw(r) if _rerank_raw(r) is not None else float("-inf"))
                kept = [best]
                logger.warning(
                    f"重排原始分阈值过滤：{before_rr_filter} 条全部低于 {rerank_min_score}，"
                    f"兜底保留最高分 1 条（避免空结果）"
                )
            elif dropped_rr > 0:
                logger.info(
                    f"重排原始分阈值过滤：丢弃 {dropped_rr} 条低于 {rerank_min_score} 的结果"
                )
            merged = kept

        # 分数归一化
        merged = self._normalize_scores(merged)

        # ===== [P2] 实体感知过滤（Reranker 后）：对不含 query 实体的 chunk 降权 =====
        # 放在 Reranker 之后，避免 Reranker 交叉编码器因语义相似（如"CNC维护"和"SMT维护"）
        # 给不相关文档高分，覆盖实体惩罚效果
        merged = self._entity_relevance_penalty(query, merged)

        # 补齐文档位置行数
        merged = self._attach_line_numbers(merged)

        # 相关度阈值过滤：低于阈值的检索结果丢弃，避免 LLM 基于低相关度 context 幻觉
        min_score = settings.RAG_MIN_RELEVANCE_SCORE
        before_count = len(merged)
        merged = [r for r in merged if r.get("relevance_score", 0.0) >= min_score]
        filtered_count = before_count - len(merged)
        if filtered_count > 0:
            logger.info(f"相关度阈值过滤：丢弃 {filtered_count} 条低于 {min_score} 的结果")

        # P0-03: 构建推理链/检索链（recall 明细 + rerank 结果）
        self.chain_trace = self._build_chain_trace(query, rerank_count=rerank_count)

        # P0-03: 兜底确保每条结果携带完整字段（原文快照/高亮行号/知识版本等），
        # 供前端"原文快照+段落高亮"与审计"命中文档(版本)→段落"直接使用
        for r in merged:
            r.setdefault("chunk_id", r.get("id"))
            r.setdefault("content", r.get("content") or "")
            r.setdefault("title", r.get("title") or "")
            r.setdefault("version", None)
            r.setdefault("item_id", None)
            r.setdefault("source", r.get("source") or "document")
            r.setdefault("relevance_score", 0.0)
            r.setdefault("start_line", None)
            r.setdefault("end_line", None)

        return merged[:settings.RAG_RERANK_TOP_K]

    # ==================== P2: 实体感知过滤 ====================

    @staticmethod
    def _extract_query_entities(query: str) -> set[str]:
        """从 query 中提取关键实体及其同义词，用于检索后实体相关性检查

        仅提取有区分度的实体（设备名、工艺名、标准名等），
        过滤掉通用词（维护、步骤、流程等）。
        """
        from app.rag.entity_extractor import ENTITY_SYNONYMS, entity_extractor

        entities = entity_extractor.extract(query, max_entities=8)
        if not entities:
            return set()

        # 收集实体名 + 所有同义词
        entity_set: set[str] = set()
        for e in entities:
            entity_set.add(e.name.lower())
            for syn in (e.synonyms or []):
                entity_set.add(syn.lower())

        # 也添加 ENTITY_SYNONYMS 中的映射（处理未通过 jieba 分出的缩写）
        query_lower = query.lower()
        for abbr, full in ENTITY_SYNONYMS.items():
            if abbr.lower() in query_lower:
                entity_set.add(abbr.lower())
                entity_set.add(full.lower())
            if full.lower() in query_lower:
                entity_set.add(full.lower())
                entity_set.add(abbr.lower())

        # 过滤掉过于通用的词（这些词在大多数 chunk 中都会出现，没有区分度）
        _GENERIC_TERMS = {"维护", "保养", "检查", "操作", "流程", "步骤", "方法", "要求", "规范", "标准"}
        entity_set = {e for e in entity_set if e not in _GENERIC_TERMS and len(e) >= 2}

        return entity_set

    def _entity_aware_boost(
        self, query: str, results: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """[P2] 实体感知加权：对含 query 关键实体的 chunk 给予相关性加分

        RRF 融合后，包含 query 关键实体的 chunk 获得 1.15x 相关性加权，
        确保同设备/同工艺的文档优先排在前面。
        """
        if not results:
            return results

        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return results

        boosted = 0
        for r in results:
            content = (r.get("content") or "").lower()
            title = (r.get("title") or r.get("item_title") or "").lower()

            # 计算 entity 命中率
            matched = sum(1 for e in query_entities if e in content or e in title)
            if matched > 0:
                old_score = r.get("relevance_score", 0.5)
                # 命中越多实体，boost 越大
                match_ratio = matched / len(query_entities)
                boost = 1.0 + 0.15 * match_ratio  # 最多 1.15x
                r["relevance_score"] = min(old_score * boost, 1.0)
                boosted += 1

        if boosted > 0:
            logger.debug(
                f"[P2] 实体加权: {boosted}/{len(results)} 条结果获得实体加分"
            )

        return results

    def _entity_relevance_penalty(
        self, query: str, results: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """[P2] 实体感知相关性惩罚：查询中的关键实体未出现在 chunk 中时降权

        核心逻辑：
        - 提取 query 中的关键实体（设备名/工艺名/标准名等）
        - 对每个 chunk 检查是否包含至少一个 query 实体（或其同义词）
        - 命中实体的 chunk → 相关性分数乘以 1.15（纯乘法加权，最高截断到 1.0）
          ⚠️ 不得强制提升到固定下限（如 0.75）：实体命中仅代表"关键词重合"，
          低相关切片一旦被保底抬高，会绕过 RAG_MIN_RELEVANCE_SCORE 阈值过滤被"保送"进生成阶段
        - 不包含任何 query 实体的 chunk → 相关性分数乘以 0.4（大幅降权）
        - 例如："SMT贴片机维护" 的实体为 {smt, 贴片机, 表面贴装技术}
          CNC 维护文档不包含这些实体 → 被降权 → 不会排在前面

        可用性兜底：如果 ALL 结果都不匹配实体（说明实体抽取可能失败或检索整体偏差），
        则跳过惩罚、返回原结果，避免全部被过滤为空；但此时 RAG_MIN_RELEVANCE_SCORE
        的阈值拦截可能失效，故以 warning 级别记录，并在 trace 中标记跳过原因。

        仅当 query 有至少 1 个可区分实体时才执行过滤。
        """
        if not results:
            return results

        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return results  # 无区分实体，不过滤

        # 先统计有多少结果包含至少一个 query 实体
        matched_indices = set()
        for i, r in enumerate(results):
            content = (r.get("content") or "").lower()
            title = (r.get("title") or r.get("item_title") or "").lower()
            has_entity = any(
                entity in content or entity in title
                for entity in query_entities
            )
            if has_entity:
                matched_indices.add(i)

        # 可用性兜底：如果没有任何结果匹配实体，不执行惩罚
        # 避免检索偏差或实体提取不全导致所有结果被过滤为空
        if not matched_indices:
            logger.warning(
                f"[P2] 实体感知过滤: query 实体={query_entities}, "
                f"0/{len(results)} 条匹配，实体抽取可能失败或检索整体偏差，已跳过实体惩罚，"
                f"注意 RAG_MIN_RELEVANCE_SCORE 阈值拦截可能失效"
            )
            self.last_trace["entity_penalty"] = {
                "status": "skipped",
                "reason": "no_entity_matched",
                "entities": sorted(query_entities),
            }
            return results

        # 对匹配实体的结果加权(纯乘法,最高截断1.0)对不匹配的结果降权(0.4倍)
        penalty_applied = 0
        boost_applied = 0
        for i, r in enumerate(results):
            if i in matched_indices:
                # 实体匹配加分：纯乘法加权，最高1.15倍并截断到1.0；不设固定下限，避免绕过阈值过滤
                old_score = r.get("relevance_score", 0.5)
                r["relevance_score"] = min(old_score * 1.15, 1.0)
                r["_entity_matched"] = True
                boost_applied += 1
            else:
                old_score = r.get("relevance_score", 0.5)
                r["relevance_score"] = old_score * 0.4
                r["_entity_mismatch"] = True
                penalty_applied += 1

        self.last_trace["entity_penalty"] = {
            "status": "success",
            "matched": boost_applied,
            "penalized": penalty_applied,
        }

        if penalty_applied > 0 or boost_applied > 0:
            logger.info(
                f"[P2] 实体感知过滤: query 实体={query_entities}, "
                f"加分 {boost_applied} 条匹配结果, "
                f"惩罚 {penalty_applied}/{len(results)} 条不匹配结果, "
                f"保留 {len(matched_indices)} 条匹配结果"
            )

        return results

    async def _title_entity_search(self, query: str) -> list[dict[str, Any]]:
        """[P2] 实体感知标题回查：通过 item title 匹配 query 实体，补充检索结果

        解决 chunk content 中不含设备名（如 "SMT" 仅出现在文档标题 "SMT贴片机操作规范" 中）
        导致向量/关键词检索遗漏的问题。

        从 query 中提取关键实体后，在 PostgreSQL 中搜索 title 包含这些实体的 KnowledgeItem，
        取其首个 chunk 作为补充结果。
        """
        query_entities = self._extract_query_entities(query)
        if not query_entities:
            return []

        try:
            from sqlalchemy import or_, select

            from app.core.database import async_session_factory
            from app.models.knowledge import DocumentChunk, KnowledgeItem

            # 构建 OR 条件：title ILIKE '%entity%' for each entity
            conditions = []
            for entity in query_entities:
                conditions.append(KnowledgeItem.title.ilike(f"%{entity}%"))

            if not conditions:
                return []

            async with async_session_factory() as session:
                # 找到 title 包含 query 实体的 KnowledgeItem，取其第一个 chunk
                rows = await session.execute(
                    select(DocumentChunk, KnowledgeItem)
                    .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                    .where(or_(*conditions))
                    .order_by(DocumentChunk.chunk_index.asc())
                    .limit(5)
                )
                hits: list[dict[str, Any]] = []
                seen_item_ids = set()
                for chunk, item in rows.all():
                    # 每个 KnowledgeItem 只取第一个 chunk，避免重复
                    if str(item.id) in seen_item_ids:
                        continue
                    seen_item_ids.add(str(item.id))
                    hits.append({
                        "chunk_id": str(chunk.id),
                        "id": str(chunk.id),
                        "content": chunk.content,
                        "title": item.title,
                        "chunk_index": chunk.chunk_index,
                        "token_count": chunk.token_count,
                        "chunk_meta": chunk.chunk_meta,
                        "classification": item.classification,
                        "knowledge_base_id": str(item.kb_id),
                        # P0-02: 标题回查结果同样带生命周期字段，供 _filter_by_lifecycle 即时过滤
                        "effective_at": item.effective_at,
                        "expire_at": item.expire_at,
                        # M8: 复核到期标记（freeze 策略下按无权限过滤）
                        "needs_review": bool((item.extra_meta or {}).get("needs_review")),
                        "relevance_score": 0.75,  # 标题精确匹配实体，给予较高初始分数（高于0.65阈值）
                        "source": "title_match",
                    })
                if hits:
                    logger.info(
                        f"[P2] 标题回查: query 实体={query_entities}, "
                        f"补充 {len(hits)} 条标题匹配结果"
                    )
                return hits
        except Exception as e:
            logger.warning(f"[P2] 标题回查失败: {e}")
            return []

    # ==================== P2: Multi-query 查询扩展 ====================

    async def _expand_query(self, query: str) -> list[str]:
        """[P2] 查询扩展：LLM 生成 2 个改写变体（同义词替换/上位词替换）

        仅当查询较长（>10 字）时触发，避免短查询过度扩展。
        """
        if len(query) <= 10:
            return []

        try:
            from langchain_core.messages import HumanMessage

            from app.rag.llm_output import parse_json_llm_output
            from app.rag.llm_router import TASK_MAIN, get_llm_for

            llm = get_llm_for(TASK_MAIN)
            if llm is None:
                return []

            prompt = f"""将以下制造业领域的问题改写为 2 个语义等价但表述不同的变体：
- 变体 1：用同义词或行业术语替换
- 变体 2：用更概括的上位词/概念替换

原始问题：{query}

请直接输出 JSON 数组，不要包含其他文字：
```json
["变体1", "变体2"]
```"""
            response = await llm.ainvoke([HumanMessage(content=prompt)])
            variants = parse_json_llm_output(response.content)
            if isinstance(variants, list):
                return [v for v in variants if isinstance(v, str) and len(v) > 5][:2]
            return []
        except Exception as e:
            logger.warning(f"查询扩展失败: {e}")
            return []

    async def retrieve_multi_query(
        self,
        query: str,
        use_vector: bool = True,
        use_keyword: bool = True,
        query_embedding: list[float] | None = None,
        user_context: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """[P2] Multi-query 检索：查询扩展 + 多路检索 + RRF 融合

        对原始 query 和扩展变体各自检索，RRF 统一融合去重。
        预期召回率提升 15-25%。
        """
        # 生成查询变体
        variants = await self._expand_query(query)
        all_queries = [query] + variants
        logger.info(f"Multi-query 检索: 原始 + {len(variants)} 变体 = {len(all_queries)} 路")

        # 多路并行检索
        # P0-03: 各子检索会覆盖 self.chain_trace，此处快照 recall 明细与 rerank 状态用于聚合
        all_results = []
        recall_accum: list[dict[str, Any]] = []
        rerank_status = "skipped"
        for q in all_queries:
            results = await self.retrieve(
                q, use_vector=use_vector, use_keyword=use_keyword,
                query_embedding=None,  # 变体需要单独 embedding
                user_context=user_context,
            )
            all_results.extend(results)
            sub_chain = self.chain_trace or {}
            recall_accum.extend(sub_chain.get("recall", []))
            rr = sub_chain.get("rerank") or {}
            if rr.get("status") == "success":
                rerank_status = "success"

        # P0-03: 按召回源聚合各子检索链（count 累加，duration_ms 累加，status 取 worst）
        agg_recall: dict[str, dict[str, Any]] = {}
        for r in recall_accum:
            src = r.get("source", "unknown")
            if src not in agg_recall:
                agg_recall[src] = {
                    "source": src,
                    "count": 0,
                    "status": r.get("status", "skipped"),
                    "duration_ms": None,
                }
            agg_recall[src]["count"] += r.get("count", 0)
            d = r.get("duration_ms")
            if d:
                agg_recall[src]["duration_ms"] = (agg_recall[src]["duration_ms"] or 0) + d
            if r.get("status") == "failed":
                agg_recall[src]["status"] = "failed"
            elif r.get("status") == "success" and agg_recall[src]["status"] != "failed":
                agg_recall[src]["status"] = "success"
        merged_recall = list(agg_recall.values())

        if not all_results:
            self.chain_trace = {
                "question": query,
                "route": "multi_query",
                "recall": merged_recall,
                "fusion": "rrf",
                "rerank": {
                    "enabled": bool(settings.RAG_ENABLE_RERANKER),
                    "count": 0,
                    "status": rerank_status,
                },
                "generation": None,
            }
            return []

        # RRF 融合去重（query 透传用于参数类问题的行级表格切片加权）
        merged = self._rrf_fusion(all_results, query=query)
        self.chain_trace = {
            "question": query,
            "route": "multi_query",
            "recall": merged_recall,
            "fusion": "rrf",
            "rerank": {
                "enabled": bool(settings.RAG_ENABLE_RERANKER),
                "count": len(merged),
                "status": rerank_status,
            },
            "generation": None,
        }
        return merged

    async def vector_search(
        self, query: str, top_k: int = 10,
        query_embedding: list[float] | None = None,
        filter_expr: str | None = None,
        collection: str | None = None,
    ) -> list[dict[str, Any]]:
        """向量检索：返回 chunk_id + score（无 content，由 retrieve 统一回查 DB）

        A4: 支持 filter_expr 参数进行密级权限过滤（传入 Milvus expr）。
        M3: collection 参数指定检索的 Milvus collection（默认公开；总开关关闭时忽略）。
        注：embedding 已由 retrieve() 上层测量，本方法不再重复测量。
        """
        from app.metrics import inc_service
        inc_service("向量库")
        try:
            # embedding 模型未加载时返回零向量，跳过向量检索避免无意义召回
            if query_embedding is None:
                # 兜底：若上层未传 embedding 也不在上层测量，则此处懒加载
                from app.rag.embedding import embedding_manager
                if embedding_manager._model is None:
                    await embedding_manager.load_model()
                query_embedding = await embedding_manager.embed_query(query)
            if not any(query_embedding):
                return []
            from app.rag.milvus_client import milvus_client
            # 同步网络 I/O 放到线程池 + 10s 超时保护，避免 Milvus load 卡住
            # M3: collection 仅在非空时透传，保持既有调用签名完全向后兼容
            kwargs: dict[str, Any] = {"top_k": top_k, "filter_expr": filter_expr}
            if collection:
                kwargs["collection"] = collection
            return await asyncio.wait_for(
                asyncio.to_thread(milvus_client.search, query_embedding, **kwargs),
                timeout=10.0,
            )
        except TimeoutError:
            # 上抛供 _vector_with_trace 捕获并标记链路 failed（业务降级由 wrapper 的 return [] 完成）
            logger.warning("向量检索超时（10s），Milvus 可能不可用")
            raise TimeoutError("向量检索超时(10s)，Milvus 可能不可用") from None
        except Exception as e:
            logger.warning(f"向量检索失败: {e}")
            raise

    async def keyword_search(
        self, query: str, top_k: int = 10,
        filters: dict | None = None,
        index: str | None = None,
    ) -> list[dict[str, Any]]:
        """关键词检索

        A4: 支持 filters 参数进行密级权限过滤（传入 ES bool.filter）。
        M3: index 参数指定检索的 ES index（默认公开；总开关关闭时忽略）。
        """
        try:
            from app.rag.es_client import es_client
            # 同步网络 I/O 放到线程池 + 10s 超时保护
            kwargs: dict[str, Any] = {"top_k": top_k, "filters": filters}
            if index:
                kwargs["index"] = index
            return await asyncio.wait_for(
                asyncio.to_thread(es_client.search, query, **kwargs),
                timeout=10.0,
            )
        except TimeoutError:
            # 上抛供 _keyword_with_trace 捕获并标记链路 failed（业务降级由 wrapper 的 return [] 完成）
            logger.warning("关键词检索超时（10s），ES 可能不可用")
            raise TimeoutError("关键词检索超时(10s)，ES 可能不可用") from None
        except Exception as e:
            logger.warning(f"关键词检索失败: {e}")
            raise

    async def graph_search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """知识图谱检索：从 query 抽取实体后查询 Neo4j 关联的知识项

        返回格式与 vector_search/keyword_search 一致（含 id/title/score/source）。
        content 为空，由 _enrich_content 回查 PG 补全。
        """
        try:
            from app.rag.entity_extractor import entity_extractor
            from app.rag.graph_client import graph_client

            # 1. 抽取实体
            entities = entity_extractor.extract(query)

            entity_names = [e.name for e in entities]
            # [13.3] 设备型号补充：图谱中的设备节点可能以「品牌+型号」命名（如「德马吉 DMU 50」，
            # 由设备参数表结构化抽取写入），而 entity_extractor 按分词只切出型号前缀（"DMU"）。
            # 这里在同一路 graph_search 内补充完整型号串做实体名匹配，不新增检索分支。
            for model in detect_device_models(query):
                if model not in entity_names:
                    entity_names.append(model)
            if not entity_names:
                return []

            # 2. 查询 Neo4j
            results = await graph_client.search_by_entities(entity_names, top_k=top_k)
            if not results:
                return []

            # 3. 转换为统一格式
            # graph_search 返回的是知识项 ID（不是 chunk_id），
            # 这里需要回查 PG 取该知识项的第一个 chunk 作为代表
            return [
                {
                    "id": r["id"],
                    "chunk_id": r["id"],  # 复用 id 字段，_enrich_content 会回查
                    "title": r["title"],
                    "content": None,  # 由 _enrich_content 回查
                    "score": r["score"],
                    "source": "graph",
                    "entity_hits": r.get("entity_hits", 0),
                }
                for r in results
            ]
        except Exception as e:
            # 需要向上抛（而不是吞掉），否则 _graph_with_trace 只能看到空列表，
            # 把"图谱不可用降级"误记成 success/0 结果，链路追踪无法告警
            logger.warning(f"知识图谱检索失败: {e}")
            raise

    async def _enrich_content(self, results: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """对缺少 content 的检索结果回查 PostgreSQL 补充 content/title/chunk_index

        同时为所有结果补齐 id 字段（保持与既有调用方约定的返回结构一致）。
        支持两种来源：
        - chunk_id（向量/关键词检索）：回查 DocumentChunk.id
        - knowledge_id（图谱检索 source=graph）：回查 KnowledgeItem.id，取其首个 chunk
        """
        # 统一补齐 id 字段
        for r in results:
            if not r.get("id") and r.get("chunk_id") is not None:
                r["id"] = str(r["chunk_id"])

        # 分离两类：chunk_id（向量/关键词）和 knowledge_id（图谱）
        # P0-03: 结果缺少 version（知识项版本，前端/审计需要）也纳入回查
        # 行级表格子切片的 chunk_id 是合成 ID（{父UUID}#r{n}），无对应 document_chunks
        # 记录，需改为回查其父切片，再用行切分函数重建第 n 行文本
        chunk_ids_missing = []
        knowledge_ids_missing = []
        table_row_requests: dict[str, tuple[str, int]] = {}
        for r in results:
            if r.get("content") is None or r.get("title") is None or r.get("version") is None:
                cid = r.get("chunk_id")
                if r.get("source") == "graph" and cid is not None:
                    knowledge_ids_missing.append(cid)
                elif cid is not None:
                    parsed_row = parse_table_row_id(str(cid))
                    if parsed_row is not None:
                        table_row_requests[str(cid)] = parsed_row
                        chunk_ids_missing.append(parsed_row[0])
                    else:
                        chunk_ids_missing.append(cid)

        if not chunk_ids_missing and not knowledge_ids_missing:
            return results

        content_map: dict[str, dict[str, Any]] = {}
        try:
            import uuid

            from sqlalchemy import select

            from app.core.database import async_session_factory
            from app.models.knowledge import DocumentChunk, KnowledgeItem

            # 1. 回查 chunk_id（向量/关键词检索）
            if chunk_ids_missing:
                uuid_ids: list[uuid.UUID] = []
                for cid in chunk_ids_missing:
                    try:
                        uuid_ids.append(uuid.UUID(str(cid)))
                    except Exception:
                        pass
                if uuid_ids:
                    async with async_session_factory() as session:
                        rows = await session.execute(
                            select(DocumentChunk, KnowledgeItem)
                            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                            .where(DocumentChunk.id.in_(uuid_ids))
                        )
                        for chunk, item in rows.all():
                            content_map[str(chunk.id)] = {
                            "content": chunk.content,
                            "title": item.title,
                            "chunk_index": chunk.chunk_index,
                            "token_count": chunk.token_count,
                            "chunk_meta": chunk.chunk_meta,
                            # P0-03: 知识项当前版本 + 条目 id（命中文档(版本)审计）
                            "version": item.version,
                            "item_id": str(item.id),
                            # A4: 补充密级权限过滤所需字段
                            "classification": item.classification,
                            "knowledge_base_id": str(item.kb_id),
                            # P0-02: 补充生命周期字段用于 DB 级即时过滤
                            "effective_at": item.effective_at,
                            "expire_at": item.expire_at,
                            # M8: 复核到期标记（freeze 策略下按无权限过滤）
                            "needs_review": bool((item.extra_meta or {}).get("needs_review")),
                        }
                    for r in results:
                        if r.get("source") == "graph":
                            continue
                        cid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                        if cid and cid in content_map:
                            info = content_map[cid]
                            if r.get("content") is None:
                                r["content"] = info["content"]
                            if not r.get("title"):
                                r["title"] = info.get("title")
                            if r.get("chunk_index") is None:
                                r["chunk_index"] = info.get("chunk_index")
                            if r.get("token_count") is None:
                                r["token_count"] = info.get("token_count")
                            if r.get("chunk_meta") is None:
                                r["chunk_meta"] = info.get("chunk_meta")
                            # A4: 补充密级权限过滤字段（若搜索后端未返回则从 DB 补齐）
                            if not r.get("classification"):
                                r["classification"] = info.get("classification")
                            if not r.get("knowledge_base_id"):
                                r["knowledge_base_id"] = info.get("knowledge_base_id")
                            # P0-02: 补充生命周期字段（DB 级即时过滤）
                            if r.get("effective_at") is None:
                                r["effective_at"] = info.get("effective_at")
                            if r.get("expire_at") is None:
                                r["expire_at"] = info.get("expire_at")
                            # M8: 补充复核到期标记（freeze 策略下按无权限过滤）
                            if r.get("needs_review") is None:
                                r["needs_review"] = info.get("needs_review")
                            # P0-03: 补充知识项版本与条目 id（供前端高亮/审计追溯）
                            if r.get("version") is None:
                                r["version"] = info.get("version")
                            if r.get("item_id") is None:
                                r["item_id"] = info.get("item_id")

            # 1.5 行级表格子切片：合成 ID（{父UUID}#r{n}）无对应 document_chunks 记录，
            #     以父表格切片内容为准，用同一套行切分函数重建第 n 行文本（确定性）
            if table_row_requests:
                for r in results:
                    cid = str(r.get("chunk_id")) if r.get("chunk_id") is not None else None
                    parsed_row = table_row_requests.get(cid) if cid else None
                    if parsed_row is None:
                        continue
                    parent_id, row_index = parsed_row
                    info = content_map.get(parent_id)
                    rows = split_table_rows(info.get("content") or "") if info else []
                    if not info or row_index > len(rows):
                        # 父切片缺失（条目已删除/重新解析）或行号越界（内容变短）→ 无法重建，丢弃
                        r["_unresolved_table_row"] = True
                        continue
                    r["content"] = rows[row_index - 1]
                    # 携带可区分信息：来源标注 + 父切片回指（供 RRF 行级加权与审计追溯）
                    r["parent_chunk_id"] = parent_id
                    r["source_type"] = "table_row"
                    r["row_index"] = row_index
                    if not r.get("title"):
                        r["title"] = info.get("title")
                    if r.get("chunk_index") is None:
                        r["chunk_index"] = info.get("chunk_index")
                    if r.get("token_count") is None:
                        r["token_count"] = info.get("token_count")
                    # chunk_meta 改写为行级标记（父切片 chunk_meta 保留原 source_type 不动）
                    chunk_meta = dict(info.get("chunk_meta") or {})
                    chunk_meta["source_type"] = "table_row"
                    r["chunk_meta"] = chunk_meta
                    if not r.get("classification"):
                        r["classification"] = info.get("classification")
                    if not r.get("knowledge_base_id"):
                        r["knowledge_base_id"] = info.get("knowledge_base_id")
                    if r.get("effective_at") is None:
                        r["effective_at"] = info.get("effective_at")
                    if r.get("expire_at") is None:
                        r["expire_at"] = info.get("expire_at")
                    if r.get("needs_review") is None:
                        r["needs_review"] = info.get("needs_review")
                    if r.get("version") is None:
                        r["version"] = info.get("version")
                    if r.get("item_id") is None:
                        r["item_id"] = info.get("item_id")

            # 2. 回查 knowledge_id（图谱检索），取每个知识项的第一个 chunk
            if knowledge_ids_missing:
                uuid_kids: list[uuid.UUID] = []
                for kid in knowledge_ids_missing:
                    try:
                        uuid_kids.append(uuid.UUID(str(kid)))
                    except Exception:
                        pass
                if uuid_kids:
                    async with async_session_factory() as session:
                        # 取每个知识项 chunk_index 最小的 chunk（首个 chunk 作为代表）
                        rows = await session.execute(
                            select(DocumentChunk, KnowledgeItem)
                            .join(KnowledgeItem, DocumentChunk.knowledge_id == KnowledgeItem.id)
                            .where(DocumentChunk.knowledge_id.in_(uuid_kids))
                            .order_by(DocumentChunk.knowledge_id, DocumentChunk.chunk_index)
                        )
                        # 每个 knowledge_id 取第一条
                        knowledge_map: dict[str, dict[str, Any]] = {}
                        for chunk, item in rows.all():
                            kid_str = str(chunk.knowledge_id)
                            if kid_str not in knowledge_map:
                                knowledge_map[kid_str] = {
                                    "content": chunk.content,
                                    "title": item.title,
                                    "chunk_index": chunk.chunk_index,
                                    "token_count": chunk.token_count,
                                    "chunk_meta": chunk.chunk_meta,
                                    "chunk_id": str(chunk.id),
                                    # P0-03: 知识项当前版本 + 条目 id（命中文档(版本)审计）
                                    "version": item.version,
                                    "item_id": str(item.id),
                                    # A4: 补充密级权限过滤字段
                                    "classification": item.classification,
                                    "knowledge_base_id": str(item.kb_id),
                                    # P0-02: 补充生命周期字段（DB 级即时过滤）
                                    "effective_at": item.effective_at,
                                    "expire_at": item.expire_at,
                                    # M8: 复核到期标记（freeze 策略下按无权限过滤）
                                    "needs_review": bool((item.extra_meta or {}).get("needs_review")),
                                }
                    for r in results:
                        if r.get("source") != "graph":
                            continue
                        kid = str(r["chunk_id"]) if r.get("chunk_id") is not None else None
                        if kid and kid in knowledge_map:
                            info = knowledge_map[kid]
                            if r.get("content") is None:
                                r["content"] = info["content"]
                            if not r.get("title"):
                                r["title"] = info.get("title")
                            if r.get("chunk_index") is None:
                                r["chunk_index"] = info.get("chunk_index")
                            if r.get("token_count") is None:
                                r["token_count"] = info.get("token_count")
                            if r.get("chunk_meta") is None:
                                r["chunk_meta"] = info.get("chunk_meta")
                            # 更新 chunk_id 为真实 DocumentChunk.id（便于后续引用追溯）
                            r["chunk_id"] = info["chunk_id"]
                            # A4: 补充密级权限过滤字段
                            if not r.get("classification"):
                                r["classification"] = info.get("classification")
                            if not r.get("knowledge_base_id"):
                                r["knowledge_base_id"] = info.get("knowledge_base_id")
                            # P0-02: 补充生命周期字段（DB 级即时过滤）
                            if r.get("effective_at") is None:
                                r["effective_at"] = info.get("effective_at")
                            if r.get("expire_at") is None:
                                r["expire_at"] = info.get("expire_at")
                            # M8: 补充复核到期标记（freeze 策略下按无权限过滤）
                            if r.get("needs_review") is None:
                                r["needs_review"] = info.get("needs_review")
                            # P0-03: 补充知识项版本与条目 id（供前端高亮/审计追溯）
                            if r.get("version") is None:
                                r["version"] = info.get("version")
                            if r.get("item_id") is None:
                                r["item_id"] = info.get("item_id")
                            r["id"] = info["chunk_id"]
        except Exception as e:
            logger.warning(f"回查 content/title 失败: {e}")

        # 无法重建的行级表格子切片（父切片缺失/行号越界）剔除，避免空内容污染生成与引用
        return [r for r in results if not r.pop("_unresolved_table_row", False)]

    def _rrf_fusion(self, results: list[dict], k: int = 60, query: str = "") -> list[dict]:
        """RRF (Reciprocal Rank Fusion) 融合排序

        Phase A 改动：不再原地改写 item["score"]，改为新增 rrf_score 字段，
        保留上游原始分数（向量 L2 距离、ES BM25 _score）。

        Phase B 改动：QA chunk（chunk_meta.source_type='qa'）在 RRF 融合中获得 boost 加权，
        因 QA 切片精度更高（精炼问答对），boost 系数由 RAG_QA_BOOST 配置（默认 1.3，1.0=关闭）。

        表格行级加权：query 命中参数类属性词（_TABLE_ATTR_KEYWORDS）时，对行级表格切片
        （source_type='table_row'）额外乘 RAG_TABLE_ROW_BOOST（默认 1.2，1.0=关闭）。
        """
        if not results:
            return []

        qa_boost = settings.RAG_QA_BOOST
        table_row_boost = settings.RAG_TABLE_ROW_BOOST
        # 仅当 query 命中参数类属性词时才对行级表格切片加权
        query_has_table_attr = bool(query) and any(kw in query for kw in _TABLE_ATTR_KEYWORDS)
        scored = {}
        for rank, item in enumerate(results):
            doc_id = item.get("chunk_id") or item.get("id") or str(rank)
            key = str(doc_id)
            if key not in scored:
                # 浅拷贝避免污染上游
                scored[key] = {"item": dict(item), "score": 0.0}
            # QA chunk / 行级表格 chunk 加权：按 source_type 乘 boost 系数（1.0=不加权）
            chunk_meta = item.get("chunk_meta") or {}
            source_type = chunk_meta.get("source_type") or item.get("source_type")
            if source_type == "qa":
                boost = qa_boost
            elif source_type == "table_row" and query_has_table_attr:
                boost = table_row_boost
            else:
                boost = 1.0
            scored[key]["score"] += boost / (k + rank + 1)
            scored[key]["item"]["rrf_score"] = scored[key]["score"]

        return sorted(
            [v["item"] for v in scored.values()],
            key=lambda x: x.get("rrf_score", 0),
            reverse=True,
        )

    def _normalize_scores(self, results: list[dict]) -> list[dict]:
        """分数归一化到 [0, 1]，写入 relevance_score 字段

        归一化策略（C2 优化）：
        - Reranker 分支：sigmoid 归一化（绝对相关度）
          rerank_score 是 Cross-Encoder logits，用 sigmoid 映射到 [0,1]，
          避免min-max 最低分恒为 0 被 0.65 阈值误杀
        - RRF 降级分支：min-max 归一化（相对归一化）
          RRF 分数本身已是相对排名分，min-max 适用

        保留原 score/rerank_score/rrf_score 字段不动。
        """
        if not results:
            return results

        # 选择归一化源字段
        scores = []
        has_rerank = False
        for r in results:
            s = r.get("rerank_score")
            if s is not None:
                has_rerank = True
            else:
                s = r.get("rrf_score")
            if s is None:
                s = r.get("score", 0.0)
            try:
                scores.append(float(s))
            except (TypeError, ValueError):
                scores.append(0.0)

        if not scores:
            return results

        if has_rerank:
            # Reranker 分支：sigmoid 归一化（绝对相关度）
            # rerank_score 是 Cross-Encoder logits，sigmoid 映射为绝对相关度概率
            for r, s in zip(results, scores, strict=False):
                try:
                    normalized = 1.0 / (1.0 + math.exp(-float(s)))
                except (OverflowError, ValueError):
                    normalized = 0.0
                r["relevance_score"] = round(normalized, 4)
        else:
            # RRF 降级分支：min-max 归一化（相对归一化）
            min_s = min(scores)
            max_s = max(scores)
            range_s = max_s - min_s

            for r, s in zip(results, scores, strict=False):
                if range_s > 0:
                    normalized = (s - min_s) / range_s
                else:
                    normalized = 1.0 if s > 0 else 0.0
                r["relevance_score"] = round(normalized, 4)

        return results

    def _attach_line_numbers(self, results: list[dict]) -> list[dict]:
        """为每个检索结果补齐 start_line / end_line（基于 chunk_index 动态估算）

        语义边界对齐后 chunk 长度不均，用 token_count 动态估算每个 chunk 的行数：
        - chunk_lines = max(1, token_count / _CHARS_PER_LINE)
        - start_line = chunk_index * chunk_lines + 1
        - end_line = (chunk_index + 1) * chunk_lines

        QA 对 chunk_index = -1（标记为非文档切片），不计算行号，置为 None。
        """
        for r in results:
            chunk_index = r.get("chunk_index")
            if chunk_index is None:
                r.setdefault("start_line", None)
                r.setdefault("end_line", None)
                continue
            try:
                idx = int(chunk_index)
            except (TypeError, ValueError):
                r.setdefault("start_line", None)
                r.setdefault("end_line", None)
                continue
            # QA 对 chunk_index = -1，不算行号
            if idx < 0:
                r["start_line"] = None
                r["end_line"] = None
                continue
            # 动态估算：用当前 chunk 的 token_count 推算行数，退化为固定值
            token_count = r.get("token_count") or 0
            try:
                token_count = int(token_count)
            except (TypeError, ValueError):
                token_count = 800  # 退化为默认 chunk_size
            chunk_lines = max(1, token_count // _CHARS_PER_LINE)
            r["start_line"] = idx * chunk_lines + 1
            r["end_line"] = (idx + 1) * chunk_lines
        return results


retriever = HybridRetriever()
