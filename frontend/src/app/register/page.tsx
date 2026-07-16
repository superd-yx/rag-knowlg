'use client';
import React, { useState } from 'react';
import { Form, Input, Button, Card, message, Typography, Select } from 'antd';
import { UserOutlined, LockOutlined, MailOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi } from '@/services/api';

const { Text } = Typography;

export default function RegisterPage() {
  const [loading, setLoading] = useState(false);
  const router = useRouter();

  const onFinish = async (values: any) => {
    setLoading(true);
    try {
      await authApi.register({
        username: values.username,
        password: values.password,
        email: values.email,
        role: values.role,
        display_name: values.display_name,
      });
      message.success('注册成功，请登录');
      router.push('/login');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '注册失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <div style={{
      minHeight: '100vh',
      display: 'flex',
      justifyContent: 'center',
      alignItems: 'center',
      background: 'linear-gradient(135deg, #667eea 0%, #764ba2 100%)',
      touchAction: 'manipulation',
    }}>
      <Card style={{ width: 420, boxShadow: '0 8px 24px rgba(0,0,0,0.15)' }}>
        <div style={{ textAlign: 'center', marginBottom: 32 }}>
          <h1 style={{ fontSize: 24, fontWeight: 600, marginBottom: 4 }}>注册账号</h1>
          <Text type="secondary">制造业知识库 Agent 系统</Text>
        </div>
        <Form name="register" onFinish={onFinish} size="large">
          <Form.Item
            label="员工姓名"
            name="display_name"
          >
            <Input placeholder="请输入员工姓名" autoComplete="name" />
          </Form.Item>
          <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
            <Input prefix={<UserOutlined />} placeholder="用户名…" autoComplete="username" />
          </Form.Item>
          <Form.Item name="email" rules={[{ type: 'email', message: '请输入有效邮箱' }]}>
            <Input prefix={<MailOutlined />} placeholder="邮箱（选填）…" type="email" autoComplete="email" />
          </Form.Item>
          <Form.Item name="password" rules={[{ required: true, min: 6, message: '密码至少6位' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="密码…" autoComplete="new-password" />
          </Form.Item>
          <Form.Item name="role" initialValue="viewer">
            <Select
              options={[
                { label: '查看者', value: 'viewer' },
                { label: '编辑者', value: 'editor' },
              ]}
              placeholder="选择角色…"
            />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={loading} block>
              注册
            </Button>
          </Form.Item>
          <div style={{ textAlign: 'center' }}>
            <Button type="link" onClick={() => router.push('/login')}>已有账号？去登录</Button>
          </div>
        </Form>
      </Card>
    </div>
  );
}