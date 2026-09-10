"""P1 阶段二门禁专项冒烟：治理中台 + Text-to-SQL + 图谱探查"""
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
            try:
                return r.status, json.loads(raw.decode() or "{}")
            except Exception:
                return r.status, raw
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
ok("登录", code == 200 and "access_token" in d.get("data", {}), f"({code})")
h = {"Authorization": f"Bearer {d['data']['access_token']}"}

# 2. 治理流水线列表 + 详情
code, d = call("GET", "/governance/pipelines?page=1&page_size=5", headers=h)
ok("治理 pipelines 列表", code == 200, f"({code})")
runs = (d.get("data") or {}).get("items") or d.get("data") or []
ok("pipeline 有历史记录", len(runs) > 0, f"(count={len(runs)})")
if runs:
    rid = runs[0].get("run_id") or runs[0].get("id")
    code2, d2 = call("GET", f"/governance/pipelines/{rid}", headers=h)
    ok("pipeline 详情(含步骤)", code2 == 200, f"({code2})")

# 3. 治理规则 + 质量
code, d = call("GET", "/governance/rules", headers=h)
ok("governance rules", code == 200, f"({code})")
code, d = call("GET", "/governance/quality", headers=h)
ok("governance quality", code == 200, f"({code})")

# 4. 图谱探查
code, d = call("GET", "/knowledge/graph/explore?entity=" + urllib.parse.quote("数控机床"), headers=h)
ok("图谱探查 explore", code == 200, f"({code})")

# 5. Text-to-SQL 数据问答（工单数）
code, d = call("POST", "/chat/sessions", headers=h, body={"title": "p1-smoke"})
ok("建会话", code == 200, f"({code})")
sid = (d.get("data") or {}).get("session_id")
if sid:
    code, d = call("POST", f"/chat/sessions/{sid}/messages", headers=h,
                   body={"content": "工单一共有多少条"}, timeout=90)
    ok("data_query 消息接口", code == 200, f"({code})")

# 6. 血缘（asset_id 必填，取首个 pipeline 的 source_id）
asset_id = ""
if runs:
    asset_id = runs[0].get("source_id") or ""
code, d = call("GET", "/governance/lineage?asset_id=" + urllib.parse.quote(asset_id), headers=h)
ok("血缘 lineage 接口", code == 200, f"({code}, asset_id={asset_id[:12]}...)")

print("\nP1 SMOKE DONE")
