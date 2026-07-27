import { describe, it, expect, vi } from 'vitest';
import React from 'react';
import { render, screen, fireEvent } from '@testing-library/react';
import MessageList from '../MessageList';
import type { ChatMessage } from '@/types';

const makeAssistantMessage = (overrides: Partial<ChatMessage> = {}): ChatMessage => ({
  id: 'msg-1',
  session_id: 'session-1',
  role: 'assistant',
  content: '这是一条测试回答',
  sources: [],
  intent: 'general',
  tokens_used: 0,
  created_at: '2024-01-01T00:00:00Z',
  feedback: null,
  ...overrides,
});

const makeUserMessage = (overrides: Partial<ChatMessage> = {}): ChatMessage => ({
  id: 'msg-2',
  session_id: 'session-1',
  role: 'user',
  content: '这是一个问题',
  sources: [],
  intent: 'general',
  tokens_used: 0,
  created_at: '2024-01-01T00:00:00Z',
  feedback: null,
  ...overrides,
});

const createMessagesEndRef = () => ({ current: null }) as React.RefObject<HTMLDivElement>;

describe('MessageList', () => {
  it('test_dislike_button_opens_modal', async () => {
    const onFeedback = vi.fn();
    const onSourceClick = vi.fn();
    render(
      <MessageList
        messages={[makeAssistantMessage()]}
        loading={false}
        onFeedback={onFeedback}
        onSourceClick={onSourceClick}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 点击点踩按钮（aria-label="无用"），应弹出 Modal
    const dislikeButton = screen.getByRole('button', { name: '无用' });
    fireEvent.click(dislikeButton);

    // 验证 Modal 标题出现
    expect(await screen.findByText('感谢您的反馈')).toBeInTheDocument();
    // 验证 Modal 内包含 TextArea（通过 placeholder 定位）
    expect(
      screen.getByPlaceholderText(/例如：答案过时、与问题无关、内容错误、缺少关键信息等/),
    ).toBeInTheDocument();
  });

  it('test_dislike_submit_calls_onfeedback_with_comment', async () => {
    const onFeedback = vi.fn();
    const onSourceClick = vi.fn();
    render(
      <MessageList
        messages={[makeAssistantMessage()]}
        loading={false}
        onFeedback={onFeedback}
        onSourceClick={onSourceClick}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 打开点踩 Modal
    fireEvent.click(screen.getByRole('button', { name: '无用' }));
    const textarea = await screen.findByPlaceholderText(/例如：答案过时/);

    // 在 TextArea 中输入反馈意见
    fireEvent.change(textarea, { target: { value: '答案不够详细' } });

    // 点击"提交意见"按钮
    fireEvent.click(screen.getByRole('button', { name: '提交意见' }));

    // 验证 onFeedback 被调用，第三参数为意见文本
    expect(onFeedback).toHaveBeenCalledTimes(1);
    expect(onFeedback).toHaveBeenCalledWith('msg-1', false, '答案不够详细');
  });

  it('test_like_button_calls_onfeedback', () => {
    const onFeedback = vi.fn();
    const onSourceClick = vi.fn();
    render(
      <MessageList
        messages={[makeAssistantMessage()]}
        loading={false}
        onFeedback={onFeedback}
        onSourceClick={onSourceClick}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 点击点赞按钮（aria-label="有用"）
    fireEvent.click(screen.getByRole('button', { name: '有用' }));

    // 验证 onFeedback 被调用且 isHelpful=true
    expect(onFeedback).toHaveBeenCalledTimes(1);
    expect(onFeedback).toHaveBeenCalledWith('msg-1', true);

    // 验证未弹出 Modal
    expect(screen.queryByText('感谢您的反馈')).not.toBeInTheDocument();
  });

  it('test_user_message_has_no_feedback_buttons', () => {
    const onFeedback = vi.fn();
    const onSourceClick = vi.fn();
    render(
      <MessageList
        messages={[makeUserMessage()]}
        loading={false}
        onFeedback={onFeedback}
        onSourceClick={onSourceClick}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // user 角色消息不渲染点赞/点踩按钮
    expect(screen.queryByRole('button', { name: '有用' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '无用' })).not.toBeInTheDocument();
  });

  // ============================================================
  // 引用对话功能测试（新增：quoted_message_id 引用历史对话继续提问）
  // ============================================================

  it('test_assistant_message_has_quote_button', () => {
    render(
      <MessageList
        messages={[makeAssistantMessage()]}
        loading={false}
        onFeedback={vi.fn()}
        onSourceClick={vi.fn()}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // assistant 消息应有"引用此对话"按钮
    expect(screen.getByRole('button', { name: '引用此对话' })).toBeInTheDocument();
  });

  it('test_user_message_has_quote_button', () => {
    render(
      <MessageList
        messages={[makeUserMessage()]}
        loading={false}
        onFeedback={vi.fn()}
        onSourceClick={vi.fn()}
        onQuote={vi.fn()}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // user 消息也应有"引用此对话"按钮
    expect(screen.getByRole('button', { name: '引用此对话' })).toBeInTheDocument();
  });

  it('test_quote_button_calls_onquote', () => {
    const onQuote = vi.fn();
    render(
      <MessageList
        messages={[makeAssistantMessage({ id: 'msg-quote-1' })]}
        loading={false}
        onFeedback={vi.fn()}
        onSourceClick={vi.fn()}
        onQuote={onQuote}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 点击引用按钮，应调用 onQuote 并传入消息对象
    fireEvent.click(screen.getByRole('button', { name: '引用此对话' }));
    expect(onQuote).toHaveBeenCalledTimes(1);
    expect(onQuote).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'msg-quote-1', role: 'assistant' }),
    );
  });

  it('test_quoted_message_highlight_button', () => {
    // 当 quotedMessageId 匹配某条消息时，该消息的引用按钮应显示"已引用"
    render(
      <MessageList
        messages={[makeAssistantMessage({ id: 'msg-active' })]}
        loading={false}
        onFeedback={vi.fn()}
        onSourceClick={vi.fn()}
        onQuote={vi.fn()}
        quotedMessageId="msg-active"
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 按钮文字应为"已引用"
    expect(screen.getByRole('button', { name: '引用此对话' })).toHaveTextContent('已引用');
  });

  it('test_quote_button_with_attachment_message', () => {
    // 带附件的 user 消息也支持引用（核心场景：引用含附件的对话继续追问）
    const msgWithAttachment = makeUserMessage({
      id: 'msg-att',
      content: '总结这份文档\n\n📎 附件: 财务制度.docx',
      attachments: [{ attachment_id: 'att-1', file_name: '财务制度.docx', file_type: 'docx' }],
    });
    const onQuote = vi.fn();
    render(
      <MessageList
        messages={[msgWithAttachment]}
        loading={false}
        onFeedback={vi.fn()}
        onSourceClick={vi.fn()}
        onQuote={onQuote}
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // 点击引用按钮
    fireEvent.click(screen.getByRole('button', { name: '引用此对话' }));
    expect(onQuote).toHaveBeenCalledWith(
      expect.objectContaining({
        id: 'msg-att',
        attachments: expect.arrayContaining([
          expect.objectContaining({ file_name: '财务制度.docx' }),
        ]),
      }),
    );
  });
});
