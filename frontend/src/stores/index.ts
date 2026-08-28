// 全局状态管理
import { create } from 'zustand';
import type { User, ChatSession, ChatMessage, Skill, AgentTemplate } from '@/types';

interface AuthStore {
  user: User | null;
  isAuthenticated: boolean;
  // 平台级租户切换：当前选中租户（仅 super_admin/admin 可切换）
  currentTenantId: string | null;
  canSwitchTenant: boolean;
  setUser: (user: User) => void;
  setCurrentTenantId: (id: string | null) => void;
  logout: () => void;
}

function readStoredTenant(): string | null {
  if (typeof window === 'undefined') return null;
  return localStorage.getItem('current_tenant_id');
}

export const useAuthStore = create<AuthStore>((set) => ({
  user: null,
  isAuthenticated: false,
  currentTenantId: readStoredTenant(),
  canSwitchTenant: false,
  setUser: (user) => set({
    user,
    isAuthenticated: true,
    canSwitchTenant: user?.role === 'super_admin' || user?.role === 'admin',
  }),
  setCurrentTenantId: (id) => {
    if (typeof window !== 'undefined') {
      if (id) localStorage.setItem('current_tenant_id', id);
      else localStorage.removeItem('current_tenant_id');
    }
    set({ currentTenantId: id });
  },
  logout: () => {
    if (typeof window !== 'undefined') localStorage.removeItem('current_tenant_id');
    set({ user: null, isAuthenticated: false, currentTenantId: null, canSwitchTenant: false });
  },
}));

interface UIStore {
  sidebarCollapsed: boolean;
  toggleSidebar: () => void;
  // v2 主题：浅色/暗色（持久化到 localStorage，key: rag-v2-theme）
  theme: 'light' | 'dark';
  toggleTheme: () => void;
}

function readStoredTheme(): 'light' | 'dark' {
  if (typeof window === 'undefined') return 'light';
  return localStorage.getItem('rag-v2-theme') === 'dark' ? 'dark' : 'light';
}

export const useUIStore = create<UIStore>((set) => ({
  sidebarCollapsed: false,
  toggleSidebar: () => set((s) => ({ sidebarCollapsed: !s.sidebarCollapsed })),
  theme: readStoredTheme(),
  toggleTheme: () => {
    set((s) => {
      const next: 'light' | 'dark' = s.theme === 'dark' ? 'light' : 'dark';
      if (typeof window !== 'undefined') localStorage.setItem('rag-v2-theme', next);
      return { theme: next };
    });
  },
}));

// 聊天输入区相关状态（切换菜单时需保留）
export interface ChatAttachment {
  id: string;
  name: string;
  type: string;
}

export interface ChatSelectedKnowledgeItem {
  id: string;
  title: string;
  kb_name?: string;
}

interface ChatStore {
  sessions: ChatSession[];
  activeSessionId: string | null;
  messages: ChatMessage[];
  // 输入区状态（切换菜单保留）
  inputValue: string;
  attachments: ChatAttachment[];
  uploadingAttachment: boolean;
  selectedSkill: Skill | null;
  selectedKnowledgeItems: ChatSelectedKnowledgeItem[];
  selectedAgentTemplate: AgentTemplate | null;
  quotedMessage: ChatMessage | null;

  setSessions: (sessions: ChatSession[]) => void;
  setActiveSession: (id: string | null) => void;
  setMessages: (messages: ChatMessage[]) => void;
  addMessage: (message: ChatMessage) => void;
  updateLastMessage: (content: string) => void;
  removeSession: (id: string) => void;
  updateSession: (id: string, title: string) => void;
  reset: () => void;

  // 输入区状态 setter
  setInputValue: (v: string) => void;
  setAttachments: (a: ChatAttachment[]) => void;
  addAttachment: (a: ChatAttachment) => void;
  removeAttachment: (index: number) => void;
  clearAttachments: () => void;
  setUploadingAttachment: (b: boolean) => void;
  setSelectedSkill: (s: Skill | null) => void;
  setSelectedKnowledgeItems: (items: ChatSelectedKnowledgeItem[]) => void;
  setSelectedAgentTemplate: (a: AgentTemplate | null) => void;
  setQuotedMessage: (m: ChatMessage | null) => void;
  // 清空输入区（发送消息后调用）
  clearInputContext: () => void;
}

export const useChatStore = create<ChatStore>((set) => ({
  sessions: [],
  activeSessionId: null,
  messages: [],
  inputValue: '',
  attachments: [],
  uploadingAttachment: false,
  selectedSkill: null,
  selectedKnowledgeItems: [],
  selectedAgentTemplate: null,
  quotedMessage: null,

  setSessions: (sessions) => set({ sessions }),
  setActiveSession: (id) => set({ activeSessionId: id }),
  setMessages: (messages) => set({ messages }),
  addMessage: (message) => set((state) => ({ messages: [...state.messages, message] })),
  updateLastMessage: (content) => set((state) => {
    const msgs = [...state.messages];
    if (msgs.length > 0) {
      msgs[msgs.length - 1] = { ...msgs[msgs.length - 1], content };
    }
    return { messages: msgs };
  }),
  removeSession: (id) => set((state) => ({
    sessions: state.sessions.filter((s) => s.id !== id),
    activeSessionId: state.activeSessionId === id ? null : state.activeSessionId,
    messages: state.activeSessionId === id ? [] : state.messages,
  })),
  updateSession: (id, title) => set((state) => ({
    sessions: state.sessions.map((s) => (s.id === id ? { ...s, title } : s)),
  })),
  reset: () => set({
    sessions: [], activeSessionId: null, messages: [],
    inputValue: '', attachments: [], uploadingAttachment: false,
    selectedSkill: null, selectedKnowledgeItems: [], selectedAgentTemplate: null, quotedMessage: null,
  }),

  setInputValue: (v) => set({ inputValue: v }),
  setAttachments: (a) => set({ attachments: a }),
  addAttachment: (a) => set((state) => ({ attachments: [...state.attachments, a] })),
  removeAttachment: (index) => set((state) => ({
    attachments: state.attachments.filter((_, i) => i !== index),
  })),
  clearAttachments: () => set({ attachments: [] }),
  setUploadingAttachment: (b) => set({ uploadingAttachment: b }),
  setSelectedSkill: (s) => set({ selectedSkill: s }),
  setSelectedKnowledgeItems: (items) => set({ selectedKnowledgeItems: items }),
  setSelectedAgentTemplate: (a) => set({ selectedAgentTemplate: a }),
  setQuotedMessage: (m) => set({ quotedMessage: m }),
  clearInputContext: () => set({
    inputValue: '',
    attachments: [],
    selectedSkill: null,
    selectedKnowledgeItems: [],
    selectedAgentTemplate: null,
    quotedMessage: null,
  }),
}));