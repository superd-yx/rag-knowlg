'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message, Tabs, Checkbox, Upload, Switch, InputNumber, Descriptions, Row, Col, Typography } from 'antd';
import { PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined, SettingOutlined, DownloadOutlined, UploadOutlined, HistoryOutlined, CloudServerOutlined, UserOutlined, ApartmentOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';
import { User } from '@/types';
import { useAuthStore } from '@/stores';
import TenantManagement from '@/components/admin/TenantManagement';
import TenantAdminSelfDashboard from '@/components/admin/TenantAdminSelfDashboard';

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

export default function AdminPage() {
  const { user, currentTenantId } = useAuthStore();
  const isTenantAdmin = user?.role === 'tenant_admin';
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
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
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);

  // 角色权限编辑
  const [roleEditModalOpen, setRoleEditModalOpen] = useState(false);
  const [editingRole, setEditingRole] = useState<string>('');
  const [editingRolePerms, setEditingRolePerms] = useState<string[]>([]);
  const [allPermissions, setAllPermissions] = useState<Array<{ code: string; label: string }>>([]);
  const [roleEditSaving, setRoleEditSaving] = useState(false);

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

  // P2-34: 用户活动日志
  const [activityUserId, setActivityUserId] = useState<string>('');
  const [activityLogs, setActivityLogs] = useState<any[]>([]);
  const [activityLoading, setActivityLoading] = useState(false);
  const [activityPage, setActivityPage] = useState(1);
  const [activityTotal, setActivityTotal] = useState(0);
  const [userSearchOptions, setUserSearchOptions] = useState<{ label: string; value: string }[]>([]);

  useEffect(() => {
    // 登录状态就绪后加载；切换账号/租户时依赖变化自动重载，避免需手动刷新
    if (!user) return;
    loadUsers();
    loadRoles();
    loadTenantOptions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user?.id, currentTenantId]);

  const loadTenantOptions = async () => {
    try {
      const res = await adminApi.listTenants({ page: 1, page_size: 100, status: 'active' });
      const items = res.data.data?.items || [];
      setTenantOptions(items.map((t: any) => ({ label: t.name, value: t.id })));
    } catch {}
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
      });
      const data = res.data.data;
      setUsers(data.items || []);
      setTotal(data.total || 0);
      setPage(data.page || 1);
      setPageSize(data.page_size || 20);
    } catch {} finally {
      setLoading(false);
    }
  };

  const loadRoles = async () => {
    try {
      const res = await adminApi.listRoles();
      setRoles(res.data.data || []);
    } catch {}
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

  // P2-34: 加载用户活动日志
  const loadActivity = async (userId: string, page = 1) => {
    setActivityUserId(userId);
    setActivityLoading(true);
    try {
      const res = await adminApi.getUserActivity(userId, { page, page_size: 20 });
      const data = res.data?.data || res.data || {};
      setActivityLogs(data.items || []);
      setActivityTotal(data.total || 0);
      setActivityPage(page);
    } catch (err: any) {
      message.error('加载活动日志失败');
    } finally {
      setActivityLoading(false);
    }
  };

  const handleOpenEdit = async (user: User) => {
    setEditingUser(user);
    editForm.setFieldsValue({
      display_name: user.display_name,
      email: user.email,
      employee_no: (user as any).employee_no,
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

  const userColumns = [
    { title: '用户名', dataIndex: 'username', key: 'username' },
    {
      title: '显示名称',
      dataIndex: 'display_name',
      key: 'display_name',
      width: 120,
      render: (v: string) => v || '-',
    },
    {
      title: '工号',
      dataIndex: 'employee_no',
      key: 'employee_no',
      width: 120,
      render: (v: string) => v || '-',
    },
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    { title: '角色', dataIndex: 'role', key: 'role',
      render: (r: string) => <Tag>{ROLE_LABELS[r] || r}</Tag> },
    { title: '所属租户', dataIndex: 'tenant_id', key: 'tenant_id', width: 140,
      render: (v: string) => {
        const t = tenantOptions.find((o) => o.value === v);
        return t ? <Tag color="purple">{t.label}</Tag> : <Text type="secondary">-</Text>;
      } },
    { title: '状态', dataIndex: 'status', key: 'status',
      render: (s: string) => <Tag color={s === 'active' ? 'green' : 'red'}>{s === 'active' ? '活跃' : '禁用'}</Tag> },
    { title: '最后登录', dataIndex: 'last_login_at', key: 'last_login_at',
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
    { title: '操作', key: 'actions', width: 160,
      render: (_: any, record: User) => (
        <Space size="small">
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => handleOpenEdit(record)}>编辑</Button>
          <Button type="link" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteUser(record.id)}>删除</Button>
        </Space>
      ),
    },
  ];

  const roleColumns = [
    { title: '角色', dataIndex: 'role', key: 'role',
      render: (r: string, record: any) => (
        <Space>
          <Tag color="blue">{record.role_label || ROLE_LABELS[r] || r}</Tag>
          {record.is_customized && <Tag color="orange" style={{ fontSize: 10 }}>已自定义</Tag>}
        </Space>
      ),
    },
    { title: '权限', key: 'permissions',
      render: (_: any, record: any) => {
        const labels = record.permissions_label || (record.permissions || []).map((p: string) => PERMISSION_LABELS[p] || p);
        const codes = record.permissions || [];
        return (
          <Space wrap>
            {labels.map((label: string, i: number) => (
              <Tag key={codes[i] || label} title={codes[i] || ''}>{label}</Tag>
            ))}
          </Space>
        );
      },
    },
    { title: '操作', key: 'actions', width: 100,
      render: (_: any, record: any) => (
        <Button type="link" size="small" icon={<SettingOutlined />}
          onClick={() => handleOpenRoleEdit(record.role, record.permissions)}>
          配置权限
        </Button>
      ),
    },
  ];

  return (
    <div>
      <Tabs defaultActiveKey="users">
        <Tabs.TabPane tab="用户管理" key="users">
          <Card
            extra={
              <Space>
                <Button icon={<DownloadOutlined />} onClick={handleExport}>导出</Button>
                <Button icon={<UploadOutlined />} onClick={() => { setImportFile(null); setImportResult(null); setImportModalOpen(true); }}>导入</Button>
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>添加用户</Button>
              </Space>
            }
          >
            <div style={{ marginBottom: 16, display: 'flex', gap: 12 }}>
              <Input
                allowClear
                placeholder="搜索用户名/显示名称/邮箱/工号"
                style={{ width: 280 }}
                prefix={<SearchOutlined />}
                value={keyword}
                onChange={(e) => setKeyword(e.target.value)}
                onPressEnter={handleSearch}
              />
              <Select
                allowClear
                placeholder="角色筛选"
                style={{ width: 160 }}
                value={filterRole}
                onChange={(v) => { setFilterRole(v); setPage(1); }}
                options={roles.map((r) => ({ label: r.role_label || ROLE_LABELS[r.role] || r.role, value: r.role }))}
              />
              <Select
                allowClear
                placeholder="状态筛选"
                style={{ width: 120 }}
                value={filterStatus}
                onChange={(v) => { setFilterStatus(v); setPage(1); }}
                options={[
                  { label: '活跃', value: 'active' },
                  { label: '禁用', value: 'disabled' },
                ]}
              />
              <Button type="primary" onClick={handleSearch}>搜索</Button>
            </div>
            <Table
              columns={userColumns}
              dataSource={users}
              rowKey="id"
              loading={loading}
              pagination={{
                current: page,
                pageSize: pageSize,
                total: total,
                showSizeChanger: true,
                pageSizeOptions: ['10', '20', '50'],
                onChange: (p, ps) => loadUsers(p, ps),
                showTotal: (t) => `共 ${t} 个用户`,
              }}
              scroll={{ x: 900 }}
            />
          </Card>
        </Tabs.TabPane>
        {!isTenantAdmin && (
          <Tabs.TabPane tab="角色权限" key="roles">
            <Card>
              <Table columns={roleColumns} dataSource={roles} rowKey="role" pagination={false} />
            </Card>
          </Tabs.TabPane>
        )}
        <Tabs.TabPane tab={<span><ApartmentOutlined /> {isTenantAdmin ? '租户设置' : '租户管理'}</span>} key="tenants">
          {isTenantAdmin ? <TenantAdminSelfDashboard /> : <TenantManagement />}
        </Tabs.TabPane>
        {!isTenantAdmin && (
        <Tabs.TabPane tab={<span><CloudServerOutlined /> 系统配置</span>} key="config">
          <Card loading={configLoading} title="系统配置">
            <Descriptions column={1} bordered size="small">
              <Descriptions.Item label="应用名称">
                <Input value={systemConfig.app_name || ''} disabled />
              </Descriptions.Item>
              <Descriptions.Item label="版本">
                <Input value={systemConfig.version || ''} disabled />
              </Descriptions.Item>
              <Descriptions.Item label="LLM 模型">
                <Input value={systemConfig.llm_model || ''} disabled />
              </Descriptions.Item>
              <Descriptions.Item label="嵌入模型">
                <Input value={systemConfig.embedding_model || ''} disabled />
              </Descriptions.Item>
              <Descriptions.Item label="最大上传大小">
                <Input value={systemConfig.max_upload_size || '50MB'} onChange={(e) => setSystemConfig({ ...systemConfig, max_upload_size: e.target.value })} />
              </Descriptions.Item>
              <Descriptions.Item label="会话超时(秒)">
                <InputNumber value={systemConfig.session_timeout || 3600} onChange={(v) => setSystemConfig({ ...systemConfig, session_timeout: v })} style={{ width: '100%' }} />
              </Descriptions.Item>
              <Descriptions.Item label="自动审批">
                <Switch checked={systemConfig.auto_approve_enabled} onChange={(v) => setSystemConfig({ ...systemConfig, auto_approve_enabled: v })} />
              </Descriptions.Item>
              <Descriptions.Item label="通知功能">
                <Switch checked={systemConfig.notification_enabled} onChange={(v) => setSystemConfig({ ...systemConfig, notification_enabled: v })} />
              </Descriptions.Item>
              <Descriptions.Item label="备份保留天数">
                <InputNumber value={systemConfig.backup_retention_days || 30} onChange={(v) => setSystemConfig({ ...systemConfig, backup_retention_days: v })} style={{ width: '100%' }} />
              </Descriptions.Item>
              <Descriptions.Item label="日志级别">
                <Select value={systemConfig.log_level || 'INFO'} onChange={(v) => setSystemConfig({ ...systemConfig, log_level: v })} options={[
                  { label: 'DEBUG', value: 'DEBUG' }, { label: 'INFO', value: 'INFO' }, { label: 'WARNING', value: 'WARNING' }, { label: 'ERROR', value: 'ERROR' },
                ]} style={{ width: 120 }} />
              </Descriptions.Item>
              <Descriptions.Item label="最大并发执行数">
                <InputNumber value={systemConfig.max_concurrent_executions || 5} onChange={(v) => setSystemConfig({ ...systemConfig, max_concurrent_executions: v })} style={{ width: '100%' }} />
              </Descriptions.Item>
            </Descriptions>
            <div style={{ marginTop: 16 }}>
              <Button type="primary" onClick={saveConfig} loading={configSaving}>保存配置</Button>
              <Button style={{ marginLeft: 8 }} onClick={loadConfig}>重新加载</Button>
            </div>
          </Card>
          <Card style={{ marginTop: 16 }} title="数据维护">
            <p style={{ color: '#666', marginBottom: 12, fontSize: 13 }}>
              全量重建知识图谱：遍历所有已入库的知识条目，重新抽取实体关系写入 Neo4j。
              适用于 Neo4j 数据丢失或清空后的一键恢复（数据源为 PostgreSQL，重建不会丢失业务数据）。
            </p>
            <Button
              type="primary"
              icon={<CloudServerOutlined />}
              onClick={() => setRebuildModalOpen(true)}
            >
              全量重建知识图谱
            </Button>
          </Card>
        </Tabs.TabPane>
        )}
        {!isTenantAdmin && (
        <Tabs.TabPane tab={<span><HistoryOutlined /> 用户活动</span>} key="activity">
          <Card>
            <div style={{ marginBottom: 16 }}>
              <Space>
                <span>选择用户：</span>
                <Select
                  showSearch
                  placeholder="搜索用户"
                  style={{ width: 250 }}
                  value={activityUserId || undefined}
                  onChange={(val) => val && loadActivity(val)}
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
                  allowClear
                />
              </Space>
            </div>
            <Table
              columns={[
                { title: '操作类型', dataIndex: 'action_type', key: 'action_type', width: 140, render: (v: string) => <Tag>{v}</Tag> },
                { title: '资源类型', dataIndex: 'resource_type', key: 'resource_type', width: 100 },
                { title: '详情', dataIndex: 'detail', key: 'detail', ellipsis: true },
                { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 130 },
                { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170, render: (v: string) => v ? new Date(v).toLocaleString() : '-' },
              ]}
              dataSource={activityLogs}
              rowKey="id"
              loading={activityLoading}
              size="small"
              pagination={{
                current: activityPage,
                pageSize: 20,
                total: activityTotal,
                onChange: (p) => activityUserId && loadActivity(activityUserId, p),
              }}
            />
          </Card>
        </Tabs.TabPane>
        )}
      </Tabs>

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

      {/* 角色权限编辑 Modal */}
      <Modal
        title={`编辑角色权限 - ${ROLE_LABELS[editingRole] || editingRole}`}
        open={roleEditModalOpen}
        onOk={handleSaveRolePermissions}
        onCancel={() => setRoleEditModalOpen(false)}
        confirmLoading={roleEditSaving}
        okText="保存"
        width={600}
      >
        <Checkbox.Group
          value={editingRolePerms}
          onChange={(vals) => setEditingRolePerms(vals as string[])}
          style={{ width: '100%' }}
        >
          <Row gutter={[16, 12]}>
            {allPermissions.length > 0 ? allPermissions.map((perm) => (
              <Col span={12} key={perm.code}>
                <Checkbox value={perm.code}>{perm.label}</Checkbox>
              </Col>
            )) : (
              <Col span={24}>
                <Text type="secondary">正在加载权限列表...</Text>
              </Col>
            )}
          </Row>
        </Checkbox.Group>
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
    </div>
  );
}