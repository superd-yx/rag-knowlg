# -*- coding: utf-8 -*-
"""验证：current_tenant_id 自动落租户导致的搜索过滤问题"""
import json
import urllib.request
import urllib.parse

BASE = "http://localhost/api/v1"


def req(method, url, token=None, body=None, params=None, tenant=None):
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    if tenant:
        headers["X-Tenant-Id"] = tenant
    r = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")[:300]


def main():
    status, resp = req("POST", f"{BASE}/auth/login", body={"username": "admin", "password": "admin123"})
    token = (resp.get("data") or {}).get("access_token") or resp.get("access_token")
    print(f"[login] {status} token={'Y' if token else 'N'}")

    # 1. 用户可访问租户顺序（前端 TenantSwitcher 会落到第一个）
    status, resp = req("GET", f"{BASE}/auth/me/tenants", token=token)
    tenants = (resp.get("data") or [])
    print(f"[me/tenants] {status} count={len(tenants)} order={[t.get('name') for t in tenants]}")

    # 2. 不带 X-Tenant-Id 搜索
    status, resp = req("POST", f"{BASE}/knowledge/search", token=token, params={"keyword": "注塑", "page_size": 20})
    d = resp.get("data") or {}
    print(f"[search 全量] {status} total={d.get('total')}")

    # 3. 对每个租户带 X-Tenant-Id 搜索
    for t in tenants:
        status, resp = req("POST", f"{BASE}/knowledge/search", token=token,
                           params={"keyword": "注塑", "page_size": 20}, tenant=t.get("id"))
        d = resp.get("data") or {}
        print(f"[search tenant={t.get('name')}] {status} total={d.get('total')}")


if __name__ == "__main__":
    main()
