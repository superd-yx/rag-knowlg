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
from abc import ABC, abstractmethod
from datetime import datetime, timedelta

from app.core.logging import logger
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


# ==================== 数据获取（复用 data_source_engine 只读能力） ====================

def _fetch_postgres(config: dict) -> dict:
    """postgres：复用系统主库只读 SELECT（防注入 + 行数上限 + 超时）"""
    from app.rag.data_source_engine import data_source_engine
    return asyncio.run(data_source_engine._execute_postgres(config, {}))


def _fetch_mysql(config: dict) -> dict:
    """mysql：dsn 一次性 async 引擎，同样只读校验"""
    from app.rag.data_source_engine import data_source_engine
    return asyncio.run(data_source_engine._execute_sql_family("mysql", config, {}))


def _fetch_http_api(config: dict) -> dict:
    """http_api：外部 REST API（SSRF 白名单 + 鉴权）"""
    from app.rag.data_source_engine import data_source_engine
    return asyncio.run(data_source_engine._execute_http_api(config, {}))


# ==================== 连接器基类 ====================

class BaseConnector(ABC):
    """连接器基类：fetch 数据 → build_content 转文本 → sync 离线入库"""

    connector_type: str = "base"

    @abstractmethod
    def fetch(self, config: dict) -> dict:
        """拉取数据，返回规范化结果 {"columns": [...], "rows": [...], "row_count": N}"""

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

    def fetch(self, config: dict) -> dict:
        return _fetch_postgres(config)


class MySQLConnector(BaseConnector):
    connector_type = "mysql"

    def fetch(self, config: dict) -> dict:
        return _fetch_mysql(config)


class HttpApiConnector(BaseConnector):
    connector_type = "http_api"

    def fetch(self, config: dict) -> dict:
        return _fetch_http_api(config)


CONNECTOR_REGISTRY: dict[str, type[BaseConnector]] = {
    "postgres": PostgresConnector,
    "mysql": MySQLConnector,
    "http_api": HttpApiConnector,
}


def get_connector(connector_type: str) -> BaseConnector:
    cls = CONNECTOR_REGISTRY.get(connector_type)
    if cls is None:
        raise SyncError(f"不支持的连接器类型: {connector_type}")
    return cls()


# ==================== 同步执行 ====================

def run_connector_sync(sync_id, dispatch: bool = True) -> dict:
    """执行一次连接器同步（离线入库快照）

    流程：fetch → 建 KnowledgeItem → create PipelineRun → run_pipeline →
    publish（版本/效期/密级/向量/图谱/审批联动）→ 更新 ConnectorSync 状态/心跳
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
            connector_config = dict(connector.config or {})
            connector_type = connector.connector_type
            target_kb_id = connector_config.get("target_kb_id")
            if target_kb_id is None:
                raise SyncError("连接器 config 缺少 target_kb_id（离线入库目标知识库）")
            kb = db.get(KnowledgeBase, _to_uuid(target_kb_id))
            if kb is None:
                raise SyncError(f"目标知识库不存在: {target_kb_id}")
            sync_rec.heartbeat_at = started

        # 1. 拉取数据
        inst = get_connector(connector_type)
        data = inst.fetch(connector_config)
        rows = data.get("rows") or []
        content = inst.build_content(data, connector_config)
        if not content:
            raise SyncError("连接器拉取结果为空，跳过入库")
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
                sync_rec.heartbeat_at = datetime.utcnow()

        # 3. run_pipeline → publish（离线入库）
        from app.services.governance import publish, run_pipeline
        run_id = f"pl-{uuid.uuid4().hex[:16]}"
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

        # 4. 更新同步记录状态
        with sync_session_scope() as db:
            sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
            connector = db.get(DataSourceConnector, sync_rec.connector_id)
            if result.get("status") == "success":
                sync_rec.status = "success"
                sync_rec.run_id = run_id
                sync_rec.error = None
            else:
                sync_rec.status = "failed"
                sync_rec.error = result.get("error") or "流水线失败"
            sync_rec.finished_at = datetime.utcnow()
            if connector:
                connector.last_sync_at = datetime.utcnow()

        logger.info(
            f"[governance.connector] 同步完成 sync_id={sync_id} connector={connector.name} "
            f"rows={len(rows)} run_id={run_id} publish={pub_result and pub_result.get('status')}"
        )
        return {
            "status": "success",
            "sync_id": str(sync_id),
            "connector_type": connector_type,
            "rows_synced": len(rows),
            "asset_id": str(item_id),
            "run_id": run_id,
            "publish": pub_result,
        }
    except Exception as e:
        logger.error("[governance.connector] 同步失败 sync_id={} : {}", sync_id, e)
        try:
            with sync_session_scope() as db:
                sync_rec = db.get(ConnectorSync, _to_uuid(sync_id))
                if sync_rec:
                    sync_rec.status = "failed"
                    sync_rec.error = str(e)[:2000]
                    sync_rec.finished_at = datetime.utcnow()
                    sync_rec.heartbeat_at = datetime.utcnow()
        except Exception as inner:
            logger.warning("[governance.connector] 更新同步失败状态异常 : {}", inner)
        return {"status": "error", "sync_id": str(sync_id), "error": str(e)}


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
