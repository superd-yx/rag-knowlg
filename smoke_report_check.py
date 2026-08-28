import urllib.request, urllib.parse, json

BASE = "http://localhost/api/v1"
def call(method, path, headers=None, body=None, timeout=30):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode() or "{}")
    except urllib.error.HTTPError as e:
        return e.code, {}

code, data = call("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {data['data']['access_token']}"}

code, data = call("GET", "/analytics/reports?page=1&page_size=5", h)
if code == 200:
    items = data.get("data", {}).get("items", [])
    for it in items[:5]:
        print(f"  report_id={it.get('id')} status={it.get('status')} type={it.get('report_type')} "
              f"period={it.get('period_start')}~{it.get('period_end')} file={it.get('file_path') or it.get('output_path')}")
        cfg = (it.get('summary') or {}).get('_config')
        if cfg:
            print(f"    _config scope={cfg.get('scope')} include={cfg.get('include')} template={cfg.get('template')}")
else:
    print("list reports failed", code, data)
