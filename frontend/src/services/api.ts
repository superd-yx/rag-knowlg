// API 服务层
import axios, { AxiosInstance } from 'axios';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || '';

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
  logout: () => api.post('/auth/logout'),
  changePassword: (data: { old_password: string; new_password: string }) =>
    api.put('/auth/me/password', data),
  updateProfile: (data: { display_name?: string; email?: string }) =>
    api.put('/auth/me/profile', data),
  uploadAvatar: (file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post('/auth/me/avatar', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  // Task 15: MFA 管理
  mfaSetup: () => api.post('/auth/mfa/setup'),
  mfaVerify: (code: string) => api.post('/auth/mfa/verify', { code }),
  mfaDisable: (code: string) => api.post('/auth/mfa/disable', { code }),
  mfaStatus: () => api.get('/auth/mfa/status'),
  // Task 16: SSO
  ssoConfig: () => api.get('/auth/sso/config'),
  ssoLoginUrl: (provider: string) => `${API_BASE}/api/v1/auth/sso/${provider}`,
  ssoCallback: (SAMLResponse: string, RelayState?: string) =>
    api.post('/auth/sso/callback', { SAMLResponse, RelayState }),
  // Task 6.1: 短期文件访问 token
  getFileToken: () => api.post('/auth/file-token'),
};

// ========== 知识库 ==========
export const knowledgeApi = {
  listBases: (params?: any) => api.get('/knowledge/bases', { params }),
  createBase: (data: any) => api.post('/knowledge/bases', data),
  getBase: (id: string) => api.get(`/knowledge/bases/${id}`),
  updateBase: (id: string, data: any) => api.put(`/knowledge/bases/${id}`, data),
  deleteBase: (id: string) => api.delete(`/knowledge/bases/${id}`),
  uploadDocument: (kbId: string, file: File) => {
    const formData = new FormData();
    formData.append('file', file);
    return api.post(`/knowledge/bases/${kbId}/upload`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
  },
  listItems: (params?: any) => api.get('/knowledge/items', { params }),
  createItem: (data: any) => api.post('/knowledge/items', data),
  getItem: (id: string) => api.get(`/knowledge/items/${id}`),
  updateItem: (id: string, data: any) => api.put(`/knowledge/items/${id}`, data),
  deleteItem: (id: string) => api.delete(`/knowledge/items/${id}`),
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
  updateQAPair: (id: string, data: any) =>
    api.put(`/knowledge/qa-pairs/${id}`, data),
  deleteQAPair: (id: string) =>
    api.delete(`/knowledge/qa-pairs/${id}`),
  batchDeleteQAPairs: (ids: string[]) => api.post('/knowledge/qa-pairs/batch-delete', { ids }),
  searchQAPairs: (keyword: string, params?: any) =>
    api.get('/knowledge/qa-pairs/search', { params: { keyword, ...params } }),
  search: (keyword: string, params?: any) => api.post('/knowledge/search', null, { params: { keyword, ...params } }),
  // Task 6.2: 知识条目原文件下载 URL
  getItemFileUrl: (itemId: string) => `/api/v1/knowledge/items/${itemId}/file`,
};

// ========== 对话 ==========
export const chatApi = {
  createSession: (title?: string) => api.post('/chat/sessions', { title }),
  listSessions: (params?: any) => api.get('/chat/sessions', { params }),
  getSession: (id: string) => api.get(`/chat/sessions/${id}`),
  deleteSession: (id: string) => api.delete(`/chat/sessions/${id}`),
  renameSession: (id: string, title: string) =>
    api.put(`/chat/sessions/${id}`, { title }),
  getHotQuestions: () => api.get('/chat/hot-questions'),
  getChatStreamUrl: (sessionId: string) => `${API_BASE}/api/v1/chat/sessions/${sessionId}/messages`,
  submitFeedback: (data: any) => api.post('/chat/feedback', data),
};

// ========== 审批 ==========
export const approvalApi = {
  listPending: (params?: any) => api.get('/approval/pending', { params }),
  listHistory: (params?: any) => api.get('/approval/history', { params }),
  approve: (id: string, comment?: string) => api.post(`/approval/${id}/approve`, { comment }),
  reject: (id: string, comment?: string) => api.post(`/approval/${id}/reject`, { comment }),
  submitForApproval: (knowledgeId: string) => api.post(`/approval/submit/${knowledgeId}`),
  listWorkflows: () => api.get('/approval/workflows'),
  // Phase D: 获取审批请求关联的 QA 对明细（用于批量审批 Modal 展示）
  listRequestQAPairs: (requestId: string) => api.get(`/approval/${requestId}/qa-pairs`),
  // B4: 获取审批请求关联的知识条目内容（用于审批 Modal 预览）
  getRequestItem: (requestId: string) => api.get(`/approval/${requestId}/item`),
  delegate: (requestId: string, delegateToId: string, reason: string) =>
    api.post(`/approval/${requestId}/delegate`, { delegate_to_id: delegateToId, reason }),
  getRecords: (requestId: string) => api.get(`/approval/${requestId}/records`),
};

// ========== 数据分析 ==========
export const analyticsApi = {
  getOverview: () => api.get('/analytics/overview'),
  getKnowledge: (days?: number) => api.get('/analytics/knowledge', { params: { days } }),
  getChat: (days?: number) => api.get('/analytics/chat', { params: { days } }),
  getQuality: () => api.get('/analytics/quality'),
  getUsers: (days?: number) => api.get('/analytics/users', { params: { days } }),
  trackEvent: (data: any) => api.post('/analytics/events', data),
  getEvents: (params?: any) => api.get('/analytics/events', { params }),
  // B5: 扩展指标（真实 DB 数据）
  getHotKnowledge: (limit?: number) => api.get('/analytics/knowledge/hot', { params: { limit } }),
  getQualityTrend: (days?: number) => api.get('/analytics/quality/trend', { params: { days } }),
  getMissedQuestions: (limit?: number) => api.get('/analytics/chat/missed', { params: { limit } }),
  getLowQualityDist: () => api.get('/analytics/quality/low_dist'),
  getNewUserTrend: (days?: number) => api.get('/analytics/users/new_trend', { params: { days } }),
  // 首 token 耗时 TOP20 排行（质量分析）
  getTtftTop: (limit?: number) => api.get('/analytics/quality/ttft_top', { params: { limit } }),
  // 点踩反馈意见列表（质量分析）
  getNegativeFeedback: (limit?: number) => api.get('/analytics/feedback/negative', { params: { limit } }),
};

// ========== 管理 ==========
export const adminApi = {
  listUsers: (params?: any) => api.get('/admin/users', { params }),
  createUser: (data: any) => api.post('/admin/users', data),
  updateUser: (id: string, data: any) => api.put(`/admin/users/${id}`, data),
  deleteUser: (id: string) => api.delete(`/admin/users/${id}`),
  listRoles: () => api.get('/admin/roles'),
  getSettings: () => api.get('/admin/settings'),
  updateSettings: (data: any) => api.put('/admin/settings', data),
  listAuditLogs: (params?: any) => api.get('/admin/audit-logs', { params }),
  getSimpleUsers: (params?: { keyword?: string; role?: string; limit?: number }) =>
    api.get('/admin/users/simple', { params }),
};

export default api;