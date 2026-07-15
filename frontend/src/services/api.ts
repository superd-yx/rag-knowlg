// API 服务层
import axios, { AxiosInstance } from 'axios';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || 'http://localhost:8000';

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
    if (error.response?.status === 401 && typeof window !== 'undefined') {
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
  login: (username: string, password: string) =>
    api.post('/auth/login', { username, password }),
  register: (data: { username: string; password: string; email?: string; role?: string }) =>
    api.post('/auth/register', data),
  refreshToken: (refreshToken: string) =>
    api.post('/auth/refresh', { refresh_token: refreshToken }),
  getMe: () => api.get('/auth/me'),
  logout: () => api.post('/auth/logout'),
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
  generateQAPairs: (itemId: string) => api.post(`/knowledge/items/${itemId}/qa-pairs/generate`),
  listQAPairs: (params?: any) => api.get('/knowledge/qa-pairs', { params }),
  search: (keyword: string, params?: any) => api.post('/knowledge/search', null, { params: { keyword, ...params } }),
};

// ========== 对话 ==========
export const chatApi = {
  createSession: (title?: string) => api.post('/chat/sessions', { title }),
  listSessions: (params?: any) => api.get('/chat/sessions', { params }),
  getSession: (id: string) => api.get(`/chat/sessions/${id}`),
  deleteSession: (id: string) => api.delete(`/chat/sessions/${id}`),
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
};

export default api;