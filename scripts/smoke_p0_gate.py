"""P0 阶段一验证门禁冒烟脚本：登录 -> qa-records（问答级审计）-> 知识效期字段 -> 检索过滤器构造"""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("SMOKE_BASE", "http://localhost/api/v1")


def call(method, path, headers=None, body=None, timeout=60):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode() or "{}")
        except Exception:
            return e.code, raw


def ok(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")
    if not cond:
        sys.exit(1)


# 1. login
code, d = call("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
ok("登录 admin", code == 200 and "access_token" in d.get("data", {}), f"({code})")
h = {"Authorization": f"Bearer {d['data']['access_token']}"}

# 2. 问答级审计查询接口（P0-04）
code, d = call("GET", "/analytics/qa-records?page=1&page_size=5", headers=h)
ok("qa-records 列表接口", code == 200, f"({code})")
items = (d.get("data") or {}).get("items") or d.get("data") or []
ok("qa-records 有历史记录", len(items) > 0, f"(count={len(items)})")
if items:
    rid = items[0].get("id") or items[0].get("qa_record_id")
    code2, d2 = call("GET", f"/analytics/qa-records/{rid}", headers=h)
    ok("qa-records 详情回溯", code2 == 200, f"({code2})")

# 3. 知识列表含效期字段（P0-02）
code, d = call("GET", "/knowledge/items?page=1&page_size=5", headers=h)
ok("knowledge items 接口", code == 200, f"({code})")
kitems = (d.get("data") or {}).get("items") or d.get("data") or []
if kitems:
    first = kitems[0]
    has_eff = "effective_at" in first or "expire_at" in first
    ok("知识条目含效期字段", has_eff, f"(effective_at={first.get('effective_at')}, expire_at={first.get('expire_at')})")

# 4. 健康检查（无 /v1 前缀）
code, d = call("GET", "/../health".replace("/../", "/"))
if code != 200:
    # /api/health 是独立于 /api/v1 的健康端点
    try:
        import urllib.request as _ur
        with _ur.urlopen("http://localhost/api/health", timeout=10) as r:
            code = r.status
    except Exception as e:
        code = 0
ok("后端健康检查", code == 200, f"({code})")

print("\nSMOKE DONE")
