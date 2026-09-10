'use client';
import React, { useState, useEffect, useRef } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Button, message, Typography } from 'antd';
import { CloseOutlined, MessageOutlined, RobotOutlined } from '@ant-design/icons';
import { chatApi, analyticsApi, skillApi } from '@/services/api';
import { ChatSession, ChatMessage, HotQuestion, ChainTrace } from '@/types';
import { useChatStore, useAuthStore } from '@/stores';
import { showErrorMessage } from '@/utils/errorMessage';
import SessionList from '@/components/chat/SessionList';
import MessageList from '@/components/chat/MessageList';
import HotQuestions from '@/components/chat/HotQuestions';
import SourceDrawer, { SourceItem } from '@/components/chat/SourceDrawer';
import EvidenceChainDrawer from '@/components/chat/EvidenceChainDrawer';
import ChatInputBar from '@/components/chat/ChatInputBar';
import { CHAT_THEME } from '@/components/chat/theme';

const { Text } = Typography;

// DashboardLayout Content 可用高度推导：视口 100vh - Header 64 - Content margin 24×2 - padding 24×2 = calc(100vh - 160px)
const CHAT_CONTENT_HEIGHT = 'calc(100vh - 160px)';

export default function ChatPage() {
  const router = useRouter();
  const searchParams = useSearchParams();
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
  const { user } = useAuthStore();
  // P2 聊天头：当前会话标题 + 参与者首字（AI 机器人 + 当前用户）
  const currentSession = sessions.find((s) => s.id === activeSessionId);
  const chatTitle = currentSession?.title || '新对话';
  const userName = user?.display_name || user?.username || '';
  const userChar = (userName || '我').charAt(0).toUpperCase();
  const [loading, setLoading] = useState(false);
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameValue, setRenameValue] = useState('');
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  const [sourceDrawerOpen, setSourceDrawerOpen] = useState(false);
  const [activeSource, setActiveSource] = useState<SourceItem | null>(null);
  // P0-03: 引用来源关键词高亮（记录打开 SourceDrawer 时对应的提问）
  const [activeSourceQuestion, setActiveSourceQuestion] = useState<string>('');
  // P0-03: 证据链抽屉（数据来自 SSE done 事件的 chain_trace）
  const [evidenceDrawerOpen, setEvidenceDrawerOpen] = useState(false);
  const [activeEvidenceChain, setActiveEvidenceChain] = useState<ChainTrace | Record<string, any> | null>(null);
  const [activeEvidenceQuestion, setActiveEvidenceQuestion] = useState<string>('');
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
  // UX: 流式标记 — 流式输出中滚动跟随到底部；新建/切换历史会话（非流式）定位到顶部
  const streamingRef = useRef(false);

  useEffect(() => {
    loadSessions();
    loadHotQuestions();
  }, []);

  // UX: 滚动策略 — 流式输出中跟随到底部；新建/切换历史会话（非流式）定位到顶部，便于查看对话内容
  useEffect(() => {
    const end = messagesEndRef.current;
    if (!end) return;
    // 找到 messagesEndRef 所在的滚动容器（MessageList 的 overflow:auto 容器）
    let node: HTMLElement | null = end;
    while (node && !/auto|scroll/.test(getComputedStyle(node).overflowY)) {
      node = node.parentElement;
    }
    if (!node) return;
    if (streamingRef.current) {
      node.scrollTop = node.scrollHeight; // 流式：跟随输出到底部
    } else {
      node.scrollTop = 0; // 非流式（新建/切换历史/删除）：定位到顶部
    }
  }, [messages]);

  // B2: 组件卸载时取消未完成的流 + RAF
  useEffect(() => {
    return () => {
      abortRef.current?.abort();
      if (rafIdRef.current) cancelAnimationFrame(rafIdRef.current);
    };
  }, []);

  // 治理/演示视图跳转入口（/chat?panel=evidence）：进入后自动打开最近一条可溯源回答的证据链
  const panelParam = searchParams?.get('panel');
  const autoEvidenceRef = useRef(false);
  useEffect(() => {
    if (panelParam !== 'evidence' || autoEvidenceRef.current) return;
    const lastTraceable = [...messages].reverse().find((m) => m.role === 'assistant' && m.chain_trace);
    if (!lastTraceable) return;
    autoEvidenceRef.current = true;
    handleEvidenceClick(lastTraceable);
  }, [panelParam, messages]);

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

      streamingRef.current = true;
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
                  // P0-03: 证据链/推理链（SSE done 事件携带）
                  chain_trace: data.chain_trace ?? last.chain_trace ?? null,
                  // P1-08: 活数据检索结构化结果（SSE done 事件携带）
                  data_result: data.data_result ?? last.data_result ?? null,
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

  const handleSourceClick = (source: any, question?: string) => {
    setActiveSource(source);
    setActiveSourceQuestion(question || '');
    setSourceDrawerOpen(true);
  };

  // P0-03: 打开证据链抽屉（数据来自该条回答 SSE done 事件的 chain_trace）
  function handleEvidenceClick(msg: ChatMessage) {
    if (!msg.chain_trace) {
      message.info('该回答暂无证据链数据');
      return;
    }
    // 向上回溯最近一条用户消息作为提问原文
    let question = '';
    for (let i = messages.length - 1; i >= 0; i--) {
      if (messages[i].id === msg.id) {
        for (let j = i - 1; j >= 0; j--) {
          if (messages[j].role === 'user') {
            question = messages[j].content;
            break;
          }
        }
        break;
      }
    }
    setActiveEvidenceChain(msg.chain_trace);
    setActiveEvidenceQuestion(question);
    setEvidenceDrawerOpen(true);
  }

  // P2 聊天头「溯源」：打开最近一条含溯源来源的助手回答
  const handleTraceOpen = () => {
    for (let i = messages.length - 1; i >= 0; i--) {
      const m = messages[i];
      if (m.sources && m.sources.length > 0) {
        handleSourceClick(m.sources[0]);
        return;
      }
    }
    message.info('当前会话暂无可溯源的回答');
  };

  // 定位并聚焦输入框（欢迎页卡片点击时滚动到搜索框）
  const focusChatInput = () => {
    const el = document.querySelector<HTMLTextAreaElement>('[data-chat-input]');
    el?.scrollIntoView({ behavior: 'smooth', block: 'center' });
    setTimeout(() => el?.focus(), 350);
  };

  // 知识检索卡片：定位到搜索框
  const handleKnowledgeCardClick = () => {
    focusChatInput();
  };

  // Agent 任务卡片：跳转 Agent 市场
  const handleAgentCardClick = () => {
    router.push('/agent-market');
  };

  // 文档摘要卡片：定位到搜索框并自动填充"文档摘要"技能
  const handleDocSummaryCardClick = async () => {
    focusChatInput();
    try {
      const res = await skillApi.listMySkills();
      const skills = res.data || [];
      const docSkill = skills.find(
        (s: any) => s.display_name === '文档摘要' || s.skill_name === 'document_summary'
      );
      if (docSkill) {
        setSelectedSkill(docSkill);
        message.success(`已选择技能「${docSkill.display_name}」，请添加附件后发送`);
      } else {
        message.warning('未找到「文档摘要」技能，请先在技能市场启用');
      }
    } catch {
      message.error('加载技能失败');
    }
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
          <div className="no-scrollbar" style={{ flex: 1, overflowY: 'auto', overflowX: 'hidden', display: 'flex', flexDirection: 'column', alignItems: 'center', padding: 24, minWidth: 0, width: '100%' }}>
            {/* 内层用 margin:auto 实现居中：内容超高时 margin 塌缩为 0，可完整滚动到顶部 */}
            <div style={{ margin: 'auto', width: '100%', maxWidth: 720, display: 'flex', flexDirection: 'column', alignItems: 'center' }}>
            {/* ===== 品牌区 ===== */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                textAlign: 'center',
                opacity: 0,
                animation: 'fadeInUp 0.5s ease 0s forwards',
              }}
            >
              {/* 48px 品牌图标 */}
              <div
                style={{
                  width: 48,
                  height: 48,
                  borderRadius: 'var(--radius-lg, 12px)',
                  background: 'var(--accent-primary, #2D3B5E)',
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'center',
                  boxShadow: 'var(--shadow-md, 0 4px 12px rgba(26,26,46,0.06))',
                  marginBottom: 16,
                }}
                aria-hidden="true"
              >
                <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" style={{ width: 24, height: 24, color: 'var(--accent-on-primary, #FFFFFF)' }}>
                  <path d="M21 11.5a8.38 8.38 0 0 1-.9 3.8 8.5 8.5 0 0 1-7.6 4.7 8.38 8.38 0 0 1-3.8-.9L3 21l1.9-5.7a8.38 8.38 0 0 1-.9-3.8 8.5 8.5 0 0 1 4.7-7.6 8.38 8.38 0 0 1 3.8-.9h.5a8.48 8.48 0 0 1 8 8v.5z"/>
                </svg>
              </div>
              <div
                style={{
                  fontFamily: 'var(--font-display)',
                  fontSize: 'var(--text-2xl, 22px)',
                  fontWeight: 'var(--font-semibold, 600)',
                  color: 'var(--text-primary, #1A1A2E)',
                  lineHeight: 1.3,
                  letterSpacing: 'var(--tracking-tight, -0.01em)',
                  marginBottom: 8,
                }}
              >
                企业智能助手
              </div>
              <div
                style={{
                  fontSize: 'var(--text-md, 14px)',
                  color: 'var(--text-secondary, #5A5A6E)',
                }}
              >
                {userName ? `您好，${userName}，有什么可以帮您？` : '您好，有什么可以帮您？'}
              </div>
            </div>

            {/* ===== 快捷入口 2×2 网格 ===== */}
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: 'repeat(2, 1fr)',
                gap: 16,
                width: '100%',
                marginTop: 32,
                marginBottom: 40,
              }}
            >
              {[
                {
                  icon: (
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 18, height: 18 }}>
                      <circle cx="11" cy="11" r="8"/>
                      <line x1="21" y1="21" x2="16.65" y2="16.65"/>
                    </svg>
                  ),
                  iconBg: 'var(--accent-primary-soft, #E8EAF0)',
                  iconColor: 'var(--accent-primary, #2D3B5E)',
                  title: '知识检索',
                  desc: '精准检索企业知识库内容',
                  delay: '0s',
                  action: handleKnowledgeCardClick,
                },
                {
                  icon: (
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 18, height: 18 }}>
                      <path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/>
                      <polyline points="14 2 14 8 20 8"/>
                      <line x1="8" y1="13" x2="16" y2="13"/>
                      <line x1="8" y1="17" x2="13" y2="17"/>
                    </svg>
                  ),
                  iconBg: 'var(--accent-teal-soft, #E0EDED)',
                  iconColor: 'var(--accent-teal, #2D6A6A)',
                  title: '文档摘要',
                  desc: '快速生成文档摘要和要点提取',
                  delay: '0.05s',
                  action: handleDocSummaryCardClick,
                },
                {
                  icon: (
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 18, height: 18 }}>
                      <line x1="12" y1="20" x2="12" y2="10"/>
                      <line x1="18" y1="20" x2="18" y2="4"/>
                      <line x1="6" y1="20" x2="6" y2="16"/>
                    </svg>
                  ),
                  iconBg: 'var(--accent-gold-soft, #FEF6E4)',
                  iconColor: 'var(--accent-gold, #B7791F)',
                  title: '数据分析',
                  desc: '基于知识库的智能数据查询分析',
                  delay: '0.1s',
                },
                {
                  icon: (
                    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 18, height: 18 }}>
                      <rect x="3" y="11" width="18" height="10" rx="2"/>
                      <circle cx="12" cy="5" r="2"/>
                      <path d="M12 7v4"/>
                      <line x1="8" y1="16" x2="8" y2="16"/>
                      <line x1="16" y1="16" x2="16" y2="16"/>
                    </svg>
                  ),
                  iconBg: 'var(--status-success-bg, #E8F5EE)',
                  iconColor: 'var(--status-success, #2D6A4F)',
                  title: 'Agent 任务',
                  desc: '调用专业 Agent 执行复杂任务',
                  delay: '0.25s',
                  action: handleAgentCardClick,
                },
              ].map((item) => (
                <div
                  key={item.title}
                  onClick={item.action}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    height: 100,
                    background: 'var(--bg-surface, #FFFFFF)',
                    border: '1px solid var(--border-default, #E8E6E1)',
                    borderRadius: 'var(--radius-card, 10px)',
                    padding: 20,
                    cursor: 'pointer',
                    opacity: 0,
                    animation: `fadeInUp 0.5s ease ${item.delay} forwards`,
                    transition: 'transform 200ms cubic-bezier(0.4, 0, 0.2, 1), box-shadow 200ms cubic-bezier(0.4, 0, 0.2, 1), border-color 200ms cubic-bezier(0.4, 0, 0.2, 1)',
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.transform = 'translateY(-2px)';
                    e.currentTarget.style.boxShadow = 'var(--shadow-md, 0 4px 12px rgba(26,26,46,0.06))';
                    e.currentTarget.style.borderColor = 'var(--accent-primary, #2D3B5E)';
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.transform = 'translateY(0)';
                    e.currentTarget.style.boxShadow = 'none';
                    e.currentTarget.style.borderColor = 'var(--border-default, #E8E6E1)';
                  }}
                >
                  <div
                    style={{
                      width: 32,
                      height: 32,
                      borderRadius: 'var(--radius-full, 9999px)',
                      display: 'flex',
                      alignItems: 'center',
                      justifyContent: 'center',
                      flexShrink: 0,
                      background: item.iconBg,
                      color: item.iconColor,
                    }}
                    aria-hidden="true"
                  >
                    {item.icon}
                  </div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 2, minWidth: 0 }}>
                    <div
                      style={{
                        fontSize: 'var(--text-md, 14px)',
                        fontWeight: 'var(--font-semibold, 600)',
                        color: 'var(--text-primary, #1A1A2E)',
                        lineHeight: 1.3,
                      }}
                    >
                      {item.title}
                    </div>
                    <div
                      style={{
                        fontSize: 'var(--text-sm, 12px)',
                        color: 'var(--text-tertiary, #8E8E9E)',
                        lineHeight: 1.5,
                        overflow: 'hidden',
                        textOverflow: 'ellipsis',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      {item.desc}
                    </div>
                  </div>
                </div>
              ))}
            </div>

            <HotQuestions questions={hotQuestions} onSelect={handleHotQuestion} />

            {/* ===== 底部提示 ===== */}
            <div
              style={{
                marginTop: 32,
                display: 'flex',
                flexDirection: 'column',
                alignItems: 'center',
                gap: 16,
                width: '100%',
                opacity: 0,
                animation: 'fadeInUp 0.5s ease 0.7s forwards',
              }}
            >
              <div
                style={{
                  fontSize: 'var(--text-base, 13px)',
                  color: 'var(--text-tertiary, #8E8E9E)',
                  textAlign: 'center',
                }}
              >
                💡 您可以输入问题，或选择技能/Agent 开始智能对话
              </div>
              <div style={{ display: 'flex', gap: 12 }}>
                <button
                  type="button"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '8px 20px',
                    fontSize: 'var(--text-md, 14px)',
                    fontWeight: 'var(--font-medium, 500)',
                    fontFamily: 'var(--font-body)',
                    color: 'var(--accent-primary, #2D3B5E)',
                    background: 'transparent',
                    border: '1px solid var(--accent-primary, #2D3B5E)',
                    borderRadius: 'var(--radius-btn, 8px)',
                    cursor: 'pointer',
                    transition: 'background 200ms cubic-bezier(0.4, 0, 0.2, 1), color 200ms cubic-bezier(0.4, 0, 0.2, 1), box-shadow 200ms cubic-bezier(0.4, 0, 0.2, 1)',
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.background = 'var(--accent-primary, #2D3B5E)';
                    e.currentTarget.style.color = 'var(--accent-on-primary, #FFFFFF)';
                    e.currentTarget.style.boxShadow = 'var(--shadow-sm, 0 1px 3px rgba(26,26,46,0.04))';
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.background = 'transparent';
                    e.currentTarget.style.color = 'var(--accent-primary, #2D3B5E)';
                    e.currentTarget.style.boxShadow = 'none';
                  }}
                  onClick={() => {
                    // 触发技能选择器
                    document.querySelector<HTMLButtonElement>('[data-trigger="skill"]')?.click();
                  }}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 16, height: 16 }}>
                    <polygon points="12 2 15.09 8.26 22 9.27 17 14.14 18.18 21.02 12 17.77 5.82 21.02 7 14.14 2 9.27 8.91 8.26 12 2"/>
                  </svg>
                  选择技能
                </button>
                <button
                  type="button"
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 8,
                    padding: '8px 20px',
                    fontSize: 'var(--text-md, 14px)',
                    fontWeight: 'var(--font-medium, 500)',
                    fontFamily: 'var(--font-body)',
                    color: 'var(--accent-primary, #2D3B5E)',
                    background: 'transparent',
                    border: '1px solid var(--accent-primary, #2D3B5E)',
                    borderRadius: 'var(--radius-btn, 8px)',
                    cursor: 'pointer',
                    transition: 'background 200ms cubic-bezier(0.4, 0, 0.2, 1), color 200ms cubic-bezier(0.4, 0, 0.2, 1), box-shadow 200ms cubic-bezier(0.4, 0, 0.2, 1)',
                  }}
                  onMouseEnter={(e) => {
                    e.currentTarget.style.background = 'var(--accent-primary, #2D3B5E)';
                    e.currentTarget.style.color = 'var(--accent-on-primary, #FFFFFF)';
                    e.currentTarget.style.boxShadow = 'var(--shadow-sm, 0 1px 3px rgba(26,26,46,0.04))';
                  }}
                  onMouseLeave={(e) => {
                    e.currentTarget.style.background = 'transparent';
                    e.currentTarget.style.color = 'var(--accent-primary, #2D3B5E)';
                    e.currentTarget.style.boxShadow = 'none';
                  }}
                  onClick={() => {
                    // 触发 Agent 选择器
                    document.querySelector<HTMLButtonElement>('[data-trigger="agent"]')?.click();
                  }}
                >
                  <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" style={{ width: 16, height: 16 }}>
                    <rect x="3" y="11" width="18" height="10" rx="2"/>
                    <circle cx="12" cy="5" r="2"/>
                    <path d="M12 7v4"/>
                  </svg>
                  选择 Agent
                </button>
              </div>
            </div>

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
          </div>
        ) : (
          <>
            {/* P2 聊天头：标题 + 参与者头像堆叠 + 溯源按钮（对齐 chat.html .chat-header） */}
            <div style={{ height: 52, flexShrink: 0, display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '0 20px', borderBottom: `1px solid ${CHAT_THEME.divider}`, background: 'var(--bg-surface, #FFFFFF)' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
                <span style={{ fontSize: 14, fontWeight: 600, color: CHAT_THEME.textPrimary, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {chatTitle}
                </span>
                {/* 参与者头像堆叠：AI 机器人 + 当前用户首字（margin-left -6 环形叠放） */}
                <div style={{ display: 'flex', alignItems: 'center' }}>
                  <div title="企业智能助手" style={{ width: 22, height: 22, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', background: CHAT_THEME.primary, color: '#fff', border: '2px solid var(--bg-surface, #fff)', flexShrink: 0 }}>
                    <RobotOutlined style={{ fontSize: 12 }} />
                  </div>
                  <div title={userName || '我'} style={{ width: 22, height: 22, borderRadius: '50%', display: 'flex', alignItems: 'center', justifyContent: 'center', marginLeft: -6, background: 'var(--accent-teal, #2D6A6A)', color: '#fff', border: '2px solid var(--bg-surface, #fff)', flexShrink: 0, fontSize: 12, fontWeight: 600 }}>
                    {userChar}
                  </div>
                </div>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
                <Button
                  size="small"
                  type="text"
                  onClick={handleTraceOpen}
                  style={{ display: 'inline-flex', alignItems: 'center', gap: 4, padding: '4px 10px', borderRadius: 8, height: 28, color: CHAT_THEME.textSecondary, fontSize: 12, fontWeight: 500 }}
                >
                  <span role="img" aria-hidden="true" style={{ fontSize: 13 }}>🔗</span>
                  溯源
                </Button>
              </div>
            </div>
            <MessageList
              messages={messages}
              loading={loading}
              onFeedback={handleFeedback}
              onSourceClick={handleSourceClick}
              onEvidenceClick={handleEvidenceClick}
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
      <SourceDrawer open={sourceDrawerOpen} source={activeSource} question={activeSourceQuestion} onClose={() => setSourceDrawerOpen(false)} />

      {/* P0-03: 证据链 / 推理链 Drawer */}
      <EvidenceChainDrawer
        open={evidenceDrawerOpen}
        chainTrace={activeEvidenceChain}
        question={activeEvidenceQuestion}
        onClose={() => setEvidenceDrawerOpen(false)}
      />

    </div>
  );
}
