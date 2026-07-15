'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Input, Button, List, Card, message, Space, Tag, Typography, Empty, Spin } from 'antd';
import { SendOutlined, PlusOutlined, LikeOutlined, DislikeOutlined, CopyOutlined } from '@ant-design/icons';
import { chatApi } from '@/services/api';
import { ChatSession, ChatMessage } from '@/types';
import ReactMarkdown from 'react-markdown';

const { TextArea } = Input;
const { Text, Title } = Typography;

export default function ChatPage() {
  const [sessions, setSessions] = useState<ChatSession[]>([]);
  const [activeSession, setActiveSession] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [inputValue, setInputValue] = useState('');
  const [loading, setLoading] = useState(false);
  const messagesEndRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    loadSessions();
  }, []);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages]);

  const loadSessions = async () => {
    try {
      const res = await chatApi.listSessions();
      setSessions(res.data.data.items || []);
    } catch {}
  };

  const loadMessages = async (sessionId: string) => {
    try {
      const res = await chatApi.getSession(sessionId);
      setMessages(res.data.data.messages || []);
    } catch {}
  };

  const handleNewSession = async () => {
    try {
      const res = await chatApi.createSession('新对话');
      const newId = res.data.data.session_id;
      setActiveSession(newId);
      setMessages([]);
      await loadSessions();
    } catch (err: any) {
      message.error('创建会话失败');
    }
  };

  const handleSelectSession = (sessionId: string) => {
    setActiveSession(sessionId);
    loadMessages(sessionId);
  };

  const handleSend = async () => {
    if (!inputValue.trim()) return;
    if (!activeSession) {
      await handleNewSession();
      return;
    }

    const userMsg: ChatMessage = {
      id: Date.now().toString(),
      session_id: activeSession,
      role: 'user',
      content: inputValue,
      sources: [],
      intent: '',
      tokens_used: 0,
      created_at: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, userMsg]);
    setInputValue('');
    setLoading(true);

    try {
      const token = localStorage.getItem('access_token');
      const response = await fetch(chatApi.getChatStreamUrl(activeSession), {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ content: userMsg.content, attachments: [] }),
      });

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      let assistantContent = '';

      const assistantMsg: ChatMessage = {
        id: (Date.now() + 1).toString(),
        session_id: activeSession,
        role: 'assistant',
        content: '',
        sources: [],
        intent: '',
        tokens_used: 0,
        created_at: new Date().toISOString(),
      };

      setMessages((prev) => [...prev, assistantMsg]);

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
                setMessages((prev) => {
                  const updated = [...prev];
                  const last = updated[updated.length - 1];
                  if (last.role === 'assistant') {
                    last.content = assistantContent;
                  }
                  return [...updated];
                });
              }
              if (data.sources) {
                setMessages((prev) => {
                  const updated = [...prev];
                  const last = updated[updated.length - 1];
                  if (last.role === 'assistant') {
                    last.sources = data.sources;
                  }
                  return [...updated];
                });
              }
            } catch {}
          }
        }
      }
    } catch (err) {
      message.error('发送消息失败');
    } finally {
      setLoading(false);
      loadSessions();
    }
  };

  return (
    <div style={{ display: 'flex', height: 'calc(100vh - 112px)', gap: 16 }}>
      <Card title="会话列表" style={{ width: 260 }} bodyStyle={{ padding: 0 }}
        extra={<Button type="text" icon={<PlusOutlined />} onClick={handleNewSession} aria-label="新建会话" />}>
        <List
          dataSource={sessions}
          renderItem={(item) => (
            <List.Item
              onClick={() => handleSelectSession(item.id)}
              style={{
                padding: '12px 16px',
                cursor: 'pointer',
                background: activeSession === item.id ? '#e6f4ff' : 'transparent',
              }}
            >
              <Text ellipsis>{item.title}</Text>
            </List.Item>
          )}
          locale={{ emptyText: <Empty description="暂无会话" /> }}
        />
      </Card>

      <Card style={{ flex: 1 }} bodyStyle={{ padding: 0, display: 'flex', flexDirection: 'column', height: '100%' }}>
        {!activeSession ? (
          <div style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
            <Empty description="选择或创建一个会话开始对话">
              <Button type="primary" onClick={handleNewSession}>新建对话</Button>
            </Empty>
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
                          <Tag key={i} style={{ fontSize: 11 }}>{s.title}</Tag>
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
            <div style={{ padding: '12px 16px', borderTop: '1px solid #f0f0f0' }}>
              <Space.Compact style={{ width: '100%' }}>
                <TextArea
                  value={inputValue}
                  onChange={(e) => setInputValue(e.target.value)}
                  onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); handleSend(); } }}
                  placeholder="输入您的问题，按 Enter 发送…"
                  autoSize={{ minRows: 1, maxRows: 4 }}
                  disabled={loading}
                  autoComplete="off"
                />
                <Button type="primary" icon={<SendOutlined />} onClick={handleSend} loading={loading} />
              </Space.Compact>
            </div>
          </>
        )}
      </Card>
    </div>
  );
}