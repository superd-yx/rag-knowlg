# -*- coding: utf-8 -*-
"""排查租户管理 详情/成员：多租户 + X-Tenant-Id 作用域影响"""
import json
import urllib.request
import urllib.error

BASE = "http://localhost/api/v1"


def req(method, url, token=None, body=None, tid=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if tid:
        headers["X-Tenant-Id"] = tid
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


status, resp = req("POST", f"{BASE}/auth/login", body={"username": "admin", "password": "admin123"})
token = (resp.get("data") or {}).get("access_token") or resp.get("access_token")
print(f"[login] {status}")

status, resp = req("GET", f"{BASE}/admin/tenants?page=1&page_size=100", token=token)
items = (resp.get("data") or {}).get("items") or []
print(f"[list tenants] {status}, n={len(items)}")

for t in items:
    tid = t["id"]
    s1, r1 = req("GET", f"{BASE}/admin/tenants/{tid}/stats", token=token)
    s2, r2 = req("GET", f"{BASE}/admin/tenants/{tid}/users?page=1&page_size=5", token=token)
    print(f"  tenant {t['name']}: stats={s1} users={s2}")

# 带 X-Tenant-Id 作用域时查看其他租户 —— 复现前端会默认携带的切换租户头
if len(items) >= 2:
    switch_tid = items[0]["id"]
    other_tid = items[1]["id"]
    s1, r1 = req("GET", f"{BASE}/admin/tenants/{other_tid}/stats", token=token, tid=switch_tid)
    s2, r2 = req("GET", f"{BASE}/admin/tenants/{other_tid}/users?page=1&page_size=5", token=token, tid=switch_tid)
    print(f"[with X-Tenant-Id={switch_tid[:8]} viewing {other_tid[:8]}] stats={s1} users={s2} -> {json.dumps(r1 if isinstance(r1, dict) else r1, ensure_ascii=False)[:200]}")