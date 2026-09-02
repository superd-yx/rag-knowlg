#!/usr/bin/env python3
"""prod_smoke.py —— 发布后 API 级冒烟：核心只读接口可访问性检查。

收敛仓库根散落的 smoke_*.py；由 CI/CD 发布后调用或运维手动执行。
用法：python scripts/smoke/prod_smoke.py --base http://localhost
"""
import argparse
import sys

import httpx


def smoke(base: str) -> int:
    checks = [
        ("health", "GET", f"{base}/api/health"),
        ("登录页应用信息", "GET", f"{base}/api/v1/auth/app-info"),
        ("热度问题(公开)", "GET", f"{base}/api/v1/chat/hot-questions"),
        ("服务拓扑(需能访问路由)", "GET", f"{base}/api/v1/ops/monitoring/topology"),
    ]
    failed = 0
    with httpx.Client(timeout=10) as client:
        for name, method, url in checks:
            try:
                r = client.request(method, url)
                ok = r.status_code < 500  # 401/403 属鉴权正常，500+ 才算故障
                print(f"  [{'ok' if ok else 'FAIL'}] {name}: {r.status_code}")
                failed += 0 if ok else 1
            except Exception as e:  # noqa: BLE001
                print(f"  [FAIL] {name}: {e}")
                failed += 1
    return 0 if failed == 0 else 1


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost")
    args = ap.parse_args()
    code = smoke(args.base)
    print("SMOKE", "PASS" if code == 0 else "FAIL")
    return code


if __name__ == "__main__":
    sys.exit(main())