// API 类型定义

export interface User {
  id: string;
  username: string;
  email: string;
  role: string;
  status: string;
  created_at: string;
}

export interface KnowledgeBase {
  id: string;
  name: string;
  description: string;
  category: string;
  chunk_strategy: string;
  status: string;
  doc_count: number;
  chunk_count: number;
  created_at: string;
}

export interface KnowledgeItem {
  id: string;
  kb_id: string;
  title: string;
  content: string;
  content_type: string;
  file_type: string;
  file_size: number;
  tags: string[];
  status: string;
  version: number;
  created_at: string;
}

export interface ChatSession {
  id: string;
  title: string;
  status: string;
  message_count: number;
  created_at: string;
  updated_at: string;
}

export interface ChatMessage {
  id: string;
  session_id: string;
  role: 'user' | 'assistant' | 'system';
  content: string;
  sources: any[];
  intent: string;
  tokens_used: number;
  created_at: string;
}

export interface ApprovalRequest {
  id: string;
  workflow_id: string;
  knowledge_id: string;
  submitter_id: string;
  status: string;
  current_step: number;
  created_at: string;
}

export interface AnalyticsOverview {
  knowledge: { total_bases: number; total_items: number; pending_review: number };
  chat: { total_sessions: number; today_messages: number };
  users: { total_users: number };
}

export interface ApiResponse<T = any> {
  success: boolean;
  message: string;
  data: T;
}

export interface PaginatedData<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
  total_pages: number;
}