'use client';
import React, { Fragment, useState } from 'react';
import { Button, Space, Tag, Modal, Input, message } from 'antd';
import { LikeOutlined, LikeFilled, DislikeOutlined, DislikeFilled, CopyOutlined, PaperClipOutlined, CloudUploadOutlined, MessageOutlined, RobotOutlined, ApartmentOutlined } from '@ant-design/icons';
import { ChatMessage } from '@/types';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import PromoteModal, { PromoteAttachmentMeta } from './PromoteModal';
import ProgressCard from './ProgressCard';
import DataResultBlock from './DataResultBlock';
import { CHAT_THEME } from './theme';
import { fmtTime, toBeijingDayjs, nowBeijing } from '@/lib/time';

export interface MessageListProps {
  messages: ChatMessage[];
  loading: boolean;
  onFeedback: (messageId: string, isHelpful: boolean, comment?: string) => void;
  onSourceClick: (source: any, question?: string) => void;
  onQuote: (message: ChatMessage) => void;
  /** P0-03: 查看证据链（消息含 chain_trace 时展示入口） */
  onEvidenceClick?: (message: ChatMessage) => void;
  quotedMessageId?: string | null;
  messagesEndRef: React.RefObject<HTMLDivElement>;
}

/** 跨天时插入日期分隔条（今天 HH:mm / 昨天 HH:mm / YYYY-MM-DD，北京时间） */
function getDateDividerLabel(createdAt: string): string {
  const d = toBeijingDayjs(createdAt);
  if (!d) return fmtTime(createdAt, 'YYYY-MM-DD');
  const now = nowBeijing();
  if (d.isSame(now, 'day')) return `今天 ${d.format('HH:mm')}`;
  if (d.isSame(now.subtract(1, 'day'), 'day')) return `昨天 ${d.format('HH:mm')}`;
  return d.format('YYYY-MM-DD');
}

/**
 * 消息列表组件
 *
 * 美化重构：
 * - 用户气泡亮蓝 #1677ff；助手气泡白底 + 细描边（左侧小圆角制造方向感）
 * - 助手消息新增 meta 行（圆形机器人头像 + 名称 + HH:mm 时间）
 * - 跨天消息插入日期分隔条（今天 / 昨天 / 日期）
 * - 操作按钮（赞/踩/复制/引用/上传）hover 显隐（opacity + pointer-events，保持可访问性）
 * - 赞/踩激活态语义分离：赞=品牌蓝实心，踩=危险红实心
 * - 参考来源 chip 化（浅蓝底 + 主色字），相关度徽标
 * - ProgressCard 移出气泡（放气泡上方，语义=处理过程）
 * - 流式加载改为三段跳动点动画
 */
export default function MessageList({ messages, loading, onFeedback, onSourceClick, onEvidenceClick, onQuote, quotedMessageId, messagesEndRef }: MessageListProps) {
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

  const openDislikeModal = (messageId: string) => {
    setDislikeMessageId(messageId);
    setDislikeComment('');
    setDislikeModalOpen(true);
  };

  const handleDislikeSubmit = () => {
    if (dislikeMessageId) {
      onFeedback(dislikeMessageId, false, dislikeComment.trim() || undefined);
      setDislikeModalOpen(false);
      setDislikeMessageId(null);
      setDislikeComment('');
    }
  };

  const handleDislikeSkip = () => {
    if (dislikeMessageId) {
      onFeedback(dislikeMessageId, false, undefined);
      setDislikeModalOpen(false);
      setDislikeMessageId(null);
      setDislikeComment('');
    }
  };

  return (
    <div style={{ flex: 1, overflow: 'auto', padding: 16, overscrollBehavior: 'contain' }}>
      {messages.map((msg, idx) => {
        const prev = messages[idx - 1];
        const prevDay = prev ? toBeijingDayjs(prev.created_at) : null;
        const currDay = toBeijingDayjs(msg.created_at);
        const showDateDivider = idx === 0 || !(prevDay && currDay && prevDay.isSame(currDay, 'day'));

        return (
          <Fragment key={msg.id}>
            {showDateDivider && (
              <div className="msg-date-divider">
                <span>{getDateDividerLabel(msg.created_at)}</span>
              </div>
            )}
            <div className="msg-row" style={{ marginBottom: 20, display: 'flex', justifyContent: msg.role === 'user' ? 'flex-end' : 'flex-start' }}>
              <div style={{ maxWidth: '80%', minWidth: 0 }}>
                {msg.role === 'assistant' && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 6 }}>
                    <div
                      style={{
                        width: 32,
                        height: 32,
                        borderRadius: 'var(--radius-full, 9999px)',
                        background: CHAT_THEME.primary,
                        color: CHAT_THEME.textInverse,
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'center',
                        flexShrink: 0,
                      }}
                    >
                      <RobotOutlined style={{ fontSize: 15 }} />
                    </div>
                    <span style={{ fontSize: 12, fontWeight: 500, color: CHAT_THEME.textTertiary }}>知识助手</span>
                    <span style={{ fontSize: 11, color: CHAT_THEME.textTertiary }}>
                      {fmtTime(msg.created_at, 'HH:mm')}
                    </span>
                  </div>
                )}
                {/* 处理进度卡：置于气泡上方，语义=处理过程而非回答内容 */}
                {msg.role === 'assistant' && msg.progress && msg.progress.status !== 'all_done' && (
                  <ProgressCard progress={msg.progress} />
                )}
                <div style={{
                  padding: msg.role === 'assistant' ? 16 : '10px 16px',
                  borderRadius: msg.role === 'user'
                    ? 'var(--radius-lg, 12px) var(--radius-lg, 12px) var(--radius-sm, 4px) var(--radius-lg, 12px)'
                    : `0 var(--radius-lg, 12px) var(--radius-lg, 12px) 0`,
                  background: msg.role === 'user' ? CHAT_THEME.bubbleUserBg : CHAT_THEME.bubbleAssistantBg,
                  color: msg.role === 'user' ? CHAT_THEME.textInverse : CHAT_THEME.textPrimary,
                  border: msg.role === 'user' ? 'none' : `1px solid ${CHAT_THEME.bubbleBorder}`,
                  // v2 设计：助手消息卡片左侧 3px 主色条
                  borderLeft: msg.role === 'user' ? undefined : `3px solid ${CHAT_THEME.primary}`,
                  overflowWrap: 'break-word',
                  wordBreak: 'break-word',
                  maxWidth: '100%',
                  overflow: 'hidden',
                }}>
                  <div className="msg-markdown" style={{ overflowX: 'hidden', maxWidth: '100%' }}>
                    <ReactMarkdown remarkPlugins={[remarkGfm]}>{msg.content}</ReactMarkdown>
                  </div>
                  {/* P1-08: 数据类回答结构化结果（表格 + 图表） */}
                  {msg.role === 'assistant' && msg.data_result && (
                    <DataResultBlock data={msg.data_result} />
                  )}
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
                  <div style={{ marginTop: 10, display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
                    {msg.sources.slice(0, 3).map((s: any, i: number) => {
                      const relevancePct = s.relevance_score != null
                        ? Math.round((s.relevance_score || 0) * 100)
                        : null;
                      // P0-03: 向上回溯最近一条用户消息作为提问原文（供来源抽屉关键词高亮）
                      let question = '';
                      for (let j = idx - 1; j >= 0; j--) {
                        if (messages[j].role === 'user') {
                          question = messages[j].content;
                          break;
                        }
                      }
                      return (
                        <span
                          key={i}
                          onClick={() => onSourceClick(s, question)}
                          title={s.title}
                          style={{
                            display: 'inline-flex',
                            alignItems: 'center',
                            gap: 5,
                            maxWidth: 220,
                            height: 26,
                            padding: '0 10px',
                            borderRadius: 'var(--radius-sm, 4px)',
                            background: CHAT_THEME.sourceChipBg,
                            color: CHAT_THEME.primary,
                            fontSize: 12,
                            fontWeight: 500,
                            cursor: 'pointer',
                            transition: 'all var(--transition-fast, 120ms)',
                            lineHeight: 1,
                          }}
                          onMouseEnter={(e) => { e.currentTarget.style.background = CHAT_THEME.primaryBorder; }}
                          onMouseLeave={(e) => { e.currentTarget.style.background = CHAT_THEME.sourceChipBg; }}
                        >
                          <PaperClipOutlined style={{ fontSize: 11, flexShrink: 0 }} />
                          <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {s.title}{s.chunk_index != null ? ` (片段${s.chunk_index + 1})` : ''}
                          </span>
                          {/* M9: 脱敏披露——无权限敏感片段标注"需审批"，禁止展示原文 */}
                          {s.masked && (
                            <span style={{
                              flexShrink: 0, fontSize: 10, fontWeight: 600,
                              color: '#cf1322', marginLeft: 2,
                              border: '1px solid rgba(255,77,79,0.4)',
                              borderRadius: 3, padding: '0 4px',
                            }}>
                              需审批
                            </span>
                          )}
                          {s.version != null && (
                            <span style={{ flexShrink: 0, fontSize: 10, fontWeight: 600, color: CHAT_THEME.textSecondary }}>v{s.version}</span>
                          )}
                          {relevancePct != null && (
                            <span style={{ flexShrink: 0, fontWeight: 600, color: relevancePct >= 70 ? CHAT_THEME.primary : CHAT_THEME.textSecondary }}>
                              {relevancePct}%
                            </span>
                          )}
                        </span>
                      );
                    })}
                    {msg.sources.length > 3 && (
                      <span
                        onClick={() => onSourceClick(msg.sources[0])}
                        style={{
                          display: 'inline-flex',
                          alignItems: 'center',
                          padding: '3px 8px',
                          fontSize: 12,
                          fontWeight: 500,
                          color: CHAT_THEME.primary,
                          cursor: 'pointer',
                          background: 'none',
                          border: 'none',
                        }}
                      >
                        查看全部 ({msg.sources.length})
                      </span>
                    )}
                  </div>
                )}
                {/* P0-03: 证据链入口（回答携带 chain_trace 时展示） */}
                {msg.role === 'assistant' && msg.chain_trace && onEvidenceClick && (
                  <div style={{ marginTop: 8 }}>
                    <Button
                      size="small"
                      type="text"
                      icon={<ApartmentOutlined style={{ fontSize: 13 }} />}
                      onClick={() => onEvidenceClick(msg)}
                      style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '2px 8px', height: 24, color: CHAT_THEME.primary, fontSize: 12, fontWeight: 500 }}
                    >
                      查看证据链
                    </Button>
                  </div>
                )}
                {msg.role === 'assistant' && (
                  <Space className="msg-actions" style={{ marginTop: 4, display: 'flex' }}>
                    <Button
                      type={msg.feedback === 'like' ? 'primary' : 'text'}
                      size="small"
                      icon={msg.feedback === 'like' ? <LikeFilled /> : <LikeOutlined />}
                      aria-label="有用"
                      onClick={() => onFeedback(msg.id, true)}
                    />
                    <Button
                      type={msg.feedback === 'dislike' ? 'primary' : 'text'}
                      danger={msg.feedback === 'dislike'}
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
                      if (msg.role !== 'assistant' || idx <= 0) return null;
                      const prevMsg = messages[idx - 1];
                      if (prevMsg.role !== 'user' || !prevMsg.attachments || prevMsg.attachments.length === 0) return null;
                      const atts: PromoteAttachmentMeta[] = prevMsg.attachments.map((a) => ({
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
                  <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 8 }}>
                    <span style={{ fontSize: 12, color: CHAT_THEME.textTertiary }}>
                      {fmtTime(msg.created_at, 'HH:mm')}
                    </span>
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
          </Fragment>
        );
      })}
      {loading && (
        <div className="msg-thinking" aria-label="思考中">
          <span className="dot" />
          <span className="dot" />
          <span className="dot" />
        </div>
      )}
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

      {/* 样式：操作栏 hover 显隐、日期分隔条、思考动画、markdown 细节 */}
      <style>{`
        .msg-row .msg-actions {
          opacity: 0;
          transition: opacity 0.15s ease;
          pointer-events: none;
        }
        .msg-row:hover .msg-actions {
          opacity: 1;
          pointer-events: auto;
        }
        .msg-date-divider {
          display: flex;
          align-items: center;
          gap: 12px;
          margin: 12px 0;
        }
        .msg-date-divider::before,
        .msg-date-divider::after {
          content: '';
          flex: 1;
          height: 1px;
          background: ${CHAT_THEME.divider};
        }
        .msg-date-divider span {
          font-size: 12px;
          color: ${CHAT_THEME.textTertiary};
          flex-shrink: 0;
        }
        .msg-thinking {
          display: flex;
          gap: 5px;
          align-items: center;
          justify-content: center;
          padding: 16px 0;
        }
        .msg-thinking .dot {
          width: 7px;
          height: 7px;
          border-radius: 50%;
          background: ${CHAT_THEME.primary};
          opacity: 0.35;
          animation: msg-dot-bounce 1.2s ease-in-out infinite;
        }
        .msg-thinking .dot:nth-child(2) { animation-delay: 0.2s; }
        .msg-thinking .dot:nth-child(3) { animation-delay: 0.4s; }
        @keyframes msg-dot-bounce {
          0%, 80%, 100% { transform: translateY(0); opacity: 0.35; }
          40% { transform: translateY(-5px); opacity: 1; }
        }
        @media (prefers-reduced-motion: reduce) {
          .msg-thinking .dot { animation: none; }
        }
        .msg-markdown > * {
          max-width: 100%;
        }
        .msg-markdown pre {
          overflow-x: hidden;
          max-width: 100%;
          margin: 8px 0;
          padding: 12px;
          background: #F7F9FB;
          border: 1px solid ${CHAT_THEME.divider};
          border-radius: 8px;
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
          border: 1px solid ${CHAT_THEME.bubbleBorder};
          margin: 8px 0;
        }
        .msg-markdown th, .msg-markdown td {
          word-break: break-word;
          overflow-wrap: break-word;
          padding: 6px 8px;
          border: 1px solid ${CHAT_THEME.bubbleBorder};
        }
        .msg-markdown th {
          background: #F7F9FB;
          font-weight: 600;
        }
        .msg-markdown tr:nth-child(even) td {
          background: #FBFCFE;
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
