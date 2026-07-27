'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message, Tabs } from 'antd';
import { PlusOutlined, DeleteOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';
import { User } from '@/types';
import ChatConfigTab from '@/components/admin/ChatConfigTab';

// B6: 角色/权限中文映射（与后端 PERMISSION_LABELS / ROLE_LABELS 一致）
const ROLE_LABELS: Record<string, string> = {
  super_admin: '超级管理员',
  admin: '管理员',
  knowledge_manager: '知识管理员',
  approver: '审批人',
  editor: '编辑者',
  viewer: '只读用户',
  api_user: 'API用户',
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
};

export default function AdminPage() {
  const [users, setUsers] = useState<User[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [roles, setRoles] = useState<any[]>([]);
  const [form] = Form.useForm();

  useEffect(() => {
    loadUsers();
    loadRoles();
  }, []);

  const loadUsers = async () => {
    setLoading(true);
    try {
      const res = await adminApi.listUsers({ page_size: 100 });
      setUsers(res.data.data.items || []);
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

  const userColumns = [
    { title: '用户名', dataIndex: 'username', key: 'username' },
    {
      title: '工号',
      dataIndex: 'employee_no',
      key: 'employee_no',
      width: 120,
      render: (v: string, record: any) => v || record.username || '-',
    },
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    { title: '角色', dataIndex: 'role', key: 'role',
      render: (r: string) => <Tag>{ROLE_LABELS[r] || r}</Tag> },
    { title: '状态', dataIndex: 'status', key: 'status',
      render: (s: string) => <Tag color={s === 'active' ? 'green' : 'red'}>{s}</Tag> },
    { title: '最后登录', dataIndex: 'last_login_at', key: 'last_login_at',
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
    { title: '操作', key: 'actions',
      render: (_: any, record: User) => (
        <Button type="text" danger icon={<DeleteOutlined />} onClick={() => handleDeleteUser(record.id)} aria-label="删除" />
      ),
    },
  ];

  const roleColumns = [
    { title: '角色', dataIndex: 'role', key: 'role',
      render: (r: string, record: any) => <Tag color="blue">{record.role_label || ROLE_LABELS[r] || r}</Tag> },
    { title: '权限', key: 'permissions',
      render: (_: any, record: any) => {
        // 优先用后端返回的 permissions_label，否则本地映射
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
  ];

  return (
    <div>
      <Tabs defaultActiveKey="users">
        <Tabs.TabPane tab="用户管理" key="users">
          <Card extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>添加用户</Button>}>
            <Table columns={userColumns} dataSource={users} rowKey="id" loading={loading}
              pagination={{ pageSize: 20 }} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="角色权限" key="roles">
          <Card>
            <Table columns={roleColumns} dataSource={roles} rowKey="role" pagination={false} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="对话配置" key="chat-config">
          <ChatConfigTab />
        </Tabs.TabPane>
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
    </div>
  );
}