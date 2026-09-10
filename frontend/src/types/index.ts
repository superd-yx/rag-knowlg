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
  department?: string;
  phone?: string;
  position?: string;
  tenant_id?: string;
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
  // 模块 A：KB 级密级策略
  default_classification?: string;
  // M1: 密级上限——库内条目密级不得超过该值
  max_classification?: string;
  allow_confidential_preview?: boolean;
  allow_confidential_download?: boolean;
  allow_secret_preview?: boolean;
  allow_secret_download?: boolean;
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
  // 模块 A：条目密级 public/internal/confidential/secret
  classification?: string;
  // 权限隔离：无权限用户的机密/绝密条目 content 为空 + permission_denied=true（后端 list 接口下发）
  permission_denied?: boolean;
  // P0-02: 知识生命周期（生效/失效时间，UTC ISO 字符串，来自后端）
  effective_at?: string | null;
  expire_at?: string | null;
  // M8: 维护责任人组与复核状态
  owner_group_id?: string | null;
  review_interval_days?: number | null;
  next_review_at?: string | null;
  needs_review?: boolean;
  created_by_name?: string;
  updated_by_name?: string;
  approved_by_name?: string;
  created_at: string;
  updated_at?: string;
}

// M8: 责任岗（维护责任人组）
export interface KnowledgeGroup {
  id: string;
  name: string;
  description?: string | null;
  parent_group_id?: string | null;
  created_at?: string;
  member_count?: number;
  members?: Array<{ user_id: string; username?: string; display_name?: string }>;
}

// 模块 A：密级类型与展示映射
export type KnowledgeClassification = 'public' | 'internal' | 'confidential' | 'secret';

export const CLASSIFICATION_LABELS: Record<KnowledgeClassification, string> = {
  public: '外部公开',
  internal: '内部公开',
  confidential: '机密',
  secret: '绝密',
};

export const CLASSIFICATION_COLORS: Record<KnowledgeClassification, string> = {
  public: 'green',
  internal: 'blue',
  confidential: 'orange',
  secret: 'red',
};

// 密级卡片色板（与知识库卡片/知识条目表格统一，hex 实色）
export const CLASSIFICATION_CARD_COLORS: Record<KnowledgeClassification, string> = {
  public: '#2D6A4F',
  internal: '#2D4A7E',
  confidential: '#B7791F',
  secret: '#B91C1C',
};

// 模块 A：KB 成员
export interface KnowledgeBaseMember {
  id: string;
  kb_id: string;
  user_id: string;
  role: 'kb_admin' | 'kb_editor' | 'kb_viewer';
  granted_at?: string;
  granted_by?: string;
  username?: string;
  display_name?: string;
}

export const KB_MEMBER_ROLE_LABELS: Record<string, string> = {
  kb_admin: '知识库管理员',
  kb_editor: '编辑者',
  kb_viewer: '只读者',
};

// 模块 A：文档访问审批
export interface DocumentAccessToken {
  id?: string;
  request_id?: string;
  user_id?: string;
  knowledge_id?: string;
  access_type: 'preview' | 'download';
  expires_at?: string;
  used_at?: string;
  status?: 'active' | 'used' | 'expired';
}

export interface DocumentAccessStatus {
  classification: string;
  // M4: DLP 水印开关/绝密下载开关运行时下发（后端 settings 下发，前端据此叠加水印/禁用下载）
  watermark_enabled?: boolean;
  secret_allow_download?: boolean;
  preview: {
    allowed: boolean;
    has_token?: boolean;
    expires_at?: string;
    request_id?: string;
    request_status?: string;
    need_approval?: boolean;
  };
  download: {
    allowed: boolean;
    has_token?: boolean;
    expires_at?: string;
    request_id?: string;
    request_status?: string;
    need_approval?: boolean;
  };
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
  attachments?: Array<{ attachment_id: string; file_name: string; file_type: string }>;
  intent: string;
  tokens_used: number;
  created_at: string;
  feedback?: 'like' | 'dislike' | null;
  progress?: {
    completed: number;
    total: number;
    doc_name: string;
    status: string;  // "started" | "completed" | "all_done"
  } | null;
  // P0-03: 检索/推理链（SSE done 事件携带，用于证据链抽屉可视化）
  chain_trace?: ChainTrace | null;
  // P1-08: 活数据检索结构化结果（SSE done 事件携带，数据类回答渲染表格/图表）
  data_result?: DataResult | null;
}

// ========== P1-08: 活数据检索结果（Text-to-SQL 数据类回答） ==========

/** 数据表格（对齐后端 data_source_engine 规范化输出） */
export interface DataTable {
  columns: string[];
  rows: Array<Record<string, string | number | boolean | null>>;
}

/** 图表配置（type 为 null 时不渲染图表） */
export interface DataChart {
  type: 'bar' | 'line' | null;
  x: string | null;
  y: string | null;
}

/** 数据类回答的结构化结果 */
export interface DataResult {
  table: DataTable;
  chart: DataChart;
  summary: string;
  sql?: string;
  table_name?: string;  // P1-08 溯源：数据来源表名（schema.table）
  data_source?: string;
  row_count?: number;
  elapsed_ms?: number;
  route?: 'data' | 'mixed';
}

// ========== P0-03: 证据链 / 推理链（对齐后端 retriever.chain_trace / chat.py done 事件） ==========

/** 单一召回源明细（vector/keyword/graph） */
export interface ChainRecallItem {
  source: string;          // vector | keyword | graph
  count: number;
  status: string;          // success | failed | skipped
  duration_ms?: number | null;
  error?: string | null;
}

/** 重排阶段 */
export interface ChainRerank {
  enabled?: boolean;
  count?: number;
  status?: string;         // success | failed | skipped
}

/** 生成阶段（由 chat.py 在 LLM 生成后补齐） */
export interface ChainGeneration {
  model?: string;
  duration_ms?: number;
  status?: string;         // success | failed | skipped
  reason?: string;         // 兜底路径（如 empty_sources_fallback）
  error?: string | null;
}

/** 推理链整体结构：问题→路由→召回→融合→重排→生成 */
export interface ChainTrace {
  question?: string | null;
  route?: string | null;            // hybrid | multi_query | cache | negative_cache | chitchat | attachment ...
  recall?: ChainRecallItem[];
  fusion?: string | null;           // rrf
  rerank?: ChainRerank | null;
  generation?: ChainGeneration | null;
}

// ========== P0-04: 问答级审计追溯（对齐 /analytics/qa-records） ==========

/** 命中文档（按 item_id+title 去重，含版本） */
export interface QARecordHitDocument {
  item_id?: string | null;
  title?: string | null;
  version?: number | null;
}

/** 命中段落（原文快照摘要 + 高亮行号） */
export interface QARecordHitChunk {
  chunk_id?: string | null;
  paragraph?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  source?: string | null;
  relevance_score?: number | null;
}

/** 证据链引用 */
export interface QARecordCitation {
  chunk_id?: string | null;
  title?: string | null;
  start_line?: number | null;
  end_line?: number | null;
  source?: string | null;
  relevance_score?: number | null;
  version?: number | null;
}

/** 问答审计记录（列表/详情共用） */
export interface QARecord {
  id: string;
  tenant_id?: string | null;
  user_id?: string | null;
  user_name?: string | null;
  session_id?: string | null;
  message_id?: string | null;
  question: string;
  intent_route?: string | null;
  hit_documents?: QARecordHitDocument[];
  hit_chunks?: QARecordHitChunk[];
  answer?: string | null;
  citations?: QARecordCitation[];
  chain_trace?: ChainTrace | Record<string, any> | null;
  feedback?: string | null;
  retention_hold?: boolean;
  retention_until?: string | null;
  created_at: string;
}

// ===== 研发质量与发布看板（CI/CD 整改引入） =====
export interface DoraMetrics {
  window_days: number;
  total_deploys: number;
  deploy_frequency_per_week: number;   // 次/周
  change_failure_rate_pct: number;     // %
  mttr_minutes: number | null;         // 分钟
  lead_time_minutes: number | null;    // 分钟（代理估计）
  estimated?: boolean;
}

export interface QualityGate {
  name: string;          // ruff / mypy / 单测 / 集成+迁移 / 覆盖率 ...
  state: 'ok' | 'fail' | 'running' | 'pending';
  detail?: string;
}

export type PipelineStepState = 'done' | 'current' | 'failed' | 'pending';

export interface PipelineStep {
  name: string;
  state: PipelineStepState;
  dur: string;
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
  request_type?: string;  // 'knowledge_item' | 'qa_pairs' | 'qa_deletion' | 'document_access' | 'knowledge_deletion'
  qa_count?: number;      // 关联 QA 对数量（仅 qa_pairs 类型）
  // 模块 A：document_access 类型字段
  access_type?: 'preview' | 'download' | 'edit';
  doc_classification?: string;
  doc_item_title?: string;
  // M8: edit 授权申请参数（时长/原因）
  edit_reason?: string;
  edit_duration_days?: number;
  // M2: 双人复核（secret 文档访问）——所需复核人数 + 已复核人
  required_approvals?: number;
  approved_by_ids?: string[];
  // 批量分组
  batch_group?: string;
  // 超时配置
  timeout_hours?: number;
  timeout_action?: 'auto_approve' | 'auto_reject' | 'notify_only';
  created_at: string;
  updated_at?: string;
  completed_at?: string;  // 流程完成时间（approved/rejected 终态）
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

export interface ApprovalNotification {
  id: string;
  title: string;
  content: string;
  notification_type: string;
  is_read: boolean;
  request_id?: string;
  created_at: string;
}

export interface ApprovalStats {
  status_counts: Record<string, number>;
  type_counts: Record<string, number>;
  pending_by_type: Record<string, number>;
  today_pending: number;
  today_reviewed: number;
  week_reviewed: number;
  avg_processing_hours: number;
  total_pending: number;
  total_approved: number;
  total_rejected: number;
}

// 设计稿独立统计 Tab：月度总量 + 环比 / 通过率 / 平均耗时 / 驳回率 / 近 N 天趋势 / 类型分布
export interface ApprovalStatsTrend {
  month_total: number;
  month_delta_pct: number | null;
  pass_rate: number;
  reject_rate: number;
  // 环比 delta（较上月，百分点差）
  pass_rate_delta: number | null;
  reject_rate_delta: number | null;
  // 本月平均处理时长（h）及环比（h 差）
  avg_processing_hours: number;
  avg_hours_delta: number | null;
  days: number;
  trend: { date: string; created: number; approved: number; rejected: number; completed: number }[];
  by_type: { type: string; count: number; pct: number }[];
}

export interface KnowledgeVersion {
  id: string | null;
  item_id: string;
  version: number;
  title?: string;
  content?: string;
  tags: any[];
  changed_by?: string | null;
  changed_by_name?: string | null;
  changed_by_employee_no?: string | null;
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

// P1-06 知识加工流水线运行记录
export interface PipelineRun {
  id: string;
  run_id: string;
  source_id: string;
  source_type: string;
  status: 'pending' | 'running' | 'success' | 'failed' | string;
  current_step: string | null;
  error: string | null;
  total_steps: number;
  created_at: string | null;
  finished_at: string | null;
}

export interface AnalyticsOverview {
  knowledge: { total_bases: number; total_items: number; pending_review: number };
  chat: { total_sessions: number; today_messages: number; avg_rounds?: number; avg_rating?: number };
  users: { total_users: number; dau?: number; wau?: number; mau?: number };
  quality?: {
    recall_rate: number;
    hit_rate: number;
    satisfaction_rate: number;
    accuracy_rate: number;
    avg_latency_ms: number;
    avg_ttft_ms: number;
    adoption_rate?: number;
    coverage_rate?: number;
    feedback_coverage?: number;
    hallucination_rate?: number | null;
    satisfaction_score?: number;
    quality_radar?: Array<{ dim: string; value: number }>;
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
  usage_count?: number;
}

// ========== 对话链路追踪 ==========
export interface ChatTraceNode {
  id: string;
  node_name: string;
  node_label: string;
  node_order: number;
  status: 'success' | 'failed' | 'skipped';
  duration_ms?: number;
  error_message?: string;
  node_metadata?: any;
  created_at?: string;
  user_query?: string;
  intent?: string;
}

export interface ChatTraceSummary {
  trace_id: string;
  session_id: string;
  message_id?: string;
  node_count: number;
  failed_count: number;
  skipped_count: number;
  success_count: number;
  total_duration_ms?: number;
  first_created_at: string;
  status_summary: Record<string, number>;
  user_query?: string;
  intent?: string;
}

// ========== 技能市场 ==========
export interface SkillPromptConfig {
  // ===== 基础配置（现有） =====
  role?: string;                    // 角色定位
  task?: string;                    // 任务描述
  output_format?: 'paragraph' | 'list' | 'markdown' | 'json';  // 输出格式
  constraints?: string[];           // 约束条件列表
  examples?: Array<{ input: string; output: string }>;  // 示例（可选）

  // ===== SKILL_TEMPLATE.md 扩展（全部可选，向后兼容） =====
  metadata?: {
    license?: string;
    compatibility?: string;
    tags?: string[];
    allowed_tools?: string[];
    author?: string;
  };
  trigger?: {
    keywords?: string[];
    min_keywords_match?: number;
    required_params?: string[];
    rejection_scenarios?: string[];
  };
  input_params?: Array<{
    name: string;
    label: string;
    type: 'text' | 'number' | 'select' | 'file';
    required: boolean;
    validation?: {
      rule?: string;
      script?: string;
      error_msg?: string;
    };
    description?: string;
    options?: string[];  // type=select 时
  }>;
  execution_steps?: Array<{
    step_no: string;
    name: string;
    action?: string;
    params?: string;
    checkpoint?: string;
    safety?: string;
    error_code?: string;
  }>;
  output_spec?: {
    template?: string;
    required_fields?: string[];
    format?: string;
  };
  follow_up?: {
    mandatory_actions?: string[];
  };
}

export interface SkillTemplate {
  id: string;
  name: string;
  display_name: string;
  description?: string;
  icon: string;
  category: string;
  parameter_schema: Record<string, any>;
  prompt_template: string;
  prompt_config: SkillPromptConfig;  // 结构化 prompt 配置（简单模式）
  kb_binding_strategy: 'optional' | 'required' | 'disabled';
  enable_rag: boolean;
  enable_attachment: boolean;
  llm_config: Record<string, any>;
  output_format: string;
  is_system: boolean;
  author_id?: string;
  tenant_id?: string;
  version: string;
  status: string;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export interface Skill {
  id: string;
  skill_name: string;
  display_name: string;
  description?: string;
  icon: string;
  category: string;
  template_id?: string;
  prompt_template: string;
  prompt_config: SkillPromptConfig;  // 结构化 prompt 配置（简单模式）
  parameter_schema: Record<string, any>;
  kb_ids: string[];
  enable_rag: boolean;
  enable_attachment: boolean;
  llm_config: Record<string, any>;
  output_format: string;
  owner_id: string;
  tenant_id?: string;
  visibility: 'private' | 'shared' | 'marketplace';
  version: string;
  status: 'draft' | 'published' | 'archived';
  usage_count: number;
  rating_avg: number;
  rating_count: number;
  created_at: string;
  updated_at: string;
}

export interface SkillDraft {
  skill_name: string;
  display_name: string;
  description?: string;
  icon: string;
  category: string;
  prompt_template: string;
  prompt_config: SkillPromptConfig;
  parameter_schema: Record<string, any>;
  kb_ids: string[];
  enable_rag: boolean;
  enable_attachment: boolean;
  llm_config: Record<string, any>;
  output_format: string;
}

export interface SkillExecution {
  id: string;
  skill_id: string;
  user_id: string;
  session_id?: string;
  message_id?: string;
  input_text?: string;
  input_params: Record<string, any>;
  rendered_prompt?: string;
  output_text?: string;
  status: 'running' | 'success' | 'failed';
  duration_ms?: number;
  error_message?: string;
  llm_tokens_used: number;
  created_at: string;
}

export interface SkillCategory {
  value: string;
  label: string;
  icon: string;
}

// 技能分类标签与颜色映射
export const SKILL_CATEGORY_LABELS: Record<string, string> = {
  document_processing: '文档处理',
  knowledge_qa: '知识问答',
  data_analysis: '数据分析',
  workflow_guide: '流程引导',
  translation: '翻译',
  other: '其他',
};

export const SKILL_CATEGORY_COLORS: Record<string, string> = {
  document_processing: 'blue',
  knowledge_qa: 'green',
  data_analysis: 'orange',
  workflow_guide: 'purple',
  translation: 'cyan',
  other: 'default',
};

export const SKILL_VISIBILITY_LABELS: Record<string, string> = {
  private: '私有',
  shared: '共享',
  marketplace: '市场',
};

export const SKILL_STATUS_LABELS: Record<string, string> = {
  draft: '草稿',
  published: '已发布',
  archived: '已归档',
};

// ========== Agent ==========
export interface AgentTemplate {
  id: string;
  name: string;
  display_name: string;
  description?: string;
  icon: string;
  allowed_skill_ids: string[];
  allowed_tool_types: string[];
  data_source_ids?: string[];
  docx_template_ids?: string[];
  enable_rag: boolean;
  enable_memory: boolean;
  task_type?: string;
  plan_template: Record<string, any>;
  max_steps: number;
  max_duration_ms: number;
  llm_config: Record<string, any>;
  system_prompt?: string;
  is_system: boolean;
  owner_id?: string;
  tenant_id?: string;
  visibility: 'private' | 'shared' | 'marketplace';
  status: string;
  version: string;
  usage_count: number;
  rating_avg: number;
  rating_count: number;
  created_at: string;
  updated_at: string;
  // 定时调度配置
  schedule?: {
    enabled?: boolean;
    type?: 'daily' | 'weekly' | 'monthly';
    time?: string;
    weekday?: number;
    day_of_month?: number;
  };
  // ===== 高保真整改新增：卡片聚合字段（列表接口填充）=====
  is_paused?: boolean;
  is_favorited?: boolean;
  task_type_label?: string;
  last_run_at?: string;
  run_count?: number;
  success_count?: number;
  success_rate?: number;
  latest_status?: string; // running | idle（来自最近会话）
  recent_steps?: { step_name: string; status: string }[]; // 最近一次会话步骤
  data_source_names?: string[];
}

export interface AgentDataSource {
  id: string;
  name: string;
  display_name: string;
  description?: string;
  source_type: 'postgres' | 'http_api' | 'mysql' | 'orm';
  config: Record<string, any>;
  owner_id?: string;
  tenant_id?: string;
  status: string;
  created_at?: string;
  updated_at?: string;
}

export interface AgentDocxTemplate {
  id: string;
  name: string;
  display_name: string;
  description?: string;
  version: string;
  owner_id?: string;
  tenant_id?: string;
  status: string;
  created_at?: string;
  updated_at?: string;
}

export interface AgentSession {
  id: string;
  chat_session_id?: string;
  user_id: string;
  agent_template_id?: string;
  name: string;
  description?: string;
  status: 'pending' | 'planning' | 'executing' | 'waiting_input' | 'completed' | 'failed' | 'cancelled';
  task_type?: string;
  input_text?: string;
  plan: Record<string, any>;
  current_step: number;
  final_output?: string;
  report_artifact_id?: string;
  total_duration_ms?: number;
  total_tokens: number;
  tool_call_count: number;
  error_message?: string;
  created_at: string;
  updated_at: string;
  completed_at?: string;
  // 触发方式：定时 | API | 手动
  trigger?: string;
  // Agent 显示名（列表接口 enrichment 填充，缺失时前端回退到 name）
  display_name?: string;
}

export interface AgentStep {
  id: string;
  agent_session_id: string;
  step_index: number;
  step_name?: string;
  tool_type?: string;
  skill_id?: string;
  input_text?: string;
  input_params: Record<string, any>;
  output_text?: string;
  output_structured?: Record<string, any>;
  status: 'pending' | 'running' | 'success' | 'failed' | 'skipped';
  duration_ms?: number;
  tokens_used: number;
  error_message?: string;
  depends_on?: number[];
  created_at: string;
  completed_at?: string;
}

export interface AgentSessionDetail extends AgentSession {
  steps: AgentStep[];
}

export interface AgentProgressEvent {
  step_index: number;
  step_name: string;
  status: 'running' | 'success' | 'failed';
  total_steps: number;
  message: string;
}

export const AGENT_STATUS_LABELS: Record<string, string> = {
  pending: '待执行',
  planning: '规划中',
  executing: '执行中',
  waiting_input: '等待输入',
  completed: '已完成',
  failed: '失败',
  cancelled: '已取消',
};

export const AGENT_STATUS_COLORS: Record<string, string> = {
  pending: 'default',
  planning: 'processing',
  executing: 'processing',
  waiting_input: 'warning',
  completed: 'green',
  failed: 'error',
  cancelled: 'default',
};

export const AGENT_TEMPLATE_STATUS_LABELS: Record<string, string> = {
  published: '已上架',
  draft: '未上架',
  archived: '已下架',
};

export const AGENT_TEMPLATE_STATUS_COLORS: Record<string, string> = {
  published: 'green',
  draft: 'default',
  archived: 'warning',
};

export const AGENT_TASK_TYPE_LABELS: Record<string, string> = {
  free_qa: '自由问答',
  multi_doc_summary: '多文档摘要',
  compare_analysis: '对比分析',
  fault_diagnosis: '故障诊断',
  report_generate: '报告生成',
  single_skill: '单技能',
};

export const AGENT_TOOL_TYPE_LABELS: Record<string, string> = {
  rag_search: 'RAG检索',
  prompt_skill: '技能调用',
  function: '函数',
};

// ========== 数据治理中台（P1-16 Task 12：治理链路可视化三视图 + 图谱探查） ==========

/** 加工流水线单步骤明细（CleanTask） */
export interface GovernancePipelineStep {
  task_type: string;       // parse / clean / extract / generate_qa / validate / build_graph
  status: string;          // success / failed / skipped / pending
  error?: string | null;
  duration_ms?: number | null;
  input_hash?: string | null;
  output_hash?: string | null;
  created_at?: string | null;
  finished_at?: string | null;
}

/** PipelineRun 详情（governance /pipelines/{run_id}，三视图共用底层数据） */
export interface GovernancePipelineRun extends PipelineRun {
  source_title?: string | null;
  steps?: GovernancePipelineStep[];
  step_summary?: { success: number; failed: number; skipped: number; pending: number; total_ms: number };
  /** 该 run 是否已发布（存在血缘记录） */
  published?: boolean;
}

/** 低置信度项（jobs/{run_id}/low-confidence） */
export interface LowConfidenceItem {
  qa_id: string;
  question: string;
  answer: string;
  qa_type: string;         // factual / graph_confirm ...
  quality_score?: number | null;
}

/** 血缘链单条记录（lineage） */
export interface LineageChainItem {
  run_id: string;
  source_id?: string | null;
  source_type?: string | null;  // document / sync / api
  version?: number | null;
  paragraph_hash?: string | null;
  quality_score?: number | null;
  created_at?: string | null;
}

/** 资产血缘（GET /governance/lineage?asset_id=） */
export interface LineageData {
  asset_id: string;
  title?: string;
  version?: number;
  status?: string;
  chain: LineageChainItem[];
}

/** 质量分聚合看板（GET /governance/quality） */
export interface QualityDashboard {
  total_runs: number;
  avg_quality_score: number | null;
  buckets: { high_ge_0_9: number; medium_0_6_0_9: number; low_lt_0_6: number; none: number };
  by_source_type: Array<{ source_type: string; count: number; avg_quality_score: number | null }>;
}

/** 图谱邻域节点（graph/explore） */
export interface GraphNeighbor {
  id: string;
  name: string;
  labels?: string[];
  relation_type?: string | null;
  kb_id?: string | null;
}

/** 图谱探查结果（GET /knowledge/graph/explore） */
export interface GraphExploreData {
  available: boolean;
  entity: string;
  neighbors?: GraphNeighbor[];
  mentions?: Array<{ entity?: string; item_id?: string; title?: string; score?: number }>;
  error?: string | null;
}

/** 多跳路径节点 */
export interface GraphPathNode {
  id?: string;
  name?: string;
  labels?: string[];
}

/** 多跳路径结果（GET /knowledge/graph/paths） */
export interface GraphPathData {
  available: boolean;
  from: string;
  to: string;
  path_count?: number;
  paths?: Array<{ nodes: GraphPathNode[]; relationships: string[] }>;
  error?: string | null;
}
