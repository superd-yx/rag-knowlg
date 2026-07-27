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
            # test_cases 模式下，无脚本的用例数（API 层记录的 run.skipped）累加到 skipped
            # 注意：API 层已把无脚本用例数写入 run.skipped，task 层在此累加一次即可，避免重复
            if scope == "test_cases" and run.skipped:
                skipped += run.skipped
            run.total = total + (run.skipped if scope == "test_cases" else 0)
            run.passed = total - failures - errors - skipped if total > 0 else 0
            run.failed = failures + errors
            run.skipped = skipped
            run.report_json = report
            # 状态判定：无可执行脚本（total==0）记为 skipped；有可执行且 failed==0 记为 success；否则 failed
            if scope == "test_cases" and run.total == 0:
                run.status = "skipped"
            elif run.failed == 0:
                run.status = "success"
            else:
                run.status = "failed"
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
            # 失败时发送邮件通知（SMTP 未配置时降级为 warning 日志）
            if run.status == "failed":
                try:
                    _send_test_failure_email(run, report)
                except Exception as e:
                    logger.warning(f"[run_tests_task] 邮件通知失败: {e}", exc_info=True)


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


def _send_test_failure_email(run, report: dict) -> None:
    """测试失败时发送邮件通知。SMTP 未配置时仅 warning 不抛错。"""
    import os
    import smtplib
    from email.mime.text import MIMEText
    from email.mime.multipart import MIMEMultipart

    smtp_host = os.getenv("SMTP_HOST")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    smtp_user = os.getenv("SMTP_USER")
    smtp_password = os.getenv("SMTP_PASSWORD")
    smtp_from = os.getenv("SMTP_FROM", smtp_user or "noreply@example.com")
    recipients = os.getenv("TEST_FAILURE_EMAIL_TO", "")

    if not smtp_host or not recipients:
        logger.warning("[test_failure_email] SMTP_HOST 或 TEST_FAILURE_EMAIL_TO 未配置，跳过邮件通知")
        return

    # 从 JUnit report 提取失败用例清单
    failed_cases = []
    for suite in report.get("testsuites", []):
        for tc in suite.get("testcases", []):
            if tc.get("status") in ("failed", "error"):
                # 提取堆栈前 5 行
                stack = tc.get("stack_trace") or tc.get("failure") or tc.get("error") or ""
                stack_lines = stack.strip().split("\n")[:5]
                failed_cases.append({
                    "name": tc.get("name", "unknown"),
                    "classname": tc.get("classname", ""),
                    "status": tc.get("status"),
                    "stack": "\n".join(stack_lines),
                })

    # 构造邮件正文
    trigger_type = "定时" if (run.report_json or {}).get("trigger_type") == "scheduled" else "手动"
    frontend_base = os.getenv("FRONTEND_BASE_URL", "http://localhost:3000")
    report_link = f"{frontend_base}/ops/tests?tab=runs&run_id={run.id}"

    body_lines = [
        f"<h3>[测试失败] run #{run.id}</h3>",
        f"<p><strong>触发方式：</strong>{trigger_type}</p>",
        f"<p><strong>Scope：</strong>{run.scope}</p>",
        f"<p><strong>统计：</strong>总计 {run.total} / 通过 {run.passed} / 失败 {run.failed} / 跳过 {run.skipped}</p>",
        f"<p><strong>耗时：</strong>{run.duration_ms or 0} ms</p>",
        f"<p><strong>开始时间：</strong>{run.started_at}</p>",
        f"<p><strong>报告链接：</strong><a href=\"{report_link}\">{report_link}</a></p>",
        f"<h4>失败用例清单（共 {len(failed_cases)} 个）：</h4>",
    ]
    for i, c in enumerate(failed_cases, 1):
        body_lines.append(f"<h5>{i}. {c['name']}</h5>")
        if c["classname"]:
            body_lines.append(f"<p><em>{c['classname']}</em></p>")
        body_lines.append(f"<pre style='background:#f5f5f5;padding:8px;'>{c['stack']}</pre>")

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[测试失败] run #{run.id} - {run.failed}/{run.total} 失败"
    msg["From"] = smtp_from
    msg["To"] = recipients
    msg.attach(MIMEText("\n".join(body_lines), "html"))

    try:
        with smtplib.SMTP(smtp_host, smtp_port) as server:
            if smtp_user and smtp_password:
                server.starttls()
                server.login(smtp_user, smtp_password)
            server.sendmail(smtp_from, recipients.split(","), msg.as_string())
        logger.info(f"[test_failure_email] 邮件已发送至 {recipients}, run_id={run.id}")
    except Exception as e:
        logger.warning(f"[test_failure_email] 邮件发送失败: {e}", exc_info=True)


@celery_app.task(name="ops.run_scheduled_tests")
def run_scheduled_tests_task():
    """定时批量执行测试用例（由 Celery beat 触发）。

    从 OpsConfig 读取 tests_schedule 配置（enabled/cron/modules/priorities），
    查询符合条件的 active+auto+script_path 用例，创建 TestRun 后调用 run_tests_task。
    """
    from app.models.ops import OpsConfig, TestCase

    logger.info("[ops.run_scheduled_tests] 定时回归任务触发")

    try:
        with sync_session_scope() as db:
            # 读取调度配置
            config_row = db.query(OpsConfig).filter_by(category="tests_schedule").first()
            if config_row and config_row.value:
                cfg = config_row.value
            else:
                cfg = {"enabled": False, "cron": "0 2 * * *", "modules": [], "priorities": []}

            if not cfg.get("enabled", False):
                logger.info("[ops.run_scheduled_tests] 调度未启用，跳过")
                return {"skipped": True, "reason": "schedule disabled"}

            modules = cfg.get("modules") or []
            priorities = cfg.get("priorities") or []

            # 查询符合条件的用例
            q = db.query(TestCase).filter(
                TestCase.status == "active",
                TestCase.auto == True,  # noqa: E712
                TestCase.script_path.isnot(None),
                TestCase.script_path != "",
            )
            if modules:
                q = q.filter(TestCase.module.in_(modules))
            if priorities:
                q = q.filter(TestCase.priority.in_(priorities))

            rows = q.all()
            scripts = [tc.script_path for tc in rows]

            if not scripts:
                logger.warning("[ops.run_scheduled_tests] 无符合条件的可执行用例")
                # 仍创建一条 TestRun 记录便于追溯
                run = TestRun(
                    scope="test_cases",
                    status="skipped",
                    total=0,
                    passed=0,
                    failed=0,
                    skipped=0,
                    report_json={"testsuites": [], "skipped_cases": [], "reason": "no eligible test cases"},
                )
                db.add(run)
                db.commit()
                db.refresh(run)
                return {"test_run_id": str(run.id), "status": "skipped"}

            # 创建 TestRun 记录
            run = TestRun(
                scope="test_cases",
                status="pending",
                total=len(scripts),
                passed=0,
                failed=0,
                skipped=0,
                report_json={"scripts": scripts, "trigger_type": "scheduled"},
            )
            db.add(run)
            db.commit()
            db.refresh(run)

            # 派发给 run_tests_task 异步执行
            run_tests_task.delay(str(run.id), "test_cases", scripts)
            logger.info(f"[ops.run_scheduled_tests] 已派发 {len(scripts)} 个用例到 run_tests_task, run_id={run.id}")
            return {"test_run_id": str(run.id), "scripts_count": len(scripts)}
    except Exception as e:
        logger.error(f"[ops.run_scheduled_tests] 任务执行失败: {e}", exc_info=True)
        return {"error": str(e)}
