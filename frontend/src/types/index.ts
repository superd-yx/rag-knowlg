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
  // 所属部门（可空，null 表示未分配）
  department_id?: string | null;
  department_name?: string | null;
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
  // 所属知识库（一个责任岗可绑定多个知识库）
  kb_ids?: string[];
  kb_names?: string[];
  // 当前用户是否有配置（编辑/删除）权限
  can_manage?: boolean;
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

/** 数据类回答的证据（对齐后端 DataResult.evidence） */
export interface DataEvidence {
  evidence_id?: string | null;
  evidence_type?: string | null;
  data_source_id?: string | null;
  data_source_name?: string | null;
  schema_table?: string | null;
  sql?: string | null;
  columns?: string[] | null;
  row_count?: number | null;
  rows_sample?: Array<Record<string, string | number | boolean | null>> | null;
  executed_at?: string | null;
  status?: string | null;
  reason?: string | null;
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
  // P1-08 溯源：数据类证据（选自链 recall 中的 database 项）
  evidence?: DataEvidence | null;
}

// ========== P0-03: 证据链 / 推理链（对齐后端 retriever.chain_trace / chat.py done 事件） ==========

/** 单一召回源明细（vector/keyword/graph/database） */
export interface ChainRecallItem {
  source: string;          // vector | keyword | graph | database
  count: number;
  status: string;          // success | failed | skipped
  duration_ms?: number | null;
  error?: string | null;
  // P1-08 溯源：database 数据类召回项（Text-to-SQL 结果）
  data_source?: string | null;
  schema_table?: string | null;
  sql?: string | null;
  columns?: string[] | null;
  row_count?: number | null;
  rows_sample?: Array<Record<string, string | number | boolean | null>> | null;
  route?: string | null;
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
  // 知识条目的加工状态：'draft' | 'pending' | 'pending_review' | 'parsed' | 'indexed' | 'approved' | 'rejected' | 'failed'
  // 非知识条目类型或条目已删除时为 null；审批通过后仅当条目完成向量化入库（indexed）才会置为 approved
  item_status?: string | null;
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
  // 当前审批节点的全部可审批人（后端 pending/history 下发；缺省回退 current_assignee_*）
  current_step_approvers?: { id?: string; name: string; employee_no?: string | null }[];
  // 催单：已催单次数（>0 时列表展示「已催单 N 次」）
  remind_count?: number;
}

export interface ApprovalStep {
  name?: string;
  type?: 'manual' | 'auto';
  role?: string;
  approver_ids?: string[];
  // 审批人范围：知识库管理员 / 部门主管 / 不限（缺省不限）
  approver_scope?: 'kb_admin' | 'dept_leader' | 'any';
  approvers?: { id: string; name: string; employee_no?: string | null }[];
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
    recall_rate: number | null;
    hit_rate: number | null;
    satisfaction_rate: number | null;
    accuracy_rate: number | null;
    avg_latency_ms: number;
    avg_ttft_ms: number;
    adoption_rate?: number | null;
    coverage_rate?: number | null;
    feedback_coverage?: number | null;
    hallucination_rate?: number | null;
    satisfaction_score?: number;
    quality_radar?: Array<{ dim: string; value: number | null }>;
  };
  /** §6.1 数据质量标记（后端新增，向后兼容）：metric_code → ok | low | na */
  quality_flags?: Record<string, 'ok' | 'low' | 'na'>;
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
  /** 链路模板 key：document / qa_generate / qa_import（旧批次为 NULL，读取侧按 source_type 推导） */
  pipeline_template?: string | null;
  steps?: GovernancePipelineStep[];
  step_summary?: { success: number; failed: number; skipped: number; pending: number; total_ms: number };
  /** 该 run 是否已发布（存在血缘记录） */
  published?: boolean;
}

/** 链路模板单步骤定义（GET /governance/pipeline-templates 返回） */
export interface PipelineTemplateStep {
  key: string;        // parse / clean / chunk / extract / generate_qa / validate / import / embed / publish / build_graph
  label: string;
  group: string;      // 加工 / 质检 / 发布
}

/** 链路模板定义（document / qa_generate / qa_import） */
export interface PipelineTemplate {
  key: string;
  label: string;
  steps: PipelineTemplateStep[];
}

/** QA 治理统计（GET /governance/qa/stats 返回 data） */
export interface QaStats {
  total: number;
  pending_review: number;
  low_confidence: number;
  approved: number;
  low_confidence_threshold: number;
  by_source: { auto: number; manual: number; graph: number };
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
  /** 关系置信度（graph/explore 下发） */
  confidence?: number | null;
  kb_id?: string | null;
  /** 距起点实体的最小跳距（depth 2/3 时分层依据；旧响应可能缺失） */
  hop?: number | null;
}

/** 图谱探查结果（GET /knowledge/graph/explore） */
export interface GraphExploreData {
  available: boolean;
  entity: string;
  /** 实际生效跳数（1-3） */
  depth?: number;
  /** 关系类型过滤条件（请求回显） */
  relation_types?: string[];
  neighbors?: GraphNeighbor[];
  mentions?: Array<{ entity?: string; item_id?: string; title?: string; score?: number }>;
  /** 节点/边统计 */
  stats?: GraphExploreStats;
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

// ========== 数据治理中台：统一确认队列（Task 1.1） ==========

/** 队列来源类型：流水线 QA / 图谱确认 / 文档级问题项 */
export type ReviewQueueSourceType = 'qa' | 'graph' | 'docissue';

/** 队列项处置动作 */
export type ReviewQueueAction = 'approve' | 'reject' | 'edit_approve' | 'mark_document_issue';

/** 置信度维度拆解（对齐后端 pipeline.confidence_breakdown） */
export interface ReviewConfidenceBreakdown {
  total: number;
  base: number;
  dimensions: Array<{ key: string; label: string; score: number; max: number }>;
}

/** 队列项证据片段引用 */
export interface ReviewQueueEvidence {
  chunk_id?: string | null;
  chunk_index?: number | null;
  snippet?: string;
  document?: string | null;
  /** 文档问题项：命中规则名 */
  rule?: string | null;
}

/** 负反馈建议（点踩反馈，含反馈者身份与意见） */
export interface FeedbackSuggestion {
  feedback_id?: string;
  comment?: string;
  user_id?: string | null;
  user_name?: string | null;
  employee_no?: string | null;
  created_at?: string | null;
}

/** 复核标签（needs_review=待复核 / qa_error=QA错误 / doc_issue=文档问题；保留字符串扩展） */
export type ReviewTag = 'needs_review' | 'qa_error' | 'doc_issue' | (string & {});

/** 统一确认队列项（qa / graph / docissue 三类共用结构） */
export interface ReviewQueueItem {
  /** 复合 ID：qa:{id} / graph:{id} / docissue:{kid}:{dim}:{idx} */
  id: string;
  item_type: ReviewQueueSourceType;
  item_id: string;
  run_id?: string | null;
  knowledge_id: string;
  knowledge_title?: string | null;
  kb_id?: string | null;
  /** 置信度（0-1，越低越需人工确认；文档问题项按严重级映射） */
  confidence?: number | null;
  confidence_breakdown?: ReviewConfidenceBreakdown | null;
  question: string;
  answer: string;
  qa_type?: string | null;
  evidence?: ReviewQueueEvidence | null;
  enqueued_at?: string | null;
  /** 是否已转审批 */
  to_approval?: boolean;
  approval_request_id?: string | null;
  /** 文档问题项严重级 */
  severity?: 'high' | 'medium' | 'low' | null;
  /** 复核标签 */
  review_tag?: ReviewTag | null;
  /** 生命周期阶段（expired/retired/reviewing 等） */
  lifecycle_stage?: string | null;
  /** 初始归属（问题根源） */
  initial_attribution?: string | null;
  /** 累积负反馈（点踩）次数 */
  negative_count?: number;
  /** 负反馈建议明细（反馈者姓名工号 + 意见） */
  negative_feedback_suggestions?: FeedbackSuggestion[];
}

/** GET /governance/review-queue 响应 data */
export interface ReviewQueueResponse {
  total: number;
  page: number;
  page_size: number;
  counts: { qa: number; graph: number; docissue: number };
  low_confidence_threshold: number;
  items: ReviewQueueItem[];
}

/** POST /governance/review-queue/actions 入参 */
export interface ReviewQueueActionPayload {
  action: ReviewQueueAction;
  items: Array<{ id: string; question?: string; answer?: string }>;
  note?: string;
}

/** 单条队列项处置结果（含失败原因） */
export interface ReviewQueueActionItemResult {
  id: string;
  success: boolean;
  error?: string;
}

/** POST /governance/review-queue/actions 响应 data */
export interface ReviewQueueActionResult {
  action: ReviewQueueAction;
  processed: number;
  failed: ReviewQueueActionItemResult[];
  results: ReviewQueueActionItemResult[];
  graph_written: number;
  qa_embedded: string[];
  publishing_runs: string[];
}

/** 处置留痕编辑差异（就地编辑/问题项处置） */
export interface ReviewActionEditDiff {
  question?: { before?: string | null; after?: string | null };
  answer?: { before?: string | null; after?: string | null };
  issue?: { dim: string; idx: number; status: string };
}

/** 处置留痕记录（GET /governance/review-actions） */
export interface ReviewActionRecord {
  id: string;
  tenant_id?: string | null;
  item_type: string;
  item_id: string;
  run_id?: string | null;
  action: string;
  actor_id?: string | null;
  duration_ms?: number | null;
  edit_diff?: ReviewActionEditDiff | null;
  note?: string | null;
  created_at?: string | null;
}

// ========== 治理阈值（GET/PUT /governance/thresholds） ==========

/** 阈值键值集合（与后端 DEFAULT_THRESHOLDS 一一对应） */
export interface GovernanceThresholdValues {
  low_confidence_threshold: number;
  graph_confirm_threshold: number;
  quality_high_threshold: number;
  quality_medium_threshold: number;
  doc_quality_pass_threshold: number;
  review_remind_days: number;
  manual_review_minutes_per_item: number;
}

/** 阈值字段元信息（类型 + 取值范围） */
export interface GovernanceThresholdFieldMeta {
  type: 'float' | 'int';
  min: number;
  max: number;
}

/** GET /governance/thresholds 响应 data（readonly=true 时前端不提供保存操作） */
export interface GovernanceThresholdMeta {
  readonly: boolean;
  tenant_id?: string | null;
  values: GovernanceThresholdValues;
  defaults: GovernanceThresholdValues;
  /** 字段元信息（后端可选下发） */
  meta?: Record<string, GovernanceThresholdFieldMeta>;
}

/** PUT /governance/thresholds 入参（部分字段更新） */
export type GovernanceThresholdUpdatePayload = Partial<GovernanceThresholdValues>;

/** PUT /governance/thresholds 响应 data */
export interface GovernanceThresholdUpdateResult {
  tenant_id?: string | null;
  values: GovernanceThresholdValues;
  updated: string[];
}

// ========== 文档治理（文档质量 + 生命周期） ==========

/** 生命周期阶段（权威存储值） */
export type DocumentLifecycleStage =
  | 'admission'
  | 'processing'
  | 'published'
  | 'reviewing'
  | 'expired'
  | 'retired';

/** 复核状态 */
export type DocumentReviewStatus = 'ok' | 'due' | 'overdue';

/** 质量分档（pending 表示待加工、无总分） */
export type DocumentQualityGrade = 'high' | 'medium' | 'low' | 'pending';

/** 文档批量处置动作 */
export type DocumentActionType = 'reprocess' | 'return_revision' | 'mark_reviewed' | 'archive';

/** 文档质量问题项（对齐 doc_quality.compute_document_quality 输出） */
export interface DocumentQualityIssue {
  dimension?: string;
  idx?: number;
  severity?: 'high' | 'medium' | 'low';
  description?: string;
  deduction?: number;
  location?: string | null;
  paragraph_index?: number | null;
  excerpt?: string;
  rule?: string | null;
  /** 已处置时后端写回；未处置项缺省 */
  status?: string | null;
  resolved_at?: string | null;
}

/** 文档质量单维度（score/weight/label/issues） */
export interface DocumentQualityDimension {
  label?: string | null;
  score?: number | null;
  weight?: number | null;
  issues: DocumentQualityIssue[];
}

/** doc_lifecycle 规则违规项 */
export interface DocumentLifecycleViolation {
  knowledge_id?: string | null;
  title?: string | null;
  rule: string;
  reason: string;
}

/** 文档治理列表行（GET /governance/documents） */
export interface DocumentGovernanceRow {
  knowledge_id: string;
  title: string;
  kb_id: string;
  kb_name?: string | null;
  total_score?: number | null;
  grade: DocumentQualityGrade;
  lifecycle_stage: DocumentLifecycleStage;
  lifecycle_stage_label: string;
  review_status: DocumentReviewStatus | null;
  review_status_label: string;
  issue_count: number;
  issue_tags: Array<{ dimension?: string; severity?: string; description?: string }>;
  /** 总分是否达到合格阈值 */
  passed: boolean;
  is_violation: boolean;
  violations: DocumentLifecycleViolation[];
  /** 复核标签 */
  review_tag?: ReviewTag | null;
  /** 累积负反馈（点踩）次数 */
  negative_count?: number;
  /** 负反馈建议明细 */
  negative_feedback_suggestions?: FeedbackSuggestion[];
}

/** 文档处置历史（详情 actions） */
export interface DocumentActionRecord {
  id: string;
  action: string;
  item_type: string;
  actor_id?: string | null;
  duration_ms?: number | null;
  edit_diff?: ReviewActionEditDiff | null;
  note?: string | null;
  created_at?: string | null;
}

/** 文档治理详情（GET /governance/documents/{knowledge_id}） */
export interface DocumentGovernanceDetail {
  knowledge_id: string;
  title: string;
  kb_id: string;
  kb_name?: string | null;
  version?: number;
  status?: string;
  classification?: string | null;
  lifecycle_stage: DocumentLifecycleStage;
  lifecycle_stage_label: string;
  review_status: DocumentReviewStatus | null;
  review_status_label: string;
  total_score?: number | null;
  grade: DocumentQualityGrade;
  issue_count: number;
  /** 五维度明细：key 为维度英文名（completeness/standardness/timeliness/consistency/retrievability） */
  dimensions: Record<string, DocumentQualityDimension>;
  issues: DocumentQualityIssue[];
  violations: DocumentLifecycleViolation[];
  lineage: LineageChainItem[];
  actions: DocumentActionRecord[];
  /** 加工方式：fulltext_chunking(全文切片向量化) / qa_generation(智能QA生成)；仅有产物的项 */
  process_methods?: DocumentProcessMethod[];
  /** 普通切片数（source_type!='qa'） */
  chunk_count?: number;
  /** 智能QA对数 */
  qa_pair_count?: number;
  /** 复核标签 */
  review_tag?: ReviewTag | null;
  /** 累积负反馈（点踩）次数 */
  negative_count?: number;
  /** 负反馈建议明细（含 QA 转来的 doc_issue 反馈） */
  negative_feedback_suggestions?: FeedbackSuggestion[];
}

/** 文档加工方式类型 */
export type DocumentProcessMethod = 'fulltext_chunking' | 'qa_generation';

/** 文档治理统计（GET /governance/documents/stats） */
export interface DocumentLifecycleStats {
  total: number;
  quality_distribution: Record<DocumentQualityGrade, number>;
  stage_distribution: Record<DocumentLifecycleStage, number>;
  review_distribution: Record<string, number>;
  review_due: number;
  review_overdue: number;
  expired: number;
  archived: number;
  /** 合格率（分母排除 pending；无已评估文档时为 null） */
  pass_rate?: number | null;
  pass_threshold: number;
  pass_evaluated: number;
  pass_passed: number;
  pass_pending: number;
}

/** POST /governance/documents/actions 入参 */
export interface DocumentActionPayload {
  action: DocumentActionType;
  knowledge_ids: string[];
  note?: string;
}

/** 文档处置单条结果 */
export interface DocumentActionResultItem {
  knowledge_id: string;
  success: boolean;
  error?: string;
  run_id?: string;
  lifecycle_stage?: DocumentLifecycleStage;
  review_status?: DocumentReviewStatus;
}

/** POST /governance/documents/actions 响应 data */
export interface DocumentActionResponse {
  action: DocumentActionType;
  processed: number;
  results: DocumentActionResultItem[];
}

// ========== 治理成效度量（GET /governance/metrics） ==========

/** 单项指标环比趋势（同长度前一周期） */
export interface GovernanceMetricTrend {
  previous: number;
  delta: number;
}

/** 单项治理成效指标（含口径说明与目标对比） */
export interface GovernanceMetric {
  key: string;
  name: string;
  value?: number | null;
  unit: string;
  /** 指标口径说明（禁止前端硬编码） */
  description: string;
  target?: number | null;
  trend?: GovernanceMetricTrend | null;
  numerator?: number;
  denominator?: number;
  low_confidence_threshold?: number;
  baseline_minutes_per_item?: number;
  saved_minutes?: number;
  auto_passed_items?: number;
  evaluated?: number;
  passed?: number;
  scheduled?: number;
  overdue?: number;
  expired?: number;
  total?: number;
  feedback?: number;
  action_count?: number;
  hours?: number | null;
}

/** GET /governance/metrics 响应 data */
export interface GovernanceMetricsResponse {
  period: { start?: string | null; end?: string | null };
  baseline: { manual_review_minutes_per_item: number };
  metrics: GovernanceMetric[];
  /** key → 指标值（快速取值） */
  values: Record<string, number | null>;
}

// ========== 图谱实体详情 / 健康度（/knowledge/graph） ==========

/** 图谱探查节点/边统计 */
export interface GraphExploreStats {
  node_count: number;
  edge_count: number;
  /** 返回邻居中的最大跳距（graph/explore 下发） */
  max_hop?: number;
}

/** 图谱实体属性 */
export interface GraphEntityProperties {
  name?: string | null;
  type?: string | null;
  labels?: string[];
  attributes?: Record<string, string | number | boolean | null>;
}

/** 图谱实体关系（类型/置信度） */
export interface GraphEntityRelation {
  target_id: string;
  target_name?: string | null;
  target_labels?: string[];
  relation_type: string;
  confidence?: number | null;
  kb_id?: string | null;
}

/** 图谱实体来源知识条目（可跳转） */
export interface GraphEntitySource {
  knowledge_id: string;
  title?: string | null;
}

/** GET /knowledge/graph/entity 响应 data */
export interface GraphEntityDetail {
  available: boolean;
  entity: string;
  found?: boolean;
  properties?: GraphEntityProperties;
  relations?: GraphEntityRelation[];
  sources?: GraphEntitySource[];
  stats?: { relation_count: number; source_count: number };
  error?: string | null;
}

/** GET /knowledge/graph/health 响应 data */
export interface GraphHealth {
  available: boolean;
  error?: string | null;
  isolated_entities?: number | null;
  low_confidence_relations?: number | null;
  pending_graph_confirms: number;
  graph_confirm_threshold: number;
}

/** 低置信关系三元组入参 */
export interface GraphRelationInput {
  subject: string;
  predicate: string;
  object: string;
  confidence?: number | null;
}

/** POST /knowledge/graph/relations/enqueue-review 入参 */
export interface EnqueueGraphRelationsPayload {
  relations: GraphRelationInput[];
  knowledge_id: string;
  note?: string | null;
}

/** 单条关系入队结果 */
export interface EnqueueGraphRelationResult {
  relation: GraphRelationInput;
  success: boolean;
  duplicate?: boolean;
  error?: string;
}

/** POST /knowledge/graph/relations/enqueue-review 响应 data */
export interface EnqueueGraphRelationsResult {
  knowledge_id: string;
  created: number;
  results: EnqueueGraphRelationResult[];
}

// ========== 数据源接入（连接器 / 统一注册表） ==========

/** 连接器能力标签 */
export type ConnectorCapability = 'query' | 'ingest' | 'event' | 'auth';

/** 统一注册表连接状态 */
export type ConnectorRegistryStatus = 'connected' | 'disconnected' | 'error' | 'disabled';

/** 连接器调度策略 */
export interface ConnectorSchedule {
  cron?: string;
  polling_seconds?: number;
}

/** 连接器列表项（GET /governance/connectors） */
export interface GovernanceConnector {
  id: string;
  name: string;
  connector_type: string;
  capabilities?: ConnectorCapability[];
  credential_ref?: string | null;
  /** 已脱敏 config（敏感字段为引用/掩码，非敏感字段可读） */
  config?: Record<string, unknown>;
  last_test_at?: string | null;
  last_test_status?: string | null;
  schedule?: ConnectorSchedule | null;
  enabled: boolean;
  last_sync_at?: string | null;
  tenant_id?: string | null;
}

/** 连接器配置样例（GET /governance/connectors/samples） */
export interface ConnectorSample {
  connector_type: string;
  capabilities: ConnectorCapability[];
  required_fields: string[];
  sample_config: Record<string, unknown>;
  notes?: string;
}

/** POST /governance/connectors 入参 */
export interface ConnectorCreatePayload {
  name: string;
  connector_type: string;
  config: Record<string, unknown>;
  capabilities?: ConnectorCapability[];
  owner_id?: string | null;
}

/** PUT /governance/connectors/{id}/schedule 入参 */
export interface ConnectorSchedulePayload {
  cron?: string | null;
  polling_seconds?: number | null;
  enabled?: boolean | null;
}

/** 连接器连通性检测结果（POST /governance/connectors/{id}/test） */
export interface ConnectorTestResult {
  id: string;
  connector_type: string;
  status?: string | null;
  detail?: string | null;
  elapsed_ms?: number | null;
  last_test_at?: string | null;
}

/** 连接器同步记录（GET /governance/connectors/{id}/syncs） */
export interface ConnectorSyncRecord {
  sync_id: string;
  run_id?: string | null;
  status: string;
  error?: string | null;
  rows_synced?: number | null;
  asset_id?: string | null;
  cursor?: string | null;
  consecutive_failures?: number | null;
  started_at?: string | null;
  finished_at?: string | null;
  heartbeat_at?: string | null;
}

/** GET /governance/connectors/{id}/syncs 响应 data */
export interface ConnectorSyncListResponse {
  connector_id: string;
  name: string;
  total: number;
  items: ConnectorSyncRecord[];
}

/** POST /governance/connectors/{id}/sync 响应 data */
export interface ConnectorSyncTriggerResult {
  sync_id: string;
  connector_id: string;
  status: string;
}

/** 统一注册表条目（GET /governance/registry） */
export interface GovernanceRegistryItem {
  connector_id: string;
  name: string;
  kind: 'data_source' | 'connector' | 'integration';
  capabilities: ConnectorCapability[];
  connector_type?: string | null;
  status: ConnectorRegistryStatus;
  credential_ref?: string | null;
  owner_id?: string | null;
  tenant_id?: string | null;
  last_test_at?: string | null;
  last_sync_at?: string | null;
}

/** GET /governance/registry 响应 data */
export interface GovernanceRegistryResponse {
  total: number;
  capability?: ConnectorCapability | null;
  items: GovernanceRegistryItem[];
}

// ========== 治理规则（GET/PUT /governance/rules） ==========

/** 治理规则类型 */
export type GovernanceRuleType = 'clean' | 'dedup' | 'term' | 'validate' | 'doc_lifecycle' | 'doc_quality' | 'qa_quality';

/** 治理规则（列表项） */
export interface GovernanceRule {
  id: string;
  name: string;
  rule_type: GovernanceRuleType;
  config: Record<string, unknown>;
  enabled: boolean;
  version: number;
  tenant_id?: string | null;
  updated_at?: string | null;
}

/** PUT /governance/rules 入参 */
export interface GovernanceRuleUpsertPayload {
  name: string;
  rule_type: GovernanceRuleType;
  config?: Record<string, unknown>;
  enabled?: boolean;
}

/** PUT /governance/rules 响应 data */
export interface GovernanceRuleUpsertResult {
  id: string;
  name: string;
  rule_type: GovernanceRuleType;
  version: number;
  enabled: boolean;
  tenant_id?: string | null;
}

// ========== 加工批次创建 / 续跑 ==========

/** POST /governance/pipelines 入参 */
export interface PipelineCreatePayload {
  source_id: string;
  source_type?: string;
  config?: Record<string, unknown>;
}

/** POST /governance/pipelines 响应 data */
export interface PipelineCreateResult {
  run_id: string;
  status: string;
}

/** POST /governance/pipelines/{run_id}/resume 响应 data */
export interface PipelineResumeResult {
  run_id: string;
  status: string;
  resumed: boolean;
  dispatched: boolean;
}

// ========== 治理枚举中文标签（页面复用，避免重复硬编码） ==========

export const LIFECYCLE_STAGE_LABELS: Record<DocumentLifecycleStage, string> = {
  admission: '准入',
  processing: '加工',
  published: '发布',
  reviewing: '复核',
  expired: '过期',
  retired: '淘汰',
};

export const REVIEW_STATUS_LABELS: Record<DocumentReviewStatus | 'none' | 'pending', string> = {
  ok: '正常',
  due: '临近到期',
  overdue: '逾期',
  none: '未评估',
  pending: '待复核',
};

export const QUALITY_GRADE_LABELS: Record<DocumentQualityGrade, string> = {
  high: '高',
  medium: '中',
  low: '低',
  pending: '待加工',
};

export const REVIEW_QUEUE_SOURCE_LABELS: Record<ReviewQueueSourceType, string> = {
  qa: '知识问答',
  graph: '图谱确认',
  docissue: '文档问题',
};

export const REVIEW_ACTION_LABELS: Record<ReviewQueueAction, string> = {
  approve: '确认通过',
  reject: '驳回',
  edit_approve: '编辑后通过',
  mark_document_issue: '标记文档问题',
};

/** 复核标签展示文案 */
export const REVIEW_TAG_LABELS: Record<string, string> = {
  needs_review: '待复核',
  qa_error: 'QA错误',
  doc_issue: '文档问题',
};

export const DOCUMENT_ACTION_LABELS: Record<DocumentActionType, string> = {
  reprocess: '重新加工',
  return_revision: '退回修订',
  mark_reviewed: '复核完成',
  archive: '归档淘汰',
};

export const DOCUMENT_PROCESS_METHOD_LABELS: Record<DocumentProcessMethod, string> = {
  fulltext_chunking: '全文切片向量化',
  qa_generation: '智能QA生成',
};

export const GOVERNANCE_RULE_TYPE_LABELS: Record<GovernanceRuleType, string> = {
  clean: '清洗',
  dedup: '去重',
  term: '术语统一',
  validate: '校验',
  doc_lifecycle: '文档生命周期',
  doc_quality: '文档质量',
  qa_quality: 'QA质量',
};
