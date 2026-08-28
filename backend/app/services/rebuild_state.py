"""
向量索引重建进度状态（内存态 + 历史文件持久化）

设计稿目标（admin.html「基础配置-索引与图谱重建」区）：向量索引重建卡（进度+暂停+查看进度）、
知识图谱重建卡（开始重建+查看历史）。

实现说明：
- 重建任务由 celery 的 rebuild_all_embeddings_task 派发多个 embed_chunks_task 子任务，
  本模块用进程内共享状态记录 total/done 供 /admin/rebuild-embeddings/status 轮询。
- 由于子任务为 fire-and-forget 派发，done 由每个 embed_chunks_task 完成后自增。
- 历史记录持久化到 data/rebuild_history.json（向量重建与图谱重建共用）。
"""
import json
import os
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

_lock = threading.Lock()

# 进程内共享状态
_STATE = {
    "status": "idle",          # idle | running | paused | completed
    "kb_id": None,             # 指定知识库（None = 全量）
    "total": 0,
    "done": 0,
    "started_at": None,        # ISO 字符串
    "finished_at": None,       # ISO 字符串
    "triggered_at": None,
}

_HISTORY_PATH = Path(__file__).resolve().parent.parent.parent.parent / "data" / "rebuild_history.json"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def start(kb_id=None, total: int = 0):
    """开始一次重建，重置进度"""
    with _lock:
        _STATE.update({
            "status": "running",
            "kb_id": kb_id,
            "total": total,
            "done": 0,
            "started_at": _now_iso(),
            "finished_at": None,
            "triggered_at": _now_iso(),
        })


def mark_done(n: int = 1):
    """子任务完成一个文档时调用（仅重建运行期间累计）"""
    with _lock:
        if _STATE["status"] == "running":
            _STATE["done"] += n


def pause():
    """暂停（阻止新的重建启动；已排队的子任务仍会执行完）"""
    with _lock:
        if _STATE["status"] == "running":
            _STATE["status"] = "paused"


def resume():
    with _lock:
        if _STATE["status"] == "paused":
            _STATE["status"] = "running"


def finish():
    """标记完成（全部触发完成时调用）"""
    with _lock:
        _STATE["status"] = "completed"
        _STATE["finished_at"] = _now_iso()


def snapshot() -> dict:
    with _lock:
        s = dict(_STATE)
        if s["total"] > 0:
            s["progress_pct"] = round(min(100, s["done"] * 100 / s["total"]), 1)
        else:
            s["progress_pct"] = 0
        return s


def is_running() -> bool:
    return _STATE["status"] == "running"


def add_history(record: dict):
    """追加一条重建历史（向量重建 / 图谱重建）"""
    with _lock:
        records = _load_history_locked()
        record.setdefault("id", str(uuid.uuid4()))
        record.setdefault("created_at", _now_iso())
        records.insert(0, record)
        _HISTORY_PATH.parent.mkdir(parents=True, exist_ok=True)
        with open(_HISTORY_PATH, "w", encoding="utf-8") as f:
            json.dump(records[:200], f, ensure_ascii=False, indent=2)


def list_history(kind: str = None, limit: int = 50) -> list:
    with _lock:
        records = _load_history_locked()
        if kind:
            records = [r for r in records if r.get("kind") == kind]
        return records[:limit]


def _load_history_locked() -> list:
    if not _HISTORY_PATH.exists():
        return []
    try:
        with open(_HISTORY_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []
