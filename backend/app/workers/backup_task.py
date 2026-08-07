"""
定时数据库备份 Celery 任务
"""
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from app.workers.celery_app import celery_app


@celery_app.task(name="backup.scheduled")
def scheduled_backup_task():
    """每日自动备份任务"""
    backup_dir = Path("/app/backups")
    backup_dir.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"backup_auto_{timestamp}.sql"
    filepath = backup_dir / filename

    result = subprocess.run(
        [
            "pg_dump",
            "-h", os.getenv("POSTGRES_HOST", "postgres"),
            "-U", os.getenv("POSTGRES_USER", "ragknowlg"),
            "-d", os.getenv("POSTGRES_DB", "ragknowlg"),
            "-f", str(filepath),
            "-F", "p",
        ],
        env={**os.environ, "PGPASSWORD": os.getenv("POSTGRES_PASSWORD", "ragknowlg123")},
        capture_output=True, text=True, timeout=300,
    )

    if result.returncode != 0:
        return {"success": False, "filename": filename, "error": result.stderr[:500]}

    file_size = filepath.stat().st_size
    return {
        "success": True,
        "filename": filename,
        "size": file_size,
        "size_display": f"{file_size / 1024 / 1024:.2f} MB" if file_size > 1024 * 1024 else f"{file_size / 1024:.2f} KB",
    }