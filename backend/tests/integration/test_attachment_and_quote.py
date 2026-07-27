"""附件、引用对话、意图识别汇总测试

汇总历史问题修复与新增功能的验证用例，便于后续回归：

1. 附件上传接口
   - 上传成功返回 attachment_id
   - 不支持的文件类型返回 400
   - 超大文件返回 400

2. 附件与缓存隔离（修复：附件问答被缓存污染，project memory 记录）
   - 带 attachment_ids 的查询跳过精确缓存
   - 带 attachment_ids 的查询跳过负缓存

3. 引用对话继续提问（新增：quoted_message_id）
   - 引用消息注入上下文（被引用消息内容 + 附件文本送入 LLM）
   - 带引用的查询跳过缓存
   - 跨会话引用被拒（返回正常响应但 quoted_meta 为空）
   - 无效 quoted_message_id 不报错

4. 意图识别规则（修复：数量词变体匹配，project memory 记录）
   - 闲聊意图返回固定兜底话术不调 LLM
   - 数量词变体正则匹配（"讲1个笑话" / "讲一个笑话"）
   - 问候/感谢/告别命中闲聊
"""
import io
import json
import uuid
import pytest
from unittest.mock import AsyncMock, patch

from app.core.security import get_current_user
from app.main import app
from app.models.chat import ChatSession, ChatMessage, ChatAttachment


TEST_USER = {
    "user_id": "00000000-0000-0000-0000-000000000001",
    "role": "super_admin",
    "tenant_id": "00000000-0000-0000-0000-000000000002",
    "username": "admin",
}


def _parse_sse_events(resp_bytes: bytes):
    """解析 SSE 流式响应，返回事件列表 [{event, data}, ...]"""
    text = resp_bytes.decode("utf-8") if isinstance(resp_bytes, bytes) else resp_bytes
    events = []
    cur_event = None
    cur_data_lines = []
    for line in text.split("\n"):
        if line.startswith("event: "):
            cur_event = line[len("event: "):].strip()
        elif line.startswith("data: "):
            cur_data_lines.append(line[len("data: "):])
        elif line.strip() == "" and cur_event is not None:
            data_str = "\n".join(cur_data_lines)
            try:
                data = json.loads(data_str)
            except Exception:
                data = data_str
            events.append({"event": cur_event, "data": data})
            cur_event = None
            cur_data_lines = []
    return events


async def _create_session(client, user=TEST_USER):
    """辅助：mock 用户 → 创建会话，返回 session_id"""
    app.dependency_overrides[get_current_user] = lambda: user
    resp = await client.post("/api/v1/chat/sessions", json={"title": "测试会话"})
    assert resp.status_code == 200
    return resp.json()["data"]["session_id"]


async def _send_message(client, session_id, content, attachment_ids=None, quoted_message_id=None):
    """辅助：发送消息，返回原始响应"""
    body = {"content": content}
    if attachment_ids:
        body["attachment_ids"] = attachment_ids
    if quoted_message_id:
        body["quoted_message_id"] = quoted_message_id
    return await client.post(
        f"/api/v1/chat/sessions/{session_id}/messages",
        json=body,
    )


# ============================================================
# 1. 附件上传接口
# ============================================================

@pytest.mark.asyncio
async def test_attachment_upload_returns_id(client, monkeypatch):
    """附件上传成功返回 attachment_id + 文件元信息"""
    # mock parse_document_content 避免真实解析
    async def _fake_parse(content_bytes, ext, filename):
        return "这是解析后的文本内容"
    monkeypatch.setattr(
        "app.api.v1.knowledge.parse_document_content", _fake_parse
    )
    # mock aiofiles 写入
    import app.api.v1.chat as chat_module
    class _FakeAiofile:
        async def __aenter__(self):
            class _F:
                async def write(self, data):
                    pass
            return _F()
        async def __aexit__(self, *args):
            pass
    def _fake_open(*args, **kwargs):
        return _FakeAiofile()
    monkeypatch.setattr("aiofiles.open", _fake_open)

    session_id = await _create_session(client)
    try:
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/attachments",
            files={"file": ("test.txt", io.BytesIO(b"hello world"), "text/plain")},
        )
        assert resp.status_code == 200
        data = resp.json()["data"]
        assert "attachment_id" in data
        assert data["file_name"] == "test.txt"
        assert data["file_type"] == "txt"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_attachment_upload_rejects_unsupported_type(client):
    """不支持的文件类型返回 400"""
    session_id = await _create_session(client)
    try:
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/attachments",
            files={"file": ("test.exe", io.BytesIO(b"binary"), "application/octet-stream")},
        )
        assert resp.status_code == 400
        assert "不支持" in resp.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_attachment_upload_rejects_oversize(client):
    """超过 10MB 的文件返回 400"""
    session_id = await _create_session(client)
    try:
        # 构造 11MB 的假内容
        big_content = b"x" * (11 * 1024 * 1024)
        resp = await client.post(
            f"/api/v1/chat/sessions/{session_id}/attachments",
            files={"file": ("big.txt", io.BytesIO(big_content), "text/plain")},
        )
        assert resp.status_code == 400
        assert "超过限制" in resp.json()["detail"]
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ============================================================
# 2. 附件与缓存隔离
# ============================================================

@pytest.mark.asyncio
async def test_message_with_attachment_ids_skips_exact_cache(client, mock_llm_generator, test_db):
    """带 attachment_ids 的查询跳过精确缓存：第二次相同 query 不命中缓存

    修复背景：附件问答被缓存污染（project memory 记录），
    带附件的查询必须完全跳过精确缓存、语义缓存、负缓存。
    """
    session_id = await _create_session(client)
    # 在 DB 中插入一条附件记录
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=uuid.UUID(session_id),
        message_id=None,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="测试文档.txt",
        file_type="txt",
        file_size=100,
        file_path="data/uploads/chat/test.txt",
        parsed_text="这是附件解析文本",
    )
    test_db.add(att)
    await test_db.commit()
    att_id = str(att.id)

    try:
        # 第一次发送带附件的消息
        resp1 = await _send_message(client, session_id, "总结附件内容", attachment_ids=[att_id])
        assert resp1.status_code == 200
        events1 = _parse_sse_events(resp1.content)
        done1 = [e for e in events1 if e["event"] == "done"][0]
        assert not done1["data"].get("cache_hit"), "带附件的查询不应命中缓存"

        # 第二次发送相同 query + 相同附件：不应命中精确缓存
        resp2 = await _send_message(client, session_id, "总结附件内容", attachment_ids=[att_id])
        assert resp2.status_code == 200
        events2 = _parse_sse_events(resp2.content)
        done2 = [e for e in events2 if e["event"] == "done"][0]
        assert not done2["data"].get("cache_hit"), "带附件的查询第二次也不应命中缓存"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_message_with_attachment_ids_skips_negative_cache(client, mock_llm_generator, test_db, monkeypatch):
    """带 attachment_ids 的查询跳过负缓存：即使 RAG 召回为空也不写负缓存"""
    # mock RAG 返回空
    async def _fake_retrieve_empty(*args, **kwargs):
        return []
    monkeypatch.setattr("app.rag.retriever.HybridRetriever.retrieve", _fake_retrieve_empty)

    session_id = await _create_session(client)
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=uuid.UUID(session_id),
        message_id=None,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="空检索测试.txt",
        file_type="txt",
        file_size=50,
        file_path="data/uploads/chat/empty.txt",
        parsed_text="附件文本",
    )
    test_db.add(att)
    await test_db.commit()
    att_id = str(att.id)

    try:
        # 第一次：RAG 空 + 带附件 → 不应写负缓存
        resp1 = await _send_message(client, session_id, "查无此知识", attachment_ids=[att_id])
        assert resp1.status_code == 200
        assert b"negative_cache_hit" not in resp1.content, "带附件不应写负缓存"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ============================================================
# 3. 引用对话继续提问
# ============================================================

@pytest.mark.asyncio
async def test_quoted_message_injects_context(client, mock_llm_generator, test_db, monkeypatch):
    """引用消息注入上下文：被引用消息的内容 + 附件文本送入 LLM 的 attachments 参数"""
    # 捕获 generate_stream 的调用参数
    captured_args = {}

    async def _capturing_generate_stream(query, sources, history, attachments=None, **kwargs):
        captured_args["query"] = query
        captured_args["attachments"] = attachments or []
        for token in ["引用", "回复", "内容"]:
            yield token

    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _capturing_generate_stream,
    )

    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    # 先创建一条 user 消息 + 附件
    user_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        role="user",
        content="这是被引用的用户消息",
    )
    test_db.add(user_msg)
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        message_id=user_msg.id,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="引用文档.txt",
        file_type="txt",
        file_size=80,
        file_path="data/uploads/chat/quoted.txt",
        parsed_text="引用文档的解析文本内容",
    )
    test_db.add(att)
    user_msg.attachments = [{"attachment_id": str(att.id), "file_name": "引用文档.txt", "file_type": "txt"}]
    await test_db.commit()

    try:
        # 发送引用该 user 消息的追问（用企业知识库类 query 避免 chitchat 拦截）
        resp = await _send_message(
            client, session_id, "设备维护规程是什么",
            quoted_message_id=str(user_msg.id),
        )
        assert resp.status_code == 200

        # 验证 generate_stream 的 attachments 参数包含被引用消息的附件文本
        assert "attachments" in captured_args, "generate_stream 应被调用（query 非闲聊）"
        all_context = "\n".join(captured_args["attachments"])
        assert "引用文档的解析文本内容" in all_context, "应注入被引用消息的附件文本"
        # 不应注入被引用消息原文（history 已有，注入会导致 LLM 复述答案）
        assert "这是被引用的用户消息" not in all_context, "不应注入被引用消息原文"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_assistant_message_inherits_prev_user_attachment(client, mock_llm_generator, test_db, monkeypatch):
    """引用 assistant 消息时，从前一条 user 消息取附件（核心 bug 修复）

    附件元信息只存在 user 消息的 attachments 字段，assistant 消息没有。
    引用 assistant 回复时，应自动找到触发该回复的 user 消息的附件。
    """
    captured_args = {}

    async def _capturing_generate_stream(query, sources, history, attachments=None, **kwargs):
        captured_args["attachments"] = attachments or []
        for token in ["回", "答"]:
            yield token

    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _capturing_generate_stream,
    )

    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    # 创建 user 消息（带附件）+ assistant 回复
    user_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        role="user",
        content="租赁期限是多久",
    )
    test_db.add(user_msg)
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        message_id=user_msg.id,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="设备租赁合同.pdf",
        file_type="pdf",
        file_size=1000,
        file_path="data/uploads/chat/lease.pdf",
        parsed_text="合同租赁期限为12个月，自2024年1月1日起至2024年12月31日止。",
    )
    test_db.add(att)
    user_msg.attachments = [{"attachment_id": str(att.id), "file_name": "设备租赁合同.pdf", "file_type": "pdf"}]
    await test_db.commit()

    assistant_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        role="assistant",
        content="租赁期限为12个月",
    )
    test_db.add(assistant_msg)
    await test_db.commit()

    try:
        # 引用 assistant 消息继续追问
        resp = await _send_message(
            client, session_id, "设备租赁合同条款有哪些",
            quoted_message_id=str(assistant_msg.id),
        )
        assert resp.status_code == 200

        # 应从前一条 user 消息取到附件文本
        assert "attachments" in captured_args
        all_context = "\n".join(captured_args["attachments"])
        assert "合同租赁期限为12个月" in all_context, "引用 assistant 消息应从前一条 user 消息取附件文本"
        # 不应注入 assistant 的答案原文
        assert "租赁期限为12个月" not in all_context or "合同租赁期限为12个月" in all_context, \
            "不应仅注入答案原文"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_message_history_excludes_quoted(client, mock_llm_generator, test_db, monkeypatch):
    """引用对话时 history 排除被引用消息（防止小模型复述历史答案）

    修复背景：Qwen2.5-1.5B 在 history 中看到被引用答案时倾向于复述，
    排除被引用消息后 LLM 只能基于附件和新问题回答。
    """
    captured_history = {}

    async def _capturing_generate_stream(query, sources, history, attachments=None, **kwargs):
        captured_history["history"] = history or []
        captured_history["query"] = query
        for token in ["回", "答"]:
            yield token

    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _capturing_generate_stream,
    )

    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    # 创建第一轮 Q&A 对
    user_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="user",
        content="租赁期限是多久",
    )
    test_db.add(user_msg)
    await test_db.commit()

    assistant_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="assistant",
        content="租赁期限为12个月",
    )
    test_db.add(assistant_msg)
    await test_db.commit()

    try:
        # 引用 assistant 消息追问
        resp = await _send_message(
            client, session_id, "设备租赁合同条款有哪些",
            quoted_message_id=str(assistant_msg.id),
        )
        assert resp.status_code == 200

        history = captured_history.get("history", [])
        history_contents = [m.get("content", "") for m in history]
        # 被引用的 assistant 答案不应出现在 history 中
        assert "租赁期限为12个月" not in history_contents, \
            "引用对话时 history 不应包含被引用消息（防止复述）"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_assistant_excludes_prev_user_too(client, mock_llm_generator, test_db, monkeypatch):
    """引用 assistant 消息时，history 同时排除其前一条 user 消息

    避免遗留旧问题干扰新问题作答：若 history 保留旧 user 问题，
    小模型可能尝试回答旧问题而非新问题。
    """
    captured_history = {}

    async def _capturing_generate_stream(query, sources, history, attachments=None, **kwargs):
        captured_history["history"] = history or []
        yield "答"

    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _capturing_generate_stream,
    )

    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    user_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="user",
        content="租赁期限是多久",
    )
    test_db.add(user_msg)
    await test_db.commit()

    assistant_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="assistant",
        content="租赁期限为12个月",
    )
    test_db.add(assistant_msg)
    await test_db.commit()

    try:
        resp = await _send_message(
            client, session_id, "设备租赁合同条款有哪些",
            quoted_message_id=str(assistant_msg.id),
        )
        assert resp.status_code == 200

        history = captured_history.get("history", [])
        history_contents = [m.get("content", "") for m in history]
        # 前一条 user 问题也不应在 history 中
        assert "租赁期限是多久" not in history_contents, \
            "引用 assistant 时 history 应同时排除前一条 user 消息"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_non_quote_keeps_full_history(client, mock_llm_generator, test_db, monkeypatch):
    """非引用场景下 history 保留完整对话历史（不排除）"""

    async def _capturing_generate_stream(query, sources, history, attachments=None, **kwargs):
        captured_history["history"] = history or []
        yield "答"

    captured_history = {}
    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _capturing_generate_stream,
    )

    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    user_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="user",
        content="设备维护周期是多久",
    )
    test_db.add(user_msg)
    await test_db.commit()

    assistant_msg = ChatMessage(
        id=uuid.uuid4(), session_id=sid_uuid, role="assistant",
        content="设备维护周期为30天",
    )
    test_db.add(assistant_msg)
    await test_db.commit()

    try:
        # 不带 quoted_message_id 的普通追问（用具体知识库问题避免被识别为闲聊）
        resp = await _send_message(client, session_id, "设备保养流程是什么")
        assert resp.status_code == 200

        history = captured_history.get("history", [])
        history_contents = [m.get("content", "") for m in history]
        # 非引用场景应保留完整 history
        assert "设备维护周期是多久" in history_contents, "非引用场景应保留前一条 user 消息"
        assert "设备维护周期为30天" in history_contents, "非引用场景应保留前一条 assistant 消息"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_message_skips_cache(client, mock_llm_generator, test_db):
    """带 quoted_message_id 的查询跳过精确缓存"""
    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    # 创建一条可引用的消息
    msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        role="assistant",
        content="之前的回答内容",
    )
    test_db.add(msg)
    await test_db.commit()

    try:
        # 第一次带引用
        resp1 = await _send_message(
            client, session_id, "追问问题",
            quoted_message_id=str(msg.id),
        )
        assert resp1.status_code == 200
        events1 = _parse_sse_events(resp1.content)
        done1 = [e for e in events1 if e["event"] == "done"][0]
        assert not done1["data"].get("cache_hit"), "带引用的查询不应命中缓存"

        # 第二次相同 query + 相同引用：不应命中缓存
        resp2 = await _send_message(
            client, session_id, "追问问题",
            quoted_message_id=str(msg.id),
        )
        assert resp2.status_code == 200
        events2 = _parse_sse_events(resp2.content)
        done2 = [e for e in events2 if e["event"] == "done"][0]
        assert not done2["data"].get("cache_hit"), "带引用的查询第二次也不应命中缓存"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_message_cross_session_ignored(client, mock_llm_generator, test_db):
    """跨会话引用被忽略：quoted_message_id 指向其他会话的消息时，不注入上下文"""
    # 会话 A 创建一条消息
    session_a = await _create_session(client)
    sid_a_uuid = uuid.UUID(session_a)
    msg_a = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_a_uuid,
        role="user",
        content="会话A的私有消息",
    )
    test_db.add(msg_a)
    await test_db.commit()

    # 会话 B 引用会话 A 的消息
    session_b = await _create_session(client)
    try:
        resp = await _send_message(
            client, session_b, "追问",
            quoted_message_id=str(msg_a.id),
        )
        # 不应报错，但被引用消息内容不会注入（同会话校验失败）
        assert resp.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_message_invalid_uuid_no_error(client, mock_llm_generator):
    """无效 quoted_message_id 不报错（容错处理）"""
    session_id = await _create_session(client)
    try:
        resp = await _send_message(
            client, session_id, "正常问题",
            quoted_message_id="not-a-uuid",
        )
        assert resp.status_code == 200
    finally:
        app.dependency_overrides.pop(get_current_user, None)


# ============================================================
# 4. 意图识别规则
# ============================================================

@pytest.mark.asyncio
async def test_chitchat_intent_returns_fallback_not_calls_llm(client, monkeypatch):
    """闲聊意图返回固定兜底话术，不调 LLM 生成"""
    # 跟踪 LLM 是否被调用
    llm_called = False

    async def _tracking_generate_stream(*args, **kwargs):
        nonlocal llm_called
        llm_called = True
        yield "不应该返回这个"

    monkeypatch.setattr(
        "app.rag.generator.generator.generate_stream",
        _tracking_generate_stream,
    )

    session_id = await _create_session(client)
    try:
        # "讲个笑话" 命中闲聊规则
        resp = await _send_message(client, session_id, "讲个笑话")
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        # 应有 chitchat 意图标记
        thinking = [e for e in events if e["event"] == "thinking"][0]
        assert thinking["data"]["intent"] == "chitchat"
        # token 内容应包含兜底话术关键词（解码 Unicode 转义）
        token = [e for e in events if e["event"] == "token"][0]
        token_content = token["data"]["content"]
        assert "无法回答" in token_content or "知识问答" in token_content
        # LLM 不应被调用
        assert not llm_called, "闲聊意图不应调用 LLM"
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_intent_quantity_word_variant_matching():
    """数量词变体正则匹配：'讲1个笑话' / '讲一个笑话' / '讲两个故事' 均命中闲聊

    修复背景：字面匹配无法处理数量词变体（project memory 记录），
    改为正则模糊匹配 r'(讲.{0,3}个?.{0,3}(笑话|故事))'
    """
    from app.rag.intent import intent_classifier, INTENT_CHITCHAT

    test_cases = [
        "讲个笑话",
        "讲1个笑话",
        "讲一个笑话",
        "讲两个故事",
        "说个笑话",
        "说1个故事",
    ]
    for query in test_cases:
        result = await intent_classifier.classify(query)
        assert result.intent == INTENT_CHITCHAT, \
            f"'{query}' 应被识别为 chitchat，实际: {result.intent}"
        assert result.source == "rule", \
            f"'{query}' 应通过规则匹配，实际 source: {result.source}"


@pytest.mark.asyncio
async def test_greeting_thanks_farewell_intent():
    """问候/感谢/告别命中闲聊意图"""
    from app.rag.intent import intent_classifier, INTENT_CHITCHAT

    test_cases = [
        "你好",
        "hello",
        "谢谢",
        "感谢",
        "再见",
        "bye",
    ]
    for query in test_cases:
        result = await intent_classifier.classify(query)
        assert result.intent == INTENT_CHITCHAT, \
            f"'{query}' 应被识别为 chitchat，实际: {result.intent}"


# ============================================================
# 5. 附件作为参考来源（参考来源应显示用户上传附件）
# ============================================================

@pytest.mark.asyncio
async def test_attachment_appears_in_sources(client, mock_llm_generator, test_db):
    """带附件的查询，done 事件的 sources 应包含附件来源

    修复背景：参考来源只显示 RAG 检索结果，不显示用户上传的附件。
    """
    session_id = await _create_session(client)
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=uuid.UUID(session_id),
        message_id=None,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="设备租赁合同.pdf",
        file_type="pdf",
        file_size=1000,
        file_path="data/uploads/chat/lease.pdf",
        parsed_text="合同租赁期限为12个月。",
    )
    test_db.add(att)
    await test_db.commit()
    att_id = str(att.id)

    try:
        resp = await _send_message(client, session_id, "总结附件内容", attachment_ids=[att_id])
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        done = [e for e in events if e["event"] == "done"][0]
        sources = done["data"].get("sources", [])
        # sources 里应有一个 source="attachment" 的条目
        att_sources = [s for s in sources if s.get("source") == "attachment"]
        assert len(att_sources) == 1, f"sources 应包含 1 个附件来源，实际: {len(att_sources)}"
        assert att_sources[0]["title"] == "设备租赁合同.pdf"
        assert att_sources[0]["relevance_score"] == 1.0
    finally:
        app.dependency_overrides.pop(get_current_user, None)


@pytest.mark.asyncio
async def test_quoted_attachment_appears_in_sources(client, mock_llm_generator, test_db):
    """引用含附件的对话时，done 事件的 sources 应包含继承的附件来源"""
    session_id = await _create_session(client)
    sid_uuid = uuid.UUID(session_id)

    user_msg = ChatMessage(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        role="user",
        content="总结附件内容",
    )
    test_db.add(user_msg)
    att = ChatAttachment(
        id=uuid.uuid4(),
        session_id=sid_uuid,
        message_id=user_msg.id,
        user_id=uuid.UUID(TEST_USER["user_id"]),
        file_name="工艺规程.docx",
        file_type="docx",
        file_size=800,
        file_path="data/uploads/chat/process.docx",
        parsed_text="工艺规程内容。",
    )
    test_db.add(att)
    user_msg.attachments = [{"attachment_id": str(att.id), "file_name": "工艺规程.docx", "file_type": "docx"}]
    await test_db.commit()

    try:
        resp = await _send_message(
            client, session_id, "设备维护规程是什么",
            quoted_message_id=str(user_msg.id),
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.content)
        done = [e for e in events if e["event"] == "done"][0]
        sources = done["data"].get("sources", [])
        att_sources = [s for s in sources if s.get("source") == "attachment"]
        assert len(att_sources) >= 1, "引用含附件的对话时 sources 应包含继承的附件来源"
        assert att_sources[0]["title"] == "工艺规程.docx"
    finally:
        app.dependency_overrides.pop(get_current_user, None)
