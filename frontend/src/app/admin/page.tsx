'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message, Upload, Switch, InputNumber, Descriptions, Row, Col, Typography, Tooltip, Empty, Popconfirm, Alert, Drawer } from 'antd';
import { PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined, SettingOutlined, DownloadOutlined, UploadOutlined, HistoryOutlined, CloudServerOutlined, UserOutlined, ApartmentOutlined, SafetyCertificateOutlined, ApiOutlined, GlobalOutlined, MailOutlined, LinkOutlined, ReloadOutlined, KeyOutlined, StopOutlined, CheckOutlined, DatabaseOutlined, ProjectOutlined, CopyOutlined, ThunderboltOutlined, NodeIndexOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { adminApi } from '@/services/api';
import { User } from '@/types';
import { useAuthStore } from '@/stores';
import TenantManagement from '@/components/admin/TenantManagement';
import TenantAdminSelfDashboard from '@/components/admin/TenantAdminSelfDashboard';
import DepartmentManagement from '@/components/admin/DepartmentManagement';

const { Text } = Typography;

// B6: 角色/权限中文映射（与后端 PERMISSION_LABELS / ROLE_LABELS 一致）
const ROLE_LABELS: Record<string, string> = {
  super_admin: '超级管理员',
  admin: '管理员',
  knowledge_manager: '知识管理员',
  approver: '审批人',
  editor: '编辑者',
  viewer: '只读用户',
  api_user: 'API用户',
  tenant_admin: '租户管理员',
};
const PERMISSION_LABELS: Record<string, string> = {
  'knowledge:view': '知识条目查看',
  'knowledge:create': '知识条目创建',
  'knowledge:edit': '知识条目编辑',
  'knowledge:delete': '知识条目删除',
  'knowledge:approve': '知识审批',
  'chat:use': '智能对话使用',
  'chat:history:view': '对话历史查看',
  'chat:export': '对话导出',
  'user:manage': '用户与角色管理',
  'system:config': '系统配置',
  'audit:view': '审计日志查看',
  'analytics:view': '数据看板查看',
  'tenant:manage': '租户管理',
  'tenant:user:manage': '管理本租户用户',
  'tenant:config:view': '查看本租户配置',
  'tenant:config:edit': '编辑本租户配置',
  'tenant:analytics:view': '查看本租户数据看板',
};

// 权限矩阵：功能模块分组（对齐设计稿 admin.html 权限矩阵「列=功能模块」）
const PERM_MODULES: Array<{ key: string; label: string }> = [
  { key: 'knowledge', label: '知识' },
  { key: 'chat', label: '对话' },
  { key: 'user', label: '用户' },
  { key: 'system', label: '系统' },
  { key: 'audit', label: '审计' },
  { key: 'analytics', label: '看板' },
  { key: 'tenant', label: '租户' },
  { key: 'other', label: '其他' },
];
const moduleOfPermission = (code: string): string => {
  if (code.startsWith('knowledge:')) return 'knowledge';
  if (code.startsWith('chat:')) return 'chat';
  if (code === 'user:manage') return 'user';
  if (code === 'system:config') return 'system';
  if (code === 'audit:view') return 'audit';
  if (code === 'analytics:view') return 'analytics';
  if (code.startsWith('tenant:')) return 'tenant';
  return 'other';
};

// 操作日志操作类型中文映射（后端 AuditLog.action）
const ACTION_LABELS: Record<string, string> = {
  login: '登录',
  logout: '登出',
  create: '创建',
  update: '修改',
  delete: '删除',
  approve: '审批',
  config_update: '配置变更',
  deploy: '部署',
  other: '其他',
};
// 操作日志彩色语义标签（对齐设计稿：知识发布/技能配置/审批操作/Agent部署/配置变更/权限申请/知识编辑/用户管理）
const actionTagOf = (action: string, resourceType?: string): { cls: string; label: string } => {
  if (action === 'login') return { cls: 'login', label: '登录' };
  if (action === 'logout') return { cls: 'login', label: '登出' };
  if (action === 'approve') return { cls: 'approve', label: '审批操作' };
  if (action === 'config_update' || action === 'update' && resourceType === 'config') return { cls: 'config', label: '配置变更' };
  if (action === 'deploy') return { cls: 'deploy', label: 'Agent 部署' };
  if (action === 'create' && resourceType === 'knowledge') return { cls: 'publish', label: '知识发布' };
  if (action === 'update' && resourceType === 'knowledge') return { cls: 'edit', label: '知识编辑' };
  if (action === 'create') return { cls: 'publish', label: '创建' };
  if (action === 'update') return { cls: 'edit', label: '修改' };
  if (action === 'delete') return { cls: 'user', label: '删除' };
  if (resourceType === 'user' || resourceType === 'role') return { cls: 'user', label: '用户管理' };
  if (resourceType === 'skill' || resourceType === 'agent') return { cls: 'skill', label: '技能配置' };
  if (resourceType === 'permission' || resourceType === 'application') return { cls: 'perm', label: '权限申请' };
  return { cls: 'other', label: ACTION_LABELS[action] || action || '其他' };
};

// 左侧 8 区导航配置（3 组 8 项，对齐设计稿 admin.html settings-nav）
const NAV_GROUPS: Array<{ title: string; items: Array<{ key: string; icon: React.ReactNode; name: string; desc: string; tenantVisible?: boolean }> }> = [
  {
    title: '人员管理',
    items: [
      { key: 'users', icon: <UserOutlined />, name: '用户管理', desc: '管理系统用户账号', tenantVisible: true },
      { key: 'roles', icon: <SettingOutlined />, name: '角色权限', desc: '角色与权限配置' },
      { key: 'departments', icon: <ApartmentOutlined />, name: '部门组织', desc: '组织架构管理' },
      { key: 'tenants', icon: <CloudServerOutlined />, name: '租户管理', desc: '租户详情与资源配额', tenantVisible: true },
    ],
  },
  {
    title: '系统配置',
    items: [
      { key: 'basic-config', icon: <SettingOutlined />, name: '基础配置', desc: '系统参数设置' },
      { key: 'security', icon: <SafetyCertificateOutlined />, name: '安全策略', desc: '密码/登录/密级策略' },
      { key: 'integrations', icon: <ApiOutlined />, name: '集成管理', desc: '第三方系统集成' },
    ],
  },
  {
    title: '审计合规',
    items: [
      { key: 'operation-logs', icon: <HistoryOutlined />, name: '操作日志', desc: '全局操作审计' },
    ],
  },
];

// 导航项可见性：租户管理员仅见 用户管理/租户管理
const isNavItemVisible = (item: any, isTenantAdmin: boolean) =>
  !isTenantAdmin || item.tenantVisible;

export default function AdminPage() {
  const { user, currentTenantId } = useAuthStore();
  const isTenantAdmin = user?.role === 'tenant_admin';
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
  const [userStats, setUserStats] = useState<any>({});
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingUser, setEditingUser] = useState<User | null>(null);
  const [roles, setRoles] = useState<any[]>([]);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();

  // 搜索/筛选状态
  const [keyword, setKeyword] = useState('');
  const [filterRole, setFilterRole] = useState<string | undefined>();
  const [filterStatus, setFilterStatus] = useState<string | undefined>();
  const [filterDept, setFilterDept] = useState<string | undefined>();
  const [departmentOptions, setDepartmentOptions] = useState<{ label: string; value: string }[]>([]);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);

  // 批量选择 + 重置密码
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [resetModalOpen, setResetModalOpen] = useState(false);
  const [resetTargetIds, setResetTargetIds] = useState<string[]>([]);
  const [resetPassword, setResetPassword] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);

  // 角色权限编辑
  const [roleEditModalOpen, setRoleEditModalOpen] = useState(false);
  const [editingRole, setEditingRole] = useState<string>('');
  const [editingRolePerms, setEditingRolePerms] = useState<string[]>([]);
  const [allPermissions, setAllPermissions] = useState<Array<{ code: string; label: string }>>([]);
  const [roleEditSaving, setRoleEditSaving] = useState(false);

  // 角色区：搜索 / 状态筛选 / 新建 / 复制
  const [roleKeyword, setRoleKeyword] = useState('');
  const [roleStatusFilter, setRoleStatusFilter] = useState<string>('all');
  const [roleCreateModalOpen, setRoleCreateModalOpen] = useState(false);
  const [roleForm] = Form.useForm();
  const [roleSaving, setRoleSaving] = useState(false);

  // 权限矩阵模块（列=功能模块，对齐设计稿 admin.html 权限矩阵）
  const MATRIX_MODULES = [
    { key: 'knowledge', label: '知识管理', desc: '知识资产' },
    { key: 'chat', label: '对话', desc: '智能对话' },
    { key: 'user', label: '用户管理', desc: '用户与角色' },
    { key: 'system', label: '系统管理', desc: '系统配置' },
    { key: 'integration', label: '集成管理', desc: '第三方集成' },
    { key: 'ops', label: '运维管控', desc: '运维监控' },
    { key: 'audit', label: '审计', desc: '审计日志' },
    { key: 'analytics', label: '数据看板', desc: '统计看板' },
    { key: 'tenant', label: '租户管理', desc: '多租户' },
  ];
  const moduleOfPermCode = (code: string): string => {
    if (code.startsWith('knowledge:')) return 'knowledge';
    if (code.startsWith('chat:')) return 'chat';
    if (code === 'user:manage') return 'user';
    if (code.startsWith('system:')) return 'system';
    if (code.startsWith('integration:')) return 'integration';
    if (code.startsWith('ops:')) return 'ops';
    if (code === 'audit:view') return 'audit';
    if (code === 'analytics:view') return 'analytics';
    if (code.startsWith('tenant:')) return 'tenant';
    return 'other';
  };
  // 每个模块在全部权限码中的占比（用于三态矩阵计算）
  const matrixModuleCodes = (mKey: string) =>
    allPermissions.filter((p) => moduleOfPermCode(p.code) === mKey).map((p) => p.code);
  const matrixState = (codes: string[], granted: string[]): 'full' | 'part' | 'none' => {
    if (!codes.length) return 'none';
    const on = codes.filter((c) => granted.includes(c)).length;
    return on === 0 ? 'none' : on === codes.length ? 'full' : 'part';
  };

  // 导入状态
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [importResult, setImportResult] = useState<any>(null);

  // 租户列表（用户编辑时选择所属租户）
  const [tenantOptions, setTenantOptions] = useState<{ label: string; value: string }[]>([]);

  // P2-35: 系统配置
  const [systemConfig, setSystemConfig] = useState<any>({});
  const [configLoading, setConfigLoading] = useState(false);
  const [configSaving, setConfigSaving] = useState(false);

  // 左侧 8 区导航：当前激活区
  const [activeZone, setActiveZone] = useState<string>('users');

  // 全局操作日志（审计合规 → 操作日志）
  const [logs, setLogs] = useState<any[]>([]);
  const [logsLoading, setLogsLoading] = useState(false);
  const [logsPage, setLogsPage] = useState(1);
  const [logsTotal, setLogsTotal] = useState(0);
  const [logKeyword, setLogKeyword] = useState('');
  const [logAction, setLogAction] = useState<string>('all');
  const [logUser, setLogUser] = useState<string | undefined>();
  const [logRange, setLogRange] = useState<string>('all'); // all / today / 7d / 30d
  const [userSearchOptions, setUserSearchOptions] = useState<{ label: string; value: string }[]>([]);

  // 安全策略（可配置）
  const [securityPolicy, setSecurityPolicy] = useState<any>({});
  const [securityLoading, setSecurityLoading] = useState(false);
  const [securitySaving, setSecuritySaving] = useState(false);

  useEffect(() => {
    // 登录状态就绪后加载；切换账号/租户时依赖变化自动重载，避免需手动刷新
    if (!user) return;
    loadUsers();
    loadRoles();
    loadTenantOptions();
    loadUserStats();
    loadDepartments();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id, currentTenantId]);

  const loadDepartments = async () => {
    try {
      const res = await adminApi.listDepartments();
      const items = res.data.data?.items || [];
      setDepartmentOptions(items.map((d: any) => ({ label: d.name, value: d.name })));
    } catch {}
  };

  const loadTenantOptions = async () => {
    try {
      const res = await adminApi.listTenants({ page: 1, page_size: 100, status: 'active' });
      const items = res.data.data?.items || [];
      setTenantOptions(items.map((t: any) => ({ label: t.name, value: t.id })));
    } catch {}
  };

  const loadUserStats = async () => {
    try {
      const res = await adminApi.getUserStats();
      setUserStats(res.data?.data || {});
    } catch {}
  };

  // 权限矩阵：单权限切换
  const togglePerm = (code: string) => {
    setEditingRolePerms((prev) => (prev.includes(code) ? prev.filter((c) => c !== code) : [...prev, code]));
  };
  // 权限矩阵：整模块切换（无→全、全→无）
  const cycleModule = (codes: string[], state: string) => {
    setEditingRolePerms((prev) => {
      const set = new Set(prev);
      if (state === 'full') codes.forEach((c) => set.delete(c));
      else codes.forEach((c) => set.add(c));
      return Array.from(set);
    });
  };

  const loadUsers = async (p?: number, ps?: number) => {
    setLoading(true);
    try {
      const res = await adminApi.listUsers({
        page: p ?? page,
        page_size: ps ?? pageSize,
        keyword: keyword || undefined,
        role: filterRole || undefined,
        status: filterStatus || undefined,
        department: filterDept || undefined,
      });
      const data = res.data.data;
      setUsers(data.items || []);
      setTotal(data.total || 0);
      setPage(data.page || 1);
      setPageSize(data.page_size || 20);
      setSelectedRowKeys([]);
    } catch {} finally {
      setLoading(false);
    }
  };

  // 批量操作：重置密码 / 停用 / 启用
  const handleBatchAction = async (action: 'reset_password' | 'disable' | 'enable', ids?: string[]) => {
    const targets = ids || (selectedRowKeys as string[]);
    if (!targets.length) {
      message.warning('请先选择用户');
      return;
    }
    setBatchBusy(true);
    try {
      const res = await adminApi.batchUserAction(targets, action, action === 'reset_password' ? resetPassword || undefined : undefined);
      message.success(res.data?.message || '操作成功');
      setResetModalOpen(false);
      setResetPassword('');
      setSelectedRowKeys([]);
      loadUsers();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    } finally {
      setBatchBusy(false);
    }
  };

  // 单用户重置密码（打开弹窗）
  const openResetPassword = (ids: string[]) => {
    setResetTargetIds(ids);
    setResetPassword('');
    setResetModalOpen(true);
  };

  const loadRoles = async () => {
    try {
      const res = await adminApi.listRoles();
      setRoles(res.data.data || []);
      if (allPermissions.length === 0) {
        try {
          const r = await adminApi.listAllPermissions();
          setAllPermissions(r.data.data || []);
        } catch {}
      }
    } catch {}
  };

  // 新建角色（可基于现有角色复制）
  const handleCreateRole = async (values: any) => {
    setRoleSaving(true);
    try {
      await adminApi.createRole(values);
      message.success('角色创建成功');
      setRoleCreateModalOpen(false);
      roleForm.resetFields();
      loadRoles();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '创建失败');
    } finally {
      setRoleSaving(false);
    }
  };

  // 复制角色
  const handleCopyRole = async (role: string) => {
    try {
      await adminApi.copyRole(role);
      message.success('角色已复制');
      loadRoles();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '复制失败');
    }
  };

  // 角色启停
  const handleToggleRoleStatus = async (role: string, status: 'active' | 'disabled') => {
    try {
      await adminApi.updateRoleStatus(role, status);
      message.success(status === 'disabled' ? '角色已停用' : '角色已启用');
      loadRoles();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };

  // 导出权限矩阵 CSV
  const handleExportMatrix = () => {
    const header = ['角色', ...MATRIX_MODULES.filter((m) => matrixModuleCodes(m.key).length > 0).map((m) => m.label)];
    const rows = roles.map((r) => {
      const granted = r.permissions || [];
      return [
        r.role_label || ROLE_LABELS[r.role] || r.role,
        ...MATRIX_MODULES.filter((m) => matrixModuleCodes(m.key).length > 0).map((m) => {
          const s = matrixState(matrixModuleCodes(m.key), granted);
          return s === 'full' ? '✓' : s === 'part' ? '部分' : '✗';
        }),
      ];
    });
    const csv = '\uFEFF' + [header, ...rows].map((row) => row.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `role_perm_matrix_${dayjs().format('YYYYMMDD')}.csv`;
    a.click();
    window.URL.revokeObjectURL(url);
    message.success('权限矩阵已导出');
  };

  const handleOpenRoleEdit = async (role: string, permissions: string[]) => {
    setEditingRole(role);
    setEditingRolePerms([...permissions]);
    // 加载所有可用权限
    if (allPermissions.length === 0) {
      try {
        const res = await adminApi.listAllPermissions();
        setAllPermissions(res.data.data || []);
      } catch {}
    }
    setRoleEditModalOpen(true);
  };

  const handleSaveRolePermissions = async () => {
    setRoleEditSaving(true);
    try {
      await adminApi.updateRolePermissions(editingRole, editingRolePerms);
      message.success('角色权限更新成功');
      setRoleEditModalOpen(false);
      loadRoles();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '更新失败');
    } finally {
      setRoleEditSaving(false);
    }
  };

  const handleCreateUser = async () => {
    try {
      const values = await form.validateFields();
      await adminApi.createUser(values);
      message.success('用户创建成功');
      setCreateModalOpen(false);
      form.resetFields();
      loadUsers();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        // 后端返回的错误（如用户名已存在、密码强度不足等）
        message.error(err.response.data.detail);
      } else if (err.errorFields) {
        // 表单校验错误，antd 会自动在字段下方显示，无需额外处理
      } else {
        message.error('用户创建失败');
      }
    }
  };

  const handleDeleteUser = async (id: string) => {
    try {
      await adminApi.deleteUser(id);
      message.success('用户已删除');
      loadUsers();
    } catch {}
  };

  // P2-35: 加载/保存系统配置
  const loadConfig = async () => {
    setConfigLoading(true);
    try {
      const res = await adminApi.getSystemConfig();
      setSystemConfig(res.data?.data || res.data || {});
    } catch {} finally {
      setConfigLoading(false);
    }
  };

  const saveConfig = async () => {
    setConfigSaving(true);
    try {
      await adminApi.updateSystemConfig(systemConfig);
      message.success('配置已保存');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setConfigSaving(false);
    }
  };

  // 数据维护：全量重建知识图谱
  const [rebuildModalOpen, setRebuildModalOpen] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  // 向量索引重建进度（轮询） / 图谱重建历史（C批）
  const [rebuildStatus, setRebuildStatus] = useState<any>({ status: 'idle', total: 0, done: 0, progress_pct: 0 });
  const [rebuildPausing, setRebuildPausing] = useState(false);
  const [graphsHistory, setGraphsHistory] = useState<any[]>([]);
  const [graphsHistoryModalOpen, setGraphsHistoryModalOpen] = useState(false);

  const loadRebuildStatus = async () => {
    try {
      const res = await adminApi.getRebuildEmbeddingsStatus();
      const s = res.data?.data || {};
      setRebuildStatus((prev: any) => ({ ...prev, ...s }));
    } catch {}
  };
  const loadGraphsHistory = async () => {
    try {
      const res = await adminApi.getRebuildGraphsHistory(20);
      setGraphsHistory(res.data?.data?.items || []);
    } catch {}
  };
  // 进入基础配置区时开始轮询重建进度；离开时由组件卸载自然停止
  useEffect(() => {
    if (activeZone === 'basic-config') {
      loadRebuildStatus();
      const timer = setInterval(loadRebuildStatus, 5000);
      return () => clearInterval(timer);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeZone]);

  const handlePauseRebuild = async () => {
    setRebuildPausing(true);
    try {
      await adminApi.pauseRebuildEmbeddings();
      message.success('重建已暂停');
      loadRebuildStatus();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    } finally {
      setRebuildPausing(false);
    }
  };
  const handleResumeRebuild = async () => {
    setRebuildPausing(true);
    try {
      await adminApi.resumeRebuildEmbeddings();
      message.success('重建已恢复');
      loadRebuildStatus();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    } finally {
      setRebuildPausing(false);
    }
  };
  const handleStartRebuildEmbeddings = async () => {
    setRebuilding(true);
    try {
      const res = await adminApi.rebuildEmbeddings();
      message.success(res.data?.message || '向量索引重建任务已提交');
      setTimeout(loadRebuildStatus, 2000);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '任务提交失败');
    } finally {
      setRebuilding(false);
    }
  };

  // ===== 集成管理（设计稿集成管理区 + C批配置抽屉） =====
  const [integrations, setIntegrations] = useState<any[]>([]);
  const [integrationsLoading, setIntegrationsLoading] = useState(false);
  const [integrationDrawer, setIntegrationDrawer] = useState<any>(null); // 当前编辑的集成
  const [integrationSaving, setIntegrationSaving] = useState(false);
  const [integrationForm] = Form.useForm();

  const loadIntegrations = async () => {
    setIntegrationsLoading(true);
    try {
      const res = await adminApi.listIntegrations();
      setIntegrations(res.data?.data?.items || []);
    } catch {} finally {
      setIntegrationsLoading(false);
    }
  };
  // 集成图标（对齐设计稿 integration-icon 配色）
  const integrationIconOf = (type: string) => {
    switch (type) {
      case 'wecom': return { icon: <GlobalOutlined />, bg: '#e8f5ee', fg: '#2d6a4f' };
      case 'dingtalk': return { icon: <MailOutlined />, bg: '#e8eaf0', fg: '#2d3b5e' };
      case 'sso': return { icon: <KeyOutlined />, bg: '#faf3e3', fg: '#b7791f' };
      case 'mail': return { icon: <MailOutlined />, bg: '#e6f2f2', fg: '#2d6a6a' };
      case 'object_storage': return { icon: <DatabaseOutlined />, bg: '#e8eef5', fg: '#2d4a7e' };
      case 'vector_db': return { icon: <ProjectOutlined />, bg: '#e8eaf0', fg: '#2d3b5e' };
      default: return { icon: <LinkOutlined />, bg: '#f5f4f1', fg: '#5a5a6e' };
    }
  };
  // 打开配置抽屉（预填已有配置）
  const openIntegrationDrawer = (item: any) => {
    setIntegrationDrawer(item);
    const cfg = item.config || {};
    integrationForm.resetFields();
    if (item.type === 'wecom' || item.type === 'dingtalk') {
      integrationForm.setFieldsValue({ corp_id: cfg.corp_id || '', agent_id: cfg.agent_id || '', secret: cfg.secret || '' });
    } else if (item.type === 'sso') {
      integrationForm.setFieldsValue({ issuer: cfg.issuer || '', client_id: cfg.client_id || '', client_secret: cfg.client_secret || '', base_url: cfg.base_url || '' });
    } else if (item.type === 'mail') {
      integrationForm.setFieldsValue({ smtp_host: cfg.smtp_host || '', smtp_port: cfg.smtp_port || 465, smtp_user: cfg.smtp_user || '', smtp_password: cfg.smtp_password || '' });
    } else if (item.type === 'object_storage') {
      integrationForm.setFieldsValue({ endpoint: cfg.endpoint || '', bucket: cfg.bucket || '', access_key: cfg.access_key || '', secret_key: cfg.secret_key || '' });
    } else if (item.type === 'vector_db') {
      integrationForm.setFieldsValue({ host: cfg.host || '', port: cfg.port || 19530, collection: cfg.collection || '' });
    }
  };
  // 保存集成配置
  const handleSaveIntegration = async () => {
    if (!integrationDrawer) return;
    setIntegrationSaving(true);
    try {
      const values = await integrationForm.validateFields();
      await adminApi.updateIntegration(integrationDrawer.type, { name: integrationDrawer.name, config: values });
      message.success(`${integrationDrawer.name} 配置已保存并连接`);
      setIntegrationDrawer(null);
      loadIntegrations();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setIntegrationSaving(false);
    }
  };
  // 断开连接
  const handleDisconnectIntegration = async (type: string) => {
    try {
      const res = await adminApi.disconnectIntegration(type);
      message.success(res.data?.message || '已断开');
      loadIntegrations();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };
  // 手动同步
  const handleSyncIntegration = async (type: string) => {
    try {
      const res = await adminApi.syncIntegration(type);
      message.success(res.data?.message || '同步成功');
      loadIntegrations();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '同步失败');
    }
  };

  const handleRebuildGraphs = async () => {
    setRebuilding(true);
    try {
      await adminApi.rebuildGraphs();
      message.success('全量重建知识图谱任务已提交');
      setRebuildModalOpen(false);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '任务提交失败');
    } finally {
      setRebuilding(false);
    }
  };

  // 全局操作日志加载（审计合规 → 操作日志）
  const loadLogs = async (p = 1) => {
    setLogsLoading(true);
    try {
      let since: string | undefined;
      if (logRange === 'today') {
        since = dayjs().startOf('day').toISOString();
      } else if (logRange === '7d') {
        since = dayjs().subtract(7, 'day').toISOString();
      } else if (logRange === '30d') {
        since = dayjs().subtract(30, 'day').toISOString();
      }
      const res = await adminApi.listAuditLogs({
        page: p,
        page_size: 20,
        keyword: logKeyword || undefined,
        action: logAction === 'all' ? undefined : logAction,
        user_id: logUser,
        since,
      });
      const data = res.data?.data || {};
      setLogs(data.items || []);
      setLogsTotal(data.total || 0);
      setLogsPage(p);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载操作日志失败');
    } finally {
      setLogsLoading(false);
    }
  };

  // 导出操作日志（当前筛选结果 → CSV）
  const handleExportLogs = () => {
    if (logs.length === 0) {
      message.warning('当前无日志可导出');
      return;
    }
    const header = ['操作人', '操作类型', '对象类型', '对象ID', '详情', 'IP', '时间'];
    const rows = logs.map((l: any) => [
      l.display_name || l.username || '系统',
      ACTION_LABELS[l.action] || l.action || '',
      l.resource_type || '',
      l.resource_id || '',
      String(l.detail || '').replace(/[\n\r,]/g, ' '),
      l.ip_address || '',
      l.created_at ? new Date(l.created_at).toLocaleString('zh-CN', { hour12: false }) : '',
    ]);
    const csv = '\uFEFF' + [header, ...rows]
      .map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(','))
      .join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `audit_logs_${dayjs().format('YYYYMMDD_HHmmss')}.csv`;
    a.click();
    window.URL.revokeObjectURL(url);
    message.success('日志已导出');
  };

  const loadSecurityPolicy = async () => {
    setSecurityLoading(true);
    try {
      const res = await adminApi.getSecurityPolicy();
      setSecurityPolicy(res.data?.data || {});
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载安全策略失败');
    } finally {
      setSecurityLoading(false);
    }
  };

  const saveSecurityPolicy = async () => {
    setSecuritySaving(true);
    try {
      await adminApi.updateSecurityPolicy(securityPolicy);
      message.success('安全策略已保存');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSecuritySaving(false);
    }
  };

  // 左侧导航切换：懒加载对应区数据
  const handleZoneChange = (key: string) => {
    setActiveZone(key);
    if (key === 'security' && !securityPolicy) {
      loadSecurityPolicy();
    }
    if (key === 'operation-logs' && logs.length === 0) {
      loadLogs();
    }
    if (key === 'users' && users.length === 0) {
      loadUsers();
    }
    if (key === 'integrations' && integrations.length === 0) {
      loadIntegrations();
    }
  };

  const handleOpenEdit = async (user: User) => {
    setEditingUser(user);
    editForm.setFieldsValue({
      display_name: user.display_name,
      email: user.email,
      employee_no: (user as any).employee_no,
      department: (user as any).department || undefined,
      role: user.role,
      status: user.status,
      tenant_id: (user as any).tenant_id || undefined,
      tenant_access: [],
    });
    // 多租户授权：加载用户当前可访问的租户
    try {
      const r = await adminApi.getUserTenantAccess(user.id);
      editForm.setFieldsValue({ tenant_access: r.data?.data?.tenant_ids || [] });
    } catch { /* 忽略 */ }
    setEditModalOpen(true);
  };

  const handleEditUser = async () => {
    try {
      const values = await editForm.validateFields();
      await adminApi.updateUser(editingUser!.id, { ...values, tenant_id: values.tenant_id ?? null });
      // 保存多租户访问授权
      try {
        await adminApi.setUserTenantAccess(editingUser!.id, values.tenant_access || []);
      } catch (err: any) {
        message.error(err?.response?.data?.detail || '保存可访问租户失败');
        return;
      }
      message.success('用户已更新');
      setEditModalOpen(false);
      setEditingUser(null);
      loadUsers();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err.response?.data?.detail || '更新失败');
    }
  };

  const handleSearch = () => {
    setPage(1);
    loadUsers(1);
  };

  // 导出用户
  const handleExport = async () => {
    try {
      const res = await adminApi.exportUsers({
        keyword: keyword || undefined,
        role: filterRole || undefined,
        status: filterStatus || undefined,
      });
      const blob = new Blob([res.data], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `users_${new Date().toISOString().slice(0, 10)}.xlsx`;
      a.click();
      window.URL.revokeObjectURL(url);
      message.success('导出成功');
    } catch (err: any) {
      message.error('导出失败');
    }
  };

  // 导入用户
  const handleImport = async () => {
    if (!importFile) {
      message.warning('请选择文件');
      return;
    }
    setImporting(true);
    try {
      const res = await adminApi.importUsers(importFile);
      const data = res.data;
      setImportResult(data.data);
      message.success(data.message || '导入完成');
      loadUsers();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '导入失败');
    } finally {
      setImporting(false);
    }
  };

  // 头像配色（姓氏首字 + 品牌色底，对齐设计稿 user-avatar-sm）
  const AVATAR_COLORS = ['#2D3B5E', '#2D6A6A', '#B7791F', '#2D4A7E', '#2D6A4F', '#6B4A7E', '#8E8E9E', '#2D6A6A'];
  const avatarColor = (name: string) => {
    let h = 0;
    for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) % 997;
    return AVATAR_COLORS[h % AVATAR_COLORS.length];
  };
  const userInitial = (u: User) => (u.display_name || u.username || '?').charAt(0).toUpperCase();

  const userColumns = [
    { title: '', dataIndex: '_cb', key: '_cb', width: 40, className: 'col-cb',
      render: (_: any, r: User) => (
        <input type="checkbox" className="cb" checked={selectedRowKeys.includes(r.id)}
          onChange={(e) => setSelectedRowKeys((prev) => e.target.checked ? [...prev, r.id] : prev.filter((k) => k !== r.id))} />
      ) },
    {
      title: '用户', dataIndex: 'display_name', key: 'user', width: 220,
      render: (v: string, r: User) => (
        <div className="user-cell">
          <div className="user-avatar-sm" style={{ background: avatarColor(v || r.username || '?') }}>
            {userInitial(r)}
            <span className={`status-dot ${(r as any).is_online ? 'online' : 'offline'}`} />
          </div>
          <div>
            <div className="user-name">{v || r.username}</div>
            <div className="user-email">{r.email || '-'}</div>
          </div>
        </div>
      ),
    },
    {
      title: '部门', dataIndex: 'department', key: 'department', width: 130,
      render: (v: string) => v ? <Tag color="geekblue" style={{ marginInlineEnd: 0 }}>{v}</Tag> : <Text type="secondary">-</Text>,
    },
    { title: '角色', dataIndex: 'role', key: 'role', width: 120,
      render: (r: string) => <span className={`tag ${r === 'super_admin' ? 'tag-error' : 'tag-primary'}`}>{ROLE_LABELS[r] || r}</span> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 90,
      render: (s: string) => <span className={`tag ${s === 'active' ? 'tag-success' : 'tag-default'}`}>{s === 'active' ? '活跃' : '停用'}</span> },
    { title: '最后活跃', dataIndex: 'last_login_at', key: 'last_login_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
    { title: '操作', key: 'actions', width: 120, className: 'col-actions',
      render: (_: any, record: User) => (
        <div className="row-actions">
          <Tooltip title="编辑"><button className="action-btn" onClick={() => handleOpenEdit(record)}><EditOutlined /></button></Tooltip>
          <Tooltip title="重置密码"><button className="action-btn" onClick={() => openResetPassword([record.id])}><KeyOutlined /></button></Tooltip>
          {record.status === 'active' ? (
            <Tooltip title="停用"><button className="action-btn danger" onClick={() => handleBatchAction('disable', [record.id])}><StopOutlined /></button></Tooltip>
          ) : (
            <Tooltip title="启用"><button className="action-btn success" onClick={() => handleBatchAction('enable', [record.id])}><CheckOutlined /></button></Tooltip>
          )}
        </div>
      ),
    },
  ];

  return (
    <div style={{ display: 'flex', gap: 24, alignItems: 'flex-start' }}>
      {/* 左侧 8 区导航（对齐设计稿 settings-nav：3 组 8 项，active 左竖条 + 主色软底） */}
      <aside className="settings-nav" style={{ width: 236, flexShrink: 0, position: 'sticky', top: 16 }}>
        {NAV_GROUPS.map((group) => (
          <div key={group.title} className="settings-nav-group">
            <div className="settings-nav-group-title">{group.title}</div>
            {group.items
              .filter((item) => isNavItemVisible(item, isTenantAdmin))
              .map((item) => {
                const active = activeZone === item.key;
                return (
                  <div
                    key={item.key}
                    role="button"
                    tabIndex={0}
                    className={`settings-nav-item${active ? ' active' : ''}`}
                    onClick={() => handleZoneChange(item.key)}
                  >
                    <span className="settings-nav-item-icon">{item.icon}</span>
                    <span className="settings-nav-item-text">
                      <span className="settings-nav-item-name">{item.name}</span>
                      <span className="settings-nav-item-desc">{item.desc}</span>
                    </span>
                  </div>
                );
              })}
          </div>
        ))}
      </aside>

      {/* 右侧内容区：按激活区条件渲染 */}
      <section style={{ flex: 1, minWidth: 0 }}>
      {activeZone === 'users' && (
        <>
          {/* 页头：标题 + 副标题 + 主按钮（对齐设计稿 settings-page-header） */}
          <div className="settings-page-header">
            <div>
              <h1 className="settings-page-title">用户管理</h1>
              <p className="settings-page-subtitle">管理系统用户账号与访问权限</p>
            </div>
            <div className="page-actions">
              <Button icon={<UploadOutlined />} onClick={() => { setImportFile(null); setImportResult(null); setImportModalOpen(true); }}>批量导入</Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setCreateModalOpen(true); }}>添加用户</Button>
            </div>
          </div>

          {/* 用户统计 4 卡（对齐设计稿 admin.html：总用户/在线/今日新增/本月活跃） */}
          <div className="user-stats-grid">
            {[
              { label: '总用户数', value: userStats.total_users ?? 0, delta: `+${userStats.month_new ?? 0} 本月`, cls: 'up' },
              { label: '在线用户', value: userStats.online_today ?? 0, delta: `${userStats.online_pct ?? 0}% 在线率`, cls: 'flat' },
              { label: '今日新增', value: userStats.today_new ?? 0, delta: `+${userStats.today_delta ?? 0} 较昨日`, cls: 'up' },
              { label: '本月活跃', value: userStats.month_active ?? 0, delta: `${userStats.month_pct ?? 0}% 活跃率`, cls: 'up' },
            ].map((s) => (
              <div key={s.label} className="user-stat-card">
                <div className="user-stat-label">{s.label}</div>
                <div className="user-stat-value">{s.value}</div>
                <div className={`user-stat-sub stat-card-delta ${s.cls}`}>{s.delta}</div>
              </div>
            ))}
          </div>

          <div className="user-table-card">
            {/* 表格工具栏：搜索 + 部门/角色/状态筛选 + 导出 */}
            <div className="table-toolbar">
              <Input
                allowClear
                placeholder="搜索姓名或邮箱…"
                style={{ width: 220, height: 30 }}
                prefix={<SearchOutlined style={{ color: '#8e8e9e' }} />}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                onPressEnter={handleSearch}
              />
              <Select
                allowClear
                placeholder="全部部门"
                style={{ width: 140 }}
                value={filterDept}
                onChange={(v) => { setFilterDept(v); setPage(1); loadUsers(1); }}
                options={departmentOptions}
              />
              <Select
                allowClear
                placeholder="全部角色"
                style={{ width: 140 }}
                value={filterRole}
                onChange={(v) => { setFilterRole(v); setPage(1); loadUsers(1); }}
                options={roles.map((r) => ({ label: r.role_label || ROLE_LABELS[r.role] || r.role, value: r.role }))}
              />
              <Select
                allowClear
                placeholder="全部状态"
                style={{ width: 120 }}
                value={filterStatus}
                onChange={(v) => { setFilterStatus(v); setPage(1); loadUsers(1); }}
                options={[
                  { label: '活跃', value: 'active' },
                  { label: '停用', value: 'disabled' },
                ]}
              />
              <div className="table-toolbar-spacer" />
              <Button icon={<DownloadOutlined />} onClick={handleExport}>导出</Button>
            </div>

            {/* 用户表格 */}
            <div className="user-table-wrapper">
              <Table
                className="user-table antd-clean"
                columns={userColumns}
                dataSource={users}
                rowKey="id"
                loading={loading}
                pagination={false}
                scroll={{ x: 900 }}
              />
            </div>

            {/* 表格底部：批量操作 + 分页（对齐设计稿 table-footer） */}
            <div className="table-footer">
              <div className="batch-actions">
                <span className="batch-count">已选择 <b>{selectedRowKeys.length}</b> 项 · 共 <b>{total}</b> 条</span>
                <Button size="small" icon={<KeyOutlined />} disabled={!selectedRowKeys.length} onClick={() => openResetPassword(selectedRowKeys as string[])}>重置密码</Button>
                <Button size="small" icon={<StopOutlined />} disabled={!selectedRowKeys.length} loading={batchBusy} onClick={() => handleBatchAction('disable')}>批量停用</Button>
                <Button size="small" icon={<DownloadOutlined />} onClick={handleExport}>导出</Button>
              </div>
              <div className="pagination">
                <div className="pagination-info">共 <strong>{total}</strong> 条记录，第 <strong>{page}</strong> / <strong>{Math.max(1, Math.ceil(total / pageSize))}</strong> 页</div>
                <div className="pagination-controls">
                  <select className="page-size-select" value={pageSize} onChange={(e) => { const ps = Number(e.target.value); setPageSize(ps); loadUsers(1, ps); }}>
                    {[10, 20, 50].map((n) => <option key={n} value={n}>{n} 条/页</option>)}
                  </select>
                  <button className="page-btn" disabled={page <= 1} onClick={() => loadUsers(page - 1, pageSize)}>‹</button>
                  {Array.from({ length: Math.min(5, Math.ceil(total / pageSize)) }, (_, i) => {
                    let p = i + 1;
                    const max = Math.max(1, Math.ceil(total / pageSize));
                    const start = Math.max(1, Math.min(page - 2, max - 4));
                    p = start + i;
                    if (p > max) return null;
                    return <button key={p} className={`page-btn${p === page ? ' active' : ''}`} onClick={() => loadUsers(p, pageSize)}>{p}</button>;
                  })}
                  {Math.ceil(total / pageSize) > 5 && <span className="page-ellipsis">…</span>}
                  <button className="page-btn" disabled={page >= Math.max(1, Math.ceil(total / pageSize))} onClick={() => loadUsers(page + 1, pageSize)}>›</button>
                  <div className="page-jumper">跳至<input type="number" min={1} defaultValue={page} onKeyDown={(e: any) => { if (e.key === 'Enter') { const v = Number(e.target.value); if (v >= 1) loadUsers(v, pageSize); } }} />页</div>
                </div>
              </div>
            </div>
          </div>
        </>
      )}
      {!isTenantAdmin && activeZone === 'roles' && (
        <>
          {/* 页头：标题 + 副标题 + 复制/新建角色 */}
          <div className="settings-page-header">
            <div>
              <h1 className="settings-page-title">角色权限</h1>
              <p className="settings-page-subtitle">管理系统角色与权限矩阵</p>
            </div>
            <div className="page-actions">
              <Button icon={<CopyOutlined />} onClick={() => {
                if (roles.length) handleCopyRole(roles[0].role);
              }}>复制角色</Button>
              <Button type="primary" icon={<PlusOutlined />} onClick={() => { roleForm.resetFields(); setRoleCreateModalOpen(true); }}>新建角色</Button>
            </div>
          </div>

          <div className="user-table-card">
            {/* 工具栏：搜索角色 + 状态筛选 + 导出矩阵 */}
            <div className="table-toolbar">
              <Input
                allowClear
                placeholder="搜索角色…"
                style={{ width: 200, height: 30 }}
                prefix={<SearchOutlined style={{ color: '#8e8e9e' }} />}
                value={roleKeyword}
                onChange={(e) => setRoleKeyword(e.target.value)}
              />
              <Select
                style={{ width: 130 }}
                value={roleStatusFilter}
                onChange={setRoleStatusFilter}
                options={[
                  { label: '全部状态', value: 'all' },
                  { label: '启用', value: 'active' },
                  { label: '禁用', value: 'disabled' },
                ]}
              />
              <div className="table-toolbar-spacer" />
              <Button icon={<DownloadOutlined />} onClick={handleExportMatrix}>导出矩阵</Button>
            </div>

            {/* 权限矩阵：角色 × 功能模块 三态 */}
            <div className="perm-matrix-wrap" style={{ maxHeight: 'none', border: 'none', borderRadius: 0 }}>
              <table className="perm-matrix">
                <thead>
                  <tr>
                    <th>角色</th>
                    {MATRIX_MODULES.filter((m) => matrixModuleCodes(m.key).length > 0).map((m) => (
                      <th key={m.key}>{m.label}</th>
                    ))}
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {roles
                    .filter((r) => roleStatusFilter === 'all' || r.status === roleStatusFilter)
                    .filter((r) => (r.role_label || ROLE_LABELS[r.role] || r.role).includes(roleKeyword))
                    .map((r) => {
                      const granted = r.permissions || [];
                      const shownModules = MATRIX_MODULES.filter((m) => matrixModuleCodes(m.key).length > 0);
                      return (
                        <tr key={r.role}>
                          <td>
                            <div className="role-label">
                              <span className={`tag ${r.role === 'super_admin' ? 'tag-error' : r.role === 'tenant_admin' ? 'tag-info' : 'tag-primary'}`}>
                                {r.role_label || ROLE_LABELS[r.role] || r.role}
                              </span>
                              <span className="text-xs">{r.description || '—'}</span>
                            </div>
                          </td>
                          {shownModules.map((m) => {
                            const s = matrixState(matrixModuleCodes(m.key), granted);
                            const icon = s === 'full' ? '✓' : s === 'part' ? '－' : '✗';
                            const cls = s === 'full' ? 'perm-matrix-cell-full' : s === 'part' ? 'perm-matrix-cell-part' : 'perm-matrix-cell-none';
                            return (
                              <td key={m.key}>
                                <button type="button" className="cell-toggle" title="点击编辑该角色权限"
                                  onClick={() => handleOpenRoleEdit(r.role, granted)}>
                                  <span className={cls}>{icon}</span>
                                </button>
                              </td>
                            );
                          })}
                          <td>
                            <div className="row-actions">
                              <Tooltip title="复制角色"><button className="action-btn" onClick={() => handleCopyRole(r.role)}><CopyOutlined /></button></Tooltip>
                              <Tooltip title="配置权限"><button className="action-btn" onClick={() => handleOpenRoleEdit(r.role, granted)}><SettingOutlined /></button></Tooltip>
                              <Tooltip title="删除"><button className="action-btn danger" onClick={() => { if (r.is_custom) { adminApi.deleteRole(r.role).then(() => { message.success('角色已删除'); loadRoles(); }); } else { message.info('内置角色不可删除'); } }}><DeleteOutlined /></button></Tooltip>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                </tbody>
              </table>
            </div>
            <div className="perm-matrix-legend" style={{ padding: '12px 16px', borderTop: '1px solid var(--border-subtle, #f0eee9)', marginTop: 0 }}>
              <span><i className="perm-matrix-dot full">✓</i>全部授权</span>
              <span><i className="perm-matrix-dot part">－</i>部分授权</span>
              <span><i className="perm-matrix-dot none">✗</i>未授权</span>
              <span style={{ marginLeft: 'auto' }}>点击矩阵单元格可编辑该角色权限</span>
            </div>
          </div>
        </>
      )}
      {!isTenantAdmin && activeZone === 'departments' && (
        <DepartmentManagement />
      )}
      {activeZone === 'tenants' && (
        isTenantAdmin ? <TenantAdminSelfDashboard /> : <TenantManagement />
      )}
      {!isTenantAdmin && activeZone === 'basic-config' && (
        <>
          {/* 页头：重置默认 + 保存配置 */}
          <div className="settings-page-header">
            <div>
              <h1 className="settings-page-title">基础配置</h1>
              <p className="settings-page-subtitle">管理系统基础参数与运行环境</p>
            </div>
            <div className="page-actions">
              <Button icon={<ReloadOutlined />} onClick={loadConfig}>重置默认</Button>
              <Button type="primary" icon={<CloudServerOutlined />} onClick={saveConfig} loading={configSaving}>保存配置</Button>
            </div>
          </div>

          {/* 系统信息 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">系统信息</div><div className="config-card-desc">平台基本信息与部署环境</div></div>
              <span className="tag tag-primary">基础</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">系统名称</label>
                <Input value={systemConfig.app_name || '企业智能助手'}
                  onChange={(e) => setSystemConfig({ ...systemConfig, app_name: e.target.value })} />
              </div>
              <div className="config-field">
                <label className="config-label">版本号</label>
                <Input value={systemConfig.version || 'v1.0.0'}
                  onChange={(e) => setSystemConfig({ ...systemConfig, version: e.target.value })} />
              </div>
              <div className="config-field">
                <label className="config-label">部署模式</label>
                <Select value={systemConfig.deployment_mode || 'single'}
                  onChange={(v) => setSystemConfig({ ...systemConfig, deployment_mode: v })}
                  options={[
                    { label: '单机部署', value: 'single' },
                    { label: '集群部署', value: 'cluster' },
                    { label: '云端托管', value: 'cloud' },
                  ]} />
              </div>
              <div className="config-field">
                <label className="config-label">时区</label>
                <Select value={systemConfig.timezone || 'Asia/Shanghai'}
                  onChange={(v) => setSystemConfig({ ...systemConfig, timezone: v })}
                  options={[
                    { label: '(UTC+08:00) 北京/上海', value: 'Asia/Shanghai' },
                    { label: '(UTC+00:00) 伦敦', value: 'Europe/London' },
                    { label: '(UTC-08:00) 太平洋时间', value: 'America/Los_Angeles' },
                  ]} />
              </div>
            </div>
          </div>

          {/* 存储配置 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">存储配置</div><div className="config-card-desc">文档存储与上传策略</div></div>
              <span className="tag tag-info">存储</span>
            </div>
            <div className="config-grid">
              <div className="config-field config-field-full">
                <label className="config-label">文档存储路径</label>
                <Input value={systemConfig.document_storage_path || '/data/rag-knowlg/documents'}
                  onChange={(e) => setSystemConfig({ ...systemConfig, document_storage_path: e.target.value })} />
              </div>
              <div className="config-field config-field-full">
                <label className="config-label">向量库地址</label>
                <Input value={systemConfig.vector_db_address || 'localhost:19530'}
                  onChange={(e) => setSystemConfig({ ...systemConfig, vector_db_address: e.target.value })} />
              </div>
              <div className="config-field">
                <label className="config-label">最大上传大小</label>
                <Select value={systemConfig.max_upload_size || '50MB'}
                  onChange={(v) => setSystemConfig({ ...systemConfig, max_upload_size: v })}
                  options={['50MB', '100MB', '200MB', '500MB'].map((v) => ({ label: v, value: v }))} />
              </div>
              <div className="config-field">
                <label className="config-label">允许的文件类型</label>
                <div className="tag-input-box">
                  {(systemConfig.allowed_file_types || []).map((t: string) => (
                    <span key={t} className="tag-chip">{t.toUpperCase()}
                      <span className="tag-chip-close" onClick={() => setSystemConfig({
                        ...systemConfig,
                        allowed_file_types: (systemConfig.allowed_file_types || []).filter((x: string) => x !== t),
                      })}>×</span>
                    </span>
                  ))}
                  <input placeholder="添加类型…" onKeyDown={(e: any) => {
                    if (e.key === 'Enter' && e.target.value.trim()) {
                      const v = e.target.value.trim().toLowerCase();
                      if (!(systemConfig.allowed_file_types || []).includes(v)) {
                        setSystemConfig({ ...systemConfig, allowed_file_types: [...(systemConfig.allowed_file_types || []), v] });
                      }
                      e.target.value = '';
                    }
                  }} />
                </div>
              </div>
            </div>
          </div>

          {/* 检索配置 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">检索配置</div><div className="config-card-desc">向量检索与重排序参数</div></div>
              <span className="tag tag-warning">检索</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">默认 top_k <span className="config-label-hint">返回结果数</span></label>
                <InputNumber min={1} max={50} value={systemConfig.default_top_k ?? 5}
                  onChange={(v) => setSystemConfig({ ...systemConfig, default_top_k: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">相似度阈值 <span className="config-label-hint">0.00 - 1.00</span></label>
                <div className="slider-row">
                  <input type="range" className="slider" min={0} max={1} step={0.05} value={systemConfig.similarity_threshold ?? 0.6}
                    onChange={(e) => setSystemConfig({ ...systemConfig, similarity_threshold: Number(e.target.value) })} />
                  <span className="progress-pct">{(systemConfig.similarity_threshold ?? 0.6).toFixed(2)}</span>
                </div>
              </div>
              <div className="config-field">
                <label className="config-label">重排序策略</label>
                <Select value={systemConfig.rerank_strategy || 'rrf'}
                  onChange={(v) => setSystemConfig({ ...systemConfig, rerank_strategy: v })}
                  options={[
                    { label: '混合排序（向量+BM25）', value: 'rrf' },
                    { label: '纯向量排序', value: 'none' },
                    { label: '交叉编码器重排', value: 'cross_encoder' },
                  ]} />
              </div>
              <div className="config-field">
                <label className="config-label">向量模型</label>
                <Input value={systemConfig.vector_model || systemConfig.embedding_model || 'BAAI/bge-m3'}
                  onChange={(e) => setSystemConfig({ ...systemConfig, vector_model: e.target.value })} />
              </div>
            </div>
          </div>

          {/* 对话配置 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">对话配置</div><div className="config-card-desc">大模型生成参数</div></div>
              <span className="tag tag-success">对话</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">最大上下文长度 <span className="config-label-hint">tokens</span></label>
                <InputNumber min={1024} step={1024} value={systemConfig.max_context_length ?? 8000}
                  onChange={(v) => setSystemConfig({ ...systemConfig, max_context_length: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">温度参数 <span className="config-label-hint">0.0 - 2.0</span></label>
                <div className="slider-row">
                  <input type="range" className="slider" min={0} max={2} step={0.1} value={systemConfig.temperature ?? 0.7}
                    onChange={(e) => setSystemConfig({ ...systemConfig, temperature: Number(e.target.value) })} />
                  <span className="progress-pct">{(systemConfig.temperature ?? 0.7).toFixed(1)}</span>
                </div>
              </div>
              <div className="config-field">
                <label className="config-label">历史轮次</label>
                <Select value={systemConfig.history_rounds ?? 10}
                  onChange={(v) => setSystemConfig({ ...systemConfig, history_rounds: v })}
                  options={[3, 5, 10, 20].map((n) => ({ label: n === 20 ? '不限制' : `${n} 轮`, value: n }))} />
              </div>
              <div className="config-field">
                <div className="toggle-row">
                  <label className="config-label">流式输出</label>
                  <button type="button" className={`toggle ${systemConfig.stream_output ? 'on' : ''}`}
                    onClick={() => setSystemConfig({ ...systemConfig, stream_output: !systemConfig.stream_output })} />
                </div>
              </div>
            </div>
          </div>

          {/* 索引与图谱重建 */}
          <div className="tenant-section-title">索引与图谱重建</div>
          <div className="rebuild-card">
            <div className="rebuild-card-left">
              <span className="rebuild-icon rebuild-icon-navy"><DatabaseOutlined /></span>
              <div>
                <div className="rebuild-title">向量索引重建</div>
                <div className="rebuild-desc">重建知识库向量索引，用于升级向量模型后重新索引全部文档</div>
              </div>
            </div>
            <div className="rebuild-card-right">
              <div className="rebuild-progress progress-row">
                <div className="progress-track"><div className="progress-fill fill-navy" style={{ width: `${rebuildStatus.progress_pct ?? 0}%` }} /></div>
                <span className="progress-pct">{rebuildStatus.progress_pct ?? 0}%</span>
              </div>
              <div className="rebuild-status">
                {rebuildStatus.status === 'running' && `进行中 · ${rebuildStatus.done ?? 0}/${rebuildStatus.total ?? 0} 文档`}
                {rebuildStatus.status === 'paused' && `已暂停 · ${rebuildStatus.done ?? 0}/${rebuildStatus.total ?? 0} 文档`}
                {rebuildStatus.status === 'completed' && `已完成 · 共 ${rebuildStatus.total ?? 0} 文档`}
                {rebuildStatus.status === 'idle' && '未开始'}
              </div>
              <div className="rebuild-actions">
                {(rebuildStatus.status === 'running') && (
                  <Button size="small" icon={<StopOutlined />} loading={rebuildPausing} onClick={handlePauseRebuild}>暂停</Button>
                )}
                {(rebuildStatus.status === 'paused') && (
                  <Button size="small" icon={<CheckOutlined />} loading={rebuildPausing} onClick={handleResumeRebuild}>恢复</Button>
                )}
                {(rebuildStatus.status === 'idle' || rebuildStatus.status === 'completed' || rebuildStatus.status === 'paused') && (
                  <Button size="small" type="primary" icon={<ThunderboltOutlined />} loading={rebuilding} onClick={handleStartRebuildEmbeddings}>开始重建</Button>
                )}
                <Button size="small" icon={<HistoryOutlined />} onClick={loadRebuildStatus}>查看进度</Button>
              </div>
            </div>
          </div>

          <div className="rebuild-card">
            <div className="rebuild-card-left">
              <span className="rebuild-icon rebuild-icon-gold"><NodeIndexOutlined /></span>
              <div>
                <div className="rebuild-title">知识图谱重建</div>
                <div className="rebuild-desc">重新构建知识图谱，解析知识条目间的实体关系</div>
              </div>
            </div>
            <div className="rebuild-card-right">
              <div className="rebuild-progress progress-row">
                <div className="progress-track"><div className="progress-fill fill-gold" style={{ width: '0%' }} /></div>
                <span className="progress-pct">0%</span>
              </div>
              <div className="rebuild-status">未开始 · 点击「开始重建」提交异步任务</div>
              <div className="rebuild-actions">
                <Button size="small" type="primary" icon={<ThunderboltOutlined />} onClick={() => setRebuildModalOpen(true)}>开始重建</Button>
                <Button size="small" icon={<HistoryOutlined />} onClick={() => { loadGraphsHistory(); setGraphsHistoryModalOpen(true); }}>查看历史</Button>
              </div>
            </div>
          </div>
        </>
      )}
      {!isTenantAdmin && activeZone === 'security' && (
        <>
          {/* 页头：查看审计 + 保存策略 */}
          <div className="settings-page-header">
            <div>
              <h1 className="settings-page-title">安全策略</h1>
              <p className="settings-page-subtitle">密码、登录、密级与审计策略配置</p>
            </div>
            <div className="page-actions">
              <Button icon={<HistoryOutlined />} onClick={() => { handleZoneChange('operation-logs'); }}>查看审计</Button>
              <Button type="primary" icon={<CloudServerOutlined />} loading={securitySaving} onClick={saveSecurityPolicy}>保存策略</Button>
            </div>
          </div>

          {/* 密码策略 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">密码策略</div><div className="config-card-desc">密码强度与过期规则</div></div>
              <span className="tag tag-primary">密码</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">密码最小长度</label>
                <InputNumber min={4} max={32} value={securityPolicy.password_min_length}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, password_min_length: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">密码过期天数 <span className="config-label-hint">0=永不过期</span></label>
                <InputNumber min={0} max={365} value={securityPolicy.password_expire_days}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, password_expire_days: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">复杂度要求</label>
                <Space wrap>
                  {[
                    { code: 'uppercase', label: '大写字母' },
                    { code: 'lowercase', label: '小写字母' },
                    { code: 'digit', label: '数字' },
                    { code: 'special', label: '特殊字符' },
                    { code: 'forbid_weak', label: '禁止弱密码' },
                  ].map((opt) => {
                    const list = securityPolicy.password_complexity_requirements || [];
                    const on = list.includes(opt.code);
                    return (
                      <label key={opt.code} style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, color: '#5a5a6e', cursor: 'pointer' }}>
                        <input type="checkbox" className="cb" checked={on}
                          onChange={(e) => setSecurityPolicy({
                            ...securityPolicy,
                            password_complexity_requirements: e.target.checked ? [...list, opt.code] : list.filter((c: string) => c !== opt.code),
                          })} />
                        {opt.label}
                      </label>
                    );
                  })}
                </Space>
              </div>
              <div className="config-field">
                <label className="config-label">历史密码检查 <span className="config-label-hint">0=不检查</span></label>
                <InputNumber min={0} max={20} value={securityPolicy.password_history_check}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, password_history_check: v })} style={{ width: '100%' }} />
              </div>
            </div>
          </div>

          {/* 登录策略 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">登录策略</div><div className="config-card-desc">登录失败锁定与会话规则</div></div>
              <span className="tag tag-info">登录</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">最大登录失败次数 <span className="config-label-hint">0=不锁定</span></label>
                <InputNumber min={0} max={20} value={securityPolicy.max_login_failures}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, max_login_failures: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">锁定时长（分钟）</label>
                <InputNumber min={1} max={1440} value={securityPolicy.lock_duration_minutes}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, lock_duration_minutes: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">会话超时（秒）</label>
                <InputNumber min={300} value={securityPolicy.session_timeout}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, session_timeout: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <div className="toggle-row">
                  <label className="config-label">允许并发登录</label>
                  <button type="button" className={`toggle ${securityPolicy.allow_concurrent_login ? 'on' : ''}`}
                    onClick={() => setSecurityPolicy({ ...securityPolicy, allow_concurrent_login: !securityPolicy.allow_concurrent_login })} />
                </div>
              </div>
            </div>
          </div>

          {/* 密级策略 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">密级策略</div><div className="config-card-desc">文档密级与变更控制</div></div>
              <span className="tag tag-warning">密级</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">默认密级</label>
                <Select value={securityPolicy.default_classification || 'internal'}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, default_classification: v })}
                  options={[
                    { label: '公开 public', value: 'public' },
                    { label: '内部 internal', value: 'internal' },
                    { label: '机密 confidential', value: 'confidential' },
                    { label: '绝密 secret', value: 'secret' },
                  ]} />
              </div>
              <div className="config-field">
                <div className="toggle-row">
                  <label className="config-label">密级变更需审批</label>
                  <button type="button" className={`toggle ${securityPolicy.classification_change_approval ? 'on' : ''}`}
                    onClick={() => setSecurityPolicy({ ...securityPolicy, classification_change_approval: !securityPolicy.classification_change_approval })} />
                </div>
              </div>
              <div className="config-field config-field-full">
                <label className="config-label">密级标签颜色</label>
                <div className="cls-color-list">
                  {Object.entries(securityPolicy.classification_label_colors || { public: 'green', internal: 'blue', confidential: 'orange', secret: 'red' }).map(([k, v]) => (
                    <span key={k} className="cls-color-item">
                      <span className="cls-color-dot" style={{ background: { green: '#2d6a4f', blue: '#2d4a7e', orange: '#b7791f', red: '#b91c1c' }[v as string] || '#8e8e9e' }} />
                      {k}
                    </span>
                  ))}
                </div>
              </div>
            </div>
          </div>

          {/* 审计策略 */}
          <div className="config-card">
            <div className="config-card-header">
              <div><div className="config-card-title">审计策略</div><div className="config-card-desc">操作日志与敏感操作管理</div></div>
              <span className="tag tag-success">审计</span>
            </div>
            <div className="config-grid">
              <div className="config-field">
                <label className="config-label">操作日志保留（天）</label>
                <InputNumber min={7} max={3650} value={securityPolicy.audit_log_retention_days}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, audit_log_retention_days: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field">
                <label className="config-label">登录日志保留（天）</label>
                <InputNumber min={7} max={3650} value={securityPolicy.login_log_retention_days}
                  onChange={(v) => setSecurityPolicy({ ...securityPolicy, login_log_retention_days: v })} style={{ width: '100%' }} />
              </div>
              <div className="config-field config-field-full">
                <label className="config-label">敏感操作列表</label>
                <div className="sensitive-list">
                  {(securityPolicy.sensitive_operations || []).map((op: string) => (
                    <span key={op} className="sensitive-tag">{op}</span>
                  ))}
                </div>
              </div>
            </div>
          </div>
        </>
      )}
      {!isTenantAdmin && activeZone === 'integrations' && (
        <>
          {/* 页头：添加集成（当前预置 6 项） */}
          <div className="settings-page-header">
            <div>
              <h1 className="settings-page-title">集成管理</h1>
              <p className="settings-page-subtitle">管理第三方系统集成与数据同步</p>
            </div>
            <div className="page-actions">
              <Button icon={<ReloadOutlined />} onClick={loadIntegrations}>刷新</Button>
            </div>
          </div>

          <div className="integration-grid">
            {integrations.map((item) => {
              const vis = integrationIconOf(item.type);
              const connected = item.status === 'connected';
              return (
                <div key={item.type} className="integration-card">
                  <div className="integration-card-head">
                    <div className="integration-icon" style={{ background: vis.bg, color: vis.fg }}>{vis.icon}</div>
                    <span className={`tag ${connected ? 'tag-success' : 'tag-default'}`}>{connected ? '已连接' : '未连接'}</span>
                  </div>
                  <div className="integration-name">{item.name}</div>
                  <p className="integration-desc">{item.description}</p>
                  <div className="integration-card-foot">
                    <span className="text-xs text-tertiary">
                      {item.last_sync_at ? `最近同步：${new Date(item.last_sync_at).toLocaleString('zh-CN', { month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false })}` : (connected ? '待首次同步' : '尚未配置')}
                    </span>
                    <Space size={4}>
                      {connected && <Button size="small" type="link" onClick={() => handleSyncIntegration(item.type)}>同步</Button>}
                      {connected && <Button size="small" type="link" danger onClick={() => handleDisconnectIntegration(item.type)}>断开</Button>}
                      <Button size="small" type="primary" ghost onClick={() => openIntegrationDrawer(item)}>配置</Button>
                    </Space>
                  </div>
                </div>
              );
            })}
          </div>
        </>
      )}
      {!isTenantAdmin && activeZone === 'operation-logs' && (
        <Card title="操作日志" extra={<Button icon={<DownloadOutlined />} onClick={handleExportLogs}>导出日志</Button>}>
          <div style={{ marginBottom: 16, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            <Input
              allowClear
              placeholder="搜索操作人/对象/详情"
              style={{ width: 220 }}
              prefix={<SearchOutlined />}
              value={logKeyword}
              onChange={(e) => setLogKeyword(e.target.value)}
              onPressEnter={() => { setLogsPage(1); loadLogs(1); }}
            />
            <Select
              allowClear
              showSearch
              placeholder="操作人"
              style={{ width: 180 }}
              value={logUser}
              onChange={(v) => { setLogUser(v); setLogsPage(1); }}
              filterOption={false}
              options={userSearchOptions}
              onSearch={async (kw) => {
                if (kw) {
                  try {
                    const res = await adminApi.getSimpleUsers({ keyword: kw, limit: 20 });
                    const users = res.data?.data || [];
                    setUserSearchOptions(users.map((u: any) => ({
                      label: `${u.display_name || u.username} (${u.username})`,
                      value: u.id,
                    })));
                  } catch {}
                } else {
                  setUserSearchOptions([]);
                }
              }}
              notFoundContent="输入关键词搜索"
            />
            <Select
              style={{ width: 150 }}
              value={logAction}
              onChange={(v) => { setLogAction(v); setLogsPage(1); }}
              options={[
                { label: '全部类型', value: 'all' },
                { label: '登录', value: 'login' },
                { label: '创建', value: 'create' },
                { label: '修改', value: 'update' },
                { label: '删除', value: 'delete' },
                { label: '审批', value: 'approve' },
                { label: '配置变更', value: 'config_update' },
                { label: '登出', value: 'logout' },
              ]}
            />
            <Select
              style={{ width: 130 }}
              value={logRange}
              onChange={(v) => { setLogRange(v); setLogsPage(1); }}
              options={[
                { label: '全部时间', value: 'all' },
                { label: '今天', value: 'today' },
                { label: '近 7 天', value: '7d' },
                { label: '近 30 天', value: '30d' },
              ]}
            />
            <Button type="primary" icon={<SearchOutlined />} onClick={() => { setLogsPage(1); loadLogs(1); }}>查询</Button>
            <Button icon={<ReloadOutlined />} onClick={() => loadLogs(logsPage)}>刷新</Button>
          </div>
          <Table
            columns={[
              { title: '操作人', dataIndex: 'username', key: 'username', width: 130,
                render: (_: any, r: any) => r.display_name || r.username || <Text type="secondary">系统</Text> },
              { title: '操作类型', dataIndex: 'action', key: 'action', width: 120,
                render: (v: string, r: any) => {
                  const t = actionTagOf(v, r.resource_type);
                  return <span className={`audit-action-tag ${t.cls}`}>{t.label}</span>;
                } },
              { title: '对象', dataIndex: 'resource_type', key: 'resource_type', width: 150,
                render: (v: string, r: any) => (v ? `${v}${r.resource_id ? ` · ${String(r.resource_id).slice(0, 8)}` : ''}` : '-') },
              { title: '详情', dataIndex: 'detail', key: 'detail', ellipsis: true, render: (v: string) => v || '-' },
              { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 130, render: (v: string) => v || '-' },
              { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170,
                render: (v: string) => (v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '-') },
            ]}
            dataSource={logs}
            rowKey="id"
            loading={logsLoading}
            size="small"
            pagination={{
              current: logsPage,
              pageSize: 20,
              total: logsTotal,
              showTotal: (t) => `共 ${t} 条`,
              onChange: (p) => loadLogs(p),
            }}
          />
        </Card>
      )}
      </section>

      <Modal title="添加用户" open={createModalOpen} onOk={handleCreateUser} onCancel={() => setCreateModalOpen(false)} styles={{ body: { overscrollBehavior: 'contain' } }}>
        <Form form={form} layout="vertical">
          <Form.Item name="username" label="用户名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item label="工号" name="employee_no">
            <Input placeholder="请输入工号（如 z00001）" />
          </Form.Item>
          <Form.Item name="email" label="邮箱">
            <Input type="email" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, min: 8, message: '密码至少 8 位' }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item name="role" label="角色" initialValue="viewer">
            <Select options={roles.map((r) => ({ label: r.role_label || ROLE_LABELS[r.role] || r.role, value: r.role }))} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="编辑用户"
        open={editModalOpen}
        onOk={handleEditUser}
        onCancel={() => { setEditModalOpen(false); setEditingUser(null); }}
        styles={{ body: { overscrollBehavior: 'contain' } }}
      >
        <Form form={editForm} layout="vertical">
          <Form.Item name="display_name" label="显示名称">
            <Input />
          </Form.Item>
          <Form.Item name="email" label="邮箱">
            <Input type="email" />
          </Form.Item>
          <Form.Item name="employee_no" label="工号">
            <Input placeholder="请输入工号" />
          </Form.Item>
          <Form.Item name="department" label="部门">
            <Select
              allowClear
              placeholder="选择部门（留空表示无部门）"
              options={departmentOptions}
              optionFilterProp="label"
              notFoundContent="暂无部门，请先在「部门组织」中创建"
            />
          </Form.Item>
          <Form.Item name="role" label="角色">
            <Select options={roles.map((r) => ({ label: r.role_label || ROLE_LABELS[r.role] || r.role, value: r.role }))} />
          </Form.Item>
          <Form.Item name="tenant_id" label="所属租户">
            <Select
              allowClear
              placeholder="选择租户（留空表示无租户）"
              options={tenantOptions}
              notFoundContent="暂无租户，请先在「租户管理」中创建"
            />
          </Form.Item>
          <Form.Item name="tenant_access" label="可访问租户（多租户切换）"
            extra="除所属租户外，该用户可在这些租户间切换；super_admin/admin 自动拥有全部租户">
            <Select
              mode="multiple"
              allowClear
              placeholder="选择该用户可切换的租户"
              options={tenantOptions}
              optionFilterProp="label"
              notFoundContent="暂无租户"
            />
          </Form.Item>
          <Form.Item name="status" label="状态">
            <Select options={[
              { label: '活跃', value: 'active' },
              { label: '禁用', value: 'disabled' },
            ]} />
          </Form.Item>
          <Form.Item name="password" label="新密码（留空不修改）">
            <Input.Password placeholder="留空则不修改密码" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 批量导入用户 Modal */}
      <Modal
        title="批量导入用户"
        open={importModalOpen}
        onOk={handleImport}
        onCancel={() => { setImportModalOpen(false); setImportFile(null); setImportResult(null); }}
        confirmLoading={importing}
        okText="开始导入"
        width={600}
      >
        <div style={{ marginBottom: 16 }}>
          <p style={{ color: '#666', marginBottom: 12 }}>
            支持 Excel (.xlsx) 和 CSV 格式。文件第一行为表头，<b>必须包含：用户名、密码、角色</b>，可选：显示名称、工号、邮箱。
          </p>
          <p style={{ color: '#999', fontSize: 12 }}>
            角色可选值：super_admin(超级管理员), admin(管理员), knowledge_manager(知识管理员), approver(审批人), editor(编辑者), viewer(只读用户), api_user(API用户)
          </p>
          <Upload
            accept=".xlsx,.csv"
            maxCount={1}
            beforeUpload={(file) => {
              setImportFile(file);
              setImportResult(null);
              return false;
            }}
            onRemove={() => { setImportFile(null); setImportResult(null); }}
            fileList={importFile ? [{ uid: '-1', name: importFile.name, status: 'done' }] : []}
          >
            <Button icon={<UploadOutlined />}>选择文件</Button>
          </Upload>
        </div>
        {importResult && (
          <div style={{ background: '#f6ffed', border: '1px solid #b7eb8f', borderRadius: 6, padding: 12 }}>
            <p style={{ margin: 0, fontWeight: 'bold' }}>
              成功创建 {importResult.created} 个用户，跳过 {importResult.skipped} 个
            </p>
            {importResult.errors && importResult.errors.length > 0 && (
              <div style={{ marginTop: 8, maxHeight: 200, overflow: 'auto' }}>
                {importResult.errors.map((e: string, i: number) => (
                  <p key={i} style={{ margin: '2px 0', color: '#ff4d4f', fontSize: 12 }}>{e}</p>
                ))}
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* 重置密码 Modal（单用户 / 批量） */}
      <Modal
        title={`重置密码${resetTargetIds.length > 1 ? `（${resetTargetIds.length} 个用户）` : ''}`}
        open={resetModalOpen}
        onOk={() => handleBatchAction('reset_password', resetTargetIds)}
        onCancel={() => { setResetModalOpen(false); setResetPassword(''); }}
        confirmLoading={batchBusy}
        okText="确认重置"
        width={480}
      >
        <p style={{ color: '#666', marginBottom: 16 }}>
          留空则自动生成随机临时密码；可输入指定密码（至少 8 位）。
        </p>
        <Input.Password
          placeholder="输入新密码（留空自动生成）"
          value={resetPassword}
          onChange={(e) => setResetPassword(e.target.value)}
          prefix={<KeyOutlined />}
        />
      </Modal>

      {/* 新建角色 Modal（设计稿角色权限-新建角色） */}
      <Modal
        title="新建角色"
        open={roleCreateModalOpen}
        onOk={() => roleForm.validateFields().then(handleCreateRole)}
        onCancel={() => setRoleCreateModalOpen(false)}
        confirmLoading={roleSaving}
        okText="创建"
        width={520}
      >
        <Form form={roleForm} layout="vertical">
          <Form.Item name="name" label="角色名称" rules={[{ required: true, message: '请输入角色名称' }]}>
            <Input placeholder="如：审计员" />
          </Form.Item>
          <Form.Item name="code" label="角色编码（可选，留空自动生成）"
            extra="仅可包含小写字母、数字、下划线，如 custom_auditor">
            <Input placeholder="custom_auditor" />
          </Form.Item>
          <Form.Item name="description" label="角色说明">
            <Input.TextArea rows={2} placeholder="该角色的职责与权限范围说明" />
          </Form.Item>
          <Form.Item name="copy_from" label="基于现有角色（复制其权限）">
            <Select allowClear placeholder="不复制，从零配置"
              options={roles.map((r) => ({ label: r.role_label || ROLE_LABELS[r.role] || r.role, value: r.role }))} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 角色权限编辑 Modal（对齐设计稿：列式权限矩阵，列=功能模块，三态，冻结表头与首列） */}
      <Modal
        title={`编辑角色权限 - ${ROLE_LABELS[editingRole] || editingRole}`}
        open={roleEditModalOpen}
        onOk={handleSaveRolePermissions}
        onCancel={() => setRoleEditModalOpen(false)}
        confirmLoading={roleEditSaving}
        okText="保存"
        width={820}
      >
        {allPermissions.length === 0 ? (
          <Text type="secondary">正在加载权限列表...</Text>
        ) : (
          (() => {
            const shownModules = PERM_MODULES.filter((m) => allPermissions.some((p) => moduleOfPermission(p.code) === m.key));
            return (
              <div>
                <div className="perm-matrix-wrap">
                  <table className="perm-matrix">
                    <thead>
                      <tr>
                        <th>权限 / 功能模块</th>
                        {shownModules.map((m) => <th key={m.key}>{m.label}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {shownModules.flatMap((m) => {
                        const perms = allPermissions.filter((p) => moduleOfPermission(p.code) === m.key);
                        const codes = perms.map((p) => p.code);
                        const granted = perms.filter((p) => editingRolePerms.includes(p.code)).length;
                        const state = granted === 0 ? 'none' : granted === perms.length ? 'full' : 'part';
                        const stateSymbol = state === 'full' ? '✓' : state === 'part' ? '－' : '—';
                        const stateCls = state === 'full' ? 'perm-matrix-cell-full' : state === 'part' ? 'perm-matrix-cell-part' : 'perm-matrix-cell-none';
                        return [
                          <tr key={`m-${m.key}`} className="perm-matrix-module">
                            <td className="perm-matrix-module-label">
                              {m.label}
                              <span className="perm-matrix-module-count">{granted}/{perms.length}</span>
                            </td>
                            {shownModules.map((cm) => (
                              <td key={cm.key} className={cm.key === m.key ? '' : 'perm-matrix-empty-cell'}>
                                {cm.key === m.key && (
                                  <button
                                    type="button"
                                    className="cell-toggle"
                                    title={state === 'full' ? '整模块全部授权（点击取消）' : '整模块授权（点击全选）'}
                                    onClick={() => cycleModule(codes, state)}
                                  >
                                    <span className={stateCls}>{stateSymbol}</span>
                                  </button>
                                )}
                              </td>
                            ))}
                          </tr>,
                          ...perms.map((p) => {
                            const on = editingRolePerms.includes(p.code);
                            return (
                              <tr key={p.code}>
                                <td className="perm-matrix-perm-label">
                                  <span>{p.label}</span>
                                  <span className="perm-matrix-perm-code">{p.code}</span>
                                </td>
                                {shownModules.map((cm) => (
                                  <td key={cm.key} className={cm.key === m.key ? '' : 'perm-matrix-empty-cell'}>
                                    {cm.key === m.key && (
                                      <button
                                        type="button"
                                        className="cell-toggle"
                                        title={on ? '点击撤销授权' : '点击授权'}
                                        onClick={() => togglePerm(p.code)}
                                      >
                                        <span className={on ? 'perm-matrix-cell-full' : 'perm-matrix-cell-none'}>{on ? '✓' : '—'}</span>
                                      </button>
                                    )}
                                  </td>
                                ))}
                              </tr>
                            );
                          }),
                        ];
                      })}
                    </tbody>
                  </table>
                </div>
                <div className="perm-matrix-legend">
                  <span><i className="perm-matrix-dot full">✓</i>全部授权</span>
                  <span><i className="perm-matrix-dot part">－</i>部分授权</span>
                  <span><i className="perm-matrix-dot none">—</i>未授权</span>
                  <span style={{ marginLeft: 'auto' }}>点击模块名行聚合图标可整模块授权</span>
                </div>
              </div>
            );
          })()
        )}
      </Modal>

      {/* 全量重建知识图谱确认 Modal */}
      <Modal
        title="全量重建知识图谱"
        open={rebuildModalOpen}
        onOk={handleRebuildGraphs}
        onCancel={() => setRebuildModalOpen(false)}
        confirmLoading={rebuilding}
        okText="开始重建"
        okButtonProps={{ danger: true }}
        width={520}
      >
        <p style={{ marginTop: 0 }}>
          此操作将遍历所有已入库知识条目，重新抽取实体关系写入 Neo4j。
        </p>
        <ul style={{ color: '#666', paddingLeft: 18, marginBottom: 8, fontSize: 13 }}>
          <li>任务异步执行，可随时关闭页面，不影响后台运行</li>
          <li>重建基于 PostgreSQL 中的知识数据，不会造成业务数据丢失</li>
          <li>数据量较大时，实体抽取可能需要一些时间</li>
        </ul>
      </Modal>

      {/* 知识图谱重建历史 Modal */}
      <Modal
        title="知识图谱重建历史"
        open={graphsHistoryModalOpen}
        onCancel={() => setGraphsHistoryModalOpen(false)}
        footer={<Button onClick={() => setGraphsHistoryModalOpen(false)}>关闭</Button>}
        width={640}
      >
        {graphsHistory.length === 0 ? (
          <Empty description="暂无重建历史" />
        ) : (
          <Table
            size="small"
            rowKey="id"
            pagination={false}
            dataSource={graphsHistory}
            columns={[
              { title: '触发时间', dataIndex: 'created_at', width: 170,
                render: (v: string) => (v ? new Date(v).toLocaleString('zh-CN', { hour12: false }) : '-') },
              { title: '范围', dataIndex: 'kb_id', width: 120, render: (v: any) => v ? String(v).slice(0, 8) : '全量' },
              { title: '条目数', dataIndex: 'total', width: 80 },
              { title: '状态', dataIndex: 'result', width: 100, render: (v: string) => <span className={`tag ${v === 'success' ? 'tag-success' : 'tag-error'}`}>{v === 'success' ? '成功' : '失败'}</span> },
              { title: '说明', dataIndex: 'detail', ellipsis: true, render: (v: string) => v || '-' },
            ]}
          />
        )}
      </Modal>
      {/* 集成配置抽屉（C批：配置保存 + 连接状态） */}
      <Drawer
        title={`配置 ${integrationDrawer?.name || ''}`}
        open={!!integrationDrawer}
        onClose={() => setIntegrationDrawer(null)}
        width={440}
        extra={
          <Space>
            <Button onClick={() => setIntegrationDrawer(null)}>取消</Button>
            <Button type="primary" loading={integrationSaving} onClick={handleSaveIntegration}>保存并连接</Button>
          </Space>
        }
      >
        <Form form={integrationForm} layout="vertical">
          {integrationDrawer && (integrationDrawer.type === 'wecom' || integrationDrawer.type === 'dingtalk') && (
            <>
              <Form.Item name="corp_id" label="企业 ID / Corp ID" rules={[{ required: true, message: '请输入企业 ID' }]}>
                <Input placeholder="如 ww1234567890abcdef" />
              </Form.Item>
              <Form.Item name="agent_id" label="应用 Agent ID">
                <Input placeholder="如 1000002" />
              </Form.Item>
              <Form.Item name="secret" label="应用密钥 Secret">
                <Input.Password placeholder="请输入应用密钥" />
              </Form.Item>
            </>
          )}
          {integrationDrawer && integrationDrawer.type === 'sso' && (
            <>
              <Form.Item name="issuer" label="OIDC Issuer" rules={[{ required: true, message: '请输入 Issuer 地址' }]}>
                <Input placeholder="https://sso.company.com/oauth2" />
              </Form.Item>
              <Form.Item name="client_id" label="Client ID" rules={[{ required: true, message: '请输入 Client ID' }]}>
                <Input placeholder="oidc-client" />
              </Form.Item>
              <Form.Item name="client_secret" label="Client Secret">
                <Input.Password placeholder="请输入 Client Secret" />
              </Form.Item>
              <Form.Item name="base_url" label="用户信息端点（可选）">
                <Input placeholder="https://sso.company.com/userinfo" />
              </Form.Item>
            </>
          )}
          {integrationDrawer && integrationDrawer.type === 'mail' && (
            <>
              <Form.Item name="smtp_host" label="SMTP 主机" rules={[{ required: true, message: '请输入 SMTP 主机' }]}>
                <Input placeholder="smtp.company.com" />
              </Form.Item>
              <Form.Item name="smtp_port" label="SMTP 端口">
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="smtp_user" label="邮箱账号">
                <Input placeholder="noreply@company.com" />
              </Form.Item>
              <Form.Item name="smtp_password" label="邮箱密码 / 授权码">
                <Input.Password placeholder="请输入邮箱密码" />
              </Form.Item>
            </>
          )}
          {integrationDrawer && integrationDrawer.type === 'object_storage' && (
            <>
              <Form.Item name="endpoint" label="存储端点" rules={[{ required: true, message: '请输入存储端点' }]}>
                <Input placeholder="s3.company.com:9000" />
              </Form.Item>
              <Form.Item name="bucket" label="桶名称" rules={[{ required: true, message: '请输入桶名称' }]}>
                <Input placeholder="rag-knowlg" />
              </Form.Item>
              <Form.Item name="access_key" label="Access Key">
                <Input placeholder="请输入 Access Key" />
              </Form.Item>
              <Form.Item name="secret_key" label="Secret Key">
                <Input.Password placeholder="请输入 Secret Key" />
              </Form.Item>
            </>
          )}
          {integrationDrawer && integrationDrawer.type === 'vector_db' && (
            <>
              <Form.Item name="host" label="向量库地址" rules={[{ required: true, message: '请输入向量库地址' }]}>
                <Input placeholder="milvus.company.com" />
              </Form.Item>
              <Form.Item name="port" label="端口">
                <InputNumber min={1} max={65535} style={{ width: '100%' }} />
              </Form.Item>
              <Form.Item name="collection" label="集合名称">
                <Input placeholder="knowledge_items" />
              </Form.Item>
            </>
          )}
          {integrationDrawer && !['wecom', 'dingtalk', 'sso', 'mail', 'object_storage', 'vector_db'].includes(integrationDrawer.type) && (
            <Alert type="info" showIcon message="该集成暂未开放连接参数配置，可在接入后手动同步。" />
          )}
        </Form>
      </Drawer>
    </div>
  );
}