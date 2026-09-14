"""数据治理中台：连接器框架（P1-13 / 9.9）

设计要点：
1. 基类 BaseConnector + 注册表；示例实现：postgres / mysql / http_api
2. 复用 app.rag.data_source_engine 的只读查询能力做「离线入库快照」，
   与在线只读查询并存不删（在线查询仍走 data_source_engine）
3. sync()：fetch → 构造 KnowledgeItem（target_kb_id）→ run_pipeline →
   publish（版本/效期/密级/向量/图谱/审批联动）→ ConnectorSync 记录
4. 健康监控：connector_syncs 记录状态/心跳/失败；schedule_check 按 cron/轮询触发
"""
import asyncio
import json
import uuid
from abc import ABC
from datetime import datetime, timedelta

from app.core.logging import logger
from app.core.redaction import scrub_secrets
from app.workers.db import sync_session_scope


class SyncError(RuntimeError):
    """连接器同步失败"""


def _to_uuid(value) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except Exception:
        return None


# ==================== 数据获取（复用 data_source_engine 统一只读 + 凭证解析） ====================

async def _read_via_engine(source_type: str, config: dict) -> dict:
    """经 data_source_engine.read() 统一只读取数（内部解析 vault 凭证引用）。"""
    from app.rag.data_source_engine import data_source_engine
    return await data_source_engine.read(source_type, config, {})


async def _read_object_storage(config: dict) -> dict:
    """对象存储（MinIO/S3 兼容）：按 bucket/key 读取对象为文本行。"""
    from app.core.logging import logger
    bucket = config.get("bucket")
    key = config.get("key")
    if not bucket or not key:
        raise SyncError("对象存储连接器缺少 bucket/key")
    try:
        from minio import Minio
    except ImportError as e:  # pragma: no cover
        raise SyncError(f"对象存储连接器缺少依赖 minio: {e}")
    endpoint = config.get("endpoint")
    cred = dict(config.get("credentials") or {}) if isinstance(config.get("credentials"), dict) else {}
    access = cred.get("access_key") or config.get("access_key")
    secret = cred.get("secret_key") or config.get("secret_key")
    client = Minio(
        endpoint or "localhost:9000",
        access_key=access, secret_key=secret,
        secure=bool(config.get("secure", False)),
    )
    data = client.get_object(bucket, key)
    try:
        text = data.read().decode("utf-8", errors="replace")
    finally:
        data.close()
        data.release_conn()
    sep = config.get("separator", ",")
    rows = [{"line": " | ".join(line.split(sep))} for line in text.splitlines() if line.strip()]
    return {"columns": ["line"], "rows": rows, "row_count": len(rows)}


async def _read_vector_db(config: dict) -> dict:
    """向量库（Milvus）：按 collection/topk 查询返回命中向量条目元数据。"""
    collection = config.get("collection")
    if not collection:
        raise SyncError("向量库连接器缺少 collection")
    try:
        from pymilvus import MilvusClient, DataType  # noqa: F401
    except ImportError as e:  # pragma: no cover
        raise SyncError(f"向量库连接器缺少依赖 pymilvus: {e}")
    uri = config.get("uri") or config.get("endpoint") or "http://localhost:19530"
    token = config.get("token")
    client = MilvusClient(uri=uri, token=token or None) if token else MilvusClient(uri=uri)
    rows = client.query(
        collection,
        filter=config.get("filter", ""),
        output_fields=config.get("output_fields") or ["*"],
        limit=int(config.get("limit") or 20),
    )
    if isinstance(rows, dict):
        rows = rows.get("data") or []
    return {"columns": list(rows[0].keys()) if rows else [], "rows": rows or [], "row_count": len(rows or [])}


async def _read_kafka(config: dict) -> dict:
    """Kafka：消费 topic 尾部消息（offset 模式由增量游标控制）。"""
    topic = config.get("topic")
    if not topic:
        raise SyncError("Kafka 连接器缺少 topic")
    try:
        from confluent_kafka import Consumer, KafkaError, KafkaException
    except ImportError as e:  # pragma: no cover
        raise SyncError(f"Kafka 连接器缺少依赖 confluent-kafka: {e}")
    bootstrap = config.get("bootstrap_servers") or config.get("bootstrap_servers")
    group_id = config.get("group_id") or "connector-conn-sync"
    limit = int(config.get("max_records") or 100)
    offset = int(config.get("offset") or -1)  # -1=earliest 用于全量；有游标时由调用方注入
    conf = {
        "bootstrap.servers": bootstrap or "localhost:9092",
        "group.id": group_id,
        "auto.offset.reset": "earliest",
        "enable.auto.commit": config.get("auto_commit", True),
    }
    if config.get("username"):
        conf["security.protocol"] = "SASL_SSL"
        conf["sasl.mechanisms"] = config.get("sasl_mechanism", "PLAIN")
        conf["sasl.username"] = config.get("username")
        conf["sasl.password"] = config.get("password")
    consumer = Consumer(conf)
    rows = []
    try:
        consumer.subscribe([topic])
        while len(rows) < limit:
            msg = consumer.poll(timeout=float(config.get("poll_timeout") or 1.0))
            if msg is None:
                break
            if msg.error():
                if msg.error().code() == KafkaError._PARTITION_EOF:
                    break
                raise KafkaException(msg.error())
            rows.append({"key": msg.key().decode("utf-8", "replace") if msg.key() else "",
                         "value": msg.value().decode("utf-8", "replace") if msg.value() else "",
                         "offset": msg.offset()})
    finally:
        consumer.close()
    return {"columns": ["key", "value", "offset"], "rows": rows, "row_count": len(rows)}


async def _read_dw_http(config: dict) -> dict:
    """数仓 HTTP 网关：复用 http_api 读取（SSRF 白名单 + 鉴权 + 结果路径）。"""
    return await _read_via_engine("http_api", config)


# ==================== 连接器基类 ====================

class BaseConnector(ABC):
    """连接器基类：fetch 数据 → build_content 转文本 → sync 离线入库"""

    connector_type: str = "base"
    default_capabilities: list[str] = ["ingest"]

    async def afetch(self, config: dict) -> dict:
        """异步拉取数据，返回规范化结果 {"columns": [...], "rows": [...], "row_count": N}"""
        return {"columns": [], "rows": [], "row_count": 0}

    def fetch(self, config: dict) -> dict:
        """同步包装 afetch（旧调用点兼容）"""
        return asyncio.run(self.afetch(config))

    def build_content(self, data: dict, config: dict) -> str:
        """rows → 入库文本（默认 markdown 表格；config.format=json 时输出 JSON）"""
        rows = data.get("rows") or []
        columns = data.get("columns") or []
        if not rows:
            return ""
        if config.get("format") == "json":
            return json.dumps(rows, ensure_ascii=False, default=str)
        lines = ["| " + " | ".join(str(c) for c in columns) + " |"]
        lines.append("|" + "|".join("---" for _ in columns) + "|")
        for r in rows[: int(config.get("max_content_rows") or 2000)]:
            if isinstance(r, dict):
                vals = [r.get(c, "") for c in columns]
            else:
                vals = [r]
            lines.append("| " + " | ".join(str(v) for v in vals) + " |")
        return "\n".join(lines)


class PostgresConnector(BaseConnector):
    connector_type = "postgres"

    async def afetch(self, config: dict) -> dict:
        return await _read_via_engine("postgres", config)


class MySQLConnector(BaseConnector):
    connector_type = "mysql"

    async def afetch(self, config: dict) -> dict:
        return await _read_via_engine("mysql", config)


class HttpApiConnector(BaseConnector):
    connector_type = "http_api"

    async def afetch(self, config: dict) -> dict:
        return await _read_via_engine("http_api", config)


class ObjectStorageConnector(BaseConnector):
    connector_type = "object_storage"
    default_capabilities = ["ingest", "query"]

    async def afetch(self, config: dict) -> dict:
        return await _read_object_storage(config)


class VectorDBConnector(BaseConnector):
    connector_type = "vector_db"
    default_capabilities = ["ingest", "query"]

    async def afetch(self, config: dict) -> dict:
        return await _read_vector_db(config)


class KafkaConnector(BaseConnector):
    connector_type = "kafka"

    async def afetch(self, config: dict) -> dict:
        return await _read_kafka(config)


class DwHttpConnector(BaseConnector):
    connector_type = "dw_http"
    default_capabilities = ["ingest", "query"]

    async def afetch(self, config: dict) -> dict:
        return await _read_dw_http(config)


CONNECTOR_REGISTRY: dict[str, type[BaseConnector]] = {
    "postgres": PostgresConnector,
    "mysql": MySQLConnector,
    "http_api": HttpApiConnector,
    "object_storage": ObjectStorageConnector,
    "vector_db": VectorDBConnector,
    "kafka": KafkaConnector,
    "dw_http": DwHttpConnector,
}


def get_connector(connector_type: str) -> BaseConnector:
    cls = CONNECTOR_REGISTRY.get(connector_type)
    if cls is None:
        raise SyncError(f"不支持的连接器类型: {connector_type}")
    return cls()


def default_capabilities(connector_type: str) -> list[str]:
    """未显式声明能力时的默认能力（按类型推导）。"""
    cls = CONNECTOR_REGISTRY.get(connector_type)
    return list(cls.default_capabilities) if cls else ["ingest"]


# ==================== 连接器配置样例（GET /governance/connectors/samples） ====================

# 敏感字段样例统一用 vault://cred/<credential_id> 占位（提示用户可填引用，或直接填明文由后端自动加密）；
# 其余字段给出真实可读示例。字段名与各类型读取实现严格一致：
#   _read_object_storage / _read_vector_db / _read_kafka / _read_dw_http（本文件）
#   postgres/mysql/http_api → app/rag/data_source_engine.py 的 read() 实现
_VIRTUAL_REF = "vault://cred/<credential_id>"

CONNECTOR_SAMPLES: dict[str, dict] = {
    "postgres": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "sql": "SELECT id, name, updated_at FROM equipment WHERE updated_at > '2026-01-01'",
        "params": {},
        "max_rows": 1000,
        "timeout": 30,
        "format": "markdown",
        "classification": "internal",
    },
    "mysql": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "dsn": _VIRTUAL_REF,
        "sql": "SELECT id, name, updated_at FROM t_equipment WHERE updated_at > '2026-01-01'",
        "params": {},
        "max_rows": 1000,
        "timeout": 30,
        "format": "markdown",
    },
    "http_api": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "url": "https://api.example.com/v1/equipment",
        "method": "GET",
        "headers": {"Accept": "application/json"},
        "params": {"page": "1", "page_size": "100"},
        "auth_type": "bearer",
        "auth_config": {"token": _VIRTUAL_REF},
        "result_path": "data.items",
        "timeout": 30,
    },
    "object_storage": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "endpoint": "minio.example.com:9000",
        "bucket": "knowledge-docs",
        "key": "equipment/manual.csv",
        "credentials": {"access_key": _VIRTUAL_REF, "secret_key": _VIRTUAL_REF},
        "secure": False,
        "separator": ",",
        "format": "markdown",
    },
    "vector_db": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "uri": "http://milvus.example.com:19530",
        "collection": "equipment_vectors",
        "token": _VIRTUAL_REF,
        "filter": "id > 0",
        "output_fields": ["id", "text"],
        "limit": 20,
    },
    "kafka": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "bootstrap_servers": "kafka.example.com:9092",
        "topic": "equipment-events",
        "group_id": "connector-equipment-sync",
        "max_records": 100,
        "poll_timeout": 1.0,
        "username": "rag-consumer",
        "password": _VIRTUAL_REF,
        "sasl_mechanism": "PLAIN",
        "auto_commit": True,
        "format": "json",
    },
    "dw_http": {
        "target_kb_id": "00000000-0000-0000-0000-000000000000",
        "url": "https://dw.example.com/api/v1/query",
        "method": "POST",
        "headers": {"Content-Type": "application/json"},
        "auth_type": "basic",
        "auth_config": {"username": "dw_reader", "password": _VIRTUAL_REF},
        "json_body": {"sql": "SELECT * FROM dw_equipment"},
        "result_path": "data.rows",
        "timeout": 60,
    },
}

CONNECTOR_REQUIRED_FIELDS: dict[str, list[str]] = {
    "postgres": ["target_kb_id", "sql"],
    "mysql": ["target_kb_id", "dsn", "sql"],
    "http_api": ["target_kb_id", "url"],
    "object_storage": ["target_kb_id", "bucket", "key"],
    "vector_db": ["target_kb_id", "collection"],
    "kafka": ["target_kb_id", "topic"],
    "dw_http": ["target_kb_id", "url"],
}

CONNECTOR_NOTES: dict[str, str] = {
    "postgres": "复用系统主库只读连接，仅允许单条 SELECT（禁止分号/写操作），无需填写 DSN/密码；max_rows 缺省取 DATA_SOURCE_MAX_ROWS。",
    "mysql": "dsn 为敏感字段，填明文提交后会自动加密为 vault://cred/<id> 引用（形如 mysql+pymysql://user:pwd@host:3306/db）；仅允许单条 SELECT。",
    "http_api": (
        "url 主机须在 DATA_SOURCE_ALLOWED_API_HOSTS 白名单内（SSRF 防护）；"
        "auth_type=bearer 时 token、basic 时 username/password 为敏感字段。"
    ),
    "object_storage": "需安装 minio 依赖；credentials.access_key/secret_key 为敏感字段；bucket/key 必填，separator 用于按分隔符拆分每行。",
    "vector_db": "需安装 pymilvus 依赖；collection 必填，uri 指向 Milvus；token 为敏感字段。",
    "kafka": "需安装 confluent-kafka 依赖；topic 必填；填写 username 时自动启用 SASL_SSL/PLAIN，password 为敏感字段。",
    "dw_http": "复用 http_api 的读取实现：SSRF 白名单、bearer/basic 鉴权、result_path 结果路径均与 http_api 一致。",
}


def connector_samples() -> list[dict]:
    """返回 7 种连接器类型的配置样例清单（供 API/前端/文档使用，顺序同 CONNECTOR_REGISTRY）。"""
    return [{
        "connector_type": ctype,
        "capabilities": default_capabilities(ctype),
        "required_fields": CONNECTOR_REQUIRED_FIELDS.get(ctype, []),
        "sample_config": CONNECTOR_SAMPLES[ctype],
        "notes": CONNECTOR_NOTES.get(ctype, ""),
    } for ctype in CONNECTOR_REGISTRY]


# ==================== 增量同步辅助（T6） ====================

def _resolve_cursor_template(config: dict, cursor) -> dict:
    """在 config 全部字符串中替换 {{cursor}} 为上次游标（用户 SQL/查询里写 WHERE x > {{cursor}}）。

    与 data_source_engine 模板注入风格一致，避免框架改写任意 SQL。
    """
    def _rec(node):
        if isinstance(node, dict):
            return {k: _rec(v) for k, v in node.items()}
        if isinstance(node, list):
            return [_rec(v) for v in node]
        if isinstance(node, str):
            return node.replace("{{cursor}}", "" if cursor in (None, "") else str(cursor))
        return node
    return _rec(config)


def _compute_new_cursor(data: dict, config: dict, prev_cursor) -> str | None:
    """依据增量策略从本次结果计算新游标。

    - offset：取 rows 中最大 offset 的下一位置
    - watermark：取 rows 中 cursor_field 最大值
    无法计算时保留上一游标。
    """
    inc = config.get("incremental") or {}
    mode = inc.get("mode")
    rows = data.get("rows") or []
    try:
        if mode == "offset":
            vals = [r.get("offset") for r in rows if isinstance(r, dict) and r.get("offset") is not None]
            if vals:
                return int(max(vals)) + 1
        elif mode == "watermark":
            cf = inc.get("cursor_field")
            if cf:
                vals = [r.get(cf) for r in rows if isinstance(r, dict) and r.get(cf) is not None]
                if vals:
                    return str(max(vals))
    except (TypeError, ValueError):
        pass
    return prev_cursor


def _ensure_capabilities(connector) -> None:
    """连接器未显式声明能力时，按类型推导默认能力。"""
    if not connector.capabilities:
        connector.capabilities = default_capabilities(connector.connector_type)


def run_connector_sync(sync_id, dispatch: bool = True) -> dict:
    """执行一次连接器同步（离线入库快照）

    流程：resolve 凭证 → 增量游标 → fetch → 建 KnowledgeItem → run_pipeline →
    publish（版本/效期/密级/向量/图谱/审批联动）→ 更新 ConnectorSync 状态/游标/心跳
    """
    from app.models.governance import ConnectorSync, DataSourceConnector
    from app.models.knowledge import KnowledgeBase, KnowledgeItem

    started = datetime.utcnow()
    try:
        with sync_session_scope() as db:
            sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
            if sync_rec is None:
                raise SyncError(f"同步记录不存在: {sync_id}")
            connector = db.get(DataSourceConnector, sync_rec.connector_id)
            if connector is None:
                raise SyncError(f"连接器不存在: {sync_rec.connector_id}")
            if not connector.enabled:
                raise SyncError(f"连接器已禁用: {connector.name}")
            _ensure_capabilities(connector)
            connector_config = dict(connector.config or {})
            connector_type = connector.connector_type
            target_kb_id = connector_config.get("target_kb_id")
            if target_kb_id is None:
                raise SyncError("连接器 config 缺少 target_kb_id（离线入库目标知识库）")
            kb = db.get(KnowledgeBase, _to_uuid(target_kb_id))
            if kb is None:
                raise SyncError(f"目标知识库不存在: {target_kb_id}")
            sync_rec.heartbeat_at = started
            prev_cursor = connector_config.get("last_cursor")

        # 0. 统一凭证保险库解析（vault://cred/<id> → 明文；无引用时为 no-op）
        if connector_config.get("incremental", None):
            connector_config = _resolve_cursor_template(connector_config, prev_cursor)
        from app.services.vault import resolve_credentials
        # M1：解析引用时透传 connector.tenant_id，拒绝跨租户凭证
        connector_config = resolve_credentials(connector_config, tenant_id=connector.tenant_id)

        # 1. 拉取数据
        inst = get_connector(connector_type)
        data = inst.fetch(connector_config)
        rows = data.get("rows") or []
        content = inst.build_content(data, connector_config)
        if not content:
            raise SyncError("连接器拉取结果为空，跳过入库")
        new_cursor = _compute_new_cursor(data, connector_config, prev_cursor)
        title = connector_config.get("title_template") or f"{connector.name}数据快照"
        title = title.format(
            ts=datetime.utcnow().strftime("%Y%m%d%H%M"),
            rows=len(rows),
        )

        # 2. 构造 KnowledgeItem（离线入库快照条目）
        with sync_session_scope() as db:
            item = KnowledgeItem(
                kb_id=kb.id,
                title=title,
                content=content,
                content_type="sync",
                file_type=None,
                classification=connector_config.get("classification", "internal"),
                status="pending",
                created_by=_to_uuid(connector.owner_id),
                extra_meta={"connector_id": str(connector.id), "connector_type": connector_type},
            )
            db.add(item)
            db.flush()
            item_id = item.id
            sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
            if sync_rec:
                sync_rec.asset_id = item_id
                sync_rec.rows_synced = len(rows)
                sync_rec.cursor = str(new_cursor) if new_cursor not in (None, "") else None
                sync_rec.heartbeat_at = datetime.utcnow()

        # 3. run_pipeline → publish（离线入库；ing- 前缀用于血缘 run_type=ingest）
        from app.services.governance import publish, run_pipeline
        run_id = f"ing-{uuid.uuid4().hex[:16]}"
        result = run_pipeline(str(item_id), "document", config=None, run_id=run_id)
        pub_result = None
        if result.get("status") == "success":
            pub_result = publish(
                str(item_id), run_id=run_id,
                classification=connector_config.get("classification"),
                quality=result.get("quality_score"),
                actor_id=connector.owner_id,
                source_id=str(connector.id),
                source_type="sync",
                dispatch=dispatch,
            )

        # 4. 更新同步记录状态/游标/连续失败
        with sync_session_scope() as db:
            sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
            connector = db.get(DataSourceConnector, sync_rec.connector_id)
            if result.get("status") == "success":
                sync_rec.status = "success"
                sync_rec.run_id = run_id
                sync_rec.error = None
                sync_rec.consecutive_failures = 0
            else:
                sync_rec.status = "failed"
                # M2：error 落库前擦洗（可能残留含 DSN 的内部异常原文）
                sync_rec.error = scrub_secrets(result.get("error") or "流水线失败")
                sync_rec.consecutive_failures = (sync_rec.consecutive_failures or 0) + 1
            if new_cursor not in (None, "") and connector:
                cc = dict(connector.config or {})
                cc["last_cursor"] = str(new_cursor)
                connector.config = cc
            sync_rec.finished_at = datetime.utcnow()
            if connector:
                connector.last_sync_at = datetime.utcnow()

        logger.info(
            f"[governance.connector] 同步完成 sync_id={sync_id} connector={connector.name} "
            f"rows={len(rows)} run_id={run_id} cursor={new_cursor} "
            f"publish={pub_result and pub_result.get('status')}"
        )
        return {
            "status": "success",
            "sync_id": str(sync_id),
            "connector_type": connector_type,
            "rows_synced": len(rows),
            "asset_id": str(item_id),
            "run_id": run_id,
            "cursor": new_cursor,
            "publish": pub_result,
        }
    except Exception as e:
        # M2：异常文本可能含明文 DSN，落日志/落库/回显前统一擦洗
        scrubbed = scrub_secrets(e)
        logger.error("[governance.connector] 同步失败 sync_id={} : {}", sync_id, scrubbed)
        try:
            with sync_session_scope() as db:
                sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
                if sync_rec:
                    sync_rec.status = "failed"
                    sync_rec.error = scrubbed[:2000]
                    sync_rec.consecutive_failures = (sync_rec.consecutive_failures or 0) + 1
                    sync_rec.finished_at = datetime.utcnow()
                    sync_rec.heartbeat_at = datetime.utcnow()
        except Exception as inner:
            logger.warning("[governance.connector] 更新同步失败状态异常 : {}", scrub_secrets(inner))
        return {"status": "error", "sync_id": str(sync_id), "error": scrubbed}


# ==================== 定时调度（Celery beat 按 connector.schedule 触发） ====================

def _cron_match(expr: str, now: datetime | None = None) -> bool:
    """极简 5 字段 cron 匹配（minute hour day month dow），支持 * / 逗号 数字"""
    now = now or datetime.utcnow()
    fields = ["*"] * 5
    parts = (expr or "").strip().split()
    if len(parts) != 5:
        return False
    fields = parts
    vals = [now.minute, now.hour, now.day, now.month, now.weekday()]

    def _match(field: str, v: int) -> bool:
        if field == "*":
            return True
        for token in field.split(","):
            token = token.strip()
            if "/" in token:
                base, step = token.split("/", 1)
                try:
                    step_n = int(step)
                except ValueError:
                    continue
                lo = 0 if base in ("*", "") else int(base)
                if v >= lo and (v - lo) % step_n == 0:
                    return True
            else:
                if "-" in token:
                    a, b = token.split("-", 1)
                    try:
                        if int(a) <= v <= int(b):
                            return True
                    except ValueError:
                        continue
                else:
                    try:
                        if int(token) == v:
                            return True
                    except ValueError:
                        continue
        return False

    return all(_match(f, v) for f, v in zip(fields, vals))


def _polling_due(schedule: dict, last_sync_at, now: datetime | None = None) -> bool:
    """轮询策略：距上次同步 >= polling_seconds 即触发"""
    now = now or datetime.utcnow()
    polling = int(schedule.get("polling_seconds") or 0)
    if polling <= 0:
        return False
    if last_sync_at is None:
        return True
    return (now - last_sync_at) >= timedelta(seconds=polling)


def due_connector_ids(now: datetime | None = None) -> list[str]:
    """扫描启用的连接器，返回到期的 connector_id 列表"""
    from app.models.governance import DataSourceConnector
    now = now or datetime.utcnow()
    due: list[str] = []
    try:
        with sync_session_scope() as db:
            connectors = db.query(DataSourceConnector).filter(
                DataSourceConnector.enabled.is_(True),
            ).all()
            for c in connectors:
                schedule = c.schedule or {}
                if schedule.get("cron") and _cron_match(schedule["cron"], now):
                    due.append(str(c.id))
                elif _polling_due(schedule, c.last_sync_at, now):
                    due.append(str(c.id))
    except Exception as e:
        logger.warning("[governance.connector] 扫描到期连接器失败 : {}", e)
    return due
