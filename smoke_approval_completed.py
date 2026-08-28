# -*- coding: utf-8 -*-
"""验证：审批完成时间列 + 指标卡片后端字段 + 部门列表修复"""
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
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, (e.read().decode("utf-8", "ignore")[:400] if e.code != 401 else "{}")


def main():
    status, resp = req("POST", f"{BASE}/auth/login", body={"username": "admin", "password": "admin123"})
    d = resp.get("data") or {}
    token = d.get("access_token") or resp.get("access_token")
    print(f"[1 login] {status} token={'Y' if token else 'N'}")

    # 2. 审批统计：应包含 today_reviewed / week_reviewed
    status, resp = req("GET", f"{BASE}/approval/stats", token=token)
    d = resp.get("data") or {}
    print(f"[2 approval/stats] {status} today_reviewed={d.get('today_reviewed')} week_reviewed={d.get('week_reviewed')} avg={d.get('avg_processing_hours')}h")

    # 3. 审批列表：应包含 completed_at 字段
    status, resp = req("GET", f"{BASE}/approval", token=token, params={"page_size": 5})
    d = resp.get("data") or {}
    items = d.get("items") or []
    first = items[0] if items else {}
    print(f"[3 approval list] {status} total={d.get('total')} item0.completed_at={first.get('completed_at')}")

    # 4. 部门列表：租户管理员应能看到部门（不再恒为空）
    status, resp = req("GET", f"{BASE}/admin/departments", token=token)
    data = resp.get("data") or {}
    items = data.get("items") or []
    print(f"[4 departments] {status} count={len(items)} tenant_scoped={data.get('tenant_scoped')}")


if __name__ == "__main__":
    main()