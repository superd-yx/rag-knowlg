'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message, Tabs } from 'antd';
import { PlusOutlined, DeleteOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';
import { User } from '@/types';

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
    } catch {}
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
    { title: '邮箱', dataIndex: 'email', key: 'email' },
    { title: '角色', dataIndex: 'role', key: 'role',
      render: (r: string) => <Tag>{r}</Tag> },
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
    { title: '角色', dataIndex: 'role', key: 'role' },
    { title: '权限', dataIndex: 'permissions', key: 'permissions',
      render: (perms: string[]) => (
        <Space wrap>{perms.map((p) => <Tag key={p}>{p}</Tag>)}</Space>
      ),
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
      </Tabs>

      <Modal title="添加用户" open={createModalOpen} onOk={handleCreateUser} onCancel={() => setCreateModalOpen(false)} styles={{ body: { overscrollBehavior: 'contain' } }}>
        <Form form={form} layout="vertical">
          <Form.Item name="username" label="用户名" rules={[{ required: true }]}>
            <Input />
          </Form.Item>
          <Form.Item name="email" label="邮箱">
            <Input type="email" />
          </Form.Item>
          <Form.Item name="password" label="密码" rules={[{ required: true, min: 6 }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item name="role" label="角色" initialValue="viewer">
            <Select options={roles.map((r) => ({ label: r.role, value: r.role }))} />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}