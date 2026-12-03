#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清洗存量文档质量脏数据（Task 6 配套脚本）

脏数据定义：DocumentQuality.dimensions 仍残留「未向量化（vectorized）/无切片（chunk_count）/
切片数过低（min_chunk_count）」issue，但对应 KnowledgeItem 实际上已向量化或已有切片
（is_vectorized 为真 或 document_chunks 已有行）。这类 issue 是旧流水线在 validate 之后、
向量化/切片完成之前即落库的 DocumentQuality 遗留（后续步骤完成后未重算），需重算并在写回时
合并保留已处置 issue 的状态（status/resolved_at/resolved_by），避免误报的同时不丢失历史处置记录。

用法：
    python scripts/cleanup_stale_doc_quality.py                 # dry-run：只巡检不写库
    python scripts/cleanup_stale_doc_quality.py --apply          # 重算并写库
    python scripts/cleanup_stale_doc_quality.py --knowledge_id <uuid>  # 仅处理指定条目
"""
import argparse
import os
import sys
from copy import deepcopy

BACKEND = os.path.join(os.path.dirname(__file__), "..", "backend")
if BACKEND not in sys.path:
    sys.path.insert(0, os.path.abspath(BACKEND))


def _merge_preserved_issue_status(old_dimensions, new_dimensions):
    """重算后合并保留旧问题项的已处置状态（按 (dim, rule, description) 匹配）

    与 backend/app/api/v1/governance.py 的 _merge_preserved_issue_status 同源。
    返回深拷贝的新 dimensions，不修改入参。
    """
    new_dims = deepcopy(new_dimensions or {})
    for dim_key, old_dim in (old_dimensions or {}).items():
        if not isinstance(old_dim, dict):
            continue
        new_dim = new_dims.get(dim_key)
        if not isinstance(new_dim, dict):
            continue
        for old_issue in old_dim.get("issues") or []:
            if not isinstance(old_issue, dict) or not old_issue.get("status"):
                continue
            krule = old_issue.get("rule")
            kdesc = old_issue.get("description")
            for new_issue in new_dim.get("issues") or []:
                if not isinstance(new_issue, dict) or new_issue.get("status"):
                    continue
                if new_issue.get("rule") == krule and new_issue.get("description") == kdesc:
                    new_issue["status"] = old_issue.get("status")
                    new_issue["resolved_at"] = old_issue.get("resolved_at")
                    new_issue["resolved_by"] = old_issue.get("resolved_by")
    return new_dims


_STALE_RULES = ("vectorized", "chunk_count", "min_chunk_count")
_STALE_KEYWORDS = ("未向量化", "无切片", "切片数过低")


def _has_stale_issue(dq) -> bool:
    dims = getattr(dq, "dimensions", None) or {}
    for _dim in dims.values():
        if not isinstance(_dim, dict):
            continue
        for _iss in _dim.get("issues") or []:
            if not isinstance(_iss, dict):
                continue
            if str(_iss.get("rule") or "") in _STALE_RULES or any(
                kw in str(_iss.get("description") or "") for kw in _STALE_KEYWORDS
            ):
                return True
    return False


def _chunk_count(db, kid) -> int:
    """条目当前实际切片数（document_chunks 行数）"""
    from app.models.knowledge import DocumentChunk
    return db.query(DocumentChunk).filter(DocumentChunk.knowledge_id == kid).count()


def _collect_dirty(db, only_id):
    """全量 KnowledgeItem + DocumentQuality 关联，筛选脏行"""
    from app.models.governance import DocumentQuality
    from app.models.knowledge import KnowledgeItem
    from app.services.document_lifecycle import is_vectorized

    q = (
        db.query(KnowledgeItem, DocumentQuality)
        .join(DocumentQuality, DocumentQuality.knowledge_id == KnowledgeItem.id)
    )
    if only_id:
        from app.services.doc_quality import _to_uuid
        q = q.filter(KnowledgeItem.id == _to_uuid(only_id))
    dirty = []
    for item, dq in q.all():
        if _has_stale_issue(dq) and (is_vectorized(item) or _chunk_count(db, item.id) > 0):
            dirty.append((item, dq))
    return dirty


def _peek_new_result(db, item) -> dict:
    """预览重算结果（不写库），用于 dry-run 修复后对比"""
    from app.models.knowledge import DocumentChunk
    from app.services.doc_quality import compute_document_quality

    chunks = db.query(DocumentChunk).filter(
        DocumentChunk.knowledge_id == item.id
    ).order_by(DocumentChunk.chunk_index).all()
    return compute_document_quality(item, list(chunks))


def main():
    p = argparse.ArgumentParser(description="清洗存量 DocumentQuality「未向量化」脏 issue")
    p.add_argument("--apply", action="store_true",
                   help="实际重算并写库（默认 dry-run 只巡检不写库）")
    p.add_argument("--knowledge_id", type=str, default=None,
                   help="仅处理指定 knowledge_id")
    args = p.parse_args()

    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    from app.workers.db import sync_session_scope

    with sync_session_scope() as db:
        # _collect_dirty 已按「已向量化 或 已有切片」过滤，此处不再重复收紧
        dirty = _collect_dirty(db, args.knowledge_id)
        print(f"脏数据条数: {len(dirty)}")

        processed = []  # (kid, before_issue_count, after_issue_count)
        for item, dq in dirty:
            kid = item.id
            before = int(getattr(dq, "issue_count", 0) or 0)
            old_dims = getattr(dq, "dimensions", None) or {}
            if args.apply:
                from app.services.doc_quality import evaluate_document_quality_sync
                from app.models.governance import DocumentQuality

                result = evaluate_document_quality_sync(kid, run_id=None)
                merged = _merge_preserved_issue_status(old_dims, result.get("dimensions") or {})
                db.expire_all()
                dq = db.query(DocumentQuality).filter(
                    DocumentQuality.knowledge_id == kid
                ).first()
                if dq is not None:
                    dq.dimensions = merged
                after = int(result.get("issue_count") or 0)
            else:
                result = _peek_new_result(db, item)
                after = int(result.get("issue_count") or 0)
            processed.append((str(kid), before, after))

        print("处理的 knowledge_id 列表:")
        for kid, b, a in processed:
            print(f"  - {kid}  issue_count: {b} -> {a}")
        print("修复前后 issue_count 对比:")
        print("  " + ("、".join(f"{kid}({b}->{a})" for kid, b, a in processed) or "无"))
        print(f"[{'apply' if args.apply else 'dry-run'}] 共处理 {len(processed)} 条")


if __name__ == "__main__":
    main()