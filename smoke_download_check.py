import urllib.request, json

BASE = "http://localhost/api/v1"

def call(method, path, headers=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        ct = r.headers.get("Content-Type", "")
        try:
            return r.status, json.loads(raw.decode() or "{}"), ct
        except Exception:
            return r.status, raw, ct

code, d, _ = call("POST", "/auth/login", body={"username": "admin", "password": "admin123"})
h = {"Authorization": f"Bearer {d['data']['access_token']}"}

code, raw, ct = call("GET", "/analytics/reports/5f5b2b76-6b55-40e9-ab5f-8d3faf044404/download", h)
print(f"download status={code} content-type={ct}")
if isinstance(raw, bytes):
    print(f"body bytes={len(raw)} first40={raw[:40]}")
else:
    print(f"body={raw}")
