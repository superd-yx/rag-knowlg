# -*- coding: utf-8 -*-
"""查看当前用户技能列表，确认"文档整理"技能"""
import json
import urllib.request

BASE = "http://localhost/api/v1"


def req(method, url, token=None, body=None, params=None):
    import urllib.parse
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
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

status, resp = req("GET", f"{BASE}/skill/my", token=token)
items = resp.get("data") if isinstance(resp, dict) else resp
if not isinstance(items, list):
    items = items.get("items") or [] if isinstance(items, dict) else []
print(f"[skill/my] {status} count={len(items) if isinstance(items, list) else items}")
if isinstance(items, list):
    for s in items:
        print(f"  - {s.get('id')} | {s.get('display_name')} | {s.get('skill_name')} | {s.get('description')}")
