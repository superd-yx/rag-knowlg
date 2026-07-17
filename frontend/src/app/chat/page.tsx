'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, Card, message, Space, Tag, Typography, Upload } from 'antd';
import { SendOutlined, FireOutlined, PaperClipOutlined, CloseOutlined, FileTextOutlined, PictureOutlined } from '@ant-design/icons';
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
  const [attachments, setAttachments] = useState<File[]>([]);
  const [sourceDrawerOpen, setSourceDrawerOpen] = useState(false);
  const [activeSource, setActiveSource] = useState<SourceItem | null>(null);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    loadSessions();
    loadHotQuestions();
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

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
  };

  const handleSelectSession = (sessionId: string) => {
    setActiveSession(sessionId);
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
        setMessages([]);
        setActiveSession(null);
      }
      message.success('删除成功');
    } catch (err) {
      message.error('删除失败');
    }
  };

  const parseFileContent = (file: File): Promise<string> => {
    return new Promise((resolve) => {
      if (file.type.startsWith('image/')) {
        resolve(`[图片文件: ${file.name}]`);
      } else {
        const reader = new FileReader();
        reader.onload = (e) => {
          const text = e.target?.result as string;
          resolve(`[文件: ${file.name}]\n${text.slice(0, 2000)}`);
        };
        reader.onerror = () => resolve(`[文件: ${file.name}]`);
        reader.readAsText(file);
      }
    });
  };

  const sendMessage = async (text: string, sessionId: string) => {
    // 解析附件内容
    let fullContent = text;
    if (attachments.length > 0) {
      const fileContents = await Promise.all(attachments.map(parseFileContent));
      fullContent = `${text}\n\n附件内容:\n${fileContents.join('\n\n')}`;
    }

    addMessage({ id: 'temp-user-' + Date.now(), session_id: sessionId, role: 'user', content: text + (attachments.length > 0 ? `\n\n📎 附件: ${attachments.map(f => f.name).join(', ')}` : ''), sources: [], intent: '', tokens_used: 0, created_at: new Date().toISOString() });
    setAttachments([]);
    setLoading(true);

    // 埋点：发送消息
    try {
      analyticsApi.trackEvent({ event_type: 'chat_send_message', event_data: { session_id: sessionId } });
    } catch {}

    try {
      const token = localStorage.getItem('access_token');
      const response = await fetch(chatApi.getChatStreamUrl(sessionId), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ content: fullContent, attachments: [] }),
      });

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
              updateLastMessage(assistantContent);
            } else if (eventType === 'done') {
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
              updateLastMessage(assistantContent);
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

      const sessionsRes = await chatApi.listSessions({ page_size: 50 });
      setSessions(sessionsRes.data.data.items || []);
    } catch (err) {
      message.error('发送消息失败');
    } finally {
      setLoading(false);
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

  const handleFeedback = async (messageId: string, isHelpful: boolean) => {
    try {
      await chatApi.submitFeedback({ message_id: messageId, is_helpful: isHelpful });
      const currentMessages = useChatStore.getState().messages;
      setMessages(currentMessages.map(m => m.id === messageId ? { ...m, feedback: isHelpful ? 'like' : 'dislike' as 'like' | 'dislike' } : m));
      message.success(isHelpful ? '感谢反馈' : '已记录您的反馈');
    } catch (e) {
      message.error('反馈提交失败');
    }
  };

  const handleFileUpload = (file: File) => {
    setAttachments((prev) => [...prev, file]);
    return false;
  };

  const removeAttachment = (index: number) => {
    setAttachments((prev) => prev.filter((_, i) => i !== index));
  };

  const getFileIcon = (file: File) => {
    if (file.type.startsWith('image/')) return <PictureOutlined />;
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
              <Space.Compact style={{ width: '100%' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                >
                  <Button
                    icon={<PaperClipOutlined />}
                    size="large"
                    style={{ height: 40, borderRadius: '6px 0 0 6px' }}
                  />
                </Upload>
                <Input.Search
                  placeholder="您的问题，按 Enter 发送…"
                  enterButton={<SendOutlined />}
                  size="large"
                  onSearch={(value) => value.trim() && handleHotQuestion(value.trim())}
                  disabled={loading}
                  style={{ height: 40 }}
                />
              </Space.Compact>
            </div>
          </div>
        ) : (
          <>
            <MessageList
              messages={messages}
              loading={loading}
              onFeedback={handleFeedback}
              onSourceClick={handleSourceClick}
              messagesEndRef={messagesEndRef}
            />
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
              <Space.Compact style={{ width: '100%', alignItems: 'stretch' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                >
                  <Button
                    icon={<PaperClipOutlined />}
                    style={{ height: 40, borderRadius: '6px 0 0 6px' }}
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
                  style={{ flex: 1, minHeight: 40, resize: 'none' }}
                />
                <Button type="primary" icon={<SendOutlined />} onClick={handleSend} loading={loading} style={{ height: 40 }} />
              </Space.Compact>
            </div>
          </>
        )}
      </Card>

      {/* 溯源 Drawer */}
      <SourceDrawer open={sourceDrawerOpen} source={activeSource} onClose={() => setSourceDrawerOpen(false)} />

      </div>
  );
}
