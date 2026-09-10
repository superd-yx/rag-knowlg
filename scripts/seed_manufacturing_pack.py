"""
制造业行业方案包示例知识导入脚本

将 docs/industry-pack/manufacturing/sample-knowledge/ 下的示例文档导入知识库，
用于客户现场 30 分钟演示与行业方案验证（P0-05 行业方案包配套脚本）。

支持两种方式：
  1) 数据库直连（默认，推荐，幂等）：
       python scripts/seed_manufacturing_pack.py
     容器部署：
       docker compose exec -T backend python scripts/seed_manufacturing_pack.py
     说明：直连方式仅入库文档与切片，不做向量化；如需参与向量检索，入库后执行：
       docker compose exec -T backend python scripts/vectorize_chunks.py --kb <kb_id>
     （或直接使用方式 2，走完整上传流水线自动触发解析/向量化/图谱构建）

  2) 后端 API（走完整上传流水线，异步触发解析/向量化/图谱构建）：
       python scripts/seed_manufacturing_pack.py --api \
         --base-url http://localhost --username admin --password admin123
     说明：需要已部署后端服务，且当前 Python 环境已安装 requests。

幂等设计：已导入（按标题匹配）的文档自动跳过，可重复执行。
"""
import argparse
import asyncio
import glob
import hashlib
import json
import os
import sys
import uuid

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE_DIR = os.path.join(REPO_ROOT, "docs", "industry-pack", "manufacturing", "sample-knowledge")
KB_NAME = "制造业方案包示例知识库"

# 文档元数据（按文件名前缀匹配；未匹配项使用默认 internal）
DOC_META = {
    "01-数控机床与SMT贴片机维护规程": {
        "classification": "internal",
        "tags": ["设备维护", "CNC", "SMT", "操作规程"],
        "valid_until": "2027-12-31",
        "review_cycle": "12个月",
    },
    "02-设备点检标准TPM基准": {
        "classification": "internal",
        "tags": ["点检", "TPM", "设备管理"],
        "valid_until": "2026-12-31",
        "review_cycle": "12个月",
    },
    "03-安全生产规范": {
        "classification": "internal",
        "tags": ["安全", "EHS", "PPE", "LOTO"],
        "valid_until": "2027-12-31",
        "review_cycle": "12个月",
    },
    "04-注塑成型工艺与质量检验标准": {
        "classification": "confidential",
        "tags": ["工艺参数", "质量检验", "注塑", "MES追溯"],
        "valid_until": "2027-06-30",
        "review_cycle": "6个月",
    },
    "05-EHS与危化品管理规范": {
        "classification": "internal",
        "tags": ["EHS", "危化品", "职业健康", "危废"],
        "valid_until": "2027-03-31",
        "review_cycle": "12个月",
    },
}
DEFAULT_META = {
    "classification": "internal",
    "tags": ["制造业", "方案包"],
    "valid_until": "2027-12-31",
    "review_cycle": "12个月",
}


def discover_docs() -> list[tuple[str, str, dict]]:
    """返回 [(路径, 标题, 元数据)]，按文件名排序。"""
    docs = []
    for path in sorted(glob.glob(os.path.join(SAMPLE_DIR, "*.md"))):
        stem = os.path.splitext(os.path.basename(path))[0]
        # 去掉前导序号，如 "01-数控机床..." -> "数控机床..."
        title = stem.split("-", 1)[1].strip() if "-" in stem else stem
        meta = DOC_META.get(stem, DEFAULT_META)
        docs.append((path, title, meta))
    return docs


def split_chunks(content: str, title: str) -> list[tuple[str, dict]]:
    """按 Markdown 二级标题（##）分块，保留章节路径作为 chunk_meta.section。"""
    chunks: list[tuple[str, dict]] = []
    current_lines: list[str] = []
    current_section: str | None = None

    def flush() -> None:
        nonlocal current_lines, current_section
        text = "\n".join(current_lines).strip()
        if text:
            chunks.append((text, {"title": title, "section": current_section}))
        current_lines, current_section = [], None

    for line in content.splitlines():
        if line.startswith("## "):
            flush()
            current_section = line[3:].strip()
            current_lines.append(line)
        else:
            current_lines.append(line)
    flush()
    return chunks


# ============================================================
# 方式一：数据库直连
# ============================================================
async def seed_via_db(dry_run: bool = False) -> None:
    sys.path.insert(0, os.path.join(REPO_ROOT, "backend"))
    from sqlalchemy import select

    from app.core.database import async_session_factory, engine, init_db
    from app.core.security import hash_password
    from app.models.knowledge import DocumentChunk, KnowledgeBase, KnowledgeItem
    from app.models.user import Tenant, User

    docs = discover_docs()
    if not docs:
        print(f"[警告] 未在 {SAMPLE_DIR} 找到示例文档，请检查路径")
        return

    await init_db()
    async with async_session_factory() as db:
        # 1. 租户
        tenant = (await db.execute(select(Tenant).where(Tenant.code == "default"))).scalar_one_or_none()
        if tenant is None:
            tenant = Tenant(
                id=uuid.uuid4(),
                name="默认租户",
                code="default",
                config={"language": "zh-CN", "timezone": "Asia/Shanghai"},
                status="active",
            )
            db.add(tenant)
            await db.flush()
            print("  创建租户: 默认租户")

        # 2. 管理员
        admin = (await db.execute(select(User).where(User.username == "admin"))).scalar_one_or_none()
        if admin is None:
            admin = User(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                username="admin",
                employee_no="admin",
                display_name="系统管理员",
                email="admin@manufacturing.com",
                hashed_password=hash_password("admin123"),
                role="super_admin",
                status="active",
            )
            db.add(admin)
            await db.flush()
            print("  创建管理员: admin / admin123")

        # 3. 知识库
        kb = (await db.execute(select(KnowledgeBase).where(KnowledgeBase.name == KB_NAME))).scalar_one_or_none()
        if kb is None:
            kb = KnowledgeBase(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                name=KB_NAME,
                description="制造业行业方案包示例知识：设备维护、点检、安全、工艺质量、EHS/危化品",
                category="industry_pack",
                chunk_strategy="technical_spec",
                embedding_model="BGE-M3",
                status="active",
                doc_count=0,
                chunk_count=0,
                default_classification="internal",
                created_by=admin.id,
            )
            db.add(kb)
            await db.flush()
            print(f"  创建知识库: {KB_NAME}")

        # 4. 导入文档
        imported, skipped = 0, 0
        for path, title, meta in docs:
            with open(path, encoding="utf-8") as f:
                content = f.read()
            content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()

            existing = (await db.execute(
                select(KnowledgeItem).where(KnowledgeItem.kb_id == kb.id, KnowledgeItem.title == title)
            )).scalar_one_or_none()
            if existing:
                skipped += 1
                print(f"  跳过（已存在）: {title}")
                continue

            if dry_run:
                print(f"  [dry-run] 将导入: {title} (密级={meta['classification']}, 切片数≈{len(split_chunks(content, title))})")
                continue

            item = KnowledgeItem(
                id=uuid.uuid4(),
                kb_id=kb.id,
                title=title,
                content=content,
                content_type="document",
                file_type="md",
                file_size=len(content.encode("utf-8")),
                tags=meta["tags"],
                extra_meta={
                    "source": "制造业行业方案包",
                    "industry": "manufacturing",
                    "valid_until": meta["valid_until"],
                    "review_cycle": meta["review_cycle"],
                    "expires_at": meta["valid_until"],
                },
                classification=meta["classification"],
                status="approved",
                version=1,
                content_hash=content_hash,
                vector_hash=None,
                created_by=admin.id,
            )
            db.add(item)

            chunk_index = 0
            for chunk_text, chunk_meta in split_chunks(content, title):
                db.add(DocumentChunk(
                    knowledge_id=item.id,
                    chunk_index=chunk_index,
                    content=chunk_text,
                    token_count=len(chunk_text),
                    chunk_meta=chunk_meta,
                ))
                chunk_index += 1

            kb.doc_count = (kb.doc_count or 0) + 1
            kb.chunk_count = (kb.chunk_count or 0) + chunk_index
            imported += 1
            print(f"  导入: {title} (密级={meta['classification']}, 切片={chunk_index}个)")

        await db.commit()
        print(f"\n数据库直连导入完成：新增 {imported} 篇，跳过 {skipped} 篇")
        print(f"知识库: {KB_NAME} (id={kb.id})")
        print("提示：直连方式未向量化；如需参与向量检索，执行：")
        print(f"  docker compose exec -T backend python scripts/vectorize_chunks.py --kb {kb.id}")

    await engine.dispose()


# ============================================================
# 方式二：后端 API（requests）
# ============================================================
def seed_via_api(base_url: str, username: str, password: str) -> None:
    try:
        import requests
    except ImportError:
        print("[错误] API 方式需要 requests 库：pip install requests")
        sys.exit(1)

    api = base_url.rstrip("/") + "/api/v1"

    # 1. 登录
    resp = requests.post(
        f"{api}/auth/login",
        json={"username": username, "password": password, "auth_type": "local"},
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()["data"]
    token = data["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    print(f"  登录成功: {username}")

    # 2. 查找或创建知识库
    kb_id = None
    bases = requests.get(f"{api}/knowledge/bases", headers=headers, timeout=30).json()["data"]
    for b in bases if isinstance(bases, list) else []:
        if b.get("name") == KB_NAME:
            kb_id = b["id"]
            break
    if kb_id is None:
        resp = requests.post(
            f"{api}/knowledge/bases",
            headers=headers,
            json={
                "name": KB_NAME,
                "description": "制造业行业方案包示例知识：设备维护、点检、安全、工艺质量、EHS/危化品",
                "category": "industry_pack",
                "default_classification": "internal",
            },
            timeout=30,
        )
        resp.raise_for_status()
        kb_id = resp.json()["data"]["id"]
        print(f"  创建知识库: {KB_NAME}")

    # 3. 上传文档（上传后由后端异步执行解析/向量化/图谱构建）
    imported, skipped = 0, 0
    for path, title, meta in discover_docs():
        with open(path, "rb") as f:
            files = {"file": (os.path.basename(path), f, "text/markdown")}
            form = {"classification": meta["classification"]}
            resp = requests.post(
                f"{api}/knowledge/bases/{kb_id}/upload",
                headers=headers,
                files=files,
                data=form,
                timeout=120,
            )
        resp.raise_for_status()
        body = resp.json()
        if body.get("data", {}).get("skipped"):
            skipped += 1
            print(f"  跳过（已存在）: {title}")
        else:
            imported += 1
            print(f"  上传成功: {title} (密级={meta['classification']})")
    print(f"\nAPI 导入完成：上传 {imported} 篇，跳过 {skipped} 篇（解析/向量化在后台异步执行，可稍后查看入库状态）")


def main() -> None:
    parser = argparse.ArgumentParser(description="制造业行业方案包示例知识导入脚本")
    parser.add_argument("--api", action="store_true", help="通过后端 API 导入（默认走数据库直连）")
    parser.add_argument("--base-url", default="http://localhost", help="后端基础地址（--api 模式）")
    parser.add_argument("--username", default="admin", help="登录用户名（--api 模式）")
    parser.add_argument("--password", default="admin123", help="登录密码（--api 模式）")
    parser.add_argument("--dry-run", action="store_true", help="仅打印将导入的文档清单，不写库")
    args = parser.parse_args()

    if args.dry_run and args.api:
        print("[错误] --dry-run 仅支持数据库直连方式")
        sys.exit(1)

    print("=" * 60)
    print("制造业行业方案包示例知识导入")
    print(f"  示例文档目录: {SAMPLE_DIR}")
    print(f"  导入方式: {'后端 API' if args.api else '数据库直连'}")
    print("=" * 60)

    if args.api:
        seed_via_api(args.base_url, args.username, args.password)
    else:
        asyncio.run(seed_via_db(dry_run=args.dry_run))


if __name__ == "__main__":
    main()
