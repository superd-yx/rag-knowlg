"""信创环境核心功能自动化回归脚本（Task 10 = P1-07 信创适配）

覆盖链路：健康检查 → 登录 → 知识库列表 → 知识上传(异步解析) →
三路检索问答(SSE) → 审批流转(提交/通过) → 审计追溯 → QA 记录查询。

用法（本环境 / 信创环境通用，仅依赖 Python 标准库）:
    py scripts/regression_core.py
    # 指定环境（信创环境接入网关地址后）:
    set REGRESSION_BASE=http://<host>:<port>/api/v1   # Windows
    export REGRESSION_BASE=http://<host>:<port>/api/v1 # Linux
    py scripts/regression_core.py

退出码：全部 PASS = 0；任一 FAIL = 1（供 CI / 信创验收流水线使用）。
"""
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = os.environ.get("REGRESSION_BASE", "http://localhost/api/v1").rstrip("/")
ADMIN_USER = os.environ.get("REGRESSION_ADMIN_USER", "admin")
ADMIN_PASS = os.environ.get("REGRESSION_ADMIN_PASS", "admin123")
# SSE 问答超时（秒）：CPU 推理环境较慢，放宽到 5 分钟
CHAT_TIMEOUT = int(os.environ.get("REGRESSION_CHAT_TIMEOUT", "300"))
# 上传解析任务轮询超时（秒）
UPLOAD_TIMEOUT = int(os.environ.get("REGRESSION_UPLOAD_TIMEOUT", "240"))

_results: list = []  # (name, passed, extra)


def call(method, path, headers=None, body=None, timeout=60):
    """JSON 请求，返回 (status, parsed_json)"""
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode() or "{}")
        except Exception:
            return e.code, raw


def call_stream(path, headers=None, body=None, timeout=CHAT_TIMEOUT):
    """发送 SSE 流式请求，返回 (status, events)。events = [(event_name, payload_dict)...]"""
    data = json.dumps(body).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    events = []
    status = 0
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status = r.status
            buf = ""
            while True:
                chunk = r.read(4096)
                if not chunk:
                    break
                buf += chunk.decode("utf-8", errors="replace")
                while "\n\n" in buf:
                    block, buf = buf.split("\n\n", 1)
                    evt, payload = None, None
                    for line in block.splitlines():
                        if line.startswith("event: "):
                            evt = line[len("event: "):].strip()
                        elif line.startswith("data: "):
                            try:
                                payload = json.loads(line[len("data: "):])
                            except Exception:
                                payload = None
                    if evt:
                        events.append((evt, payload))
    except urllib.error.HTTPError as e:
        status = e.code
    except Exception as e:
        return status, events
    return status, events


def multipart_call(path, headers, fields, filename, content, content_type="text/plain", timeout=60):
    """multipart/form-data 上传（等价 curl -F file=@x -F k=v）"""
    boundary = "----RegressionCoreBoundary7MA4YWxkTrZu0gW"
    parts = []
    for k, v in fields.items():
        parts.append(
            f"--{boundary}\r\nContent-Disposition: form-data; name=\"{k}\"\r\n\r\n{v}\r\n"
        )
    parts.append(
        f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
        f"filename=\"{filename}\"\r\nContent-Type: {content_type}\r\n\r\n"
    )
    body = ("".join(parts)).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(BASE + path, data=body, method="POST")
    req.add_header("Content-Type", f"multipart/form-data; boundary={boundary}")
    for k, v in (headers or {}).items():
        req.add_header(k, v)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
            return r.status, json.loads(raw.decode() or "{}")
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            return e.code, json.loads(raw.decode() or "{}")
        except Exception:
            return e.code, raw


def record(name, passed, extra=""):
    _results.append((name, bool(passed), extra))
    print(f"[{'PASS' if passed else 'FAIL'}] {name} {extra}")


def data_of(d, key=None):
    """容错取 data 字段"""
    d = d.get("data") if isinstance(d, dict) else None
    if key and isinstance(d, dict):
        return d.get(key)
    return d


# ======================================================================
# 1. 健康检查
# ======================================================================
health_base = BASE.replace("/api/v1", "/api")
try:
    with urllib.request.urlopen(health_base + "/health", timeout=10) as r:
        code = r.status
except Exception:
    code = 0
record("健康检查 GET /api/health", code == 200, f"({code})")
if code != 200:
    print("\n健康检查失败，可能网关/后端未就绪，终止。")
    sys.exit(1)

# ======================================================================
# 2. 登录
# ======================================================================
code, d = call("POST", "/auth/login", body={"username": ADMIN_USER, "password": ADMIN_PASS})
token = None
if code == 200:
    token = (d.get("data") or {}).get("access_token") or d.get("access_token")
record("登录 admin", code == 200 and bool(token), f"({code})")
if not token:
    print("\n登录失败，终止。")
    sys.exit(1)
h = {"Authorization": f"Bearer {token}"}

# ======================================================================
# 3. 知识库列表
# ======================================================================
code, d = call("GET", "/knowledge/bases?page=1&page_size=5", headers=h)
record("知识库列表 GET /knowledge/bases", code == 200, f"({code})")

# ======================================================================
# 4. 知识上传（建库 → multipart 上传 → 轮询异步解析 → 条目完成）
# ======================================================================
kb_id, item_id, upload_ok = None, None, False
code, d = call("POST", "/knowledge/bases", headers=h,
               body={"name": f"信创回归-KB-{int(time.time())}", "description": "regression_core 自动创建"})
if code == 200:
    kb_id = data_of(d, "id")
record("创建知识库 POST /knowledge/bases", code == 200 and bool(kb_id), f"({code})")

if kb_id:
    demo_text = (
        "设备维护规程：数控机床每日开机后需执行主轴预热程序，预热温度 35℃ 保持 5 分钟；"
        "每 500 小时更换一次润滑油，每 2000 小时进行主轴精度校准。"
        "安全操作规范：操作人员必须佩戴防护眼镜与防砸鞋，设备运行时禁止伸手进入加工区域。"
        "质量管理标准：注塑件出模后需静置冷却 30 分钟，再进行尺寸抽检，抽检比例不低于 5%。"
    ).encode("utf-8")
    filename = f"xinchuang_regression_{int(time.time())}.txt"
    code, d = multipart_call(
        f"/knowledge/bases/{kb_id}/upload", h,
        fields={"classification": "internal"},
        filename=filename, content=demo_text,
    )
    task_id, item_id = None, None
    if code == 200:
        task_id = data_of(d, "task_id")
        item_id = data_of(d, "knowledge_item_id")
    record("上传文档 POST /knowledge/bases/{id}/upload", code == 200 and bool(task_id), f"({code})")

    if task_id:
        deadline = time.time() + UPLOAD_TIMEOUT
        while time.time() < deadline:
            c2, d2 = call("GET", f"/knowledge/upload-status/{task_id}", headers=h)
            st = (data_of(d2) or {}).get("status") if isinstance(data_of(d2), dict) else None
            if st in ("SUCCESS",):
                upload_ok = True
                break
            if st == "FAILURE":
                break
            time.sleep(5)
        record("上传异步解析 SUCCESS", upload_ok, f"(task={st})")

    if upload_ok and item_id:
        # 等待条目状态推进到终态 indexed（解析 parsed → 向量化 indexed；approved 为审批通过态）
        deadline = time.time() + 120
        while time.time() < deadline:
            c3, d3 = call("GET", f"/knowledge/items/{item_id}", headers=h)
            it = data_of(d3)
            if isinstance(it, dict) and it.get("status") in ("indexed", "approved", "completed"):
                break
            time.sleep(5)
        it = data_of(d3) if isinstance(data_of(d3), dict) else {}
        done = it.get("status") in ("indexed", "approved", "completed")
        record("知识条目解析向量化完成", done,
               f"(item_id={item_id}, status={it.get('status')})")
    else:
        record("知识条目解析向量化完成", False, "(无 task_id/item_id)")

# ======================================================================
# 5. 三路检索问答（建会话 → SSE 发送问题 → 校验 done 事件与来源）
# ======================================================================
chat_ok = False
session_id = None
code, d = call("POST", "/chat/sessions", headers=h, body={"title": "信创回归会话"})
if code == 200:
    session_id = data_of(d, "session_id") or data_of(d, "id")
record("创建会话 POST /chat/sessions", code == 200 and bool(session_id), f"({code})")

if session_id:
    question = "数控机床主轴预热温度是多少？"
    status, events = call_stream(f"/chat/sessions/{session_id}/messages", headers=h,
                                 body={"content": question})
    done_evt = next((p for e, p in events if e == "done"), None)
    token_evt = next((p for e, p in events if e == "token" and p and p.get("content")), None)
    sources = (done_evt or {}).get("sources") if isinstance(done_evt, dict) else None
    if status == 200 and done_evt is not None and token_evt is not None:
        chat_ok = True
    record("三路检索问答 SSE（登录→会话→检索→生成→done）",
           status == 200 and chat_ok, f"(status={status}, events={len(events)}, sources={len(sources or [])})")
    if not chat_ok:
        print("  说明：若事件流未产出 token/done，请确认 Ollama/国产模型端点已就绪（LLM_BASE_URL）。")

# ======================================================================
# 6. 审批流转（建草稿条目 → 提交审批 → 待办可见 → 通过）
# ======================================================================
approval_ok = False
if kb_id:
    draft_id = None
    code, d = call("POST", "/knowledge/items", headers=h, body={
        "kb_id": kb_id,
        "title": f"信创回归-审批草稿-{int(time.time())}",
        "content": "这是一份用于信创回归验证的审批草稿内容，长度足够通过自动审核检查项。",
        "content_type": "manual",
    })
    if code == 200:
        draft_id = data_of(d, "id")
    record("创建草稿条目 POST /knowledge/items", code == 200 and bool(draft_id), f"({code})")

    if draft_id:
        code, d = call("POST", f"/approval/submit/{draft_id}", headers=h)
        req_id = data_of(d, "request_id")
        record("提交审批 POST /approval/submit/{item_id}", code == 200 and bool(req_id), f"({code})")

        if req_id:
            code, d = call("GET", "/approval/pending?page=1&page_size=20", headers=h)
            pend = (data_of(d) or {}).get("items") or []
            visible = any(str(x.get("id")) == req_id for x in pend)
            record("待办审批列表可见 GET /approval/pending", code == 200 and visible, f"({code}, in_list={visible})")

            code, d = call("POST", f"/approval/{req_id}/approve", headers=h, body={"comment": "信创回归通过"})
            approval_ok = code == 200
            record("审批通过 POST /approval/{id}/approve", approval_ok, f"({code})")
    else:
        record("提交审批 POST /approval/submit/{item_id}", False, "(无草稿条目)")

# ======================================================================
# 7. 审计追溯（审计日志查询）
# ======================================================================
code, d = call("GET", "/admin/audit-logs?page=1&page_size=10", headers=h)
audit_items = (data_of(d) or {}).get("items") or []
record("审计日志追溯 GET /admin/audit-logs", code == 200, f"({code}, items={len(audit_items)})")

# ======================================================================
# 8. QA 记录查询（问答级推理链审计）
# ======================================================================
code, d = call("GET", "/analytics/qa-records?page=1&page_size=10", headers=h)
qa_items = (data_of(d) or {}).get("items") or []
record("QA 记录查询 GET /analytics/qa-records", code == 200, f"({code}, items={len(qa_items)})")
if qa_items:
    rid = qa_items[0].get("id")
    code2, d2 = call("GET", f"/analytics/qa-records/{rid}", headers=h)
    record("QA 记录详情回溯 GET /analytics/qa-records/{id}", code2 == 200, f"({code2})")

# ======================================================================
# 汇总
# ======================================================================
print("\n" + "=" * 60)
print("信创核心功能回归清单")
print("=" * 60)
failed = 0
for name, passed, extra in _results:
    print(f"  [{'PASS' if passed else 'FAIL'}] {name}")
    if not passed:
        failed += 1
print("-" * 60)
print(f"总计: {len(_results) - failed}/{len(_results)} 通过, {failed} 失败")
if failed:
    print("结论: REGRESSION FAILED")
    sys.exit(1)
print("结论: REGRESSION PASSED")
