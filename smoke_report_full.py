import urllib.request, urllib.parse, json, time, sys

import os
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
            ct = r.headers.get("Content-Type", "")
            try:
                return r.status, json.loads(raw.decode() or "{}"), ct
            except Exception:
                return r.status, raw, ct
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode() or "{}"), e.headers.get("Content-Type", "")
        except Exception:
            return e.code, raw, e.headers.get("Content-Type", "")

def ok(name, cond, extra=""):
    print(f"[{'PASS' if cond else 'FAIL'}] {name} {extra}")
    if not cond:
        sys.exit(1)

# 1. login
code, d, _ = call("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
ok("login", code == 200 and "access_token" in d.get("data", {}), f"({code})")
h = {"Authorization": f"Bearer {d['data']['access_token']}"}

# 2. generate weekly report
q = urllib.parse.urlencode({
    "report_type": "weekly",
    "start_date": "2026-08-17",
    "end_date": "2026-08-23",
    "format": "docx",
    "scope": "knowledge,chat,quality,user,system",
    "include": "kpi,charts,top,detail",
})
code, d, _ = call("POST", f"/analytics/reports/generate?{q}", h, body={})
ok("generate report", code == 200 and d.get("data", {}).get("report_id"), f"({code}) resp={d.get('data')}")
report_id = d["data"]["report_id"]
print(f"  report_id={report_id}")

# 3. poll until not pending
rid = None
for i in range(30):
    time.sleep(2)
    code, d, _ = call("GET", f"/analytics/reports?page=1&page_size=20", h)
    items = d.get("data", {}).get("items", [])
    for it in items:
        if it.get("id") == report_id:
            rid = it
            break
    if rid:
        print(f"  poll[{i}] status={rid.get('status')}")
        if rid.get("status") in ("success", "failed"):
            break
    else:
        print(f"  poll[{i}] not found yet")
ok("report finished", rid and rid.get("status") == "success",
   f"(status={rid.get('status') if rid else None})")
print(f"  file_path={rid.get('file_path') or rid.get('output_path')}")

# 4. download and verify
code, raw, ct = call("GET", f"/analytics/reports/{report_id}/download", h, timeout=60)
if isinstance(raw, bytes):
    ok("download ok", code == 200 and len(raw) > 1000, f"({code}) ct={ct} bytes={len(raw)} first8={raw[:8]}")
else:
    ok("download ok", code == 200, f"({code}) body={raw}")
print("ALL REPORT FLOW CHECKS PASSED")
