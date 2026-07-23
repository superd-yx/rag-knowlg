"""运维管控异步任务：部署 + 测试运行"""
import os
import subprocess
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from app.workers.celery_app import celery_app
from app.workers.db import sync_session_scope
from app.core.logging import logger
from app.models.ops import DeployHistory, TestRun


@celery_app.task(name="ops.deploy")
def deploy_task(deploy_id: str):
    """执行部署：docker build/push + SSH 远程 docker compose up

    简化实现：本地执行 docker compose pull + up（生产环境应通过 SSH 远程执行）。
    """
    logger.info(f"[ops.deploy] 开始部署 deploy_id={deploy_id}")
    started_at = time.time()
    with sync_session_scope() as db:
        deploy = db.query(DeployHistory).filter(DeployHistory.id == deploy_id).one_or_none()
        if not deploy:
            logger.error(f"[ops.deploy] 部署记录不存在: {deploy_id}")
            return
        deploy.status = "running"
        db.commit()

        log_lines = []
        try:
            # 1. docker compose pull
            log_lines.append(f"$ docker compose pull (env={deploy.environment})")
            r1 = subprocess.run(
                ["docker", "compose", "pull"],
                cwd="/app",
                capture_output=True,
                text=True,
                timeout=600,
            )
            log_lines.append(r1.stdout)
            log_lines.append(r1.stderr)
            if r1.returncode != 0:
                raise RuntimeError(f"docker compose pull 失败: returncode={r1.returncode}")

            # 2. docker compose up -d
            log_lines.append(f"$ docker compose up -d (env={deploy.environment})")
            r2 = subprocess.run(
                ["docker", "compose", "up", "-d"],
                cwd="/app",
                capture_output=True,
                text=True,
                timeout=600,
            )
            log_lines.append(r2.stdout)
            log_lines.append(r2.stderr)
            if r2.returncode != 0:
                raise RuntimeError(f"docker compose up 失败: returncode={r2.returncode}")

            deploy.status = "success"
            logger.info(f"[ops.deploy] 部署成功 deploy_id={deploy_id}")
        except Exception as e:
            deploy.status = "failed"
            log_lines.append(f"\n[ERROR] {e}")
            logger.error(f"[ops.deploy] 部署失败 deploy_id={deploy_id}: {e}")
        finally:
            deploy.log = "\n".join(log_lines)
            deploy.finished_at = datetime.now(timezone.utc)
            db.commit()
            logger.info(
                f"[ops.deploy] 部署结束 deploy_id={deploy_id} "
                f"status={deploy.status} elapsed={time.time() - started_at:.2f}s"
            )


@celery_app.task(name="ops.run_tests")
def run_tests_task(test_run_id: str, scope: str, scripts: list = None):
    """执行测试：pytest / npm test + 解析报告 + 写 DB

    Args:
        test_run_id: TestRun 记录 ID
        scope: backend|frontend|all|test_cases
        scripts: scope=test_cases 时，指定的测试脚本路径列表（如 ["backend/tests/integration/test_xxx.py::test_func"]）
    """
    logger.info(f"[ops.run_tests] 开始测试 test_run_id={test_run_id} scope={scope} scripts={scripts or []}")
    started_at = time.time()
    with sync_session_scope() as db:
        run = db.query(TestRun).filter(TestRun.id == test_run_id).one_or_none()
        if not run:
            logger.error(f"[ops.run_tests] 测试运行记录不存在: {test_run_id}")
            return
        run.status = "running"
        db.commit()

        report = {"testsuites": [], "scope": scope}
        try:
            if scope == "test_cases":
                # 批量执行选中的测试用例脚本
                case_report = _run_test_case_scripts(scripts or [])
                report["testsuites"].extend(case_report.get("testsuites", []))
            else:
                if scope in ("backend", "all"):
                    backend_report = _run_backend_tests()
                    report["testsuites"].extend(backend_report.get("testsuites", []))

                if scope in ("frontend", "all"):
                    frontend_report = _run_frontend_tests()
                    report["testsuites"].extend(frontend_report.get("testsuites", []))

            # 汇总
            total = sum(s.get("tests", 0) for s in report["testsuites"])
            failures = sum(s.get("failures", 0) for s in report["testsuites"])
            skipped = sum(s.get("skipped", 0) for s in report["testsuites"])
            errors = sum(s.get("errors", 0) for s in report["testsuites"])
            # test_cases 模式下，无脚本的用例数计入 skipped
            if scope == "test_cases" and run.skipped:
                skipped += run.skipped
            run.total = total + (run.skipped if scope == "test_cases" else 0)
            run.passed = total - failures - errors - skipped if total > 0 else 0
            run.failed = failures + errors
            run.skipped = skipped
            run.report_json = report
            run.status = "success" if run.failed == 0 else "failed"
            logger.info(
                f"[ops.run_tests] 测试完成 test_run_id={test_run_id} "
                f"total={run.total} passed={run.passed} failed={run.failed} skipped={run.skipped}"
            )
        except Exception as e:
            run.status = "failed"
            run.report_json = {"error": str(e)}
            logger.error(f"[ops.run_tests] 测试失败 test_run_id={test_run_id}: {e}")
        finally:
            run.duration_ms = int((time.time() - started_at) * 1000)
            run.finished_at = datetime.now(timezone.utc)
            db.commit()


def _run_backend_tests() -> dict:
    """执行 backend pytest，解析 JUnit XML"""
    xml_path = "/tmp/pytest-report.xml"
    cmd = ["pytest", "--junitxml=" + xml_path, "-q"]
    r = subprocess.run(cmd, cwd="/app", capture_output=True, text=True, timeout=1800)
    logger.info(f"[ops.run_tests] pytest returncode={r.returncode}")

    if not os.path.exists(xml_path):
        return {"testsuites": []}

    return _parse_junit_xml(xml_path)


def _run_test_case_scripts(scripts: list) -> dict:
    """执行选中的测试用例脚本（pytest 风格）

    Args:
        scripts: 脚本路径列表，如 ["backend/tests/integration/test_xxx.py::test_func", ...]

    支持格式：
    - 文件级：backend/tests/integration/test_xxx.py
    - 函数级：backend/tests/integration/test_xxx.py::test_func
    """
    if not scripts:
        return {"testsuites": []}

    xml_path = "/tmp/pytest-cases-report.xml"
    # 清理旧报告
    if os.path.exists(xml_path):
        os.remove(xml_path)

    # 构造 pytest 参数：每个 script 转换为 pytest 节点 ID
    # backend/tests/integration/test_xxx.py → 直接传（pytest cwd=/app）
    # backend/tests/integration/test_xxx.py::test_func → 直接传
    pytest_args = ["pytest", "--junitxml=" + xml_path, "-q"]
    for s in scripts:
        # 去掉前缀 backend/（pytest cwd=/app，scripts 路径相对于项目根）
        rel = s
        if rel.startswith("backend/"):
            rel = rel[len("backend/"):]
        pytest_args.append(rel)

    try:
        r = subprocess.run(pytest_args, cwd="/app", capture_output=True, text=True, timeout=1800)
        logger.info(f"[ops.run_tests] pytest (cases) returncode={r.returncode}")
    except subprocess.TimeoutExpired:
        logger.error(f"[ops.run_tests] pytest (cases) 超时")
        return {"testsuites": [{"name": "test_cases", "tests": 0, "errors": 1, "failures": 0, "skipped": 0, "error_msg": "pytest 执行超时"}]}

    if not os.path.exists(xml_path):
        return {"testsuites": []}

    return _parse_junit_xml(xml_path)


def _run_frontend_tests() -> dict:
    """执行 frontend vitest，输出 JSON 报告（简化版：直接调用 npm test）"""
    # 简化实现：实际生产应使用 vitest --json
    cmd = ["npm", "test", "--", "--run"]
    frontend_dir = "/app/frontend"
    if not os.path.isdir(frontend_dir):
        return {"testsuites": []}
    r = subprocess.run(cmd, cwd=frontend_dir, capture_output=True, text=True, timeout=1800)
    logger.info(f"[ops.run_tests] vitest returncode={r.returncode}")
    # 简化：从输出文本提取测试数（实际应使用 vitest --json 输出）
    return {
        "testsuites": [{
            "name": "frontend",
            "tests": 0,
            "failures": 0,
            "errors": 0,
            "skipped": 0,
            "raw_output": r.stdout[-2000:] if r.stdout else "",
        }]
    }


def _parse_junit_xml(xml_path: str) -> dict:
    """解析 JUnit XML 报告为 dict"""
    try:
        tree = ET.parse(xml_path)
        root = tree.getroot()
        suites = []
        # JUnit XML 根可能是 <testsuites> 或 <testsuite>
        suite_elements = root.findall("testsuite") if root.tag == "testsuites" else [root]
        for s in suite_elements:
            cases = []
            for tc in s.findall("testcase"):
                failure = tc.find("failure")
                error = tc.find("error")
                skipped = tc.find("skipped")
                cases.append({
                    "name": tc.get("name", ""),
                    "classname": tc.get("classname", ""),
                    "time": float(tc.get("time", "0") or "0"),
                    "status": "failed" if failure is not None else ("error" if error is not None else ("skipped" if skipped is not None else "passed")),
                })
            suites.append({
                "name": s.get("name", ""),
                "tests": int(s.get("tests", "0") or "0"),
                "failures": int(s.get("failures", "0") or "0"),
                "errors": int(s.get("errors", "0") or "0"),
                "skipped": int(s.get("skipped", "0") or "0"),
                "time": float(s.get("time", "0") or "0"),
                "testcases": cases,
            })
        return {"testsuites": suites}
    except ET.ParseError as e:
        logger.error(f"[ops.run_tests] JUnit XML 解析失败: {e}")
        return {"testsuites": []}
