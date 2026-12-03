// API 服务层
import axios, { AxiosInstance } from 'axios';

export const API_BASE = process.env.NEXT_PUBLIC_API_URL || '';

let authToken: string | null = null;

if (typeof window !== 'undefined') {
  authToken = localStorage.getItem('access_token');
}

const api: AxiosInstance = axios.create({
  baseURL: `${API_BASE}/api/v1`,
  headers: { 'Content-Type': 'application/json' },
});

api.interceptors.request.use((config) => {
  if (authToken) {
    config.headers.Authorization = `Bearer ${authToken}`;
  }
  // 平台级租户切换：附带当前选中租户，由后端认证层校验并临时限定数据作用域
  if (typeof window !== 'undefined') {
    const tid = localStorage.getItem('current_tenant_id');
    if (tid) {
      config.headers['X-Tenant-Id'] = tid;
    }
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalConfig = error.config as any;
    if (error.response?.status === 401 && typeof window !== 'undefined' && originalConfig && !originalConfig._retry) {
      originalConfig._retry = true;
      try {
        const refreshToken = localStorage.getItem('refresh_token');
        if (refreshToken) {
          const res = await axios.post(`${API_BASE}/api/v1/auth/refresh`, { refresh_token: refreshToken });
          const newToken = res.data.data.access_token;
          authToken = newToken;
          localStorage.setItem('access_token', newToken);
          if (res.data.data.refresh_token) {
            localStorage.setItem('refresh_token', res.data.data.refresh_token);
          }
          originalConfig.headers.Authorization = `Bearer ${newToken}`;
          return api(originalConfig);
        }
      } catch (refreshError) {
        // refresh 失败，跳登录
      }
      localStorage.removeItem('access_token');
      localStorage.removeItem('refresh_token');
      localStorage.removeItem('current_tenant_id'); // 会话失效跳登录，一并清空遗留租户缓存
      window.location.href = '/login';
    }
    return Promise.reject(error);
  }
);

export const setToken = (token: string) => {
  authToken = token;
  if (typeof window !== 'undefined') {
    localStorage.setItem('access_token', token);
  }
};

export const clearToken = () => {
  authToken = null;
  if (typeof window !== 'undefined') {
    localStorage.removeItem('access_token');
    localStorage.removeItem('refresh_token');
  }
};

// ========== 认证 ==========
export const authApi = {
  // Task 17: auth_type 支持 'local' (默认) / 'ldap'
  login: (username: string, password: string, auth_type: 'local' | 'ldap' = 'local') =>
    api.post('/auth/login', { username, password, auth_type }),
  // Task 15: MFA 二步登录
  loginWithMfa: (mfa_token: string, totp_code: string) =>
    api.post('/auth/login/mfa', { mfa_token, totp_code }),
  register: (data: { username: string; password: string; email?: string; role?: string; display_name?: string }) =>
    api.post('/auth/register', data),
  refreshToken: (refreshToken: string) =>
    api.post('/auth/refresh', { refresh_token: refreshToken }),
  getMe: () => api.get('/auth/me'),
  // 平台级租户切换：当前用户可访问的租户列表
  getMyTenants: () => api.get('/auth/me/tenants'),
  // 全部启用租户（申请租户用），标注是否已可访问
  getTenantOptions: () => api.get('/auth/tenant-options'),
  logout: () => api.post('/auth/logout'),
  changePassword: (data: { old_password: string; new_password: string }) =>
    api.put('/auth/me/password', data),
  updateProfile: (data: { display_name?: string; email?: string; phone?: string; department?: string; position?: string }) =>
    api.put('/auth/me/profile', data),
  uploadAvatar: (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    // 关键：ax-form 体必须 multipart 且含 boundary。axios 1.x 若沿用实例默认
    // Content-Type: application/json 会把 FormData 以 JSON 发送→后端 422 收不到 file。
    // 显式置 multipart/form-data，并交由浏览器/axios 追加 boundary。
    return api.post('/auth/me/avatar', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      // 关闭实例默认 JSON 序列化，原样发送 FormData，让 axios 自动补 boundary
      transformRequest: [(data) => data],
    });
  },
  // Task 15: MFA 管理
  mfaSetup: () => api.post('/auth/mfa/setup'),
  mfaVerify: (code: string) => api.post('/auth/mfa/verify', { code }),
  mfaDisable: (code: string) => api.post('/auth/mfa/disable', { code }),
  mfaStatus: () => api.get('/auth/mfa/status'),
  // 公开应用信息（登录/注册页展示版本号）
  appInfo: () => api.get('/auth/app-info'),
  // Task 16: SSO
  ssoConfig: () => api.get('/auth/sso/config'),
  ssoLoginUrl: (provider: string) => `${API_BASE}/api/v1/auth/sso/${provider}`,
  ssoCallback: (SAMLResponse: string, RelayState?: string) =>
    api.post('/auth/sso/callback', { SAMLResponse, RelayState }),
  // Task 6.1: 短期文件访问 token
  getFileToken: () => api.post('/auth/file-token'),
  // design-remediation-plan 安全设置：当前用户设备会话管理
  listMySessions: () => api.get('/auth/me/sessions'),
  revokeSession: (sessionId: string) => api.post(`/auth/me/sessions/${sessionId}/revoke`),
};

// ========== 知识库 ==========
export const knowledgeApi = {
  listBases: (params?: any) => api.get('/knowledge/bases', { params }),
  createBase: (data: any) => api.post('/knowledge/bases', data),
  getBase: (id: string) => api.get(`/knowledge/bases/${id}`),
  updateBase: (id: string, data: any) => api.put(`/knowledge/bases/${id}`, data),
  deleteBase: (id: string) => api.delete(`/knowledge/bases/${id}`),
  // 治理整改 Task 6：轻量部门下拉（免 user:manage 高权限，知识管理员可用）
  listDepartments: () => api.get('/knowledge/departments'),
  uploadDocument: (kbId: string, file: File, classification?: string, lifecycle?: { effective_at?: string | null; expire_at?: string | null }, ownerGroupId?: string, changeReason?: string) => {
    const formData = new FormData();
    formData.append('file', file);
    if (classification) formData.append('classification', classification);
    // M8: 维护责任人组（机密/绝密必填）
    if (ownerGroupId) formData.append('owner_group_id', ownerGroupId);
    // 审批工作台「新建审批单」：说明/变更原因（后端 Form 字段预留，未消费时忽略）
    if (changeReason) formData.append('change_reason', changeReason);
    // P0-02: 知识有效期（UTC ISO 字符串，后端 Form 字段）
    if (lifecycle?.effective_at) formData.append('effective_at', lifecycle.effective_at);
    if (lifecycle?.expire_at) formData.append('expire_at', lifecycle.expire_at);
    return api.post(`/knowledge/bases/${kbId}/upload`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  // B7: 批量上传（单次最多 50 个文件，前端自动分批）
  uploadDocumentsBatch: (
    kbId: string,
    files: File[],
    options?: { classification?: string; autoApprove?: boolean; effective_at?: string | null; expire_at?: string | null; owner_group_id?: string }
  ) => {
    const formData = new FormData();
    files.forEach((f) => formData.append('files', f));
    if (options?.classification) formData.append('classification', options.classification);
    formData.append('auto_approve', String(options?.autoApprove ?? false));
    // M8: 维护责任人组（机密/绝密必填）
    if (options?.owner_group_id) formData.append('owner_group_id', options.owner_group_id);
    // P0-02: 知识有效期（作用于本批次全部文件，UTC ISO 字符串）
    if (options?.effective_at) formData.append('effective_at', options.effective_at);
    if (options?.expire_at) formData.append('expire_at', options.expire_at);
    return api.post(`/knowledge/bases/${kbId}/upload-batch`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000, // 批量上传允许 2 分钟
    });
  },
  listItems: (params?: any) => api.get('/knowledge/items', { params }),
  createItem: (data: any) => api.post('/knowledge/items', data),
  getItem: (id: string) => api.get(`/knowledge/items/${id}`),
  updateItem: (id: string, data: any) => api.put(`/knowledge/items/${id}`, data),
  // 治理整改 Task 11：文档/QA 续期（双线共用入参：new_expire_at + reason 必填）
  renewItem: (id: string, data: { new_expire_at: string; reason: string; effective_at?: string | null; review_interval_days?: number | null }) =>
    api.put(`/knowledge/items/${id}/renew`, data),
  renewQAPair: (id: string, data: { new_expire_at: string; reason: string; effective_at?: string | null; review_interval_days?: number | null }) =>
    api.put(`/knowledge/qa-pairs/${id}/renew`, data),
  deleteItem: (id: string) => api.delete(`/knowledge/items/${id}`),
  // B12: 驳回后重新上传文档
  reuploadItem: (itemId: string, file: File, classification?: string) => {
    const formData = new FormData();
    formData.append('file', file);
    if (classification) formData.append('classification', classification);
    return api.post(`/knowledge/items/${itemId}/reupload`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    });
  },
  // 重新派发解析/向量化（审批通过后条目解析失败时重试）
  reprocessItem: (itemId: string) => api.post(`/knowledge/items/${itemId}/reprocess`),
  // Task 13 / 14: 版本管理
  listVersions: (itemId: string) => api.get(`/knowledge/items/${itemId}/versions`),
  rollback: (itemId: string, version: number, changeReason?: string) =>
    api.post(`/knowledge/items/${itemId}/rollback`, null, {
      params: { version, change_reason: changeReason || undefined },
    }),
  getDiff: (itemId: string, fromVersion: string, toVersion: string) =>
    api.get(`/knowledge/items/${itemId}/diff`, {
      params: { from_version: fromVersion, to_version: toVersion },
    }),
  generateQAPairs: (itemId: string) => api.post(`/knowledge/items/${itemId}/qa-pairs/generate`),
  listQAPairs: (params?: any) => api.get('/knowledge/qa-pairs', { params }),
  createQAPair: (data: { knowledge_id: string; question: string; answer: string; qa_type?: string }) =>
    api.post('/knowledge/qa-pairs', data),
  batchImportQAPairs: (data: { knowledge_id: string; pairs: any[] }) =>
    api.post('/knowledge/qa-pairs/batch', data),
  batchUploadQAPairs: (knowledgeId: string, file: File) => {
    const formData = new FormData();
    formData.append('knowledge_id', knowledgeId);
    formData.append('file', file);
    return api.post('/knowledge/qa-pairs/batch-upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      timeout: 120000,
    });
  },
  downloadQATemplate: () =>
    api.get('/knowledge/qa-pairs/import-template', { responseType: 'blob' }),
  updateQAPair: (id: string, data: any) =>
    api.put(`/knowledge/qa-pairs/${id}`, data),
  deleteQAPair: (id: string) =>
    api.delete(`/knowledge/qa-pairs/${id}`),
  batchDeleteQAPairs: (ids: string[]) => api.post('/knowledge/qa-pairs/batch-delete', { ids }),
  searchQAPairs: (keyword: string, params?: any) =>
    api.get('/knowledge/qa-pairs/search', { params: { keyword, ...params } }),
  // P1-06 知识加工确认工作台：确认/驳回不再走 PUT 直改状态（已封堵后端直改后门），
  // 一律引导至治理域「加工确认」队列处置（approve/reject 由审批/治理合法链路推进）。
  // remove approveQAPair / rejectQAPair：请前往 governance/review-queue 处置。
  // P1-06 知识加工流水线进度
  listPipelineRuns: (params?: any) => api.get('/knowledge/pipeline-runs', { params }),
  search: (keyword: string, params?: any) => api.post('/knowledge/search', null, { params: { keyword, ...params } }),
  // Task 6.2: 知识条目原文件下载 URL
  getItemFileUrl: (itemId: string) => `/api/v1/knowledge/items/${itemId}/file`,
  // 模块 A：KB 成员管理
  listKbMembers: (kbId: string) => api.get(`/knowledge/bases/${kbId}/members`),
  addKbMember: (kbId: string, data: { user_id: string; role: string }) =>
    api.post(`/knowledge/bases/${kbId}/members`, data),
  updateKbMember: (kbId: string, userId: string, role: string) =>
    api.put(`/knowledge/bases/${kbId}/members/${userId}`, { role }),
  deleteKbMember: (kbId: string, userId: string) =>
    api.delete(`/knowledge/bases/${kbId}/members/${userId}`),
  getMyKbPermission: (kbId: string) => api.get(`/knowledge/bases/${kbId}/my-permission`),
  // 模块 A：文档访问/编辑授权审批（M8: access_type 支持 edit，携带 reason/duration_days）
  requestDocumentAccess: (itemId: string, accessType: 'preview' | 'download' | 'edit', opts?: { reason?: string; duration_days?: number }) =>
    api.post(`/knowledge/items/${itemId}/request-access`, {
      access_type: accessType,
      reason: opts?.reason,
      duration_days: opts?.duration_days,
    }),
  getDocumentAccessStatus: (itemId: string) => api.get(`/knowledge/items/${itemId}/access-status`),
  // M8: 责任岗（维护责任人组）
  listGroups: (params?: { kb_id?: string }) => api.get('/knowledge/groups', { params }),
  createGroup: (data: any) => api.post('/knowledge/groups', data),
  updateGroup: (groupId: string, data: any) => api.put(`/knowledge/groups/${groupId}`, data),
  deleteGroup: (groupId: string) => api.delete(`/knowledge/groups/${groupId}`),
  // M8: 责任岗可选成员检索（返回数组；传 kb_id 时按该知识库所属租户检索）
  listGroupAvailableUsers: (params?: { kb_id?: string; keyword?: string; limit?: number }) =>
    api.get('/knowledge/groups/available-users', { params }),
  // M8: 条目复核（valid / needs_update / classification_change）
  reviewItem: (itemId: string, data: { action: string; target_classification?: string; comment?: string }) =>
    api.post(`/knowledge/items/${itemId}/review`, data),
};

// ========== 对话 ==========
export const chatApi = {
  createSession: (title?: string) => api.post('/chat/sessions', { title }),
  listSessions: (params?: any) => api.get('/chat/sessions', { params }),
  getSession: (id: string) => api.get(`/chat/sessions/${id}`),
  deleteSession: (id: string) => api.delete(`/chat/sessions/${id}`),
  renameSession: (id: string, title: string) =>
    api.put(`/chat/sessions/${id}`, { title }),
  getHotQuestions: (params?: { start_date?: string; end_date?: string; limit?: number }) =>
    api.get('/chat/hot-questions', { params: params || {} }),
  getChatStreamUrl: (sessionId: string) => `${API_BASE}/api/v1/chat/sessions/${sessionId}/messages`,
  submitFeedback: (data: any) => api.post('/chat/feedback', data),
  // 上传对话附件（服务端解析，返回 attachment_id）
  uploadAttachment: (sessionId: string, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post(`/chat/sessions/${sessionId}/attachments`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  // 附件转知识库入库（提交审批）
  promoteAttachment: (attachmentId: string, data: { kb_id: string; classification?: string; title?: string }) =>
    api.post(`/chat/attachments/${attachmentId}/promote`, data),
};

// ========== 审批 ==========
export const approvalApi = {
  listPending: (params?: any) => api.get('/approval/pending', { params }),
  listHistory: (params?: any) => api.get('/approval/history', { params }),
  approve: (id: string, comment?: string) => api.post(`/approval/${id}/approve`, { comment }),
  reject: (id: string, comment?: string) => api.post(`/approval/${id}/reject`, { comment }),
  submitForApproval: (knowledgeId: string) => api.post(`/approval/submit/${knowledgeId}`),
  listWorkflows: () => api.get('/approval/workflows'),
  // 审批流配置：按审批人范围（kb_admin 知识库管理员 / dept_leader 部门主管 / any 不限）检索候选审批人
  listWorkflowApproverCandidates: (params?: { scope?: string; keyword?: string }) =>
    api.get('/approval/workflow-approver-candidates', { params }),
  // 审批流配置：增删改 + 催单
  createWorkflow: (data: { name: string; steps: any[]; auto_rules?: any }) => api.post('/approval/workflows', data),
  updateWorkflow: (id: string, data: any) => api.put(`/approval/workflows/${id}`, data),
  deleteWorkflow: (id: string) => api.delete(`/approval/workflows/${id}`),
  remind: (requestId: string, comment?: string) => api.post(`/approval/${requestId}/remind`, { comment }),
  // Phase D: 获取审批请求关联的 QA 对明细（用于批量审批 Modal 展示）
  listRequestQAPairs: (requestId: string) => api.get(`/approval/${requestId}/qa-pairs`),
  // B4: 获取审批请求关联的知识条目内容（用于审批 Modal 预览）
  getRequestItem: (requestId: string) => api.get(`/approval/${requestId}/item`),
  delegate: (requestId: string, delegateToId: string, reason: string) =>
    api.post(`/approval/${requestId}/delegate`, { delegate_to_id: delegateToId, reason }),
  getRecords: (requestId: string) => api.get(`/approval/${requestId}/records`),
  withdraw: (requestId: string, comment?: string) =>
    api.post(`/approval/${requestId}/withdraw`, { comment }),
  // 重新提交被驳回的审批电子流（复用同一请求，重置回待审批）
  resubmit: (requestId: string, comment?: string) =>
    api.post(`/approval/${requestId}/resubmit`, { comment }),
  // 恢复已删除项（还原删除的审批关联对象）
  restoreDeletion: (requestId: string, comment?: string) =>
    api.post(`/approval/${requestId}/restore`, { comment }),
  // 新增：统计
  getStats: () => api.get('/approval/stats'),
  // 新增：统计增强（月度总量+环比、通过率/驳回率、近 N 天趋势、类型分布）——对齐设计稿独立统计 Tab
  getStatsTrend: (params?: { days?: number }) => api.get('/approval/stats/trend', { params }),
  // 新增：通知
  listNotifications: (params?: { page?: number; page_size?: number; unread_only?: boolean }) =>
    api.get('/approval/notifications', { params }),
  markNotificationRead: (notificationId: string) =>
    api.post(`/approval/notifications/${notificationId}/read`),
  markAllNotificationsRead: () =>
    api.post('/approval/notifications/read-all'),
  // 新增：批量审批
  batchAction: (requestIds: string[], action: 'approve' | 'reject', comment?: string) =>
    api.post('/approval/batch-action', { request_ids: requestIds, action, comment }),
  // 新增：部分 QA 对操作
  partialQAAction: (requestId: string, qaIds: string[], action: 'approve' | 'reject', comment?: string) =>
    api.post(`/approval/${requestId}/partial-qa`, { qa_ids: qaIds, action, comment }),
  // 新增：超时设置
  setTimeoutSettings: (requestIds: string[], timeoutHours: number, timeoutAction: string) =>
    api.post('/approval/timeout-settings', { request_ids: requestIds, timeout_hours: timeoutHours, timeout_action: timeoutAction }),
};

// ========== 数据分析 ==========
// 模块 B：所有时间范围接口统一支持 start_date / end_date（覆盖 days）
export interface AnalyticsTimeParams {
  days?: number;
  start_date?: string;
  end_date?: string;
  /** 手动刷新时置 1：跳过后端 Redis 缓存强制重算 */
  refresh?: number;
}

export const analyticsApi = {
  getOverview: (params?: AnalyticsTimeParams) => api.get('/analytics/overview', { params }),
  getKnowledge: (params?: AnalyticsTimeParams) => api.get('/analytics/knowledge', { params }),
  getChat: (params?: AnalyticsTimeParams) => api.get('/analytics/chat', { params }),
  getQuality: (params?: AnalyticsTimeParams) => api.get('/analytics/quality', { params }),
  getUsers: (params?: AnalyticsTimeParams) => api.get('/analytics/users', { params }),
  trackEvent: (data: any) => api.post('/analytics/events', data),
  getEvents: (params?: any) => api.get('/analytics/events', { params }),
  // B5: 扩展指标（真实 DB 数据）
  getHotKnowledge: (params?: AnalyticsTimeParams & { limit?: number; page?: number }) =>
    api.get('/analytics/knowledge/hot', { params: params || {} }),
  getQualityTrend: (params?: AnalyticsTimeParams) => api.get('/analytics/quality/trend', { params }),
  getMissedQuestions: (params?: AnalyticsTimeParams & { limit?: number; page?: number }) => api.get('/analytics/chat/missed', { params }),
  getLowQualityDist: (params?: AnalyticsTimeParams) => api.get('/analytics/quality/low_dist', { params }),
  getNewUserTrend: (params?: AnalyticsTimeParams) => api.get('/analytics/users/new_trend', { params }),
  // S4/M2：用户留存曲线（COHORT）+ 会话深度分布 + 活跃→提问→反馈漏斗
  // 留存由看板聊天会话数据派生，与 ops 的审计日志保留配置（/ops/audit/retention）无关
  getUserRetention: (params?: AnalyticsTimeParams) => api.get('/analytics/users/retention', { params }),
  // 高保真设计稿缺失图表的补充数据集（对话来源/时长、活跃用户、时段热力、热门关键词、知识库质量排名等）
  getExtra: (params?: AnalyticsTimeParams) => api.get('/analytics/extra', { params }),
  // 系统：服务调用分布 + 错误类型分布已归口运维（/ops 模块），业务看板不再提供此接口
  // getOpsDist（原 /analytics/ops/dist）已停用，请改引 opsApi 的 /ops/monitoring 系列
  // 平均响应别名指标见 analytics.getOverview().quality（主指标名 hit_rate）
  // 首 token 耗时 TOP20 排行（质量分析）
  getTtftTop: (params?: AnalyticsTimeParams & { limit?: number }) => api.get('/analytics/quality/ttft_top', { params }),
  // 点踩反馈意见列表（质量分析）
  getNegativeFeedback: (params?: AnalyticsTimeParams & { limit?: number }) => api.get('/analytics/feedback/negative', { params }),
  // P2-10 (Task 16): 知识库健康度仪表盘
  getKbHealth: (params?: AnalyticsTimeParams) => api.get('/analytics/kb-health', { params }),
  // 数据导出（Excel）
  exportData: (params?: AnalyticsTimeParams & { tabs?: string; layout?: string }) =>
    api.get('/analytics/export', { params, responseType: 'blob' }),
  // 指标下钻
  drilldown: (metric: string, params?: AnalyticsTimeParams & { limit?: number }) =>
    api.get('/analytics/drilldown', { params: { metric, ...params } }),
  // 时段对比
  getCompare: (params: { start_a: string; end_a: string; start_b: string; end_b: string }) =>
    api.get('/analytics/compare', { params }),
  // v2 运营周报导出
  generateReport: (params: {
    report_type?: string;
    start_date: string;
    end_date: string;
    template_name?: string;
    format: string;
    scope?: string;
    include?: string;
    layout?: string;
  }) => api.post('/analytics/reports/generate', null, { params }),
  listReports: (params?: any) => api.get('/analytics/reports', { params }),
  downloadReport: (reportId: string) =>
    api.get(`/analytics/reports/${reportId}/download`, { responseType: 'blob' }),
  // P0-04: 问答级审计追溯（QA 记录列表 + 详情）
  listQARecords: (params?: { user_id?: string; start_date?: string; end_date?: string; keyword?: string; page?: number; page_size?: number }) =>
    api.get('/analytics/qa-records', { params }),
  getQARecord: (recordId: string) => api.get(`/analytics/qa-records/${recordId}`),
  // S6 · 看板业务阈值告警配置（命中率/采纳率/反馈率/未命中数），租户隔离
  getDashboardAlertConfig: () => api.get('/analytics/dashboard/alerts/config'),
  saveDashboardAlertConfig: (data: { rules: any[] }) => api.put('/analytics/dashboard/alerts/config', data),
};

// ========== 自定义看板（S5c/M3：按 用户/租户 持久化 + 共享可见；localStorage 仅离线兜底） ==========
export interface DashboardWidget {
  key: string;
  type: string;
  x: number;
  y: number;
  w: number;
  h: number;
  params?: {
    timeRange?: [string, string] | null;
    filter?: string;
    page?: number;
    topN?: number;
  };
}
export interface CustomDashboard {
  id: string;
  name: string;
  owner_id: string | null;
  user_id: string | null;
  tenant_id: string | null;
  layout: DashboardWidget[];
  is_shared: boolean;
  created_at?: string;
  updated_at?: string;
}

export const dashboardApi = {
  getDashboards: (params?: { include_shared?: boolean }) =>
    api.get('/analytics/dashboards', { params: params || {} }),
  createDashboard: (data: { name: string; layout: DashboardWidget[]; is_shared?: boolean }) =>
    api.post('/analytics/dashboards', data),
  updateDashboard: (id: string, data: Partial<{ name: string; layout: DashboardWidget[]; is_shared: boolean }>) =>
    api.put(`/analytics/dashboards/${id}`, data),
  deleteDashboard: (id: string) =>
    api.delete(`/analytics/dashboards/${id}`),
};

// ========== 管理 ==========
export const adminApi = {
  listUsers: (params?: any) => api.get('/admin/users', { params }),
  getUserStats: () => api.get('/admin/users/stats'),
  createUser: (data: any) => api.post('/admin/users', data),
  updateUser: (id: string, data: any) => api.put(`/admin/users/${id}`, data),
  deleteUser: (id: string) => api.delete(`/admin/users/${id}`),
  // 批量操作 / 重置密码（设计稿用户管理）
  batchUserAction: (userIds: string[], action: 'reset_password' | 'disable' | 'enable', password?: string) =>
    api.post('/admin/users/batch-action', { user_ids: userIds, action, password }),
  resetUserPassword: (id: string, password?: string) => api.post(`/admin/users/${id}/reset-password`, { password }),
  // 部门筛选数据（复用 listDepartments）
  // 多租户授权：用户可访问租户
  getUserTenantAccess: (id: string) => api.get(`/admin/users/${id}/tenant-access`),
  setUserTenantAccess: (id: string, tenantIds: string[]) => api.post(`/admin/users/${id}/tenant-access`, { tenant_ids: tenantIds }),
  // 租户访问权限申请 / 审批
  applyTenantAccess: (tenantId: string, reason?: string) => api.post('/admin/tenant-applications', { tenant_id: tenantId, reason }),
  listTenantApplications: (params?: any) => api.get('/admin/tenant-applications', { params }),
  approveTenantApplication: (id: string, comment?: string) => api.post(`/admin/tenant-applications/${id}/approve`, { comment }),
  rejectTenantApplication: (id: string, comment?: string) => api.post(`/admin/tenant-applications/${id}/reject`, { comment }),
  batchTenantApplicationAction: (appIds: string[], action: 'approve' | 'reject', comment?: string) =>
    api.post('/admin/tenant-applications/batch', { app_ids: appIds, action, comment }),
  // 批量导入/导出
  exportUsers: (params?: any) => api.get('/admin/users/export', { params, responseType: 'blob' }),
  importUsers: (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post('/admin/users/import', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  listRoles: (params?: any) => api.get('/admin/roles', { params }),
  listAllPermissions: () => api.get('/admin/roles/permissions'),
  updateRolePermissions: (role: string, permissions: string[]) => api.put(`/admin/roles/${role}`, { permissions }),
  // 角色创建 / 复制 / 启停 / 删除（设计稿角色权限）
  createRole: (data: { name: string; code?: string; description?: string; permissions?: string[]; copy_from?: string }) =>
    api.post('/admin/roles', data),
  copyRole: (role: string, data?: { name?: string; code?: string; description?: string }) =>
    api.post(`/admin/roles/${role}/copy`, data || {}),
  updateRoleStatus: (role: string, status: 'active' | 'disabled') =>
    api.put(`/admin/roles/${role}/status`, { status }),
  deleteRole: (role: string) => api.delete(`/admin/roles/${role}`),
  // ========== 租户管理 ==========
  listTenants: (params?: any) => api.get('/admin/tenants', { params }),
  getTenant: (id: string) => api.get(`/admin/tenants/${id}`),
  createTenant: (data: any) => api.post('/admin/tenants', data),
  updateTenant: (id: string, data: any) => api.put(`/admin/tenants/${id}`, data),
  deleteTenant: (id: string) => api.delete(`/admin/tenants/${id}`),
  listTenantUsers: (id: string, params?: any) => api.get(`/admin/tenants/${id}/users`, { params }),
  assignTenantUsers: (id: string, data: any) => api.post(`/admin/tenants/${id}/users`, data),
  removeTenantUser: (id: string, userId: string) => api.delete(`/admin/tenants/${id}/users/${userId}`),
  getTenantStats: (id: string) => api.get(`/admin/tenants/${id}/stats`),
  // 多租户：配置中心 / 资源配额
  getTenantConfig: (id: string) => api.get(`/admin/tenants/${id}/config`),
  updateTenantConfig: (id: string, data: any) => api.put(`/admin/tenants/${id}/config`, data),
  getTenantQuota: (id: string) => api.get(`/admin/tenants/${id}/quota`),
  updateTenantQuota: (id: string, data: any) => api.put(`/admin/tenants/${id}/quota`, data),
  getSettings: () => api.get('/admin/settings'),
  updateSettings: (data: any) => api.put('/admin/settings', data),
  listAuditLogs: (params?: any) => api.get('/admin/audit-logs', { params }),
  getSimpleUsers: (params?: { keyword?: string; role?: string; limit?: number }) =>
    api.get('/admin/users/simple', { params }),
  // P2-34: 用户活动日志
  getUserActivity: (userId: string, params?: { page?: number; page_size?: number }) =>
    api.get(`/admin/users/${userId}/activity`, { params }),
  // P2-35: 系统配置
  getSystemConfig: () => api.get('/admin/config'),
  updateSystemConfig: (data: any) => api.put('/admin/config', data),
  // ========== 对话配置：热门问题 ==========
  getHotQuestionsConfig: () => api.get('/admin/chat-config/hot-questions'),
  updateHotQuestionsConfig: (data: { strategy?: 'manual' | 'auto'; manual_questions?: Array<{ question: string; category?: string; role_scope?: string[] }>; count?: number }) =>
    api.put('/admin/chat-config/hot-questions', data),
  refreshAutoHotQuestions: (data?: { count?: number }) => api.post('/admin/chat-config/hot-questions/refresh', data || {}),
  // 数据维护：全量重建知识图谱（Neo4j 丢失后一键重建）
  rebuildGraphs: () => api.post('/admin/rebuild-graphs'),
  // 向量索引重建：触发重建
  rebuildEmbeddings: () => api.post('/admin/rebuild-embeddings'),
  // 向量索引重建：进度 / 暂停 / 历史（设计稿基础配置-重建卡）
  getRebuildEmbeddingsStatus: () => api.get('/admin/rebuild-embeddings/status'),
  pauseRebuildEmbeddings: () => api.post('/admin/rebuild-embeddings/pause'),
  resumeRebuildEmbeddings: () => api.post('/admin/rebuild-embeddings/resume'),
  getRebuildEmbeddingsHistory: (limit: number = 50) => api.get('/admin/rebuild-embeddings/history', { params: { limit } }),
  getRebuildGraphsHistory: (limit: number = 50) => api.get('/admin/rebuild-graphs/history', { params: { limit } }),
  // ========== 集成管理（设计稿集成管理区） ==========
  listIntegrations: () => api.get('/admin/integrations'),
  updateIntegration: (type: string, data: any) => api.put(`/admin/integrations/${type}`, data),
  disconnectIntegration: (type: string) => api.post(`/admin/integrations/${type}/disconnect`),
  syncIntegration: (type: string) => api.post(`/admin/integrations/${type}/sync`),
  // ========== 部门组织 ==========
  listDepartments: () => api.get('/admin/departments'),
  createDepartment: (data: { name: string; parent_id?: string | null; leader_id?: string | null; description?: string; sort_order?: number }) =>
    api.post('/admin/departments', data),
  updateDepartment: (id: string, data: any) => api.put(`/admin/departments/${id}`, data),
  deleteDepartment: (id: string) => api.delete(`/admin/departments/${id}`),
  getDepartmentMembers: (id: string, params?: { page?: number; page_size?: number }) =>
    api.get(`/admin/departments/${id}/members`, { params }),
  assignDepartmentMembers: (id: string, userIds: string[]) =>
    api.post(`/admin/departments/${id}/members`, { user_ids: userIds }),
  removeDepartmentMember: (id: string, userId: string) =>
    api.delete(`/admin/departments/${id}/members/${userId}`),
  // ========== 安全策略 ==========
  getSecurityPolicy: () => api.get('/admin/security-policy'),
  updateSecurityPolicy: (data: any) => api.put('/admin/security-policy', data),
};

// ========== 治理合规演示（P1-17 Task 13）==========
export const governanceApi = {
  // 权限沙盘：同一问题在管理员/受限用户视角下的检索隔离对比（仅 admin/super_admin 可调用）
  previewSearch: (data: {
    query: string;
    as_role?: string;
    tenant_id?: string | null;
    kb_memberships?: string[];
    kb_role?: string;
    top_k?: number;
  }) => api.post('/governance/preview-search', data),
  // ========== 数据治理中台（P1-16 Task 12：治理链路可视化三视图） ==========
  // PipelineRun 列表（含来源标题 + 步骤汇总 + 发布标记）
  listPipelineRuns: (params?: { status?: string; source_id?: string; keyword?: string; page?: number; page_size?: number }) =>
    api.get('/governance/pipelines', { params }),
  // PipelineRun 详情（含 CleanTask 逐步骤明细）
  getPipelineRun: (runId: string) => api.get(`/governance/pipelines/${runId}`),
  // 低置信度项（人工确认队列）
  getLowConfidence: (runId: string, params?: { qa_type?: string }) =>
    api.get(`/governance/jobs/${runId}/low-confidence`, { params }),
  // 资产血缘链（源→版本→段落→质量分）；支持 asset_id / run_id / title 三种查询键互斥
  getLineage: (params: { asset_id?: string; run_id?: string; title?: string }) =>
    api.get('/governance/lineage', { params }),
  // 质量分聚合看板
  getQuality: () => api.get('/governance/quality'),
  // 链路模板定义（document / qa_generate / qa_import，前端唯一数据源）
  getPipelineTemplates: () => api.get('/governance/pipeline-templates'),
  // QA 治理统计（总数/待确认/低置信/已通过/来源分布）
  getQaStats: () => api.get('/governance/qa/stats'),
  // 创建加工批次（预建 PipelineRun 并派发）
  createPipeline: (data: { source_id: string; source_type?: string; config?: Record<string, any> }) =>
    api.post('/governance/pipelines', data),
  // 从失败步骤续跑（保持同一 run_id）
  resumePipeline: (runId: string) => api.post(`/governance/pipelines/${runId}/resume`),
  // 统一加工确认队列（QA / 图谱确认 / 文档问题项聚合）
  getReviewQueue: (params?: {
    source_type?: 'qa' | 'graph' | 'docissue' | 'document';
    kb_id?: string;
    knowledge_id?: string;
    conf_min?: number;
    conf_max?: number;
    start?: string;
    end?: string;
    to_approval?: boolean;
    order?: 'enqueued_desc' | 'confidence_asc';
    review_tag?: string;
    lifecycle_stage?: string;
    page?: number;
    page_size?: number;
  }) => api.get('/governance/review-queue', { params }),
  // 批量处置确认队列（approve/reject/edit_approve/mark_document_issue，逐条返回成败）
  actOnReviewQueue: (data: {
    action: 'approve' | 'reject' | 'edit_approve' | 'mark_document_issue';
    items: Array<{ id: string; question?: string; answer?: string }>;
    note?: string;
  }) => api.post('/governance/review-queue/actions', data),
  // 处置留痕（审计追溯）
  listReviewActions: (params?: {
    source_type?: string;
    action?: string;
    object_id?: string;
    start?: string;
    end?: string;
    page?: number;
    page_size?: number;
  }) => api.get('/governance/review-actions', { params }),
  // 文档治理列表（质量分档 / 生命周期 / 复核 / 违规）
  listDocuments: (params?: {
    lifecycle_stage?: string;
    review_status?: string;
    review_tag?: string;
    grade?: string;
    kb_id?: string;
    item_id?: string;
    item_keyword?: string;
    only_failed?: boolean;
    keyword?: string;
    page?: number;
    page_size?: number;
  }) => api.get('/governance/documents', { params }),
  // 文档治理统计（分布 / 逾期 / 过期 / 合格率）
  getDocumentStats: () => api.get('/governance/documents/stats'),
  // 文档批量处置（重新加工/退回修订/复核完成/归档）
  documentActions: (data: {
    action: 'reprocess' | 'return_revision' | 'mark_reviewed' | 'archive';
    knowledge_ids: string[];
    note?: string;
  }) => api.post('/governance/documents/actions', data),
  // 文档治理详情（五维度 / 问题项 / 血缘 / 处置历史）
  getDocument: (knowledgeId: string) => api.get(`/governance/documents/${knowledgeId}`),
  // 治理成效 8 项指标（含口径说明 / 目标 / 环比）
  getMetrics: (params?: { start?: string; end?: string; targets?: string }) =>
    api.get('/governance/metrics', { params }),
  // 治理阈值（登录即可读；readonly=true 表示当前用户不可修改）
  getThresholds: () => api.get('/governance/thresholds'),
  updateThresholds: (data: Partial<{
    low_confidence_threshold: number;
    graph_confirm_threshold: number;
    quality_high_threshold: number;
    quality_medium_threshold: number;
    doc_quality_pass_threshold: number;
    review_remind_days: number;
    manual_review_minutes_per_item: number;
  }>) => api.put('/governance/thresholds', data),
  // 治理规则（清洗/去重/术语/校验/文档生命周期/文档质量）
  listRules: (params?: { rule_type?: string }) => api.get('/governance/rules', { params }),
  upsertRule: (data: { name: string; rule_type: string; config?: Record<string, any>; enabled?: boolean }) =>
    api.put('/governance/rules', data),
  // ========== 数据源接入（连接器 / 统一注册表） ==========
  listConnectors: () => api.get('/governance/connectors'),
  getConnectorSamples: () => api.get('/governance/connectors/samples'),
  createConnector: (data: {
    name: string;
    connector_type: string;
    config?: Record<string, any>;
    capabilities?: string[];
    owner_id?: string | null;
  }) => api.post('/governance/connectors', data),
  testConnector: (connectorId: string) => api.post(`/governance/connectors/${connectorId}/test`),
  scheduleConnector: (connectorId: string, data: { cron?: string | null; polling_seconds?: number | null; enabled?: boolean | null }) =>
    api.put(`/governance/connectors/${connectorId}/schedule`, data),
  syncConnector: (connectorId: string) => api.post(`/governance/connectors/${connectorId}/sync`),
  listConnectorSyncs: (connectorId: string, params?: { page?: number; page_size?: number }) =>
    api.get(`/governance/connectors/${connectorId}/syncs`, { params }),
  // 统一连接器能力分类视图
  getRegistry: (params?: { capability?: string }) => api.get('/governance/registry', { params }),
  // ========== 图谱探查（graph_router 挂载在 /knowledge/graph 前缀） ==========
  // 实体邻域：depth/relation_type/limit 为可选扩展，旧调用 graphExplore(name, 1) 仍可用
  graphExplore: (entity: string, depth: number = 1, options?: { relation_type?: string; limit?: number }) =>
    api.get('/knowledge/graph/explore', {
      params: { entity, depth, relation_type: options?.relation_type, limit: options?.limit },
    }),
  // 多跳路径（保持旧调用 graphPaths(from, to, 5) 兼容）
  graphPaths: (from: string, to: string, maxHops: number = 5) =>
    api.get('/knowledge/graph/paths', { params: { from, to, max_hops: maxHops } }),
  // 实体详情（属性 / 关系类型+置信度 / 来源知识条目）
  graphEntity: (entity: string, limit?: number) =>
    api.get('/knowledge/graph/entity', { params: { entity, limit } }),
  // 图谱健康度（孤立实体 / 低置信关系 / 待确认项）
  graphHealth: () => api.get('/knowledge/graph/health'),
  // 低置信关系批量转确认队列
  enqueueGraphRelations: (data: {
    relations: Array<{ subject: string; predicate: string; object: string; confidence?: number }>;
    knowledge_id: string;
    note?: string;
  }) => api.post('/knowledge/graph/relations/enqueue-review', data),
};

// ========== 运维管控（Ops Console）==========
export const opsApi = {
  // 监控
  getMonitoringOverview: () => api.get('/ops/monitoring/overview'),
  getSystemMetrics: (params?: { hours?: number }) =>
    api.get('/ops/monitoring/system', { params }),
  getAlerts: () => api.get('/ops/monitoring/alerts'),
  getResourceMetrics: (params?: { hours?: number }) =>
    api.get('/ops/monitoring/resources', { params }),
  getServices: () => api.get('/ops/monitoring/services'),
  getGrafanaDashboards: () => api.get('/ops/monitoring/grafana-dashboards'),
  testAlert: (data?: { severity?: string; title?: string; content?: string; source_service?: string }) =>
    api.post('/ops/monitoring/test-alert', data || {}),
  // 统一告警中心
  getAlertCenter: (params?: any) => api.get('/ops/alerts/center', { params }),
  resolveAlert: (alertId: string, data: { action: string; comment?: string; labels?: Record<string, string> }) =>
    api.put(`/ops/alerts/${alertId}/resolve`, data),
  getAlertHistory: (alertId: string) =>
    api.get(`/ops/alerts/${alertId}/history`),
  // 运维监控增强：服务实例日志下载 + AI 诊断
  getServiceLogsUrl: (serviceName: string, tail: number = 1000) =>
    `${API_BASE}/api/v1/ops/monitoring/services/${encodeURIComponent(serviceName)}/logs?tail=${tail}`,
  diagnoseServiceStreamUrl: (serviceName: string, tail: number = 500) =>
    `${API_BASE}/api/v1/ops/monitoring/services/${encodeURIComponent(serviceName)}/diagnose?tail=${tail}`,
  // 结构式服务诊断 + 重启
  getStructuredDiagnose: (serviceName: string, tail: number = 200) =>
    api.get(`/ops/monitoring/services/${encodeURIComponent(serviceName)}/structured`, { params: { tail } }),
  restartService: (serviceName: string) =>
    api.post(`/ops/monitoring/services/${encodeURIComponent(serviceName)}/restart`),
  // 拓扑图 + 诊断报告
  getTopology: () => api.get('/ops/monitoring/topology'),
  generateDiagnoseReport: () => api.post('/ops/monitoring/diagnose-report'),
  // P2-36: 备份管理
  getBackups: () => api.get('/ops/backup'),
  triggerBackup: (data?: any) => api.post('/ops/backup/trigger', data || {}),
  restoreBackup: (recordId: string, data: any) => api.post(`/ops/backup/${recordId}/restore`, data),
  getBackupConfig: () => api.get('/ops/backup/config'),
  updateBackupConfig: (data: any) => api.put('/ops/backup/config', data),
  getBackupTables: () => api.get('/ops/backup/tables'),
  downloadBackup: (recordId: string) =>
    api.get(`/ops/backup/${recordId}/download`, { responseType: 'blob' }),
  // P2-37: 事件管理
  getIncidents: (params?: any) => api.get('/ops/incidents', { params }),
  getIncident: (id: string) => api.get(`/ops/incidents/${id}`),
  createIncident: (data: any) => api.post('/ops/incidents', data),
  updateIncident: (id: string, data: any) => api.put(`/ops/incidents/${id}`, data),
  deleteIncident: (id: string) => api.delete(`/ops/incidents/${id}`),
  addIncidentTimeline: (id: string, data: any) => api.post(`/ops/incidents/${id}/timeline`, data),
  getIncidentStats: () => api.get('/ops/incidents/stats'),
  // P2-38: 自定义监控面板
  getMonitorPanels: () => api.get('/ops/monitor-panels'),
  createMonitorPanel: (data: any) => api.post('/ops/monitor-panels', data),
  updateMonitorPanel: (id: string, data: any) => api.put(`/ops/monitor-panels/${id}`, data),
  deleteMonitorPanel: (id: string) => api.delete(`/ops/monitor-panels/${id}`),
  // 流水线
  getPipelineRuns: (params?: any) => api.get('/ops/pipeline/runs', { params }),
  getPipelineRun: (runId: number) => api.get(`/ops/pipeline/runs/${runId}`),
  rerunPipeline: (runId: number) => api.post(`/ops/pipeline/runs/${runId}/rerun`),
  deploy: (data: { env: string; image_tag: string }) => api.post('/ops/pipeline/deploy', data),
  getDeployHistory: (params?: any) => api.get('/ops/pipeline/deploy/history', { params }),
  // 整改新增：DORA 四指标 / 一键回滚（回滚复用部署接口，env 固定 prod，image_tag 传上一版本）
  getDoraMetrics: (params?: { days?: number }) => api.get('/ops/dora', { params }),
  rollbackDeploy: (imageTag: string) =>
    api.post('/ops/pipeline/deploy', { env: 'prod', image_tag: imageTag }),
  // 测试
  getTestRuns: (params?: any) => api.get('/ops/tests/runs', { params }),
  getTestRun: (runId: string) => api.get(`/ops/tests/runs/${runId}`),
  getTestReport: (runId: string) => api.get(`/ops/tests/runs/${runId}/report`),
  runTests: (data: { scope: string }) => api.post('/ops/tests/run', data),
  getTestConfig: () => api.get('/ops/tests/config'),
  updateTestConfig: (data: any) => api.put('/ops/tests/config', data),
  // 测试用例管理（CRUD + 批量执行 + 导入导出）
  getTestCases: (params?: any) => api.get('/ops/test-cases', { params }),
  getTestCase: (id: string) => api.get(`/ops/test-cases/${id}`),
  createTestCase: (data: any) => api.post('/ops/test-cases', data),
  updateTestCase: (id: string, data: any) => api.put(`/ops/test-cases/${id}`, data),
  deleteTestCase: (id: string) => api.delete(`/ops/test-cases/${id}`),
  batchDeleteTestCases: (caseIds: string[]) => api.post('/ops/test-cases/batch-delete', { case_ids: caseIds }),
  batchExecuteTestCases: (caseIds: string[]) => api.post('/ops/test-cases/batch-execute', { case_ids: caseIds }),
  executeSingleTestCase: (id: string) => api.post(`/ops/test-cases/${id}/execute`),
  importTestCases: (cases: any[], overwrite: boolean = false) =>
    api.post('/ops/test-cases/import', { cases, overwrite }),
  exportTestCasesUrl: (params?: any, format: 'json' | 'csv' = 'json') =>
    `${API_BASE}/api/v1/ops/test-cases/export?format=${format}${params ? '&' + new URLSearchParams(params).toString() : ''}`,
  exportTestCases: (params?: any, format: 'json' | 'csv' = 'json') =>
    api.get('/ops/test-cases/export', { params: { ...(params || {}), format }, responseType: 'blob' }),
  // 测试套件（后端存储，供基线配置）
  getTestSuites: () => api.get('/ops/test-suites'),
  createTestSuite: (data: any) => api.post('/ops/test-suites', data),
  updateTestSuite: (id: string, data: any) => api.put(`/ops/test-suites/${id}`, data),
  deleteTestSuite: (id: string) => api.delete(`/ops/test-suites/${id}`),
  // 版本基线（多基线并存，互不继承历史）
  getTestBaselines: () => api.get('/ops/test-baselines'),
  createTestBaseline: (data: any) => api.post('/ops/test-baselines', data),
  updateTestBaseline: (id: string, data: any) => api.put(`/ops/test-baselines/${id}`, data),
  deleteTestBaseline: (id: string) => api.delete(`/ops/test-baselines/${id}`),
  executeTestBaseline: (id: string) => api.post(`/ops/test-baselines/${id}/execute`),
  getTestBaselineRuns: (id: string, params?: any) => api.get(`/ops/test-baselines/${id}/runs`, { params }),
  // 配置
  getMonitoringConfig: () => api.get('/ops/config/monitoring'),
  updateMonitoringConfig: (data: any) => api.put('/ops/config/monitoring', data),
  getPipelineConfig: () => api.get('/ops/config/pipeline'),
  updatePipelineConfig: (data: any) => api.put('/ops/config/pipeline', data),
  getConfigList: (params?: any) => api.get('/ops/config/list', { params }),
  // Prompt 模板配置
  getPromptTemplates: () => api.get('/ops/config/prompts'),
  updatePromptTemplate: (key: string, template: string) =>
    api.put(`/ops/config/prompts/${key}`, { template }),
  resetPromptTemplate: (key: string) =>
    api.post(`/ops/config/prompts/${key}/reset`),
  previewPromptTemplate: (key: string, template: string, variables: Record<string, any>) =>
    api.post(`/ops/config/prompts/${key}/preview`, { template, variables }),
  // 审计日志（基础）
  getAuditLogs: (params?: any) => api.get('/ops/audit/logs', { params }),
  getAuditLog: (logId: string) => api.get(`/ops/audit/logs/${logId}`),
  getAuditStats: () => api.get('/ops/audit/stats'),
  exportAuditLogs: (params?: any) =>
    api.get('/ops/audit/export', { params, responseType: 'blob' }),
  // ========== 审计日志增强（Phase 14-16）==========
  // 异常检测规则
  getAuditRules: () => api.get('/ops/audit/rules'),
  createAuditRule: (data: any) => api.post('/ops/audit/rules', data),
  updateAuditRule: (id: string, data: any) => api.put(`/ops/audit/rules/${id}`, data),
  deleteAuditRule: (id: string) => api.delete(`/ops/audit/rules/${id}`),
  testAuditRule: (id: string) => api.post(`/ops/audit/rules/${id}/test`),
  // 异常告警
  getAuditAlerts: (params?: any) => api.get('/ops/audit/alerts', { params }),
  getAuditAlert: (id: string) => api.get(`/ops/audit/alerts/${id}`),
  ackAuditAlert: (id: string) => api.post(`/ops/audit/alerts/${id}/ack`),
  // 操作回放
  getReplayByUser: (userId: string, params?: any) =>
    api.get(`/ops/audit/replay/user/${userId}`, { params }),
  getReplayRecent: (params?: { limit?: number; start_time?: string; end_time?: string }) =>
    api.get('/ops/audit/replay/recent', { params }),
  getReplayActiveUsers: (params?: { limit?: number }) =>
    api.get('/ops/audit/replay/active-users', { params }),
  getReplaySessions: (params?: any) => api.get('/ops/audit/replay/sessions', { params }),
  getReplayByIpUa: (params: {
    ip: string;
    user_agent: string;
    start_time?: string;
    end_time?: string;
  }) => api.get('/ops/audit/replay/by-ipua', { params }),
  // 合规报表
  getAuditReports: (params?: any) => api.get('/ops/audit/reports', { params }),
  getAuditReport: (id: string) => api.get(`/ops/audit/reports/${id}`),
  downloadAuditReport: (id: string) =>
    api.get(`/ops/audit/reports/${id}/download`, { responseType: 'blob' }),
  exportAuditReport: (id: string, format: 'word' | 'pdf') =>
    api.get(`/ops/audit/reports/${id}/export`, {
      params: { format },
      responseType: 'blob',
    }),
  generateAuditReport: (data: {
    period_type: string;
    period_start: string;
    period_end: string;
  }) => api.post('/ops/audit/reports/generate', data),
  getReportSchedule: () => api.get('/ops/audit/reports/schedule'),
  updateReportSchedule: (data: any) => api.put('/ops/audit/reports/schedule', data),
  getRiskUsers: (params?: any) => api.get('/ops/audit/risk-users', { params }),
  // 保留策略
  getRetention: () => api.get('/ops/audit/retention'),
  updateRetention: (data: any) => api.put('/ops/audit/retention', data),
  archiveNow: (data: { before_date: string }) =>
    api.post('/ops/audit/retention/archive-now', data),
  // 诉讼保留（Legal Hold）
  getAuditHolds: (params?: {
    page?: number;
    page_size?: number;
    hold_type?: 'user' | 'resource';
    user_id?: string;
    resource_type?: string;
  }) => api.get('/ops/audit/holds', { params }),
  createAuditHold: (data: {
    hold_type: 'user' | 'resource';
    user_id?: string;
    resource_type?: string;
    resource_id?: string;
    reason?: string;
    expires_at?: string;
  }) => api.post('/ops/audit/holds', data),
  deleteAuditHold: (id: string) => api.delete(`/ops/audit/holds/${id}`),
  checkActiveHold: (params: {
    user_id?: string;
    resource_type?: string;
    resource_id?: string;
  }) => api.get('/ops/audit/holds/active-check', { params }),
  // ========== 对话链路追踪 ==========
  getChatTraces: (params?: any) => api.get('/ops/traces', { params }),
  getChatTrace: (traceId: string) => api.get(`/ops/traces/${traceId}`),
  getChatTraceNodes: (traceId: string) => api.get(`/ops/traces/${traceId}/nodes`),
  diagnoseTraceNodeStreamUrl: (traceId: string, nodeName: string) =>
    `${API_BASE}/api/v1/ops/traces/${traceId}/nodes/${encodeURIComponent(nodeName)}/diagnose`,
};

// ========== 技能市场 ==========
export const skillApi = {
  // 分类
  listCategories: () => api.get('/skill/categories'),
  // 模板
  listTemplates: (params?: { category?: string }) => api.get('/skill/templates', { params }),
  getTemplate: (id: string) => api.get(`/skill/templates/${id}`),
  createTemplate: (data: any) => api.post('/skill/templates', data),
  updateTemplate: (id: string, data: any) => api.put(`/skill/templates/${id}`, data),
  deleteTemplate: (id: string) => api.delete(`/skill/templates/${id}`),
  // 技能
  listMarketSkills: (params?: { category?: string; keyword?: string; order_by?: string; order_dir?: string; page?: number; page_size?: number }) =>
    api.get('/skill/market', { params }),
  listMySkills: () => api.get('/skill/my'),
  getSkill: (id: string) => api.get(`/skill/${id}`),
  // AI 生成技能草稿（不落库，返回预览）
  generateSkill: (data: { requirement: string; kb_ids?: string[] }) =>
    api.post('/skill/generate', data),
  createSkill: (data: any) => api.post('/skill', data),
  createSkillFromTemplate: (templateId: string, data: any) =>
    api.post(`/skill/from-template/${templateId}`, data),
  updateSkill: (id: string, data: any) => api.put(`/skill/${id}`, data),
  deleteSkill: (id: string) => api.delete(`/skill/${id}`),
  publishSkill: (id: string) => api.post(`/skill/${id}/publish`),
  unpublishSkill: (id: string) => api.post(`/skill/${id}/unpublish`),
  installSkill: (id: string) => api.post(`/skill/${id}/install`),
  // 执行
  executeSkill: (id: string, data: { input_text: string; input_params?: Record<string, any> }) =>
    api.post(`/skill/${id}/execute`, data),
  // 执行历史
  listMyExecutions: (params?: { limit?: number; offset?: number }) =>
    api.get('/skill/executions', { params }),
  listSkillExecutions: (skillId: string, params?: { limit?: number }) =>
    api.get(`/skill/${skillId}/executions`, { params }),
  // 评分
  rateSkill: (skillId: string, data: { score: number; comment?: string }) =>
    api.post(`/skill/${skillId}/rate`, data),
  getSkillRating: (skillId: string) => api.get(`/skill/${skillId}/rating`),
  // 成员权限
  listMembers: (skillId: string) => api.get(`/skill/${skillId}/members`),
  addMember: (skillId: string, data: { user_id: string; role: string }) =>
    api.post(`/skill/${skillId}/members`, data),
  updateMemberRole: (skillId: string, userId: string, data: { user_id: string; role: string }) =>
    api.put(`/skill/${skillId}/members/${userId}`, data),
  removeMember: (skillId: string, userId: string) =>
    api.delete(`/skill/${skillId}/members/${userId}`),
  // 收藏
  toggleFavorite: (skillId: string) => api.post(`/skill/${skillId}/favorite`),
  listFavorites: () => api.get('/skill/favorites'),
  // 批量操作
  batchOperation: (data: { skill_ids: string[]; action: string }) => api.post('/skill/batch', data),
  // 版本历史
  listVersions: (skillId: string) => api.get(`/skill/${skillId}/versions`),
  rollbackVersion: (skillId: string, data: { target_version_id: string }) =>
    api.post(`/skill/${skillId}/versions/rollback`, data),
};

// ========== Agent ==========
export const agentApi = {
  // 模板
  listTemplates: () => api.get('/agent/templates'),
  listMarketTemplates: (params?: { task_type?: string; keyword?: string; order_by?: string; order_dir?: string; page?: number; page_size?: number }) =>
    api.get('/agent/templates/market', { params }),
  listMyTemplates: () => api.get('/agent/templates/my'),
  listAllTemplates: () => api.get('/agent/templates/all'),
  getTemplate: (id: string) => api.get(`/agent/templates/${id}`),
  createTemplate: (data: any) => api.post('/agent/templates', data),
  updateTemplate: (id: string, data: any) => api.put(`/agent/templates/${id}`, data),
  deleteTemplate: (id: string) => api.delete(`/agent/templates/${id}`),
  publishTemplate: (id: string) => api.post(`/agent/templates/${id}/publish`),
  unpublishTemplate: (id: string) => api.post(`/agent/templates/${id}/unpublish`),
  // 评分
  rateTemplate: (id: string, data: { score: number; comment?: string }) =>
    api.post(`/agent/templates/${id}/rate`, data),
  getTemplateRating: (id: string) => api.get(`/agent/templates/${id}/rating`),
  // 统计
  getStats: () => api.get('/agent/stats'),
  // 任务类型注册表
  listTaskTypes: () => api.get('/agent/task-types'),
  createTaskType: (data: { value: string; label: string; description?: string }) =>
    api.post('/agent/task-types', data),
  // 成员权限
  listMembers: (templateId: string) => api.get(`/agent/templates/${templateId}/members`),
  addMember: (templateId: string, data: { user_id: string; role: string }) =>
    api.post(`/agent/templates/${templateId}/members`, data),
  updateMemberRole: (templateId: string, userId: string, data: { user_id: string; role: string }) =>
    api.put(`/agent/templates/${templateId}/members/${userId}`, data),
  removeMember: (templateId: string, userId: string) =>
    api.delete(`/agent/templates/${templateId}/members/${userId}`),
  // 自动编排：根据需求描述生成步骤与系统提示词
  autoPlan: (data: { requirement: string; available_skills?: any[] }) => api.post('/agent/auto-plan', data),
  // 执行
  executeStreamUrl: () => `${API_BASE}/api/v1/agent/execute/stream`,
  execute: (data: { agent_template_id?: string; input_text: string; chat_session_id?: string; knowledge_item_ids?: string[]; attachment_ids?: string[] }) =>
    api.post('/agent/execute', data),
  // ----- 高保真整改新增 -----
  // 收藏（toggle）
  toggleTemplateFavorite: (templateId: string) =>
    api.post(`/agent/templates/${templateId}/favorite`),
  // 我的收藏列表
  listFavoriteTemplates: () => api.get('/agent/templates/favorites'),
  // 暂停 / 恢复
  pauseTemplate: (templateId: string) =>
    api.post(`/agent/templates/${templateId}/pause`),
  resumeTemplate: (templateId: string) =>
    api.post(`/agent/templates/${templateId}/resume`),
  // 会话列表（增强过滤）
  listSessions: (params?: {
    limit?: number;
    offset?: number;
    template_id?: string;
    status?: string;
    keyword?: string;
    days?: number;
  }) =>
    api.get('/agent/sessions', { params }),
  // 会话统计（会话记录 Tab 顶部 4 卡）
  getSessionStats: (params?: { days?: number }) =>
    api.get('/agent/sessions/stats', { params }),
  getSession: (id: string) => api.get(`/agent/sessions/${id}`),
  getSessionSteps: (id: string) => api.get(`/agent/sessions/${id}/steps`),
  cancelSession: (id: string) => api.post(`/agent/sessions/${id}/cancel`),
  retrySession: (id: string) => api.post(`/agent/sessions/${id}/retry`),
  // 定时调度管理
  listSchedules: () => api.get('/agent/schedules'),
  // 编排模板市场
  listOrchestrationTemplates: (params?: { task_type?: string; keyword?: string; page?: number; page_size?: number }) =>
    api.get('/agent/templates/orchestration', { params }),
  copyTemplate: (templateId: string) => api.post(`/agent/templates/${templateId}/copy`),
  // 执行历史对比
  compareSessions: (data: { session_id_1: string; session_id_2: string }) =>
    api.post('/agent/sessions/compare', data),
  // 数据源管理
  listDataSources: () => api.get('/agent/data-sources'),
  createDataSource: (data: any) => api.post('/agent/data-sources', data),
  updateDataSource: (id: string, data: any) => api.put(`/agent/data-sources/${id}`, data),
  deleteDataSource: (id: string) => api.delete(`/agent/data-sources/${id}`),
  testDataSource: (id: string, data: { inject?: Record<string, any> }) =>
    api.post(`/agent/data-sources/${id}/test`, data),
  // 按当前配置试运行（不落库，供新增/编辑表单保存前验证）
  testDataSourceConfig: (data: { source_type: string; config: Record<string, any>; inject?: Record<string, any> }) =>
    api.post('/agent/data-sources/test-config', data),
  // 数据源成员权限
  listDataSourceMembers: (id: string) => api.get(`/agent/data-sources/${id}/members`),
  addDataSourceMember: (id: string, data: { user_id: string; role: string }) =>
    api.post(`/agent/data-sources/${id}/members`, data),
  updateDataSourceMemberRole: (id: string, userId: string, data: { user_id: string; role: string }) =>
    api.put(`/agent/data-sources/${id}/members/${userId}`, data),
  removeDataSourceMember: (id: string, userId: string) =>
    api.delete(`/agent/data-sources/${id}/members/${userId}`),
  // docx 报告模板管理
  listDocxTemplates: () => api.get('/agent/docx-templates'),
  uploadDocxTemplate: (data: FormData) =>
    api.post('/agent/docx-templates', data, { headers: { 'Content-Type': 'multipart/form-data' } }),
  deleteDocxTemplate: (id: string) => api.delete(`/agent/docx-templates/${id}`),
  previewDocxTemplate: (id: string) => api.post(`/agent/docx-templates/${id}/preview`),
  // 生成报告下载（返回 blob）
  downloadReport: (sessionId: string) =>
    api.get(`/agent/sessions/${sessionId}/report`, { responseType: 'blob' }),
};

// ========== 开放 API / 开发者中心（Task 17 P2-11）==========
export const openApi = {
  // 凭证管理
  createKey: (params?: { name?: string; quota_per_day?: number }) =>
    api.post('/open/keys', null, { params }),
  listKeys: () => api.get('/open/keys'),
  revokeKey: (keyId: string) => api.delete(`/open/keys/${keyId}`),
  getUsage: () => api.get('/open/usage'),
  // 开放能力（Bearer sk- api-key，供文档示例/调试）
  retrieve: (params: { query: string; top_k?: number }, apiKey: string) =>
    api.get('/open/retrieve', {
      params,
      headers: { Authorization: `Bearer ${apiKey}` },
    }),
  graphExplore: (params: { entity: string; depth?: number }, apiKey: string) =>
    api.get('/open/graph/explore', {
      params,
      headers: { Authorization: `Bearer ${apiKey}` },
    }),
  approvals: (params: { status?: string; page?: number; page_size?: number }, apiKey: string) =>
    api.get('/open/approvals', {
      params,
      headers: { Authorization: `Bearer ${apiKey}` },
    }),
};

export default api;