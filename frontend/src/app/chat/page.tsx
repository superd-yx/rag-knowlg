'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, List, Card, message, Space, Tag, Typography, Empty, Spin, Popconfirm, Upload, Drawer } from 'antd';
import { SendOutlined, PlusOutlined, LikeOutlined, DislikeOutlined, CopyOutlined, EditOutlined, DeleteOutlined, FireOutlined, PaperClipOutlined, CloseOutlined, FileTextOutlined, PictureOutlined } from '@ant-design/icons';
import { chatApi } from '@/services/api';
import { ChatSession, ChatMessage, HotQuestion } from '@/types';
import { useChatStore } from '@/stores';
import ReactMarkdown from 'react-markdown';

const { TextArea } = Input;
const { Text, Title, Paragraph } = Typography;

interface SourceItem {
  title: string;
  chunk_id: string;
  content?: string;
  chunk_index?: number;
  relevance_score?: number;
  source?: string;
}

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

      addMessage({ id: 'temp-assistant-' + Date.now(), session_id: sessionId, role: 'assistant', content: '', sources: [], intent: '', tokens_used: 0, created_at: new Date().toISOString() });

      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;

        const chunk = decoder.decode(value);
        const lines = chunk.split('\n');

        for (const line of lines) {
          if (line.startsWith('data: ')) {
            try {
              const data = JSON.parse(line.slice(6));
              if (data.content) {
                assistantContent += data.content;
                updateLastMessage(assistantContent);
              }
              if (data.sources) {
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
      <Card title="会话列表" style={{ width: 260, height: '100%', overflow: 'hidden', display: 'flex', flexDirection: 'column' }} bodyStyle={{ padding: 0, flex: 1, overflow: 'hidden' }}>
        <div style={{ padding: '8px 12px' }}>
          <Button type="dashed" block icon={<PlusOutlined />} onClick={handleNewSession}>新建对话</Button>
        </div>
        <div style={{ flex: 1, overflow: 'auto', overscrollBehavior: 'contain' }}>
          <List
            dataSource={sessions}
            renderItem={(item) => (
              <List.Item
                onClick={() => renamingId !== item.id && handleSelectSession(item.id)}
                style={{
                  cursor: 'pointer',
                  padding: '8px 12px',
                  background: activeSessionId === item.id ? '#e6f4ff' : 'transparent',
                  borderLeft: activeSessionId === item.id ? '3px solid #1677ff' : '3px solid transparent',
                  position: 'relative',
                  display: 'flex',
                  alignItems: 'center',
                }}
                className="session-item"
              >
                {renamingId === item.id ? (
                  <Input
                    size="small"
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onPressEnter={() => handleRenameSubmit(item.id)}
                    onBlur={() => handleRenameSubmit(item.id)}
                    onClick={(e) => e.stopPropagation()}
                    autoFocus
                  />
                ) : (
                  <>
                    <Text ellipsis style={{ flex: 1 }} title={item.title || '新对话'}>
                      {item.title || '新对话'}
                    </Text>
                    <div className="session-actions" style={{ display: 'flex', gap: 4, marginLeft: 8 }}>
                      <Button
                        type="text"
                        size="small"
                        icon={<EditOutlined />}
                        aria-label="重命名会话"
                        onClick={(e) => { e.stopPropagation(); handleRename(item); }}
                      />
                      <Popconfirm
                        title="确定删除此对话？"
                        onConfirm={(e) => { e?.stopPropagation(); handleDelete(item.id); }}
                        onCancel={(e) => e?.stopPropagation()}
                      >
                        <Button
                          type="text"
                          size="small"
                          danger
                          icon={<DeleteOutlined />}
                          aria-label="删除会话"
                          onClick={(e) => e.stopPropagation()}
                        />
                      </Popconfirm>
                    </div>
                  </>
                )}
              </List.Item>
            )}
            locale={{ emptyText: <Empty description="暂无会话" /> }}
          />
        </div>
      </Card>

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
            {hotQuestions.length > 0 && (
              <div style={{ width: '100%', maxWidth: 640 }}>
                <Text strong style={{ fontSize: 16, display: 'block', marginBottom: 16 }}>
                  <FireOutlined style={{ color: '#ff4d4f', marginRight: 6 }} />
                  热门问题
                </Text>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12 }}>
                  {hotQuestions.map((q) => (
                    <Card
                      key={q.id}
                      hoverable
                      size="small"
                      onClick={() => handleHotQuestion(q.question)}
                      style={{ cursor: 'pointer' }}
                    >
                      <Text>{q.question}</Text>
                    </Card>
                  ))}
                </div>
              </div>
            )}
            <div style={{ width: '100%', maxWidth: 640, marginTop: 24 }}>
              <Space.Compact style={{ width: '100%' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                >
                  <Button icon={<PaperClipOutlined />} size="large" />
                </Upload>
                <Input.Search
                  placeholder="您的问题，按 Enter 发送…"
                  enterButton={<SendOutlined />}
                  size="large"
                  onSearch={(value) => value.trim() && handleHotQuestion(value.trim())}
                  disabled={loading}
                />
              </Space.Compact>
            </div>
          </div>
        ) : (
          <>
            <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
              {messages.map((msg) => (
                <div key={msg.id} style={{ marginBottom: 16, display: 'flex', justifyContent: msg.role === 'user' ? 'flex-end' : 'flex-start' }}>
                  <div style={{ maxWidth: '80%' }}>
                    <div style={{
                      padding: '10px 16px',
                      borderRadius: 12,
                      background: msg.role === 'user' ? '#1677ff' : '#f5f5f5',
                      color: msg.role === 'user' ? '#fff' : '#000',
                    }}>
                      <ReactMarkdown>{msg.content}</ReactMarkdown>
                    </div>
                    {msg.sources && msg.sources.length > 0 && (
                      <div style={{ marginTop: 8 }}>
                        <Text type="secondary" style={{ fontSize: 12 }}>参考来源：</Text>
                        {msg.sources.map((s: any, i: number) => (
                          <Tag
                            key={i}
                            style={{ fontSize: 11, cursor: 'pointer' }}
                            color="blue"
                            onClick={() => handleSourceClick(s)}
                          >
                            {s.title}{s.chunk_index != null ? ` (片段${s.chunk_index + 1})` : ''}
                          </Tag>
                        ))}
                      </div>
                    )}
                    {msg.role === 'assistant' && (
                      <Space style={{ marginTop: 4 }}>
                        <Button type="text" size="small" icon={<LikeOutlined />} aria-label="有用" />
                        <Button type="text" size="small" icon={<DislikeOutlined />} aria-label="无用" />
                        <Button type="text" size="small" icon={<CopyOutlined />} aria-label="复制" />
                      </Space>
                    )}
                  </div>
                </div>
              ))}
              {loading && <Spin tip="思考中…" style={{ display: 'block', margin: '16px auto' }} />}
              <div ref={messagesEndRef} />
            </div>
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
              <Space.Compact style={{ width: '100%' }}>
                <Upload
                  showUploadList={false}
                  beforeUpload={handleFileUpload}
                  accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.png,.jpg,.jpeg,.gif,.webp"
                  multiple
                >
                  <Button icon={<PaperClipOutlined />} style={{ height: 'auto' }} />
                </Upload>
                <TextArea
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); handleSend(); } }}
                  placeholder="输入您的问题，按 Enter 发送…"
                  autoSize={{ minRows: 1, maxRows: 4 }}
                  disabled={loading}
                  autoComplete="off"
                  style={{ flex: 1 }}
                />
                <Button type="primary" icon={<SendOutlined />} onClick={handleSend} loading={loading} />
              </Space.Compact>
            </div>
          </>
        )}
      </Card>

      {/* 溯源 Drawer */}
      <Drawer
        title="参考来源详情"
        placement="right"
        open={sourceDrawerOpen}
        onClose={() => setSourceDrawerOpen(false)}
        width={480}
      >
        {activeSource && (
          <div>
            <div style={{ marginBottom: 16 }}>
              <Text strong style={{ fontSize: 15 }}>{activeSource.title}</Text>
            </div>
            {activeSource.chunk_index != null && (
              <div style={{ marginBottom: 12 }}>
                <Tag color="orange">文档片段 #{activeSource.chunk_index + 1}</Tag>
                <Tag color="blue">相关度: {Math.round((activeSource.relevance_score || 0) * 100)}%</Tag>
                {activeSource.source === 'qa_pair' && <Tag color="green">问答对</Tag>}
              </div>
            )}
            <div style={{
              padding: 16,
              background: '#fffbe6',
              border: '1px solid #ffe58f',
              borderRadius: 8,
              borderLeft: '4px solid #ff4d4f',
            }}>
              <Text style={{ fontSize: 13, color: '#333', whiteSpace: 'pre-wrap' }}>
                {activeSource.content || '暂无内容'}
              </Text>
            </div>
            <div style={{ marginTop: 16, padding: 12, background: '#f6f8fa', borderRadius: 8 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                该片段来自知识库文档，红色左边框标注表示此内容为 AI 回答的引用来源。
                片段内容来自文档切片，可能是原始文档的一部分。
              </Text>
            </div>
          </div>
        )}
      </Drawer>

      </div>
  );
}
