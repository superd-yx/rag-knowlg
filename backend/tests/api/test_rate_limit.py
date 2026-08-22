"""速率限流中间件测试 —— 验证按 HTTP 方法拆分独立桶 (B) 与路径覆盖"""
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.middleware.rate_limit import RateLimitMiddleware, READ_METHODS, _client_ip


def _build_app(rate=2, read_rate=100, path_limits=None):
    """构造一个最小示例应用，挂载限流中间件"""
    async def endpoint(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/api/v1/anything/{p}", endpoint, methods=["GET", "POST"])])
    app.add_middleware(
        RateLimitMiddleware,
        rate=rate,
        per_seconds=60,
        read_rate=read_rate,
        path_limits=path_limits or {},
    )
    return app


def test_read_methods_definition():
    assert "GET" in READ_METHODS and "POST" not in READ_METHODS
    assert {"GET", "HEAD", "OPTIONS"} == READ_METHODS


def test_write_method_limited_independently_of_read():
    """写方法严格限流，读方法放宽：GET 不挤占 POST 桶"""
    app = _build_app(rate=2, read_rate=10)
    client = TestClient(app)

    # POST 连续 3 次，第 3 次应被 429（严格 rate=2）
    assert client.post("/api/v1/anything/x").status_code == 200
    assert client.post("/api/v1/anything/x").status_code == 200
    assert client.post("/api/v1/anything/x").status_code == 429

    # GET 不受 POST 影响，且读桶(10)高于写桶(2)
    for _ in range(5):
        assert client.get("/api/v1/anything/x").status_code == 200


def test_read_method_capped_at_read_rate():
    """读方法达到 read_rate 也会被限，但阈值是放宽后的"""
    app = _build_app(rate=2, read_rate=3)
    client = TestClient(app)

    for _ in range(3):
        assert client.get("/api/v1/anything/x").status_code == 200
    # 第 4 个读请求应触发读桶 429
    assert client.get("/api/v1/anything/x").status_code == 429


def test_path_limit_applies_to_write_only():
    """path_limits 仅对写方法生效：读方法(GET)一律走宽松读桶，避免轮询读接口被路径前缀误伤"""
    app = _build_app(rate=2, read_rate=10, path_limits={"/backup": (1, 60)})
    client = TestClient(app)

    # GET /backup 命中前缀，但读方法不走 path_limits，走读桶(10)，连续多次仍成功
    for _ in range(5):
        assert client.get("/backup").status_code == 200
        assert client.get("/api/v1/anything/y").status_code == 200

    # POST 写方法不受影响，且 /backup 前缀命中后为严格 rate=1 -> 第 2 个即 429
    # （注意 POST 走 /backup 前缀严格桶 1；POST /api/v1/anything 走写默认桶 2）
    assert client.post("/api/v1/anything/w").status_code == 200
    assert client.post("/api/v1/anything/w").status_code == 200
    assert client.post("/api/v1/anything/w").status_code == 429


def test_bucket_shared_by_method_isolated_between_methods():
    """方法默认桶按方法共享：所有 GET 共用一个桶，所有 POST 共用一个桶，方法之间相互隔离"""
    app = _build_app(rate=1, read_rate=1)
    client = TestClient(app)

    assert client.get("/api/v1/anything/a").status_code == 200
    assert client.post("/api/v1/anything/a").status_code == 200
    # GET 同桶第 2 个请求 -> 429（读桶 rate=1）
    assert client.get("/api/v1/anything/b").status_code == 429
    # POST 同桶第 2 个请求 -> 429（写桶 rate=1）
    assert client.post("/api/v1/anything/b").status_code == 429


def test_client_ip_parsing():
    """真实客户端 IP 解析：优先 X-Real-IP，回退 X-Forwarded-For 首项，再回退 socket 对端"""
    r1 = Request({"type": "http", "headers": [
        (b"x-real-ip", b"203.0.113.7"), (b"x-forwarded-for", b"198.51.100.9")], "method": "GET"})
    assert _client_ip(r1) == "203.0.113.7"

    r2 = Request({"type": "http", "headers": [
        (b"x-forwarded-for", b"198.51.100.9, 10.0.0.1")], "method": "GET"})
    assert _client_ip(r2) == "198.51.100.9"

    r3 = Request({"type": "http", "headers": [(b"x-real-ip", b"not-an-ip")], "method": "GET"})
    assert _client_ip(r3) == "unknown"


def test_different_real_ips_use_separate_buckets():
    """Docker/nginx 场景：同一 socket 对端(nginx容器IP) + 不同 X-Forwarded-For 真实IP → 独立桶"""
    app = _build_app(rate=2, read_rate=3)
    client = TestClient(app)

    # 用户 A：读桶 rate=3，前 3 个 200，第 4 个 429
    for _ in range(3):
        assert client.get("/api/v1/anything/a",
                          headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 200
    assert client.get("/api/v1/anything/a",
                      headers={"X-Forwarded-For": "203.0.113.1"}).status_code == 429

    # 用户 B：不同真实 IP，桶独立，不受 A 用量影响
    for _ in range(3):
        assert client.get("/api/v1/anything/b",
                          headers={"X-Forwarded-For": "203.0.113.2"}).status_code == 200