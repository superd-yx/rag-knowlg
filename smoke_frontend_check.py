# -*- coding: utf-8 -*-
"""验证前端 /chat 页面可访问"""
import urllib.request

for path in ["/chat", "/agent-market"]:
    try:
        with urllib.request.urlopen(f"http://localhost{path}", timeout=15) as resp:
            print(f"[{path}] {resp.status} {len(resp.read())} bytes")
    except Exception as e:
        print(f"[{path}] ERROR {e}")
