'use client';
import React from 'react';
import { Button, Space, Tag, Typography, Spin, message } from 'antd';
import { LikeOutlined, LikeFilled, DislikeOutlined, DislikeFilled, CopyOutlined } from '@ant-design/icons';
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
 *
 * Phase B 改动：
 * - 复制按钮新增 onClick（navigator.clipboard）
 * - 点赞点踩按钮图标根据 feedback 状态切换实心（LikeFilled/DislikeFilled）
 * - 参考来源 Tag 显示相关度百分比
 */
export default function MessageList({ messages, loading, onFeedback, onSourceClick, messagesEndRef }: MessageListProps) {
  const handleCopy = (content: string) => {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(content).then(
        () => message.success('已复制'),
        () => message.error('复制失败'),
      );
    } else {
      // 降级方案
      const textarea = document.createElement('textarea');
      textarea.value = content;
      textarea.style.position = 'fixed';
      textarea.style.opacity = '0';
      document.body.appendChild(textarea);
      textarea.select();
      try {
        document.execCommand('copy');
        message.success('已复制');
      } catch {
        message.error('复制失败');
      }
      document.body.removeChild(textarea);
    }
  };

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
                {msg.sources.map((s: any, i: number) => {
                  const relevancePct = s.relevance_score != null
                    ? Math.round((s.relevance_score || 0) * 100)
                    : null;
                  return (
                    <Tag
                      key={i}
                      style={{ fontSize: 11, cursor: 'pointer' }}
                      color="blue"
                      onClick={() => onSourceClick(s)}
                    >
                      {s.title}{s.chunk_index != null ? ` (片段${s.chunk_index + 1})` : ''}{relevancePct != null ? ` · ${relevancePct}%` : ''}
                    </Tag>
                  );
                })}
              </div>
            )}
            {msg.role === 'assistant' && (
              <Space style={{ marginTop: 4 }}>
                <Button
                  type={msg.feedback === 'like' ? 'primary' : 'text'}
                  size="small"
                  icon={msg.feedback === 'like' ? <LikeFilled /> : <LikeOutlined />}
                  aria-label="有用"
                  onClick={() => onFeedback(msg.id, true)}
                />
                <Button
                  type={msg.feedback === 'dislike' ? 'primary' : 'text'}
                  size="small"
                  icon={msg.feedback === 'dislike' ? <DislikeFilled /> : <DislikeOutlined />}
                  aria-label="无用"
                  onClick={() => onFeedback(msg.id, false)}
                />
                <Button
                  type="text"
                  size="small"
                  icon={<CopyOutlined />}
                  aria-label="复制"
                  onClick={() => handleCopy(msg.content)}
                />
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
