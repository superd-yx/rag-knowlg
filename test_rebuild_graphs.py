import json
import urllib.request
import urllib.error

BASE = "http://nginx/api/v1"


def call(method, path, token=None, data=None):
    req = urllib.request.Request(BASE + path, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", "Bearer " + token)
    body = json.dumps(data).encode() if data is not None else None
    try:
        with urllib.request.urlopen(req, data=body, timeout=30) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode())


s, resp = call("POST", "/auth/login", data={"username": "admin", "password": "admin123"})
token = resp.get("data", {}).get("access_token")
print("[login]", s)

s, resp = call("POST", "/admin/rebuild-graphs", token)
print("[rebuild-graphs]", s, json.dumps(resp, ensure_ascii=False))
