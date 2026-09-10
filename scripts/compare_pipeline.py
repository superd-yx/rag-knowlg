"""双跑比对脚本（P1-13 Step2 / 9.5）：新治理管线 vs 旧实现 哈希级 diff

同一输入分别跑：
- 新管线：parse（parse_document_content，与旧实现同源）→ clean（pipeline.cleaner，
  去水印/去重/术语统一）→ extract（pipeline.extractor）→ validate（pipeline.validate）
- 旧实现：parse_document_content → chunk_document（旧 parse 产物，无清洗）

比对维度：
1. parse 一致性：新旧解析文本 sha256 必须 100% 一致
2. clean 质量不降：新清洗后质量分（validate）>= 旧原始质量分；
   同时输出去重率/水印清理量/术语统一量（体现治理增益）

判定：parse 哈希 100% 且质量分不降 → 通过（exit 0）；否则失败（exit 1）。

用法（容器内，/app 为 backend 目录）:
    python scripts/compare_pipeline.py --file data/uploads/xxx.txt
    python scripts/compare_pipeline.py --dir data/uploads --pattern "*.txt"
    python scripts/compare_pipeline.py --self  # 内置样例
"""
import argparse
import asyncio
import hashlib
import json
import os
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BACKEND = os.path.join(_ROOT, "backend")
for _p in (_ROOT, _BACKEND):
    if _p not in sys.path:
        sys.path.insert(0, _p)

SELF_SAMPLE = """第 1 页 共 10 页
设备操作规程
---
本规程适用于 CNC加工中心 的日常维护。
---
机密
设备维护周期为每季度一次。
设备维护周期为每季度一次。
淬火温度要求 850℃，共 3 台设备，其中 1 台配置台架。
第 2 页 共 10 页
"""


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _read_file(path: str) -> tuple[bytes, str]:
    ext = os.path.splitext(path)[1].lower().lstrip(".") or "txt"
    with open(path, "rb") as f:
        return f.read(), ext


def run_old(content_bytes: bytes, file_type: str, filename: str) -> dict:
    """旧实现：parse_document_content → chunk_document（旧 parse 产物）"""
    from app.api.v1.knowledge import chunk_document, parse_document_content
    text = asyncio.run(parse_document_content(content_bytes, file_type, filename))
    chunks = chunk_document(text, strategy="default")
    return {
        "text": text,
        "chunks": chunks,
        "text_hash": _sha(text),
        "chunks_hash": _sha("\n".join(chunks)),
        "chunk_count": len(chunks),
    }


def run_new(content_bytes: bytes, file_type: str, filename: str) -> dict:
    """新管线：parse（同源）→ clean → extract → validate"""
    from app.api.v1.knowledge import parse_document_content
    from app.rag.pipeline.cleaner import PipelineCleaner
    from app.rag.pipeline.extractor import extract_entities
    from app.rag.pipeline.types import ParsedDoc
    from app.rag.pipeline.validate import validate

    text = asyncio.run(parse_document_content(content_bytes, file_type, filename))
    doc = ParsedDoc(source_id=filename, title=filename, content=text, source_type="document")
    clean_result = PipelineCleaner().clean(doc)
    cleaned_text = "\n".join(it.text for it in clean_result.items)
    cleaned_doc = ParsedDoc(
        source_id=filename, title=filename,
        content=cleaned_text, source_type="document",
        chunks=[it.text for it in clean_result.items],
    )
    entities = extract_entities(cleaned_doc)
    quality = validate(clean_result.items)
    return {
        "text": text,
        "text_hash": _sha(text),
        "clean_items": [it.text for it in clean_result.items],
        "clean_hash": _sha("\n".join(it.text for it in clean_result.items)),
        "clean_count": len(clean_result.items),
        "original_count": clean_result.original_count,
        "dedup_count": len(clean_result.dedup_trace),
        "removed_watermarks": clean_result.removed_watermarks,
        "unified_terms": clean_result.unified_terms,
        "entity_count": len(entities.entities),
        "relation_count": len(entities.relations),
        "quality_total": quality.total,
        "quality_uniqueness": quality.uniqueness,
        "quality_completeness": quality.completeness,
        "quality_violations": quality.rule_violations,
    }


def compare_one(name: str, content_bytes: bytes, file_type: str, filename: str) -> dict:
    old = run_old(content_bytes, file_type, filename)
    new = run_new(content_bytes, file_type, filename)

    # 维度 1：parse 一致性（哈希级）
    parse_match = old["text_hash"] == new["text_hash"]
    # 维度 2：质量分不降（同一段落粒度对比：清洗前原始段落 vs 清洗后条目；
    # 旧实现不清洗，其"产物"即原始段落，清洗不应降低段落级质量）
    old_quality = _quality_of_texts(_raw_paragraphs(old["text"]))
    new_quality = new["quality_total"]
    quality_not_lower = new_quality >= old_quality - 1e-9

    return {
        "file": name,
        "parse": {
            "match": parse_match,
            "old_hash": old["text_hash"],
            "new_hash": new["text_hash"],
        },
        "clean": {
            "old_chunk_count": old["chunk_count"],
            "new_clean_count": new["clean_count"],
            "original_count": new["original_count"],
            "dedup_count": new["dedup_count"],
            "removed_watermarks": new["removed_watermarks"],
            "unified_terms": new["unified_terms"],
            "hash_equal": old["chunks_hash"] == new["clean_hash"],
        },
        "quality": {
            "old_score": round(old_quality, 4),
            "new_score": round(new_quality, 4),
            "quality_not_lower": quality_not_lower,
        },
        "extract": {
            "entities": new["entity_count"],
            "relations": new["relation_count"],
        },
        "passed": parse_match and quality_not_lower,
    }


def _raw_paragraphs(text: str) -> list[str]:
    """按段落切分原始文本（与 cleaner._split_items 同粒度）"""
    import re
    return [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]


def _quality_of_texts(texts: list[str]) -> float:
    from app.rag.pipeline.types import CleanItem
    from app.rag.pipeline.validate import validate
    items = [CleanItem(text=t) for t in texts]
    return validate(items).total


def main() -> int:
    parser = argparse.ArgumentParser(description="新治理管线 vs 旧实现 双跑比对")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--file", help="单文件比对")
    group.add_argument("--dir", help="目录批量比对")
    group.add_argument("--self", action="store_true", help="内置样例自测")
    parser.add_argument("--pattern", default="*", help="目录模式（--dir 使用）")
    parser.add_argument("--json-out", help="输出 JSON 报告路径")
    args = parser.parse_args()

    cases: list[tuple[str, bytes, str]] = []
    if args.self:
        cases = [("self_sample.txt", SELF_SAMPLE.encode("utf-8"), "txt")]
    elif args.file:
        data, ext = _read_file(args.file)
        cases = [(os.path.basename(args.file), data, ext)]
    else:
        import glob
        for p in sorted(glob.glob(os.path.join(args.dir, args.pattern))):
            if os.path.isfile(p):
                data, ext = _read_file(p)
                cases.append((os.path.basename(p), data, ext))

    results = [compare_one(name, data, ext, name) for name, data, ext in cases]
    passed = all(r["passed"] for r in results)
    parse_match_rate = sum(1 for r in results if r["parse"]["match"]) / max(len(results), 1)

    report = {
        "summary": {
            "total": len(results),
            "passed": sum(1 for r in results if r["passed"]),
            "parse_match_rate": round(parse_match_rate, 4),
            "overall": "PASS" if (passed and parse_match_rate == 1.0) else "FAIL",
            "verdict": "一致性 100%（或质量分不降）→ 通过" if (passed and parse_match_rate == 1.0) else "存在不一致，请人工核对",
        },
        "results": results,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json_out:
        with open(args.json_out, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"\n报告已写入: {args.json_out}")
    return 0 if report["summary"]["overall"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
