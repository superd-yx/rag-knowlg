'use client';
import React, { useState } from 'react';
import { Button, Space, Tag, Typography, Spin, message, Modal, Input } from 'antd';
import { LikeOutlined, LikeFilled, DislikeOutlined, DislikeFilled, CopyOutlined, PaperClipOutlined, CloudUploadOutlined, MessageOutlined } from '@ant-design/icons';
import { ChatMessage } from '@/types';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import PromoteModal, { PromoteAttachmentMeta } from './PromoteModal';
import ProgressCard from './ProgressCard';

const { Text: TextTypography } = Typography;

export interface MessageListProps {
  messages: ChatMessage[];
  loading: boolean;
  onFeedback: (messageId: string, isHelpful: boolean, comment?: string) => void;
  onSourceClick: (source: any) => void;
  onQuote: (message: ChatMessage) => void;
  quotedMessageId?: string | null;
  messagesEndRef: React.RefObject<HTMLDivElement>;
}

/**
 * 消息列表组件
 *
 * Phase B 改动：
 * - 复制按钮新增 onClick（navigator.clipboard）
 * - 点赞点踩按钮图标根据 feedback 状态切换实心（LikeFilled/DislikeFilled）
 * - 参考来源 Tag 显示相关度百分比
 *
 * 轮次八改动：
 * - 点踩按钮改为弹出 Modal（含 TextArea）让用户填写反馈意见，意见随 is_helpful=false 一起提交
 * - 点赞按钮维持原行为（直接调用 onFeedback）
 */
export default function MessageList({ messages, loading, onFeedback, onSourceClick, onQuote, quotedMessageId, messagesEndRef }: MessageListProps) {
  // 点踩反馈 Modal 状态
  const [dislikeModalOpen, setDislikeModalOpen] = useState(false);
  const [dislikeMessageId, setDislikeMessageId] = useState<string | null>(null);
  const [dislikeComment, setDislikeComment] = useState('');

  // 附件转知识库 PromoteModal 状态
  const [promoteOpen, setPromoteOpen] = useState(false);
  const [promoteAttachments, setPromoteAttachments] = useState<PromoteAttachmentMeta[]>([]);
  const [promotedIds, setPromotedIds] = useState<Set<string>>(new Set());

  const openPromote = (atts: PromoteAttachmentMeta[]) => {
    setPromoteAttachments(atts);
    setPromoteOpen(true);
  };

  const onPromoteSuccess = (attachmentId: string) => {
    setPromotedIds((prev) => {
      const next = new Set(prev);
      next.add(attachmentId);
      return next;
    });
  };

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

  // 点踩按钮：打开 Modal 让用户填写意见
  const openDislikeModal = (messageId: string) => {
    setDislikeMessageId(messageId);
    setDislikeComment('');
    setDislikeModalOpen(true);
  };

  // Modal 确认：提交点踩 + 反馈意见
  const handleDislikeSubmit = () => {
    if (dislikeMessageId) {
      onFeedback(dislikeMessageId, false, dislikeComment.trim() || undefined);
      setDislikeModalOpen(false);
      setDislikeMessageId(null);
      setDislikeComment('');
    }
  };

  // Modal 跳过：仅提交点踩不带意见
  const handleDislikeSkip = () => {
    if (dislikeMessageId) {
      onFeedback(dislikeMessageId, false, undefined);
      setDislikeModalOpen(false);
      setDislikeMessageId(null);
      setDislikeComment('');
    }
  };

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16 }}>
      {messages.map((msg, idx) => (
        <div key={msg.id} style={{ marginBottom: 16, display: 'flex', justifyContent: msg.role === 'user' ? 'flex-end' : 'flex-start' }}>
          <div style={{ maxWidth: '80%', minWidth: 0 }}>
            <div style={{
              padding: '10px 16px',
              borderRadius: 12,
              background: msg.role === 'user' ? '#1677ff' : '#f5f5f5',
              color: msg.role === 'user' ? '#fff' : '#000',
              overflowWrap: 'break-word',
              wordBreak: 'break-word',
              maxWidth: '100%',
              overflow: 'hidden',
            }}>
              {msg.role === 'assistant' && msg.progress && msg.progress.status !== 'all_done' && (
                <ProgressCard progress={msg.progress} />
              )}
              <div className="msg-markdown" style={{ overflowX: 'hidden', maxWidth: '100%' }}>
                <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
              </div>
              {msg.role === 'user' && msg.attachments && msg.attachments.length > 0 && (
                <div style={{ marginTop: 6, display: 'flex', gap: 6, flexWrap: 'wrap', justifyContent: 'flex-end' }}>
                  {msg.attachments.map((att, i) => (
                    <Tag key={i} style={{ fontSize: 11, background: 'rgba(255,255,255,0.2)', border: 'none', color: '#fff' }}>
                      <PaperClipOutlined /> {att.file_name}
                    </Tag>
                  ))}
                </div>
              )}
            </div>
            {msg.sources && msg.sources.length > 0 && (
              <div style={{ marginTop: 8 }}>
                <TextTypography type="secondary" style={{ fontSize: 12 }}>参考来源：</TextTypography>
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
                  onClick={() => openDislikeModal(msg.id)}
                />
                <Button
                  type="text"
                  size="small"
                  icon={<CopyOutlined />}
                  aria-label="复制"
                  onClick={() => handleCopy(msg.content)}
                />
                <Button
                  type={quotedMessageId === msg.id ? 'primary' : 'text'}
                  size="small"
                  icon={<MessageOutlined />}
                  aria-label="引用此对话"
                  onClick={() => onQuote(msg)}
                >
                  {quotedMessageId === msg.id ? '已引用' : '引用'}
                </Button>
                {(() => {
                  // 仅当上一条 user 消息含附件时显示"上传到知识库"按钮
                  if (msg.role !== 'assistant' || idx <= 0) return null;
                  const prev = messages[idx - 1];
                  if (prev.role !== 'user' || !prev.attachments || prev.attachments.length === 0) return null;
                  const atts: PromoteAttachmentMeta[] = prev.attachments.map((a) => ({
                    attachment_id: a.attachment_id,
                    file_name: a.file_name,
                    file_type: a.file_type,
                  }));
                  const allPromoted = atts.every((a) => promotedIds.has(a.attachment_id));
                  return (
                    <Button
                      size="small"
                      type="text"
                      icon={<CloudUploadOutlined />}
                      disabled={allPromoted}
                      onClick={() => openPromote(atts)}
                    >
                      {allPromoted ? '已上传' : '上传到知识库'}
                    </Button>
                  );
                })()}
              </Space>
            )}
            {msg.role === 'user' && (
              <div style={{ marginTop: 4, display: 'flex', justifyContent: 'flex-end' }}>
                <Button
                  type={quotedMessageId === msg.id ? 'primary' : 'text'}
                  size="small"
                  icon={<MessageOutlined />}
                  aria-label="引用此对话"
                  onClick={() => onQuote(msg)}
                >
                  {quotedMessageId === msg.id ? '已引用' : '引用'}
                </Button>
              </div>
            )}
          </div>
        </div>
      ))}
      {loading && <Spin tip="思考中…" style={{ display: 'block', margin: '16px auto' }} />}
      <div ref={messagesEndRef} />

      {/* 点踩反馈意见 Modal */}
      <Modal
        title="感谢您的反馈"
        open={dislikeModalOpen}
        onOk={handleDislikeSubmit}
        onCancel={handleDislikeSkip}
        okText="提交意见"
        cancelText="跳过"
        destroyOnClose
        maskClosable={false}
      >
        <p style={{ marginBottom: 8, color: '#666' }}>
          请告诉我们这条回答哪里不够好，我们会将您的意见汇总到数据看板用于持续优化回答质量。
        </p>
        <Input.TextArea
          value={dislikeComment}
          onChange={(e) => setDislikeComment(e.target.value)}
          placeholder="例如：答案过时、与问题无关、内容错误、缺少关键信息等"
          autoSize={{ minRows: 4, maxRows: 8 }}
          maxLength={500}
          showCount
          autoFocus
        />
      </Modal>

      {/* 附件转知识库 PromoteModal */}
      <PromoteModal
        open={promoteOpen}
        attachments={promoteAttachments}
        onClose={() => setPromoteOpen(false)}
        onSuccess={onPromoteSuccess}
      />

      {/* markdown 内容溢出约束：强制换行，不使用横向滚动条 */}
      <style>{`
        .msg-markdown > * {
          max-width: 100%;
        }
        .msg-markdown pre {
          overflow-x: hidden;
          max-width: 100%;
          margin: 8px 0;
          padding: 12px;
          background: rgba(0,0,0,0.04);
          border-radius: 6px;
          font-size: 13px;
          white-space: pre-wrap;
          word-break: break-word;
          overflow-wrap: break-word;
        }
        .msg-markdown code {
          word-break: break-word;
          overflow-wrap: break-word;
          white-space: pre-wrap;
        }
        .msg-markdown table {
          max-width: 100%;
          border-collapse: collapse;
          table-layout: fixed;
          width: 100%;
          word-break: break-word;
          border: 1px solid #d9d9d9;
          margin: 8px 0;
        }
        .msg-markdown th, .msg-markdown td {
          word-break: break-word;
          overflow-wrap: break-word;
          padding: 6px 8px;
          border: 1px solid #d9d9d9;
        }
        .msg-markdown th {
          background: #fafafa;
          font-weight: 600;
        }
        .msg-markdown tr:nth-child(even) td {
          background: #fafafa;
        }
        .msg-markdown img {
          max-width: 100%;
          height: auto;
        }
        .msg-markdown p {
          margin: 6px 0;
          word-break: break-word;
          overflow-wrap: break-word;
        }
        .msg-markdown ul, .msg-markdown ol {
          padding-left: 20px;
          margin: 6px 0;
        }
      `}</style>
    </div>
  );
}
