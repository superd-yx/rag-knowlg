"""
Agent 数据源执行引擎

支持 4 类数据源，统一输出结构化结果 {"columns": [...], "rows": [{col: val}, ...], "row_count": N}：
- postgres : 复用系统主库（app.core.database.engine），仅允许只读 SELECT（防注入 + 行数上限 + 超时）
- http_api : 外部 REST API（httpx，bearer/basic 鉴权 + SSRF 主机白名单）
- mysql    : 其他数据库（dsn 一次性 async 引擎，同样只读校验）
- orm      : 系统内模型白名单查询（query_spec，不允许任意模型反射）

运行时参数注入：config 中的参数支持 {{user.*}} / {{session.*}} 模板（如 {{user.tenant_id}}），
由 runtime_ctx 提供 user/session 两个命名空间（白名单键，防止任意对象访问）。
"""
import asyncio
import json
import re
import time
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import text as sa_text

from app.core.config import settings
from app.core.logging import logger
from app.core.redaction import scrub_secrets
from app.models.agent import AgentDataSource

# ===== SQL 只读校验 =====
# 禁止的关键字（词边界匹配，避免误伤 updated_at 等列名）
_FORBIDDEN_SQL_KEYWORDS = [
    "insert", "update", "delete", "drop", "alter", "create",
    "truncate", "grant", "revoke", "copy", "merge", "replace",
    "vacuum", "call", "execute",
]
_SQL_SELECT_START = re.compile(r"^\s*(?:with\b[\s\S]*?)?select\b", re.IGNORECASE)
_SQL_COMMENT_LINE = re.compile(r"--[^\n]*")
_SQL_COMMENT_BLOCK = re.compile(r"/\*[\s\S]*?\*/")


def _strip_sql_comments(sql: str) -> str:
    sql = _SQL_COMMENT_BLOCK.sub(" ", sql)
    sql = _SQL_COMMENT_LINE.sub(" ", sql)
    return sql


def _assert_read_only(sql: str) -> None:
    """只读校验：仅允许单条 SELECT（允许 WITH ... SELECT），拒绝多语句与写操作"""
    if not sql or not sql.strip():
        raise ValueError("SQL 不能为空")
    cleaned = _strip_sql_comments(sql)
    if ";" in cleaned:
        raise ValueError("仅支持单条 SQL 语句，禁止使用分号")
    if not _SQL_SELECT_START.match(cleaned):
        raise ValueError("仅允许只读 SELECT 查询")
    for kw in _FORBIDDEN_SQL_KEYWORDS:
        if re.search(rf"\b{kw}\b", cleaned, re.IGNORECASE):
            raise ValueError(f"禁止使用关键字: {kw}")


def _enforce_limit(sql: str, max_rows: int) -> str:
    """未显式指定 LIMIT 时追加 LIMIT 上限"""
    if re.search(r"\blimit\b", sql, re.IGNORECASE):
        return sql
    return sql.rstrip() + f" LIMIT {int(max_rows)}"


# ===== 运行时参数注入 =====
_TEMPLATE_RE = re.compile(r"\{\{\s*([\w.]+)\s*\}\}")


def _resolve_template(value: str, runtime_ctx: dict) -> str:
    def _repl(m: re.Match) -> str:
        path = m.group(1).strip()  # 如 user.tenant_id / session.schedule
        node: Any = runtime_ctx
        for part in path.split("."):
            if isinstance(node, dict):
                node = node.get(part)
            else:
                return ""
        if node is None:
            return ""
        if isinstance(node, dict | list):
            return json.dumps(node, ensure_ascii=False, default=str)
        return str(node)
    return _TEMPLATE_RE.sub(_repl, value)


def _resolve_params(params: dict, runtime_ctx: dict) -> dict:
    resolved: dict[str, Any] = {}
    for k, v in params.items():
        if isinstance(v, str):
            resolved[k] = _resolve_template(v, runtime_ctx)
        elif isinstance(v, dict | list):
            resolved[k] = json.dumps(v, ensure_ascii=False, default=str)
        else:
            resolved[k] = v
    return resolved


def _jsonable(value: Any) -> Any:
    """将 DB/HTTP 返回的不可 JSON 序列化值（datetime/UUID/Decimal/bytes）转为 str"""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    try:
        json.dumps(value)
        return value
    except (TypeError, ValueError):
        return str(value)


def _normalize_data(data: Any, max_rows: int | None = None) -> dict:
    """将任意来源数据规范化为 {columns, rows, row_count}"""
    if isinstance(data, list):
        if not data:
            return {"columns": [], "rows": [], "row_count": 0}
        if isinstance(data[0], dict):
            columns = list(data[0].keys())
            rows = [{k: _jsonable(v) for k, v in row.items()} for row in data]
        else:
            columns = ["value"]
            rows = [{"value": _jsonable(v)} for v in data]
    elif isinstance(data, dict):
        # 常见的列表容器键优先（如 {"items": [...], "total": N}）
        for key in ("rows", "items", "data", "records", "list", "results"):
            if isinstance(data.get(key), list):
                return _normalize_data(data[key], max_rows)
        columns = list(data.keys())
        rows = [{k: _jsonable(v) for k, v in data.items()}]
    else:
        columns = ["value"]
        rows = [{"value": _jsonable(data)}]
    if max_rows and len(rows) > max_rows:
        rows = rows[:max_rows]
    return {
        "columns": columns,
        "rows": rows,
        "row_count": len(rows),
    }


# ===== HTTP API SSRF 防护 =====
def _check_ssrf(url: str) -> None:
    parsed = urlparse(url)
    host = parsed.hostname or ""
    allowlist = settings.DATA_SOURCE_ALLOWED_API_HOSTS or []
    if not allowlist:
        logger.warning(f"HTTP API 数据源未配置 SSRF 白名单（DATA_SOURCE_ALLOWED_API_HOSTS），调用: {host}")
        return
    if host not in allowlist:
        raise ValueError(f"目标主机 {host} 不在 SSRF 白名单内，已拒绝调用")


# ===== ORM 白名单 =====
def _orm_whitelist() -> dict:
    """懒加载系统模型白名单：模型名 -> (模型类, 允许的输出字段, 允许的过滤字段)"""
    from app.models.agent import AgentSession
    from app.models.chat import ChatMessage
    from app.models.knowledge import KnowledgeBase, KnowledgeItem, QAPair

    def _col_names(model) -> list[str]:
        return [c.name for c in model.__table__.columns]

    return {
        "KnowledgeItem": (KnowledgeItem, _col_names(KnowledgeItem), ["kb_id", "status", "confidential_level", "tenant_id"]),
        "QAPair": (QAPair, _col_names(QAPair), ["knowledge_id", "status", "qa_type"]),
        "KnowledgeBase": (KnowledgeBase, _col_names(KnowledgeBase), ["tenant_id"]),
        "AgentSession": (AgentSession, _col_names(AgentSession), ["user_id", "tenant_id", "status", "task_type"]),
        "ChatMessage": (ChatMessage, _col_names(ChatMessage), ["user_id", "session_id", "role"]),
    }


def _run_sync_sql(dsn: str, sql: str, params: dict, max_rows: int) -> list:
    """同步 SQLAlchemy 执行只读查询（适用于 mysql/oracle 等 sync 驱动），在 to_thread 中运行"""
    from sqlalchemy import create_engine
    from sqlalchemy import text as sa_text
    _assert_read_only(sql)
    sql = _enforce_limit(sql, max_rows)
    eng = create_engine(dsn, pool_pre_ping=True)
    try:
        with eng.connect() as conn:
            res = conn.execute(sa_text(sql), params)
            return [dict(r) for r in res.mappings()]
    finally:
        eng.dispose()


class DataSourceEngine:
    """数据源执行器（单例）"""

    @staticmethod
    def _resolve_conn_config(config: dict) -> dict:
        """解析 config 中的凭证引用（vault://cred/<id> → 明文），返回新 dict。

        加载失败/未配置引用时原样返回，兼容历史明文 config。
        """
        try:
            from app.services.vault import resolve_credentials
            return resolve_credentials(config)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"数据源配置凭证解析失败，使用原始配置: {e}")
            return config

    async def test(self, source_type: str, config: dict) -> dict:
        """统一连通性检测：做轻量连接，返回 {status: connected|disconnected, detail, elapsed_ms}。

        不抛业务异常；失败返回 disconnected + 原因。供数据源与治理连接器共用。
        """
        config = self._resolve_conn_config(config or {})
        start = time.time()
        try:
            if source_type == "postgres":
                await self._test_postgres(config)
            elif source_type == "http_api":
                await self._test_http_api(config)
            elif source_type in ("mysql", "oracle"):
                self._test_sql_family(source_type, config)
            elif source_type == "mongodb":
                await self._test_mongodb(config)
            elif source_type == "elasticsearch":
                self._test_elasticsearch(config)
            elif source_type == "hdfs":
                await self._test_hdfs(config)
            elif source_type == "orm":
                self._test_orm(config)
            else:
                return {"status": "error", "detail": f"不支持的数据源类型: {source_type}"}
        except Exception as e:  # noqa: BLE001
            return {
                "status": "disconnected",
                # H1：异常文本可能含明文 DSN（SQLAlchemy 解析失败会把整条 URL 带进异常），返回前擦洗
                "detail": scrub_secrets(e),
                "elapsed_ms": int((time.time() - start) * 1000),
            }
        return {
            "status": "connected",
            "detail": "连接成功",
            "elapsed_ms": int((time.time() - start) * 1000),
        }

    async def _test_postgres(self, config: dict) -> None:
        from app.core.database import engine as app_engine
        async with asyncio.timeout(settings.DATA_SOURCE_TIMEOUT):
            async with app_engine.connect() as conn:
                await conn.execute(sa_text("SELECT 1"))

    def _test_sql_family(self, source_type: str, config: dict) -> None:
        dsn = self._sql_dsn(source_type, config)
        from sqlalchemy import create_engine
        eng = create_engine(dsn, pool_pre_ping=True)
        try:
            with eng.connect() as conn:
                conn.execute(sa_text("SELECT 1"))
        finally:
            eng.dispose()

    async def _test_http_api(self, config: dict) -> None:
        url = config.get("url", "")
        if not url:
            raise ValueError("HTTP API 数据源缺少 url")
        _check_ssrf(url)
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)
        import httpx
        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.request("GET", url)
            if resp.status_code >= 500:
                raise ValueError(f"HTTP {resp.status_code}")

    async def _test_mongodb(self, config: dict) -> None:
        import motor.motor_asyncio
        uri = config.get("uri") or "mongodb://localhost:27017"
        client = motor.motor_asyncio.AsyncIOMotorClient(uri, serverSelectionTimeoutMS=15000)
        try:
            await client.admin.command("ping")
        finally:
            client.close()

    def _test_elasticsearch(self, config: dict) -> None:
        from app.rag.es_client import es_client as es_manager
        client = es_manager.get_client()
        if client is None:
            raise ValueError("ES 客户端不可用")
        client.ping()

    async def _test_hdfs(self, config: dict) -> None:
        import httpx
        endpoint = config.get("endpoint")
        if not endpoint:
            raise ValueError("HDFS 数据源缺少 endpoint")
        url = f"{endpoint}/webhdfs/v1/?op=LISTSTATUS"
        async with httpx.AsyncClient(timeout=settings.DATA_SOURCE_TIMEOUT) as client:
            resp = await client.get(url)
            resp.raise_for_status()

    def _test_orm(self, config: dict) -> None:
        model_name = config.get("model", "")
        if model_name not in _orm_whitelist():
            raise ValueError(f"ORM 数据源模型不在白名单内: {model_name}")

    async def read(self, source_type: str, config: dict, runtime_ctx: dict | None = None) -> dict:
        """统一只读取数（供数据源与治理连接器共用）：按 source_type 读取并规范化。

        config 中 credential_ref 引用自动解析；失败返回 {"error": ...}（不抛异常）。
        """
        start = time.time()
        ctx = runtime_ctx or {}
        config = self._resolve_conn_config(config or {})
        try:
            if source_type == "postgres":
                result = await self._execute_postgres(config, ctx)
            elif source_type == "http_api":
                result = await self._execute_http_api(config, ctx)
            elif source_type in ("mysql", "oracle"):
                result = await self._execute_sql_family(source_type, config, ctx)
            elif source_type == "mongodb":
                result = await self._execute_mongodb(config, ctx)
            elif source_type == "elasticsearch":
                result = await self._execute_elasticsearch(config, ctx)
            elif source_type == "hdfs":
                result = await self._execute_hdfs(config, ctx)
            elif source_type == "orm":
                result = await self._execute_orm(config, ctx)
            else:
                return {"error": f"不支持的数据源类型: {source_type}"}
        except TimeoutError:
            logger.warning(f"数据源 {source_type} 查询超时")
            return {"error": "数据源查询超时"}
        except Exception as e:  # noqa: BLE001
            # H3：日志落盘/可被运维日志查询读取，异常文本可能含明文 DSN，落日志前擦洗
            logger.warning(f"数据源 {source_type} 执行失败: {scrub_secrets(e)}")
            return {"error": scrub_secrets(e)}
        result["elapsed_ms"] = int((time.time() - start) * 1000)
        return result

    async def execute(self, ds: AgentDataSource, runtime_ctx: dict | None = None) -> dict:
        """执行数据源查询，返回规范化结果；失败返回 {"error": ...}（不抛异常）"""
        start = time.time()
        ctx = runtime_ctx or {}
        config = self._resolve_conn_config(ds.config or {})
        st = ds.source_type
        try:
            if st == "postgres":
                result = await self._execute_postgres(config, ctx)
            elif st == "http_api":
                result = await self._execute_http_api(config, ctx)
            elif st in ("mysql", "oracle"):
                result = await self._execute_sql_family(st, config, ctx)
            elif st == "mongodb":
                result = await self._execute_mongodb(config, ctx)
            elif st == "elasticsearch":
                result = await self._execute_elasticsearch(config, ctx)
            elif st == "hdfs":
                result = await self._execute_hdfs(config, ctx)
            elif st == "orm":
                result = await self._execute_orm(config, ctx)
            else:
                return {"error": f"不支持的数据源类型: {st}"}
        except TimeoutError:
            logger.warning(f"数据源 {ds.name} 查询超时")
            return {"error": "数据源查询超时"}
        except Exception as e:
            # H3：日志落盘/可被运维日志查询读取，异常文本可能含明文 DSN，落日志前擦洗
            logger.warning(f"数据源 {ds.name} 执行失败: {scrub_secrets(e)}")
            return {"error": scrub_secrets(e)}
        result["elapsed_ms"] = int((time.time() - start) * 1000)
        return result

    # ---- postgres ----
    async def _execute_postgres(self, config: dict, runtime_ctx: dict) -> dict:
        sql = config.get("sql", "")
        _assert_read_only(sql)
        params = _resolve_params(config.get("params") or {}, runtime_ctx)
        max_rows = min(int(config.get("max_rows") or settings.DATA_SOURCE_MAX_ROWS), settings.DATA_SOURCE_MAX_ROWS)
        sql = _enforce_limit(sql, max_rows)

        from app.core.database import engine as app_engine
        async with asyncio.timeout(settings.DATA_SOURCE_TIMEOUT):
            async with app_engine.connect() as conn:
                result = await conn.execute(sa_text(sql), params)
                rows = result.mappings().all()
        data = [dict(r) for r in rows]
        return _normalize_data(data, max_rows)

    # ---- http_api ----
    async def _execute_http_api(self, config: dict, runtime_ctx: dict) -> dict:
        url = config.get("url", "")
        if not url:
            raise ValueError("HTTP API 数据源缺少 url")
        _check_ssrf(url)
        method = str(config.get("method") or "GET").upper()
        headers = dict(config.get("headers") or {})
        auth_type = str(config.get("auth_type") or "none")
        auth_config = config.get("auth_config") or {}
        qparams = _resolve_params(config.get("params") or {}, runtime_ctx)
        json_body = config.get("json_body") or {}
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)
        result_path = config.get("result_path")

        import httpx
        auth = None
        if auth_type == "bearer":
            headers["Authorization"] = f"Bearer {auth_config.get('token', '')}"
        elif auth_type == "basic":
            auth = (str(auth_config.get("username", "")), str(auth_config.get("password", "")))

        async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
            resp = await client.request(
                method, url,
                params=qparams if method == "GET" else None,
                json=json_body if method in ("POST", "PUT", "PATCH") else None,
                headers=headers, auth=auth,
            )
            resp.raise_for_status()
            try:
                data = resp.json()
            except Exception:
                data = resp.text

        if result_path:
            node: Any = data
            for key in result_path.split("."):
                if isinstance(node, dict):
                    node = node.get(key)
                else:
                    node = None
                    break
            data = node
        return _normalize_data(data)

    # ---- mysql / oracle（SQL 家族，sync 驱动走 to_thread）----
    def _sql_dsn(self, st: str, config: dict) -> str:
        dsn = config.get("dsn", "")
        if not dsn:
            raise ValueError(f"{st} 数据源缺少 dsn")
        return dsn

    async def _execute_sql_family(self, st: str, config: dict, runtime_ctx: dict) -> dict:
        dsn = self._sql_dsn(st, config)
        sql = config.get("sql", "")
        if not sql:
            raise ValueError(f"{st} 数据源缺少 sql")
        _assert_read_only(sql)
        params = _resolve_params(config.get("params") or {}, runtime_ctx)
        max_rows = min(int(config.get("max_rows") or settings.DATA_SOURCE_MAX_ROWS), settings.DATA_SOURCE_MAX_ROWS)
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)
        rows = await asyncio.wait_for(
            asyncio.to_thread(_run_sync_sql, dsn, sql, params, max_rows),
            timeout=timeout,
        )
        return _normalize_data(rows, max_rows)

    # ---- mongodb ----
    async def _execute_mongodb(self, config: dict, runtime_ctx: dict) -> dict:
        import motor.motor_asyncio
        uri = config.get("uri") or "mongodb://localhost:27017"
        db_name = config.get("db")
        coll = config.get("collection")
        if not db_name or not coll:
            raise ValueError("MongoDB 数据源缺少 db/collection")
        pipeline = config.get("pipeline") or []
        filter_q = config.get("filter") or {}
        max_rows = min(int(config.get("limit") or settings.DATA_SOURCE_MAX_ROWS), settings.DATA_SOURCE_MAX_ROWS)
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)

        async def _run():
            client = motor.motor_asyncio.AsyncIOMotorClient(uri, serverSelectionTimeoutMS=15000)
            try:
                c = client[db_name][coll]
                if pipeline:
                    docs = [d async for d in c.aggregate(pipeline).limit(max_rows)]
                else:
                    docs = await c.find(filter_q).limit(max_rows).to_list(max_rows)
                return docs
            finally:
                client.close()

        docs = await asyncio.wait_for(_run(), timeout=timeout)
        return _normalize_data(docs, max_rows)

    # ---- elasticsearch（复用底层 ES 客户端，任意 index/query）----
    async def _execute_elasticsearch(self, config: dict, runtime_ctx: dict) -> dict:
        from app.rag.es_client import es_client as es_manager
        index = config.get("index")
        if not index:
            raise ValueError("ES 数据源缺少 index")
        body = config.get("query") or {"query": {"match_all": {}}}
        size = min(int(config.get("size") or 20), 200)
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)

        def _run():
            client = es_manager.get_client()
            if client is None:
                raise ValueError("ES 客户端不可用")
            resp = client.search(index=index, body=body, size=size)
            return [h.get("_source", {}) for h in resp.get("hits", {}).get("hits", [])]

        rows = await asyncio.wait_for(asyncio.to_thread(_run), timeout=timeout)
        return _normalize_data(rows)

    # ---- hdfs（WebHDFS REST 读文件，每行一条）----
    async def _execute_hdfs(self, config: dict, runtime_ctx: dict) -> dict:
        import httpx
        endpoint = config.get("endpoint")
        path = config.get("path")
        if not endpoint or not path:
            raise ValueError("HDFS 数据源缺少 endpoint/path")
        timeout = float(config.get("timeout") or settings.DATA_SOURCE_TIMEOUT)
        sep = config.get("separator", ",")
        url = f"{endpoint}/webhdfs/v1{path}?op=OPEN"
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url)
            resp.raise_for_status()
            text = resp.text
        rows = [{"line": " | ".join(line.split(sep))} for line in text.splitlines() if line.strip()]
        return _normalize_data(rows)

    # ---- orm ----
    async def _execute_orm(self, config: dict, runtime_ctx: dict) -> dict:
        model_name = config.get("model", "")
        whitelist = _orm_whitelist()
        if model_name not in whitelist:
            raise ValueError(f"ORM 数据源模型不在白名单内: {model_name}")
        model, output_fields, filterable = whitelist[model_name]

        query_spec = config.get("query_spec") or {}
        fields = query_spec.get("fields") or []
        filters = query_spec.get("filters") or {}
        order_by = query_spec.get("order_by")
        max_rows = min(int(query_spec.get("limit") or settings.DATA_SOURCE_MAX_ROWS), settings.DATA_SOURCE_MAX_ROWS)

        from sqlalchemy import select
        stmt = select(model)
        # 输出字段白名单校验
        if fields:
            valid = [f for f in fields if f in output_fields]
            if valid:
                stmt = select(*[getattr(model, f) for f in valid])
        # 过滤条件：仅允许白名单字段 + 标量值（等值），拒绝表达式/函数
        for f, v in (filters or {}).items():
            if f not in filterable:
                raise ValueError(f"ORM 数据源不允许按字段过滤: {f}")
            stmt = stmt.where(getattr(model, f) == v)
        # 排序：-field 表示降序
        if order_by:
            desc = str(order_by).startswith("-")
            field = str(order_by).lstrip("-")
            if field in output_fields:
                col = getattr(model, field)
                stmt = stmt.order_by(col.desc() if desc else col.asc())
        stmt = stmt.limit(max_rows)

        from app.core.database import async_session_factory
        async with asyncio.timeout(settings.DATA_SOURCE_TIMEOUT):
            async with async_session_factory() as db:
                result = await db.execute(stmt)
                rows = result.mappings().all()
        data = [dict(r) for r in rows]
        return _normalize_data(data, max_rows)


# 单例
data_source_engine = DataSourceEngine()
