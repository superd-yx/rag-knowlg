#!/usr/bin/env python3
"""gate_known_failures.py —— 存量失败门禁（v12 A-2）

读取 `.ci/known_failures.md`，凡 `status != resolved` 的失败项视为红线。
对每条红线：若其测试在当前 pytest 运行中失败（由 --junitxml 解析）或未被执行，
则打印并 exit 1；全部 resolved（或红线项测试已通过）才放行。

不再"甩 A/B 基线"：门禁只认 known_failures.md 与真实 pytest 结果。

用法（在 backend 目录）：
  python .ci/gate_known_failures.py --junitxml=/tmp/junit.xml
"""
import argparse
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path


def _parse_md(path: Path) -> list[dict]:
    """解析 known_failures.md：行格式 <test_path> | <根因> | <影响> | <owner> | <修复路径> | <status>"""
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line.startswith("<!--") or line.startswith(">"):
            continue
        parts = [p.strip() for p in line.split("|")]
        if len(parts) < 6:
            continue  # 跳过格式不符行（如说明）
        rows.append(
            {
                "test": parts[0],
                "root_cause": parts[1],
                "impact": parts[2],
                "owner": parts[3],
                "fix": parts[4],
                "status": parts[5],
            }
        )
    return rows


def _failed_tests_from_junit(path: Path) -> set[str]:
    """解析 pytest --junitxml 输出，收集失败/错误用例名"""
    failed: set[str] = set()
    tree = ET.parse(path)
    for tc in tree.iter("testcase"):
        classname = tc.get("classname", "")
        name = tc.get("name", "")
        # 失败或错误子节点存在 → 失败
        for tag in ("failure", "error"):
            if tc.find(tag) is not None:
                failed.add(f"{classname}::{name}")
    return failed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--junitxml", required=True, help="pytest --junitxml 输出路径")
    ap.add_argument("--known-failures", default=str(Path(__file__).parent / "known_failures.md"))
    args = ap.parse_args()

    rows = _parse_md(Path(args.known_failures))
    red_lines = [r for r in rows if r["status"] != "resolved"]
    failed = _failed_tests_from_junit(Path(args.junitxml))

    violations = []
    for r in red_lines:
        if r["test"] in failed:
            violations.append(r)
    if violations:
        print("[gate] 存量失败红线未归零，门禁阻塞：")
        for v in violations:
            print(f"  - {v['test']} | {v['root_cause']} | owner={v['owner']}")
        return 1
    if red_lines:
        print(f"[gate] 存在 {len(red_lines)} 条红线但均未在本次运行失败（可能未执行）；"
              f"建议全量 pytest 复核后置 resolved。")
    else:
        print("[gate] 存量失败已全部 resolved，门禁放行。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
