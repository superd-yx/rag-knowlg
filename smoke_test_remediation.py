"""整改计划 P0 改动 - 联调冒烟测试 (stdlib urllib)
覆盖新增/增强接口：
- admin: departments / security-policy / audit-logs(全局过滤)
- analytics: reports/generate (scope/include/template)
- ops: services(结构化诊断前置) / monitoring/test-alert
"""
import urllib.request, urllib.parse, json, sys
import os

BASE = os.environ.get("SMOKE_BASE", "http://localhost/api/v1")

def call(method, path, headers=None, body=None, timeout=30):
    url = BASE + path
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")
        try:
            return e.code, (json.loads(body) if body else {})
        except json.JSONDecodeError:
            return e.code, {"raw": body[:400]}

def login():
    code, data = call("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
    assert code == 200, f"LOGIN FAILED: {code} {data}"
    token = data.get("data", {}).get("access_token")
    print(f"[PASS] 登录 (admin) -> token {token[:20]}...")
    return {"Authorization": f"Bearer {token}"}

def check(name, method, path, headers, body=None, expected=200):
    code, data = call(method, path, headers, body)
    ok = code == expected
    print(f"[{'PASS' if ok else 'FAIL'}] {name} ({code})")
    if not ok:
        print(f"      -> {json.dumps(data, ensure_ascii=False)[:400]}")
    return data if ok else None

def main():
    h = login()

    # ---- Admin: 部门组织 ----
    d = check("部门组织列表 GET /admin/departments", "GET", "/admin/departments", h)
    if d is not None:
        data = d.get("data", {})
        print(f"      -> items={len(data.get('items', []))}, tenant_scoped={data.get('tenant_scoped')}")
        if data.get("tenant_scoped") is False and not data.get("items"):
            r2 = check("部门组织-创建 POST /admin/departments", "POST", "/admin/departments", h,
                       body={"name": "冒烟测试部", "description": "remediation smoke test"})
            if r2:
                pid = r2.get("data", {}).get("id")
                if pid:
                    check(f"部门组织-删除 DELETE /admin/departments/{pid}", "DELETE",
                          f"/admin/departments/{pid}", h)
        elif data.get("items"):
            print("      -> 已有部门，跳过创建冒烟")

    # ---- Admin: 安全策略 ----
    d = check("安全策略 GET /admin/security-policy", "GET", "/admin/security-policy", h)
    if d is not None:
        print(f"      -> keys: {list(d.get('data', {}).keys())[:12]}")

    # ---- Admin: 操作日志(全局过滤) ----
    check("操作日志(全部) GET /admin/audit-logs", "GET", "/admin/audit-logs", h)
    check("操作日志(登录过滤) GET /admin/audit-logs?action=login", "GET",
          "/admin/audit-logs?action=login&page_size=5", h)
    check("操作日志(关键词过滤) GET /admin/audit-logs?keyword=admin", "GET",
          "/admin/audit-logs?keyword=admin&page_size=5", h)

    # ---- Analytics: 周报导出(scope/include/template) ----
    q = urllib.parse.urlencode({
        "start_date": "2026-08-17", "end_date": "2026-08-23",
        "format": "docx", "template_name": "standard",
        "scope": "knowledge,chat,quality", "include": "kpi,charts",
    })
    d = check("周报生成 scope+include POST /analytics/reports/generate", "POST",
              f"/analytics/reports/generate?{q}", h)
    if d is not None:
        print(f"      -> data: {d.get('data')}")

    # ---- Ops: 服务诊断前置 / 测试告警 ----
    d = check("服务列表 GET /ops/monitoring/services", "GET", "/ops/monitoring/services", h)
    service_name = None
    if d is not None:
        data = d.get("data", {})
        items = data.get("items") or data.get("services") or []
        if isinstance(items, list) and items:
            service_name = items[0].get("name") or items[0].get("service_name")
            print(f"      -> 首个服务: {service_name}")
    if service_name:
        check(f"结构化诊断 GET /ops/monitoring/services/{service_name}/structured", "GET",
              f"/ops/monitoring/services/{service_name}/structured", h)
    check("测试告警 POST /ops/monitoring/test-alert", "POST",
          "/ops/monitoring/test-alert", h,
          body={"title": "冒烟测试告警", "severity": "warning", "message": "remediation smoke test"})

    print("\n=== 冒烟测试完成 ===")

if __name__ == "__main__":
    main()
