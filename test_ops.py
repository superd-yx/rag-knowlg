import requests, json, sys

BASE = "http://rag-knowlg-nginx-1/api/v1"

def login():
    r = requests.post(f"{BASE}/auth/login", json={"username": "admin", "password": "admin123"})
    if r.status_code != 200:
        print(f"LOGIN FAILED: {r.status_code} {r.text[:200]}")
        sys.exit(1)
    token = r.json().get("data", {}).get("access_token") or r.json().get("access_token")
    print("LOGIN OK")
    return token

def test(name, method, url, headers=None, expected_status=200, **kwargs):
    h = headers or {}
    fn = getattr(requests, method.lower())
    r = fn(url, headers=h, **kwargs)
    status = "PASS" if r.status_code == expected_status else "FAIL"
    resp = r.text[:200]
    print(f"[{status}] {name} ({r.status_code}): {resp}")
    return r

def main():
    token = login()
    h = {"Authorization": f"Bearer {token}"}

    # P1-23: 日志聚合搜索
    test("Log Search (no keyword)", "get", f"{BASE}/ops/logs/search", h)
    test("Log Search (keyword=error)", "get", f"{BASE}/ops/logs/search?keyword=error", h)
    test("Log Search (level=ERROR)", "get", f"{BASE}/ops/logs/search?level=ERROR", h)

    # P1-24: 服务依赖拓扑图
    test("Topology", "get", f"{BASE}/ops/monitoring/topology", h)

    # P1-25: 一键诊断报告
    test("Diagnose Report", "post", f"{BASE}/ops/monitoring/diagnose-report", h)

    print("\n=== ALL TESTS DONE ===")

if __name__ == "__main__":
    main()