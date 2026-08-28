'use client';
import React, { useState, useEffect, useCallback } from 'react';
import {
  Card, Button, Space, Modal, Form, Input, Select, Table, Tag, message,
  Empty, Popconfirm, Typography, Descriptions, Tooltip, Drawer,
} from 'antd';
import {
  PlusOutlined, EditOutlined, DeleteOutlined, DownloadOutlined,
  ApartmentOutlined, TeamOutlined, UserOutlined, UserAddOutlined, CaretRightOutlined, SearchOutlined,
} from '@ant-design/icons';
import { adminApi } from '@/services/api';

const { Text } = Typography;

interface DeptNode {
  id: string;
  name: string;
  parent_id: string | null;
  leader_id: string | null;
  description?: string | null;
  sort_order: number;
  member_count: number;
}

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

/**
 * 部门组织（admin 第 3 区）：组织架构树 + 部门详情 + 成员列表
 * 后端：GET/POST/PUT/DELETE /admin/departments、GET /admin/departments/{id}/members
 */
export default function DepartmentManagement() {
  const [depts, setDepts] = useState<DeptNode[]>([]);
  const [loading, setLoading] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  // org-tree 折叠状态（对齐设计稿 org-node.collapsed）
  const [collapsedIds, setCollapsedIds] = useState<Set<string>>(new Set());

  // 新增/编辑
  const [modalOpen, setModalOpen] = useState(false);
  const [editing, setEditing] = useState<DeptNode | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  // 成员
  const [membersOpen, setMembersOpen] = useState(false);
  const [members, setMembers] = useState<any[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [membersTotal, setMembersTotal] = useState(0);
  const [membersPage, setMembersPage] = useState(1);

  // 添加成员
  const [assignOpen, setAssignOpen] = useState(false);
  const [candidateUsers, setCandidateUsers] = useState<any[]>([]);
  const [assignKeyword, setAssignKeyword] = useState('');
  const [assignLoading, setAssignLoading] = useState(false);
  const [selectedUserIds, setSelectedUserIds] = useState<string[]>([]);
  const [assigning, setAssigning] = useState(false);

  const loadDepts = useCallback(async () => {
    setLoading(true);
    try {
      const res = await adminApi.listDepartments();
      setDepts((res.data.data?.items || []));
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载部门列表失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { loadDepts(); }, [loadDepts]);

  const selected = depts.find((d) => d.id === selectedId) || null;
  const totalMembers = depts.reduce((acc, d) => acc + (d.member_count || 0), 0);

  const buildTreeMap = () => {
    const map = new Map<string, DeptNode & { children: any[] }>();
    depts.forEach((it) => map.set(it.id, { ...it, children: [] as any[] }));
    const roots: (DeptNode & { children: any[] })[] = [];
    depts.forEach((it) => {
      const node = map.get(it.id)!;
      if (it.parent_id && map.has(it.parent_id)) {
        map.get(it.parent_id)!.children.push(node);
      } else {
        roots.push(node);
      }
    });
    const sort = (nodes: any[]) => nodes.sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
    sort(roots);
    const recSort = (nodes: any[]) => { sort(nodes); nodes.forEach((n) => recSort(n.children || [])); };
    recSort(roots);
    return roots;
  };

  // 递归渲染 org-tree（对齐设计稿 org-tree / org-node / org-node-row）
  const renderOrgNodes = (nodes: any[], depth = 0): React.ReactNode => {
    if (!nodes.length) return null;
    return (
      <ul>
        {nodes.map((n) => {
          const hasChildren = n.children && n.children.length > 0;
          const collapsed = collapsedIds.has(n.id);
          const active = selectedId === n.id;
          return (
            <li key={n.id} className={`org-node${collapsed ? ' collapsed' : ''}`}>
              <div
                className="org-node-row"
                style={active ? { background: 'var(--accent-primary-soft, #e8eaf0)' } : undefined}
                onClick={() => setSelectedId(n.id)}
              >
                <span
                  className={`org-toggle${hasChildren ? '' : ' leaf'}`}
                  onClick={(e) => {
                    e.stopPropagation();
                    setCollapsedIds((prev) => {
                      const next = new Set(prev);
                      if (next.has(n.id)) next.delete(n.id); else next.add(n.id);
                      return next;
                    });
                  }}
                >
                  {hasChildren && <CaretRightOutlined rotate={collapsed ? 0 : 90} style={{ fontSize: 12 }} />}
                </span>
                <span className={`org-icon${depth === 0 ? '' : n.children?.length ? ' gold' : ' teal'}`}>
                  {n.children?.length ? <ApartmentOutlined /> : <TeamOutlined />}
                </span>
                <span className="org-name">{n.name}</span>
                <span className="org-count">{n.member_count} 人</span>
              </div>
              {hasChildren && renderOrgNodes(n.children, depth + 1)}
            </li>
          );
        })}
      </ul>
    );
  };

  const parentOptions = depts
    .filter((d) => d.id !== selectedId)
    .map((d) => ({ label: d.name, value: d.id }));

  const openCreate = (parentId?: string) => {
    setEditing(null);
    form.setFieldsValue({ name: '', parent_id: parentId || undefined, description: '' });
    setModalOpen(true);
  };

  const openEdit = (node: DeptNode) => {
    setEditing(node);
    form.setFieldsValue({
      name: node.name,
      parent_id: node.parent_id || undefined,
      description: node.description || '',
    });
    setModalOpen(true);
  };

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      if (editing) {
        await adminApi.updateDepartment(editing.id, {
          name: values.name,
          parent_id: values.parent_id || null,
          description: values.description || null,
        });
        message.success('部门已更新');
      } else {
        await adminApi.createDepartment({
          name: values.name,
          parent_id: values.parent_id || null,
          description: values.description || null,
        });
        message.success('部门已创建');
      }
      setModalOpen(false);
      loadDepts();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (node: DeptNode) => {
    try {
      await adminApi.deleteDepartment(node.id);
      message.success('部门已删除');
      if (selectedId === node.id) setSelectedId(null);
      loadDepts();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '删除失败');
    }
  };

  const openMembers = async (node: DeptNode, page = 1) => {
    setSelectedId(node.id);
    setMembersPage(page);
    setMembersOpen(true);
    setMembersLoading(true);
    try {
      const res = await adminApi.getDepartmentMembers(node.id, { page, page_size: 20 });
      const data = res.data.data || {};
      setMembers(data.items || []);
      setMembersTotal(data.total || 0);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载成员失败');
    } finally {
      setMembersLoading(false);
    }
  };

  // 打开"添加成员"选择器：加载候选用户（排除当前部门成员）
  const openAssign = async (node: DeptNode) => {
    setSelectedId(node.id);
    setAssignKeyword('');
    setSelectedUserIds([]);
    setAssignOpen(true);
    setAssignLoading(true);
    try {
      const res = await adminApi.getSimpleUsers({ limit: 100 });
      const users = res.data?.data || [];
      const memberIds = new Set(members.map((m: any) => m.id));
      setCandidateUsers(users.filter((u: any) => !memberIds.has(u.id)));
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载用户列表失败');
    } finally {
      setAssignLoading(false);
    }
  };

  const handleAssign = async () => {
    if (!selectedId || !selectedUserIds.length) {
      message.warning('请选择要加入部门的用户');
      return;
    }
    setAssigning(true);
    try {
      const res = await adminApi.assignDepartmentMembers(selectedId, selectedUserIds);
      message.success(res.data?.message || '已添加成员');
      setAssignOpen(false);
      setSelectedUserIds([]);
      loadDepts();
      const dept = depts.find((d) => d.id === selectedId);
      if (dept) openMembers(dept, membersPage);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '添加失败');
    } finally {
      setAssigning(false);
    }
  };

  const handleRemoveMember = async (userId: string) => {
    if (!selectedId) return;
    try {
      const res = await adminApi.removeDepartmentMember(selectedId, userId);
      message.success(res.data?.message || '已移除成员');
      loadDepts();
      const dept = depts.find((d) => d.id === selectedId);
      if (dept) openMembers(dept, membersPage);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '移除失败');
    }
  };

  const handleExport = () => {
    const rows = [['部门', '上级部门', '成员数']];
    const parentMap = new Map(depts.map((d) => [d.id, d.name]));
    depts.forEach((d) => {
      rows.push([d.name, d.parent_id ? parentMap.get(d.parent_id) || '' : '', String(d.member_count)]);
    });
    const csv = '\uFEFF' + rows.map((r) => r.map((c) => `"${String(c).replace(/"/g, '""')}"`).join(',')).join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = window.URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `组织架构_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    window.URL.revokeObjectURL(url);
    message.success('组织架构已导出');
  };

  return (
    <div>
      {/* 页头：标题 + 统计 + 导出/新增（对齐设计稿 settings-page-header） */}
      <div className="settings-page-header">
        <div>
          <h1 className="settings-page-title">组织架构</h1>
          <p className="settings-page-subtitle">共 <strong>{depts.length}</strong> 个部门 · <strong>{totalMembers}</strong> 人</p>
        </div>
        <div className="page-actions">
          <Button icon={<DownloadOutlined />} onClick={handleExport} disabled={depts.length === 0}>导出架构</Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => openCreate()}>新增部门</Button>
        </div>
      </div>

      <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
        {/* 组织架构树（对齐设计稿 org-tree） */}
        <div className="user-table-card" style={{ flex: 1, minWidth: 0, padding: '16px 8px', maxHeight: 560, overflow: 'auto' }}>
          {depts.length === 0 && !loading ? (
            <Empty description="暂无部门，点击右上角「新增部门」创建" style={{ padding: 24 }} />
          ) : (
            <ul className="org-tree" style={{ padding: '0 8px' }}>{renderOrgNodes(buildTreeMap())}</ul>
          )}
        </div>

        {/* 选中部门操作区 */}
        {selected ? (
          <Card size="small" style={{ width: 300, flexShrink: 0 }} title={selected.name}>
            <Descriptions column={1} size="small">
              <Descriptions.Item label="上级部门">
                {selected.parent_id
                  ? depts.find((d) => d.id === selected.parent_id)?.name || '-'
                  : <Text type="secondary">（根部门）</Text>}
              </Descriptions.Item>
              <Descriptions.Item label="成员数">{selected.member_count} 人</Descriptions.Item>
              {selected.description && <Descriptions.Item label="描述">{selected.description}</Descriptions.Item>}
            </Descriptions>
            <Space style={{ marginTop: 12 }} wrap>
              <Button size="small" icon={<PlusOutlined />} onClick={() => openCreate(selected.id)}>新增子部门</Button>
              <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(selected)}>编辑</Button>
              <Button size="small" icon={<UserOutlined />} onClick={() => openMembers(selected)}>查看成员</Button>
              <Popconfirm
                title="确认删除该部门？"
                description="存在子部门时无法删除"
                okText="删除"
                cancelText="取消"
                okButtonProps={{ danger: true }}
                onConfirm={() => handleDelete(selected)}
              >
                <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
              </Popconfirm>
            </Space>
          </Card>
        ) : (
          <Card size="small" style={{ width: 300, flexShrink: 0 }}>
            <Empty description="点击左侧节点查看详情" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          </Card>
        )}
      </div>

      {/* 新增/编辑部门 Modal */}
      <Modal
        title={editing ? `编辑部门 - ${editing.name}` : '新增部门'}
        open={modalOpen}
        onOk={handleSave}
        onCancel={() => setModalOpen(false)}
        confirmLoading={saving}
        okText="保存"
        width={480}
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="部门名称" rules={[{ required: true, message: '请输入部门名称' }]}>
            <Input placeholder="如：技术研发部 / 前端组" maxLength={100} />
          </Form.Item>
          <Form.Item name="parent_id" label="上级部门">
            <Select
              allowClear
              placeholder="选择上级部门（留空则为根部门）"
              options={parentOptions}
              notFoundContent="暂无其他部门"
              showSearch
              optionFilterProp="label"
            />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea placeholder="部门职责说明（可选）" rows={3} maxLength={300} showCount />
          </Form.Item>
        </Form>
      </Modal>

      {/* 成员列表 Drawer（支持添加 / 移除成员） */}
      <Drawer
        title={selected ? `部门成员 - ${selected.name}` : '部门成员'}
        open={membersOpen}
        onClose={() => setMembersOpen(false)}
        width={680}
        extra={
          selected ? (
            <Button type="primary" size="small" icon={<UserAddOutlined />} onClick={() => openAssign(selected)}>
              添加成员
            </Button>
          ) : undefined
        }
      >
        <Table
          rowKey="id"
          size="small"
          loading={membersLoading}
          dataSource={members}
          columns={[
            { title: '用户', key: 'user', render: (_: any, r: any) => (
              <Space>
                <UserOutlined style={{ color: '#8E8E9E' }} />
                <span>{r.display_name || r.username}</span>
                <Text type="secondary">@{r.username}</Text>
              </Space>
            ) },
            { title: '工号', dataIndex: 'employee_no', width: 90, render: (v: string) => v || '-' },
            { title: '角色', dataIndex: 'role', width: 110, render: (v: string) => <Tag>{ROLE_LABELS[v] || v}</Tag> },
            { title: '状态', dataIndex: 'status', width: 80,
              render: (s: string) => <Tag color={s === 'active' ? 'green' : 'red'}>{s === 'active' ? '活跃' : '禁用'}</Tag> },
            { title: '操作', key: 'actions', width: 80,
              render: (_: any, r: any) => (
                <Popconfirm
                  title="确认将该用户移出本部门？"
                  okText="移除"
                  cancelText="取消"
                  okButtonProps={{ danger: true }}
                  onConfirm={() => handleRemoveMember(r.id)}
                >
                  <Button type="link" size="small" danger icon={<DeleteOutlined />}>移除</Button>
                </Popconfirm>
              ) },
          ]}
          pagination={{
            current: membersPage,
            pageSize: 20,
            total: membersTotal,
            showTotal: (t) => `共 ${t} 人`,
            onChange: (p) => selected && openMembers(selected, p),
          }}
        />
      </Drawer>

      {/* 添加成员 Modal */}
      <Modal
        title={`添加成员到「${selected?.name || ''}」`}
        open={assignOpen}
        onOk={handleAssign}
        onCancel={() => setAssignOpen(false)}
        confirmLoading={assigning}
        okText="添加"
        width={520}
      >
        <div style={{ marginBottom: 12, display: 'flex', gap: 8 }}>
          <Input
            allowClear
            placeholder="搜索姓名 / 邮箱 / 工号"
            prefix={<SearchOutlined style={{ color: '#8e8e9e' }} />}
            value={assignKeyword}
            onChange={(e) => setAssignKeyword(e.target.value)}
          />
        </div>
        <Table
          rowKey="id"
          size="small"
          loading={assignLoading}
          dataSource={candidateUsers.filter((u: any) => {
            const kw = assignKeyword.trim().toLowerCase();
            if (!kw) return true;
            return [u.display_name, u.username, u.email, u.employee_no].some((f) => f && f.toLowerCase().includes(kw));
          })}
          pagination={false}
          locale={{ emptyText: '暂无可选用户（已排除本部门成员）' }}
          rowSelection={{
            selectedRowKeys: selectedUserIds,
            onChange: (keys: React.Key[]) => setSelectedUserIds(keys as string[]),
          }}
          columns={[
            { title: '用户', key: 'user', render: (_: any, r: any) => (
              <Space>
                <UserOutlined style={{ color: '#8E8E9E' }} />
                <span>{r.display_name || r.username}</span>
                <Text type="secondary">@{r.username}</Text>
              </Space>
            ) },
            { title: '工号', dataIndex: 'employee_no', width: 100, render: (v: string) => v || '-' },
            { title: '角色', dataIndex: 'role', width: 110, render: (v: string) => <Tag>{ROLE_LABELS[v] || v}</Tag> },
          ]}
        />
      </Modal>
    </div>
  );
}
