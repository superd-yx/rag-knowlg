#!/usr/bin/env python3
"""benchmark_compare.py —— 对比最近两次基准跑，退化超阈值则以退出码 1 告警

读取 pytest-benchmark 自动保存的 `.benchmarks/*.json`，取最新两份按 benchmark name
对齐，比较 p95（毫秒）。若某项 p95 相对上次退化超过 REGRESSION_PCT，则打印并 exit 1。
"""
import glob
import json
import os

REGRESSION_PCT = float(os.getenv("REGRESSION_PCT", "20.0"))

def _load_latest_benchmarks(n: int = 2) -> list[dict]:
    files = sorted(glob.glob(".benchmarks/*.json"), key=os.path.getmtime)
    if len(files) < 2:
        # 基线不足：至少要有一次保存后才可对比；首次仅提示
        print(f"[bench] only {len(files)} baseline(s) found, need 2. First run, skip compare.")
        return []
    return [json.load(open(f)) for f in files[-n:]]

def _stats_per_name(data: dict) -> dict[str, dict]:
    out = {}
    for b in data.get("benchmarks", []):
        out[b["name"]] = b.get("stats", {})
    return out

def main() -> int:
    runs = _load_latest_benchmarks()
    if len(runs) < 2:
        return 0
    prev, cur = _stats_per_name(runs[0]), _stats_per_name(runs[1])
    failed = False
    for name, cur_stats in cur.items():
        if name not in prev:
            continue
        prev_p95, cur_p95 = prev[name].get("p95"), cur_stats.get("p95")
        if not prev_p95 or not cur_p95:
            continue
        regress = (cur_p95 - prev_p95) / prev_p95 * 100
        flag = "  <-- REGRESS" if regress > REGRESSION_PCT else ""
        print(f"[bench] {name:55s} p95 {prev_p95:9.4f}ms -> {cur_p95:9.4f}ms ({regress:+6.1f}%){flag}")
        if regress > REGRESSION_PCT:
            failed = True
    if failed:
        print(f"[bench] FAIL: p95 regression > {REGRESSION_PCT}% detected")
        return 1
    print("[bench] OK: no significant regression")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())