# -*- coding: utf-8 -*-
"""实测 /knowledge/search 接口：登录 + 关键词搜索 + 知识库列表"""
import json
import urllib.request
import urllib.parse

BASE = "http://nginx/api/v1"


def req(method, url, token=None, body=None, params=None):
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
    try:
        with urllib.request.urlopen(r, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "ignore")[:500]


def main():
    # 1. 登录
    status, resp = req("POST", f"{BASE}/auth/login", body={"username": "admin", "password": "admin123"})
    print(f"[login] {status}")
    token = (resp.get("data") or {}).get("access_token") or resp.get("access_token")
    print(f"[login] token: {token[:20] if token else None}...")
    if not token:
        return

    # 2. 知识库列表（确认可见性）
    status, resp = req("GET", f"{BASE}/knowledge/bases", token=token, params={"page": 1, "page_size": 20})
    data = resp.get("data") or {}
    print(f"[bases] {status} total={data.get('total')} items={[i.get('name') for i in (data.get('items') or [])][:5]}")

    # 3. 关键词搜索
    for kw in ["注塑", "设备", "安全生产"]:
        status, resp = req("POST", f"{BASE}/knowledge/search", token=token, params={"keyword": kw, "page_size": 20})
        d = resp.get("data") if isinstance(resp, dict) else None
        if d is None:
            print(f"[search] kw={kw} status={status} raw={str(resp)[:300]}")
        else:
            items = d.get("items") or []
            print(f"[search] kw={kw} status={status} total={d.get('total')} titles={[i.get('title') for i in items][:5]}")


if __name__ == "__main__":
    main()
