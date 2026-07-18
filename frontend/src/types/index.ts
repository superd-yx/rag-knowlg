// API 类型定义

export interface User {
  id: string;
  username: string;
  email: string;
  role: string;
  status: string;
  display_name?: string;
  avatar?: string;
  created_at: string;
  employee_no?: string;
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
  created_by_name?: string;
  created_at: string;
}

export interface KnowledgeItem {
  id: string;
  kb_id: string;
  kb_name?: string;
  title: string;
  content: string;
  content_type: string;
  file_type: string;
  file_size: number;
  tags: string[];
  status: string;
  version: number;
  created_by_name?: string;
  updated_by_name?: string;
  approved_by_name?: string;
  created_at: string;
  updated_at?: string;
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
  feedback?: 'like' | 'dislike' | null;
}

export interface ApprovalRequest {
  id: string;
  ticket_id?: string;  // 审批电子流 ID（含时间戳，格式 APR{YYYYMMDDHHmmss}{6位hash}）
  workflow_id: string;
  knowledge_id: string;
  submitter_id: string;
  status: string;
  current_step: number;
  submitter_name?: string;
  knowledge_title?: string;
  current_step_name?: string;
  workflow_steps?: any[];
  workflow_name?: string;
  request_type?: string;  // 'knowledge_item' | 'qa_pairs'
  qa_count?: number;      // 关联 QA 对数量（仅 qa_pairs 类型）
  created_at: string;
  updated_at?: string;
  current_assignee_id?: string;
  current_assignee_name?: string;
  current_assignee_employee_no?: string;
}

export interface ApprovalStep {
  name?: string;
  role?: string;
  approver_ids?: string[];
  approvers?: { id: string; name: string; employee_no: string }[];
  [key: string]: any;
}

export interface ApprovalRecordItem {
  id: string;
  approver_name: string;
  approver_employee_no?: string;
  step: number;
  action: 'approve' | 'reject' | 'delegate';
  comment?: string;
  delegate_to_name?: string;
  delegate_to_employee_no?: string;
  delegate_reason?: string;
  created_at: string;
}

export interface KnowledgeVersion {
  id: string | null;
  item_id: string;
  version: number;
  title?: string;
  content?: string;
  tags: any[];
  changed_by?: string | null;
  change_reason?: string | null;
  created_at: string;
}

export interface VersionDiff {
  from_version: number;
  to_version: number;
  from_content: string | null;
  to_content: string | null;
  diff: string[];
  html_diff: string;
}

export interface QAPair {
  id: string;
  knowledge_id: string;
  question: string;
  answer: string;
  qa_type: string;
  quality_score: number;
  status: string;
  ask_count: number;
  approval_request_id?: string;
  created_at: string;
}

export interface AnalyticsOverview {
  knowledge: { total_bases: number; total_items: number; pending_review: number };
  chat: { total_sessions: number; today_messages: number };
  users: { total_users: number };
  quality?: {
    recall_rate: number;
    hit_rate: number;
    satisfaction_rate: number;
    accuracy_rate: number;
    avg_latency_ms: number;
    avg_ttft_ms: number;
  };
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

export interface HotQuestion {
  id: string;
  question: string;
  category?: string;
  sort_order: number;
}
