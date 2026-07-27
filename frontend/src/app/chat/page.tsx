'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, Card, message, Space, Tag, Typography, Upload } from 'antd';
import { SendOutlined, FireOutlined, PaperClipOutlined, CloseOutlined, FileTextOutlined, PictureOutlined, MessageOutlined } from '@ant-design/icons';
import { chatApi, analyticsApi } from '@/services/api';
import { ChatSession, ChatMessage, HotQuestion } from '@/types';
import { useChatStore } from '@/stores';
import SessionList from '@/components/chat/SessionList';
import MessageList from '@/components/chat/MessageList';
import HotQuestions from '@/components/chat/HotQuestions';
import SourceDrawer, { SourceItem } from '@/components/chat/SourceDrawer';

const { TextArea } = Input;
const { Text, Title, Paragraph } = Typography;

export default function ChatPage() {
  const { sessions, activeSessionId, messages, setSessions, setActiveSession, setMessages, addMessage, updateLastMessage, removeSession, updateSession } = useChatStore();
  const [inputValue, setInputValue] = useState('');
  const [loading, setLoading] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  // 附件：已上传到服务端，存元信息 {id, name, type}
  const [attachments, setAttachments] = useState<Array<{id: string; name: string; type: string}>>([]);
  const [uploadingAttachment, setUploadingAttachment] = useState(false);
  // 引用历史对话继续提问：被引用消息对象；发送后清空
  const [quotedMessage, setQuotedMessage] = useState<ChatMessage | null>(null);
  const [sourceDrawerOpen, setSourceDrawerOpen] = useState(false);
  const [activeSource, setActiveSource] = useState<SourceItem | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);
  // B2: 流式优化 — AbortController（切换/删除会话时中断旧流）+ token RAF 节流
  const abortRef = useRef<AbortController | null>(null);
  const tokenBufferRef = useRef<string>('');
  const rafIdRef = useRef<number | null>(null);

  useEffect(() => {
    loadSessions();
    loadHotQuestions();
  }, []);

  // B2: 滚动改为 instant（smooth 在高频 token 更新时卡顿）
  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'auto' });
  }, [messages]);

  // B2: 组件卸载时取消未完成的流 + RAF
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      if (rafIdRef.current) cancelAnimationFrame(rafIdRef.current);
    };
  }, []);

  const loadSessions = async () => {
    try {
      const res = await chatApi.listSessions({ page_size: 50 });
      setSessions(res.data.data.items || []);
    } catch (err) {
      console.error('Failed to load sessions:', err);
    }
  };

  const loadHotQuestions = async () => {
    try {
      const res = await chatApi.getHotQuestions();
      setHotQuestions(res.data.data?.items || []);
    } catch (err) {
      console.error('Failed to load hot questions:', err);
    }
  };

  const loadMessages = async (sessionId: string) => {
    try {
      const res = await chatApi.getSession(sessionId);
      setMessages(res.data.data.messages || []);
    } catch (err) {
      console.error('Failed to load messages:', err);
    }
  };

  const handleNewSession = () => {
    // 重置到热门问题界面
    setActiveSession(null);
    setMessages([]);
    setQuotedMessage(null);  // 新建对话清空引用
  };

  const handleSelectSession = (sessionId: string) => {
    // B2: 切换会话时中断正在进行的旧流，避免 stale 写入
    abortRef.current?.abort();
    setActiveSession(sessionId);
    setQuotedMessage(null);  // 切换会话清空引用，避免跨会话引用
    loadMessages(sessionId);
  };

  const handleRename = (session: ChatSession) => {
    setRenamingId(session.id);
    setRenameValue(session.title || '新对话');
  };

  const handleRenameSubmit = async (sessionId: string) => {
    if (!renameValue.trim()) return;
    try {
      await chatApi.renameSession(sessionId, renameValue.trim());
      updateSession(sessionId, renameValue.trim());
      message.success('重命名成功');
    } catch (err) {
      message.error('重命名失败');
    }
    setRenamingId(null);
  };

  const handleDelete = async (sessionId: string) => {
    try {
      await chatApi.deleteSession(sessionId);
      removeSession(sessionId);
      if (activeSessionId === sessionId) {
        // B2: 删除当前会话时中断流
        abortRef.current?.abort();
        setMessages([]);
        setActiveSession(null);
        setQuotedMessage(null);  // 删除当前会话清空引用
      }
      message.success('删除成功');
    } catch (err) {
      console.error('删除会话失败:', err);
      message.error('删除失败');
    }
  };

  const handleFileUpload = async (file: File) => {
    const MAX_FILE_SIZE = 10 * 1024 * 1024; // 10MB
    if (file.size > MAX_FILE_SIZE) {
      message.error(`文件大小不能超过 10MB，当前文件 ${(file.size / 1024 / 1024).toFixed(1)}MB`);
      return false;
    }
    // 无活跃会话则先自动创建（与 handleSend / handleHotQuestion 路径对齐）
    let sessionId = activeSessionId;
    if (!sessionId) {
      sessionId = await createSessionAndGetId();
      if (!sessionId) return false;
    }
    setUploadingAttachment(true);
    try {
      const resp = await chatApi.uploadAttachment(sessionId, file);
      const data = resp.data.data;
      setAttachments((prev) => [...prev, { id: data.attachment_id, name: data.file_name, type: data.file_type }]);
      message.success(`附件 ${data.file_name} 上传成功`);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '附件上传失败');
    } finally {
      setUploadingAttachment(false);
    }
    return false;
  };

  const removeAttachment = (index: number) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index));
  };

  const sendMessage = async (text: string, sessionId: string) => {
    // 附件已上传到服务端，发送 attachment_ids 让后端读取解析文本
    const attachmentIds = attachments.map(a => a.id);
    const attachmentNames = attachments.map(a => a.name);
    // 引用历史对话：发送 quoted_message_id 让后端注入被引用消息内容+附件
    const quotedMessageId = quotedMessage?.id || null;

    addMessage({ id: 'temp-user-' + Date.now(), session_id: sessionId, role: 'user', content: text + (attachmentNames.length > 0 ? `\n\n📎 附件: ${attachmentNames.join(', ')}` : ''), sources: [], intent: '', tokens_used: 0, created_at: new Date().toISOString(), attachments: attachments.map(a => ({ attachment_id: a.id, file_name: a.name, file_type: a.type })) });
    setAttachments([]);
    setQuotedMessage(null);
    setLoading(true);

    // B2: AbortController — 切换/删除会话时中断旧流
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    // B2: token RAF 节流状态
    tokenBufferRef.current = '';
    if (rafIdRef.current) cancelAnimationFrame(rafIdRef.current);

    // 埋点：发送消息
    try {
      analyticsApi.trackEvent({ event_type: 'chat_send_message', event_data: { session_id: sessionId } });
    } catch {}

    const flushTokenBuffer = () => {
      rafIdRef.current = null;
      if (tokenBufferRef.current) {
        updateLastMessage(tokenBufferRef.current);
      }
    };

    try {
      const token = localStorage.getItem('access_token');
      const response = await fetch(chatApi.getChatStreamUrl(sessionId), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ content: text, attachment_ids: attachmentIds, quoted_message_id: quotedMessageId }),
        signal: controller.signal,
      });

      if (!response.ok) {
        message.error(`发送消息失败 (HTTP ${response.status})`);
        // 移除占位的 assistant 消息（store 不支持函数式更新，需读取最新状态）
        setMessages(useChatStore.getState().messages.filter((m) => !m.id.startsWith('temp-assistant-')));
        return;
      }

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      let assistantContent = '';
      // Phase B.5: SSE 缓冲解析，按 \n\n 分割完整事件，避免跨 chunk 的 data 行漏解析
      let sseBuffer = '';

      addMessage({ id: 'temp-assistant-' + Date.now(), session_id: sessionId, role: 'assistant', content: '', sources: [], intent: '', tokens_used: 0, created_at: new Date().toISOString() });

      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;

        sseBuffer += decoder.decode(value, { stream: true });
        // SSE 事件以空行(\n\n)分隔
        const events = sseBuffer.split('\n\n');
        // 最后一段可能不完整，保留到下次拼接
        sseBuffer = events.pop() || '';

        for (const evt of events) {
          if (!evt.trim()) continue;
          let eventType = '';
          let dataStr = '';
          for (const line of evt.split('\n')) {
            if (line.startsWith('event: ')) {
              eventType = line.slice(7).trim();
            } else if (line.startsWith('data: ')) {
              dataStr += line.slice(6);
            }
          }
          if (!dataStr) continue;
          try {
            const data = JSON.parse(dataStr);
            if (eventType === 'token' && data.content) {
              assistantContent += data.content;
              // B2: RAF 节流 — 合并多次 token 为一帧一次 store 更新（~60fps）
              tokenBufferRef.current = assistantContent;
              if (rafIdRef.current === null) {
                rafIdRef.current = requestAnimationFrame(flushTokenBuffer);
              }
            } else if (eventType === 'done') {
              // B2: done 前确保最后一帧 token 已 flush
              if (rafIdRef.current !== null) {
                cancelAnimationFrame(rafIdRef.current);
                rafIdRef.current = null;
              }
              if (tokenBufferRef.current) {
                updateLastMessage(tokenBufferRef.current);
              }
              // Phase B.2: 用真实 message_id 回写最后一条 assistant 消息
              const currentMessages = useChatStore.getState().messages;
              const updated = [...currentMessages];
              const last = updated[updated.length - 1];
              if (last && last.role === 'assistant') {
                updated[updated.length - 1] = {
                  ...last,
                  id: data.message_id || last.id,
                  sources: data.sources || last.sources,
                  tokens_used: data.tokens_used ?? last.tokens_used,
                };
              }
              setMessages(updated);
            } else if (eventType === 'retrieving' || eventType === 'thinking') {
              // 阶段提示事件，可扩展为 UI 提示
            } else if (data.content) {
              // 兼容无 event 类型的 data
              assistantContent += data.content;
              tokenBufferRef.current = assistantContent;
              if (rafIdRef.current === null) {
                rafIdRef.current = requestAnimationFrame(flushTokenBuffer);
              }
            } else if (data.sources) {
              const currentMessages = useChatStore.getState().messages;
              const updated = [...currentMessages];
              const last = updated[updated.length - 1];
              if (last && last.role === 'assistant') {
                updated[updated.length - 1] = { ...last, sources: data.sources };
              }
              setMessages(updated);
            }
          } catch {}
        }
      }
    } catch (err: any) {
      // B2: AbortError 是主动中断，不算错误
      if (err?.name === 'AbortError') {
        return;
      }
      message.error('发送消息失败');
    } finally {
      // B2: 清理 RAF
      if (rafIdRef.current !== null) {
        cancelAnimationFrame(rafIdRef.current);
        rafIdRef.current = null;
      }
      setLoading(false);
      // B2: 会话列表 refetch 改为 fire-and-forget（不阻塞 loading 关闭）
      chatApi.listSessions({ page_size: 50 }).then((res) => {
        setSessions(res.data.data.items || []);
      }).catch(() => {});
    }
  };

  const createSessionAndGetId = async (): Promise<string | null> => {
    try {
      const res = await chatApi.createSession();
      const sessionId = res.data.data.session_id || res.data.data.id;
      const newSession = { id: sessionId, title: '新对话', message_count: 0, created_at: new Date().toISOString(), updated_at: new Date().toISOString() } as ChatSession;
      setSessions([newSession, ...sessions]);
      setActiveSession(sessionId);
      return sessionId;
    } catch (err) {
      message.error('创建会话失败');
      return null;
    }
  };

  const handleSend = async () => {
    if (!inputValue.trim() && attachments.length === 0) return;

    // 如果没有活跃会话，先创建一个
    let sessionId = activeSessionId;
    if (!sessionId) {
      sessionId = await createSessionAndGetId();
      if (!sessionId) return;
    }

    const text = inputValue.trim();
    setInputValue('');
    await sendMessage(text, sessionId);
  };

  const handleHotQuestion = async (question: string) => {
    let sessionId = activeSessionId;
    if (!sessionId) {
      sessionId = await createSessionAndGetId();
      if (!sessionId) return;
    }
    await sendMessage(question, sessionId);
  };

  const handleSourceClick = (source: any) => {
    setActiveSource(source);
    setSourceDrawerOpen(true);
  };

  // 引用对话：再次点击同一条消息则取消引用
  const handleQuote = (msg: ChatMessage) => {
    setQuotedMessage((prev) => (prev?.id === msg.id ? null : msg));
  };

  const handleFeedback = async (messageId: string, isHelpful: boolean, comment?: string) => {
    try {
      await chatApi.submitFeedback({ message_id: messageId, is_helpful: isHelpful, comment });
      const currentMessages = useChatStore.getState().messages;
      setMessages(currentMessages.map(m => m.id === messageId ? { ...m, feedback: isHelpful ? 'like' : 'dislike' as 'like' | 'dislike' } : m));
      message.success(isHelpful ? '感谢反馈' : (comment ? '已记录您的反馈意见' : '已记录您的反馈'));
    } catch (e) {
      message.error('反馈提交失败');
    }
  };

  const getFileIcon = (file: { name: string; type: string }) => {
    if (['png', 'jpg', 'jpeg', 'gif', 'webp'].includes(file.type)) return <PictureOutlined />;
    return <FileTextOutlined />;
  };

  return (
    <div style={{ display: 'flex', height: 'calc(100vh - 112px)', gap: 16 }}>
      <SessionList
        sessions={sessions}
        activeSessionId={activeSessionId}
        renamingId={renamingId}
        renameValue={renameValue}
        onSelect={handleSelectSession}
        onDelete={handleDelete}
        onRename={handleRename}
        onNewSession={handleNewSession}
        onRenameValueChange={setRenameValue}
        onRenameSubmit={handleRenameSubmit}
      />

      <Card style={{ flex: 1 }} bodyStyle={{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%' }}>
        {!activeSessionId ? (
          <div style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: 24 }}>
            <div style={{ textAlign: 'center', marginBottom: 32 }}>
              <Title level={3} style={{ marginBottom: 8 }}>
                <FireOutlined style={{ color: '#ff4d4f', marginRight: 8 }} />
                制造业知识智能助手
              </Title>
              <Text type="secondary">基于 RAG 技术，为您提供专业的制造业知识问答服务</Text>
            </div>
            <HotQuestions questions={hotQuestions} onSelect={handleHotQuestion} />
            <div style={{ width: '100%', maxWidth: 640, marginTop: 24 }}>
              <div style={{ display: 'flex', width: '100%', gap: 0, alignItems: 'flex-end' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                  disabled={uploadingAttachment}
                >
                  <Button
                    icon={<PaperClipOutlined />}
                    size="large"
                    loading={uploadingAttachment}
                    style={{ height: 40, borderRadius: '6px 0 0 6px', flexShrink: 0 }}
                  />
                </Upload>
                <TextArea
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); handleSend(); } }}
                  placeholder="您的问题，按 Enter 发送…"
                  autoSize={{ minRows: 1, maxRows: 4 }}
                  disabled={loading}
                  autoComplete="off"
                  size="large"
                  style={{ flex: 1, minHeight: 40, resize: 'none', borderRadius: 0 }}
                />
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={handleSend}
                  loading={loading}
                  size="large"
                  style={{ height: 40, borderRadius: '0 6px 6px 0', flexShrink: 0 }}
                />
              </div>
              <div style={{ marginTop: 4, color: '#999', fontSize: 12 }}>
                支持格式: TXT/CSV/JSON/MD/PDF/DOCX/XLSX/图片(PNG/JPG/GIF/WEBP)，单个文件最大 10MB
              </div>
            </div>
          </div>
        ) : (
          <>
            <MessageList
              messages={messages}
              loading={loading}
              onFeedback={handleFeedback}
              onSourceClick={handleSourceClick}
              onQuote={handleQuote}
              quotedMessageId={quotedMessage?.id}
              messagesEndRef={messagesEndRef}
            />
            {/* 引用对话条：显示当前引用的历史消息，可点击 X 取消 */}
            {quotedMessage && (
              <div style={{ padding: '6px 16px', borderBottom: '1px solid #f0f0f0', display: 'flex', alignItems: 'center', gap: 8, background: '#fafafa' }}>
                <MessageOutlined style={{ color: '#999', flexShrink: 0 }} />
                <div style={{ flex: 1, overflow: 'hidden' }}>
                  <div style={{ fontSize: 11, color: '#999' }}>
                    引用{quotedMessage.role === 'user' ? '用户' : '助手'}消息{quotedMessage.attachments && quotedMessage.attachments.length > 0 ? `（含附件：${quotedMessage.attachments.map(a => a.file_name).join('、')}）` : ''}
                  </div>
                  <div style={{ fontSize: 13, color: '#333', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {quotedMessage.content.split('\n\n📎 附件:')[0].slice(0, 100)}
                  </div>
                </div>
                <Button type="text" size="small" icon={<CloseOutlined />} onClick={() => setQuotedMessage(null)} aria-label="取消引用" />
              </div>
            )}
            {/* 附件预览 */}
            {attachments.length > 0 && (
              <div style={{ padding: '4px 16px', display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {attachments.map((file, idx) => (
                  <Tag key={idx} closable closeIcon={<CloseOutlined />} onClose={() => removeAttachment(idx)} style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                    {getFileIcon(file)}
                    <span style={{ maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{file.name}</span>
                  </Tag>
                ))}
              </div>
            )}
            <div style={{ padding: '12px 16px', borderTop: '1px solid #f0f0f0' }}>
              <div style={{ display: 'flex', width: '100%', gap: 0, alignItems: 'flex-end' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                  disabled={uploadingAttachment}
                >
                  <Button
                    icon={<PaperClipOutlined />}
                    size="large"
                    loading={uploadingAttachment}
                    style={{ height: 40, borderRadius: '6px 0 0 6px', flexShrink: 0 }}
                  />
                </Upload>
                <TextArea
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); handleSend(); } }}
                  placeholder="输入您的问题，按 Enter 发送…"
                  autoSize={{ minRows: 1, maxRows: 4 }}
                  disabled={loading}
                  autoComplete="off"
                  size="large"
                  style={{ flex: 1, minHeight: 40, resize: 'none', borderRadius: 0 }}
                />
                <Button
                  type="primary"
                  icon={<SendOutlined />}
                  onClick={handleSend}
                  loading={loading}
                  size="large"
                  style={{ height: 40, borderRadius: '0 6px 6px 0', flexShrink: 0 }}
                />
              </div>
              <div style={{ marginTop: 4, color: '#999', fontSize: 12 }}>
                支持格式: TXT/CSV/JSON/MD/PDF/DOCX/XLSX/图片(PNG/JPG/GIF/WEBP)，单个文件最大 10MB
              </div>
            </div>
          </>
        )}
      </Card>

      {/* 溯源 Drawer */}
      <SourceDrawer open={sourceDrawerOpen} source={activeSource} onClose={() => setSourceDrawerOpen(false)} />

      </div>
  );
}
