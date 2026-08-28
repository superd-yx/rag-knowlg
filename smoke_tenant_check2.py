# -*- coding: utf-8 -*-
"""查看 admin 角色与 /auth/me 租户信息"""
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
print(f"[login] {status}")

status, resp = req("GET", f"{BASE}/auth/me", token=token)
print(f"[me] {status} {json.dumps(resp.get('data'), ensure_ascii=False)[:600]}")
