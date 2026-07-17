'use client';
import React from 'react';
import { Button, Space, Tag, Typography, Spin } from 'antd';
import { LikeOutlined, DislikeOutlined, CopyOutlined } from '@ant-design/icons';
import { ChatMessage } from '@/types';
import ReactMarkdown from 'react-markdown';

const { Text } = Typography;

export interface MessageListProps {
  messages: ChatMessage[];
  loading: boolean;
  onFeedback: (messageId: string, isHelpful: boolean) => void;
  onSourceClick: (source: any) => void;
  messagesEndRef: React.RefObject<HTMLDivElement>;
}

/**
 * 消息列表组件
 * 从 chat/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function MessageList({ messages, loading, onFeedback, onSourceClick, messagesEndRef }: MessageListProps) {
  return (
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
                    onClick={() => onSourceClick(s)}
                  >
                    {s.title}{s.chunk_index != null ? ` (片段${s.chunk_index + 1})` : ''}
                  </Tag>
                ))}
              </div>
            )}
            {msg.role === 'assistant' && (
              <Space style={{ marginTop: 4 }}>
                <Button type={msg.feedback === 'like' ? 'primary' : 'text'} size="small" icon={<LikeOutlined />} aria-label="有用" onClick={() => onFeedback(msg.id, true)} />
                <Button type={msg.feedback === 'dislike' ? 'primary' : 'text'} size="small" icon={<DislikeOutlined />} aria-label="无用" onClick={() => onFeedback(msg.id, false)} />
                <Button type="text" size="small" icon={<CopyOutlined />} aria-label="复制" />
              </Space>
            )}
          </div>
        </div>
      ))}
      {loading && <Spin tip="思考中…" style={{ display: 'block', margin: '16px auto' }} />}
      <div ref={messagesEndRef} />
    </div>
  );
}
