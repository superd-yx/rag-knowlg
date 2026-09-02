"""
数据库备份/恢复 Celery 任务（手动 + 定时 + 恢复）

备份能力：
- PostgreSQL：支持 plain SQL（-F p，psql 恢复）与 custom 压缩快照（-F c，pg_restore 恢复）
- MinIO 对象存储：遍历所有 bucket 对象打包为 tar.gz（minio SDK）
- 派生数据重建：恢复后可按需触发 rebuild_all_embeddings（Milvus/ES）、rebuild_all_graphs（Neo4j）

- scheduled_backup_task：每分钟由 beat 触发，读取页面配置的定时计划执行备份
- manual_backup_task：由手动备份接口派发
- restore_backup_task：从备份记录恢复数据
"""
import os
import subprocess
import tarfile
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

from sqlalchemy.engine import make_url

from app.core.config import settings
from app.core.logging import logger
from app.models.ops import BackupRecord, OpsConfig
from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope

BACKUP_DIR = Path("/app/backups")
BACKUP_TIMEOUT = 300  # 秒
RESTORE_TIMEOUT = 1800  # 恢复超时（秒）
SCHEDULE_TZ = ZoneInfo("Asia/Shanghai")  # 页面配置的备份时间按北京时间解释


def _db_credentials() -> dict:
    """从 DATABASE_URL 解析 pg_dump/pg_restore 所需连接信息，避免硬编码账号密码"""
    url = make_url(settings.DATABASE_URL.replace("+asyncpg", "").replace("+psycopg2", ""))
    return {
        "host": url.host or "postgres",
        "port": url.port or 5432,
        "user": url.username or "ragknowlg",
        "password": unquote(url.password) if url.password else "",
        "db": url.database or "ragknowlg",
    }


def _pg_env() -> dict:
    creds = _db_credentials()
    return {**os.environ, "PGPASSWORD": creds["password"]}


def _minio_client():
    from minio import Minio
    return Minio(
        settings.MINIO_ENDPOINT,
        access_key=settings.MINIO_ACCESS_KEY,
        secret_key=settings.MINIO_SECRET_KEY,
        secure=settings.MINIO_SECURE,
    )


def _pg_cmd(filepath: Path, scope, backup_type: str = "sql") -> list:
    """构造 pg_dump 命令；scope 为 "full" 时全库备份，否则按表名列表 -t 导出

    backup_type: sql -> -F p（plain，psql 恢复）；custom -> -F c（压缩快照，pg_restore 恢复）
    """
    creds = _db_credentials()
    cmd = [
        "pg_dump",
        "-h", creds["host"],
        "-p", str(creds["port"]),
        "-U", creds["user"],
        "-d", creds["db"],
        "-f", str(filepath),
        "-F", "c" if backup_type == "custom" else "p",
    ]
    if backup_type == "custom":
        cmd += ["-Z", "9"]  # custom 格式压缩级别
    if scope and scope != "full":
        tables = scope if isinstance(scope, list) else [scope]
        for t in tables:
            cmd += ["-t", t]
    return cmd


def _update_record(record_id, **fields) -> None:
    with sync_session_scope() as db:
        rec = db.query(BackupRecord).filter(BackupRecord.id == record_id).one_or_none()
        if rec:
            for k, v in fields.items():
                setattr(rec, k, v)


def _cleanup_old_backups() -> None:
    """按配置自动清理过期备份（文件 + 记录），最多保留最近 10 份"""
    try:
        with sync_session_scope() as db:
            cfg_row = db.query(OpsConfig).filter_by(category="backup", key="schedule").first()
            cfg = dict(cfg_row.value or {}) if cfg_row and cfg_row.value else {}
            if not cfg.get("auto_cleanup", True):
                logger.info("[backup] 过期备份自动清理已停用，跳过")
                return
            retention = min(int(cfg.get("retention", 10) or 10), 10)  # 最多保留最近 10 次
        files = sorted(BACKUP_DIR.glob("*.sql"), key=lambda x: x.stat().st_mtime, reverse=True)
        files += sorted(BACKUP_DIR.glob("*.dump"), key=lambda x: x.stat().st_mtime, reverse=True)
        files += sorted(BACKUP_DIR.glob("*.tar.gz"), key=lambda x: x.stat().st_mtime, reverse=True)
        files.sort(key=lambda x: x.stat().st_mtime, reverse=True)
        expired = files[retention:]
        if not expired:
            return
        with sync_session_scope() as db:
            for f in expired:
                f.unlink(missing_ok=True)
                rec = db.query(BackupRecord).filter(
                    (BackupRecord.file_name == f.name) | (BackupRecord.minio_file_name == f.name)
                ).first()
                if rec:
                    db.delete(rec)
                logger.info(f"[backup] 清理过期备份: {f.name}")
    except Exception as e:
        logger.warning(f"[backup] 清理旧备份失败: {e}")


def _backup_minio(tar_path: Path, progress_cb=None) -> dict:
    """遍历 MinIO 所有 bucket 对象打包为 tar.gz；返回 {objects, size}"""
    client = _minio_client()
    count = 0
    total = 0
    try:
        with tarfile.open(tar_path, "w:gz") as tar:
            all_objs = []
            for bucket in client.list_buckets():
                for obj in client.list_objects(bucket.name, recursive=True):
                    if not obj.is_dir:
                        all_objs.append((bucket.name, obj))
            for idx, (bucket_name, obj) in enumerate(all_objs):
                try:
                    resp = client.get_object(bucket_name, obj.object_name)
                    info = tarfile.TarInfo(name=f"{bucket_name}/{obj.object_name}")
                    info.size = obj.size or 0
                    tar.addfile(info, resp)
                    resp.close()
                    count += 1
                    total += info.size
                except Exception as e:
                    logger.warning(f"[backup] MinIO 对象下载失败 {bucket_name}/{obj.object_name}: {e}")
                if progress_cb and (idx + 1) % 20 == 0:
                    progress_cb(idx + 1, len(all_objs))
        logger.info(f"[backup] MinIO 打包完成: {count} 个对象, {total} 字节 -> {tar_path.name}")
    except Exception as e:
        logger.error(f"[backup] MinIO 打包异常: {e}", exc_info=True)
        raise
    return {"objects": count, "size": total}


def _restore_minio(tar_path: Path) -> dict:
    """解压 tar.gz 并将对象上传回 MinIO；返回 {objects, size}"""
    client = _minio_client()
    count = 0
    total = 0
    with tarfile.open(tar_path, "r:gz") as tar:
        for member in tar.getmembers():
            if not member.isfile():
                continue
            parts = member.name.split("/", 1)
            if len(parts) != 2:
                continue
            bucket_name, key = parts
            try:
                if not client.bucket_exists(bucket_name):
                    client.make_bucket(bucket_name)
                f = tar.extractfile(member)
                client.put_object(bucket_name, key, f, length=member.size)
                f.close()
                count += 1
                total += member.size
            except Exception as e:
                logger.warning(f"[backup] MinIO 对象恢复失败 {member.name}: {e}")
    logger.info(f"[backup] MinIO 恢复完成: {count} 个对象, {total} 字节")
    return {"objects": count, "size": total}


def _restore_postgres(filepath: Path, backup_type: str = "sql") -> str:
    """执行 PostgreSQL 恢复；成功返回 None，失败返回错误信息"""
    creds = _db_credentials()
    if backup_type == "custom":
        cmd = [
            "pg_restore", "-h", creds["host"], "-p", str(creds["port"]),
            "-U", creds["user"], "-d", creds["db"],
            "--clean", "--if-exists", str(filepath),
        ]
    else:
        cmd = [
            "psql", "-h", creds["host"], "-p", str(creds["port"]),
            "-U", creds["user"], "-d", creds["db"], "-f", str(filepath),
        ]
    result = subprocess.run(cmd, env=_pg_env(), capture_output=True, text=True, timeout=RESTORE_TIMEOUT)
    if result.returncode != 0:
        stderr = result.stderr or ""
        # 容忍版本差异导致的无害 SET 报错（如 transaction_timeout），数据已完整恢复
        real_errors = [
            line for line in stderr.splitlines()
            if line.strip()
            and "unrecognized configuration parameter" not in line
            and "errors ignored on restore" not in line
            and "Command was:" not in line
        ]
        if not real_errors:
            logger.warning(f"[backup] 恢复完成但存在无害警告: {stderr[:500]}")
            return None
        return (stderr or result.stdout or "恢复失败")[:1000]
    return None


def _run_backup(record_id, task_type: str, scope) -> dict:
    """执行备份并实时上报进度/耗时/结果到 BackupRecord"""
    start = time.time()

    with sync_session_scope() as db:
        rec = db.query(BackupRecord).filter(BackupRecord.id == record_id).one_or_none()
        if not rec:
            return {"error": "备份记录不存在"}
        backup_type = rec.backup_type or "sql"
        storage = list(rec.storage or ["postgres"])

    _update_record(record_id, status="running", started_at=datetime.utcnow(), progress=5)
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(SCHEDULE_TZ).strftime("%Y%m%d_%H%M%S")
    prefix = "backup_auto" if task_type == "scheduled" else "backup"
    suffix = "dump" if backup_type == "custom" else "sql"
    filename = f"{prefix}_{timestamp}.{suffix}"
    filepath = BACKUP_DIR / filename
    minio_file_name = None
    if "minio" in storage:
        minio_file_name = f"{prefix}_{timestamp}_minio.tar.gz"
    # 预先写入文件名：使 pg_dump 快照包含最终文件名，恢复后记录仍保留文件引用
    _update_record(record_id, file_name=filename, minio_file_name=minio_file_name)

    try:
        proc = subprocess.Popen(
            _pg_cmd(filepath, scope, backup_type),
            env=_pg_env(),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        last_progress = 0
        while proc.poll() is None:
            if time.time() - start > BACKUP_TIMEOUT:
                proc.kill()
                proc.communicate()
                elapsed_ms = int((time.time() - start) * 1000)
                _update_record(
                    record_id, status="failed", progress=0, message=f"备份超时（>{BACKUP_TIMEOUT}s）",
                    duration_ms=elapsed_ms, finished_at=datetime.utcnow(),
                )
                logger.error(f"[backup] 备份超时 record_id={record_id}")
                return {"success": False, "error": "备份超时"}
            # PG dump 阶段进度平滑推进到 55%
            progress = min(5 + int((time.time() - start) * 3), 55)
            if progress != last_progress:
                last_progress = progress
                _update_record(record_id, progress=progress)
            time.sleep(0.5)

        _, stderr = proc.communicate()
        if proc.returncode != 0:
            err = (stderr or "pg_dump 执行失败").strip()[:1000]
            _update_record(
                record_id, status="failed", progress=0, message=err,
                duration_ms=int((time.time() - start) * 1000), finished_at=datetime.utcnow(),
            )
            logger.error(f"[backup] 备份失败 record_id={record_id}: {err}")
            return {"success": False, "record_id": str(record_id), "error": err}

        file_size = filepath.stat().st_size
        minio_file_size = 0

        # MinIO 对象存储打包（60% -> 95%）
        if "minio" in storage:
            _update_record(record_id, progress=60)
            minio_path = BACKUP_DIR / minio_file_name

            def _minio_progress(done: int, total_objs: int):
                pct = 60 + int(35 * min(done / max(total_objs, 1), 1.0))
                _update_record(record_id, progress=pct)

            mr = _backup_minio(minio_path, progress_cb=_minio_progress)
            minio_file_size = mr.get("size", 0)

        elapsed_ms = int((time.time() - start) * 1000)
        _update_record(
            record_id, status="success", progress=100, file_name=filename, file_size=file_size,
            minio_file_name=minio_file_name, minio_file_size=minio_file_size,
            message=None, duration_ms=elapsed_ms, finished_at=datetime.utcnow(),
        )
        _cleanup_old_backups()
        logger.info(
            f"[backup] 备份成功 record_id={record_id} file={filename} size={file_size}"
            f" minio={minio_file_name or '无'} 耗时={elapsed_ms}ms"
        )
        return {
            "success": True, "record_id": str(record_id), "filename": filename,
            "minio_file_name": minio_file_name, "backup_type": backup_type,
        }
    except Exception as e:
        elapsed_ms = int((time.time() - start) * 1000)
        _update_record(
            record_id, status="failed", progress=0, message=str(e)[:1000],
            duration_ms=elapsed_ms, finished_at=datetime.utcnow(),
        )
        logger.error(f"[backup] 备份异常 record_id={record_id}: {e}", exc_info=True)
        return {"success": False, "record_id": str(record_id), "error": str(e)}


def _match_schedule(cfg: dict, now: datetime) -> bool:
    """判断当前时间是否命中定时计划"""
    if now.minute != int(cfg.get("minute", 0)):
        return False
    if now.hour != int(cfg.get("hour", 2)):
        return False
    frequency = cfg.get("frequency", "daily")
    if frequency == "weekly":
        return now.weekday() == int(cfg.get("weekday", 0))
    if frequency == "monthly":
        return now.day == int(cfg.get("day_of_month", 1))
    return True  # daily


@celery_app.task(name="backup.scheduled")
def scheduled_backup_task():
    """定时备份检查任务：每分钟由 beat 触发，命中配置的窗口则执行备份"""
    logger.info("[backup.scheduled] 定时备份检查")
    try:
        with sync_session_scope() as db:
            cfg_row = db.query(OpsConfig).filter_by(category="backup", key="schedule").first()
            cfg = dict(cfg_row.value or {}) if cfg_row and cfg_row.value else {}

        if not cfg.get("enabled"):
            return {"skipped": True, "reason": "定时备份未启用"}

        now = datetime.now(SCHEDULE_TZ)
        if not _match_schedule(cfg, now):
            return {"skipped": True, "reason": "未命中备份时间窗口"}

        # 同一窗口（小时粒度）已运行过则跳过，避免重复
        last_key = f"last_run_{now.strftime('%Y%m%d_%H')}"
        if cfg.get("last_run_key") == last_key:
            return {"skipped": True, "reason": "该时间窗口已运行过"}

        with sync_session_scope() as db:
            running = db.query(BackupRecord).filter(BackupRecord.status == "running").first()
            if running:
                return {"skipped": True, "reason": "已有备份任务在执行"}

        storage = ["postgres"]
        if cfg.get("include_minio"):
            storage.append("minio")
        with sync_session_scope() as db:
            rec = BackupRecord(
                task_type="scheduled", scope=cfg.get("scope", "full"), status="pending", progress=0,
                backup_type=cfg.get("backup_type", "sql"), storage=storage,
            )
            db.add(rec)
            db.flush()
            record_id = rec.id

        with sync_session_scope() as db:
            row = db.query(OpsConfig).filter_by(category="backup", key="schedule").first()
            if row:
                val = dict(row.value or {})
                val["last_run_key"] = last_key
                row.value = val

        logger.info(f"[backup.scheduled] 开始定时备份 record_id={record_id}")
        return _run_backup(record_id, "scheduled", cfg.get("scope", "full"))
    except Exception as e:
        logger.error(f"[backup.scheduled] 定时备份异常: {e}", exc_info=True)
        return {"error": str(e)}


@celery_app.task(name="backup.manual")
def manual_backup_task(record_id: str):
    """手动备份：从记录读取 scope/backup_type/storage 后执行"""
    try:
        with sync_session_scope() as db:
            rec = db.query(BackupRecord).filter(BackupRecord.id == record_id).one_or_none()
            if not rec:
                return {"error": "备份记录不存在"}
            scope = rec.scope or "full"
        return _run_backup(record_id, "manual", scope)
    except Exception as e:
        logger.error(f"[backup.manual] 手动备份异常: {e}", exc_info=True)
        return {"error": str(e)}


@celery_app.task(name="backup.restore")
def restore_backup_task(record_id: str, targets: list = None, rebuild: list = None):
    """从备份记录恢复数据

    targets: ["postgres"] / ["minio"] / ["postgres","minio"]
    rebuild: ["embeddings","graph"]，恢复后异步重建 Milvus/ES 向量与 Neo4j 图谱
    """
    targets = targets or ["postgres"]
    rebuild = rebuild or []
    logger.info(f"[backup.restore] 开始恢复 record_id={record_id} targets={targets} rebuild={rebuild}")
    try:
        with sync_session_scope() as db:
            rec = db.query(BackupRecord).filter(BackupRecord.id == record_id).one_or_none()
            if not rec:
                return {"error": "备份记录不存在"}
            record = {
                "file_name": rec.file_name,
                "minio_file_name": rec.minio_file_name,
                "backup_type": rec.backup_type or "sql",
            }

        results = {}
        if "postgres" in targets:
            if not record["file_name"]:
                results["postgres"] = {"ok": False, "error": "该备份无数据库备份文件"}
            else:
                err = _restore_postgres(BACKUP_DIR / record["file_name"], record["backup_type"])
                results["postgres"] = {"ok": err is None, "error": err}
                logger.info(f"[backup.restore] PG 恢复结果: {results['postgres']}")

        if "minio" in targets:
            if not record["minio_file_name"]:
                results["minio"] = {"ok": False, "error": "该备份无 MinIO 备份文件"}
            else:
                mr = _restore_minio(BACKUP_DIR / record["minio_file_name"])
                results["minio"] = {"ok": True, **mr}
                logger.info(f"[backup.restore] MinIO 恢复结果: {results['minio']}")

        for r in rebuild:
            try:
                if r == "embeddings":
                    from app.workers.embedding_task import rebuild_all_embeddings_task
                    rebuild_all_embeddings_task.delay()
                    results.setdefault("rebuild", []).append("embeddings")
                elif r == "graph":
                    from app.workers.graph_builder import rebuild_all_graphs_task
                    rebuild_all_graphs_task.delay()
                    results.setdefault("rebuild", []).append("graph")
            except Exception as e:
                logger.warning(f"[backup.restore] 触发重建失败 rebuild={r}: {e}")

        with sync_session_scope() as db:
            rec = db.query(BackupRecord).filter(BackupRecord.id == record_id).one_or_none()
            if rec:
                # 快照截取时刻该备份记录处于运行中（文件引用已预写），恢复后归一化为成功，
                # 避免页面出现永久"进行中"的悬挂记录
                if rec.status in ("running", "pending") and rec.file_name:
                    rec.status = "success"
                    rec.progress = 100
                rec.message = f"最近恢复: {datetime.now(SCHEDULE_TZ).strftime('%Y-%m-%d %H:%M')} targets={targets}"
        logger.info(f"[backup.restore] 恢复完成 record_id={record_id}: {results}")
        return {"status": "success", "record_id": record_id, "results": results}
    except Exception as e:
        logger.error(f"[backup.restore] 恢复异常 record_id={record_id}: {e}", exc_info=True)
        return {"status": "error", "error": str(e)}
