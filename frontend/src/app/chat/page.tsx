'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Button, message, Typography } from 'antd';
import { CloseOutlined, MessageOutlined, RobotOutlined } from '@ant-design/icons';
import { chatApi, analyticsApi } from '@/services/api';
import { ChatSession, ChatMessage, HotQuestion } from '@/types';
import { useChatStore } from '@/stores';
import { showErrorMessage } from '@/utils/errorMessage';
import SessionList from '@/components/chat/SessionList';
import MessageList from '@/components/chat/MessageList';
import HotQuestions from '@/components/chat/HotQuestions';
import SourceDrawer, { SourceItem } from '@/components/chat/SourceDrawer';
import ChatInputBar from '@/components/chat/ChatInputBar';
import { CHAT_THEME } from '@/components/chat/theme';

const { Text } = Typography;

// DashboardLayout Content 可用高度推导：视口 100vh - Header 64 - Content margin 24×2 - padding 24×2 = calc(100vh - 160px)
const CHAT_CONTENT_HEIGHT = 'calc(100vh - 160px)';

export default function ChatPage() {
  // 输入区状态（inputValue/attachments/selectedSkill/selectedKnowledgeItems/quotedMessage）放入全局 store，
  // 切换菜单时组件卸载也不会丢失，返回时仍可恢复输入上下文与附件预览
  const {
    sessions, activeSessionId, messages, setSessions, setActiveSession, setMessages, addMessage, updateLastMessage, removeSession, updateSession,
    inputValue, setInputValue,
    attachments, addAttachment, removeAttachment,
    uploadingAttachment, setUploadingAttachment,
    selectedSkill, setSelectedSkill,
    selectedKnowledgeItems, setSelectedKnowledgeItems,
    selectedAgentTemplate, setSelectedAgentTemplate,
    quotedMessage, setQuotedMessage,
    clearInputContext,
  } = useChatStore();
  const [loading, setLoading] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  const [sourceDrawerOpen, setSourceDrawerOpen] = useState(false);
  const [activeSource, setActiveSource] = useState<SourceItem | null>(null);
  // 置顶会话（localStorage 持久化，前端功能，无需后端字段）
  const [pinnedSessionIds, setPinnedSessionIds] = useState<string[]>(() => {
    if (typeof window === 'undefined') return [];
    try {
      const raw = localStorage.getItem('chat_pinned_sessions');
      return raw ? JSON.parse(raw) : [];
    } catch {
      return [];
    }
  });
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

  // 置顶/取消置顶（localStorage 持久化）
  const handleTogglePin = (sessionId: string) => {
    setPinnedSessionIds((prev) => {
      const next = prev.includes(sessionId)
        ? prev.filter((id) => id !== sessionId)
        : [...prev, sessionId];
      try {
        localStorage.setItem('chat_pinned_sessions', JSON.stringify(next));
      } catch {}
      return next;
    });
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
      addAttachment({ id: data.attachment_id, name: data.file_name, type: data.file_type });
      message.success(`附件 ${data.file_name} 上传成功`);
    } catch (err: any) {
      showErrorMessage(err, '附件上传失败');
    } finally {
      setUploadingAttachment(false);
    }
    return false;
  };

  const sendMessage = async (text: string, sessionId: string) => {
    // 附件已上传到服务端，发送 attachment_ids 让后端读取解析文本
    const attachmentIds = attachments.map(a => a.id);
    const attachmentNames = attachments.map(a => a.name);
    // 引用历史对话：发送 quoted_message_id 让后端注入被引用消息内容+附件
    const quotedMessageId = quotedMessage?.id || null;
    // 技能/知识条目（UI 选择器）：发送 ID 让后端调用技能/注入知识条目上下文
    const skillId = selectedSkill?.id || null;
    const knowledgeItemIds = selectedKnowledgeItems.map(i => i.id);
    // Agent 模板（UI 选择器）：发送 agent_template_id 让后端调用 Agent 执行
    const agentTemplateId = selectedAgentTemplate?.id || null;

    // 用户消息预览：拼装技能/知识条目/Agent/附件标记，便于用户辨识本次提问上下文
    const previewParts: string[] = [];
    if (selectedAgentTemplate) {
      previewParts.push(`🤖 Agent: ${selectedAgentTemplate.display_name || selectedAgentTemplate.name}`);
    }
    if (selectedSkill) {
      previewParts.push(`⚡ 技能: ${selectedSkill.display_name}`);
    }
    if (knowledgeItemIds.length > 0) {
      previewParts.push(`📄 知识条目: ${selectedKnowledgeItems.map(i => i.title).join('、')}`);
    }
    if (attachmentNames.length > 0) {
      previewParts.push(`📎 附件: ${attachmentNames.join(', ')}`);
    }
    const previewContent = text + (previewParts.length > 0 ? `\n\n${previewParts.join('  |  ')}` : '');

    addMessage({ id: 'temp-user-' + Date.now(), session_id: sessionId, role: 'user', content: previewContent, sources: [], intent: '', tokens_used: 0, created_at: new Date().toISOString(), attachments: attachments.map(a => ({ attachment_id: a.id, file_name: a.name, file_type: a.type })) });
    clearInputContext();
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
        body: JSON.stringify({ content: text, attachment_ids: attachmentIds, quoted_message_id: quotedMessageId, skill_id: skillId, knowledge_item_ids: knowledgeItemIds, agent_template_id: agentTemplateId }),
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
                  sources: data.sources ?? (last.sources || []),
                  tokens_used: data.tokens_used ?? last.tokens_used,
                  progress: null,  // 清除进度条
                };
              }
              setMessages(updated);
            } else if (eventType === 'progress') {
              // 多文档处理进度事件 — 更新最后一条 assistant 消息的 progress 字段
              const currentMessages = useChatStore.getState().messages;
              const updated = [...currentMessages];
              const last = updated[updated.length - 1];
              if (last && last.role === 'assistant') {
                updated[updated.length - 1] = {
                  ...last,
                  progress: {
                    completed: data.completed,
                    total: data.total,
                    doc_name: data.doc_name,
                    status: data.status,
                  },
                };
                setMessages(updated);
              }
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
    // 有技能+上下文（知识条目或附件）时允许空输入，直接按技能执行
    const hasSkill = !!selectedSkill;
    const hasAgent = !!selectedAgentTemplate;
    const hasContext = selectedKnowledgeItems.length > 0 || attachments.length > 0;
    if (!inputValue.trim() && !(hasSkill && hasContext) && !(hasAgent && hasContext) && attachments.length === 0) return;

    // 如果没有活跃会话，先创建一个
    let sessionId = activeSessionId;
    if (!sessionId) {
      sessionId = await createSessionAndGetId();
      if (!sessionId) return;
    }

    let text = inputValue.trim();
    // 有技能/Agent+上下文但输入为空时，填充默认提示文本，便于会话命名和用户消息展示
    if (!text && (hasSkill || hasAgent) && hasContext) {
      const ctxLabel = attachments.length > 0 ? '附件' : '知识条目';
      const execName = hasAgent ? (selectedAgentTemplate!.display_name || selectedAgentTemplate!.name) : selectedSkill!.display_name;
      const execType = hasAgent ? 'Agent' : '技能';
      text = `请基于以下${ctxLabel}内容执行「${execName}」${execType}`;
    }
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

  // 停止生成：flush 最后一帧 token + 中断 fetch 流
  const handleStop = () => {
    // 先 flush 未渲染的 token，避免丢失已接收内容
    if (rafIdRef.current !== null) {
      cancelAnimationFrame(rafIdRef.current);
      rafIdRef.current = null;
    }
    if (tokenBufferRef.current) {
      updateLastMessage(tokenBufferRef.current);
    }
    // 中断 fetch（触发 AbortError → finally 中 setLoading(false)）
    abortRef.current?.abort();
  };

  const handleSourceClick = (source: any) => {
    setActiveSource(source);
    setSourceDrawerOpen(true);
  };

  // 引用对话：再次点击同一条消息则取消引用
  const handleQuote = (msg: ChatMessage) => {
    const current = useChatStore.getState().quotedMessage;
    setQuotedMessage(current?.id === msg.id ? null : msg);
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

  return (
    <div style={{ display: 'flex', height: CHAT_CONTENT_HEIGHT, minWidth: 0 }}>
      <SessionList
        sessions={sessions}
        activeSessionId={activeSessionId}
        renamingId={renamingId}
        renameValue={renameValue}
        pinnedSessionIds={pinnedSessionIds}
        onTogglePin={handleTogglePin}
        onSelect={handleSelectSession}
        onDelete={handleDelete}
        onRename={handleRename}
        onNewSession={handleNewSession}
        onRenameValueChange={setRenameValue}
        onRenameSubmit={handleRenameSubmit}
      />

      <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column', height: '100%', overflow: 'hidden' }}>
        {!activeSessionId ? (
          <div style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', padding: 24, minWidth: 0 }}>
            <div style={{ textAlign: 'center', marginBottom: 32 }}>
              <div
                style={{
                  width: 56,
                  height: 56,
                  borderRadius: 16,
                  background: CHAT_THEME.primaryWeak,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  margin: '0 auto 16px',
                }}
              >
                <RobotOutlined style={{ fontSize: 28, color: CHAT_THEME.primary }} />
              </div>
              <div style={{ fontSize: 22, fontWeight: 600, color: CHAT_THEME.textPrimary, marginBottom: 8 }}>
                制造业知识智能助手
              </div>
              <Text style={{ fontSize: 14, color: CHAT_THEME.textSecondary }}>
                基于 RAG 技术，为您提供专业的制造业知识问答服务
              </Text>
            </div>
            <HotQuestions questions={hotQuestions} onSelect={handleHotQuestion} />
            <div style={{ width: '100%', maxWidth: 720, marginTop: 24 }}>
              <ChatInputBar
                inputValue={inputValue}
                onInputChange={setInputValue}
                onSend={handleSend}
                loading={loading}
                onStop={handleStop}
                attachments={attachments}
                onUploadAttachment={handleFileUpload}
                onRemoveAttachment={removeAttachment}
                uploadingAttachment={uploadingAttachment}
                selectedSkill={selectedSkill}
                onSelectedSkillChange={setSelectedSkill}
                selectedKnowledgeItems={selectedKnowledgeItems}
                onSelectedKnowledgeItemsChange={setSelectedKnowledgeItems}
                selectedAgentTemplate={selectedAgentTemplate}
                onSelectedAgentTemplateChange={setSelectedAgentTemplate}
                placeholder="您的问题，按 Enter 发送…"
              />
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
              <div style={{ padding: '8px 16px', borderBottom: `1px solid ${CHAT_THEME.divider}`, borderLeft: `3px solid ${CHAT_THEME.primary}`, display: 'flex', alignItems: 'center', gap: 8, background: CHAT_THEME.sourceChipBg }}>
                <MessageOutlined style={{ color: CHAT_THEME.primary, flexShrink: 0 }} />
                <div style={{ flex: 1, overflow: 'hidden' }}>
                  <div style={{ fontSize: 11, color: CHAT_THEME.textSecondary }}>
                    引用{quotedMessage.role === 'user' ? '用户' : '助手'}消息{quotedMessage.attachments && quotedMessage.attachments.length > 0 ? `（含附件：${quotedMessage.attachments.map(a => a.file_name).join('、')}）` : ''}
                  </div>
                  <div style={{ fontSize: 13, color: CHAT_THEME.textPrimary, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                    {quotedMessage.content.split('\n\n📎 附件:')[0].slice(0, 100)}
                  </div>
                </div>
                <Button type="text" size="small" icon={<CloseOutlined />} onClick={() => setQuotedMessage(null)} aria-label="取消引用" />
              </div>
            )}
            <div style={{ padding: '12px 16px', borderTop: `1px solid ${CHAT_THEME.divider}` }}>
              <ChatInputBar
                inputValue={inputValue}
                onInputChange={setInputValue}
                onSend={handleSend}
                loading={loading}
                onStop={handleStop}
                attachments={attachments}
                onUploadAttachment={handleFileUpload}
                onRemoveAttachment={removeAttachment}
                uploadingAttachment={uploadingAttachment}
                selectedSkill={selectedSkill}
                onSelectedSkillChange={setSelectedSkill}
                selectedKnowledgeItems={selectedKnowledgeItems}
                onSelectedKnowledgeItemsChange={setSelectedKnowledgeItems}
                selectedAgentTemplate={selectedAgentTemplate}
                onSelectedAgentTemplateChange={setSelectedAgentTemplate}
                placeholder="输入您的问题，按 Enter 发送…"
              />
            </div>
          </>
        )}
      </div>

      {/* 溯源 Drawer */}
      <SourceDrawer open={sourceDrawerOpen} source={activeSource} onClose={() => setSourceDrawerOpen(false)} />

    </div>
  );
}
