# -*- coding: utf-8 -*-
"""精确查看 /skill/my 响应体结构"""
import json
import urllib.request

BASE = "http://localhost/api/v1"


def req(method, url, token=None, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(r, timeout=15) as resp:
        return resp.status, json.loads(resp.read().decode("utf-8"))


status, resp = req("POST", f"{BASE}/auth/login", body={"username": "admin", "password": "admin123"})
token = (resp.get("data") or {}).get("access_token") or resp.get("access_token")

status, resp = req("GET", f"{BASE}/skill/my", token=token)
print(f"[skill/my] {status}")
print("top-level keys:", list(resp.keys()) if isinstance(resp, dict) else type(resp))
d = resp.get("data") if isinstance(resp, dict) else None
print("data type:", type(d).__name__)
if isinstance(d, dict):
    print("data keys:", list(d.keys()))
    inner = d.get("data")
    print("data.data type:", type(inner).__name__)
    if isinstance(inner, list):
        print("data.data count:", len(inner))
        print("first:", json.dumps(inner[0], ensure_ascii=False)[:300])
elif isinstance(d, list):
    print("data count:", len(d))
    print("first:", json.dumps(d[0], ensure_ascii=False)[:300])
