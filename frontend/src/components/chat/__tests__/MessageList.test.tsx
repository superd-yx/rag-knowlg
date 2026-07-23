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
        messagesEndRef={createMessagesEndRef()}
      />,
    );

    // user 角色消息不渲染点赞/点踩按钮
    expect(screen.queryByRole('button', { name: '有用' })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: '无用' })).not.toBeInTheDocument();
  });
});
