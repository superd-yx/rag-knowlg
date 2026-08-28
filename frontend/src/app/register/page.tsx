'use client';
import React, { useState } from 'react';
import { Form, Input, Button, Card, message, Typography } from 'antd';
import { UserOutlined, LockOutlined, MailOutlined, IdcardOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi } from '@/services/api';
import BrandPanel from '@/components/common/BrandPanel';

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
        role: 'viewer',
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

  // v2 分屏注册：左品牌区 + 右表单区（对齐 register.html）
  return (
    <div style={{ display: 'flex', minHeight: '100vh', touchAction: 'manipulation' }}>
      <BrandPanel />
      <div style={{
        flex: 1,
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        background: 'var(--bg-canvas, #FAFAF8)',
        padding: 24,
      }}>
        <Card style={{ width: 440, boxShadow: 'var(--shadow-lg, 0 8px 24px rgba(0,0,0,0.08))', borderRadius: 12 }}>
          <div style={{ textAlign: 'center', marginBottom: 32 }}>
            <h1 style={{ fontSize: 24, fontWeight: 600, marginBottom: 4, color: 'var(--text-primary, #1A1A2E)' }}>
              注册账号
            </h1>
            <Text type="secondary">加入企业智能助手 Agent 系统</Text>
          </div>
          <Form name="register" onFinish={onFinish} size="large" layout="vertical">
            <Form.Item
              label="员工姓名"
              name="display_name"
            >
              <Input prefix={<IdcardOutlined />} placeholder="请输入员工姓名" autoComplete="name" />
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
            <Form.Item name="confirm" dependencies={['password']} rules={[
              { required: true, message: '请再次输入密码' },
              ({ getFieldValue }) => ({
                validator(_, value) {
                  if (!value || getFieldValue('password') === value) return Promise.resolve();
                  return Promise.reject(new Error('两次输入的密码不一致'));
                },
              }),
            ]}>
              <Input.Password prefix={<LockOutlined />} placeholder="确认密码…" autoComplete="new-password" />
            </Form.Item>
            <Form.Item name="invite_code">
              <Input prefix={<MailOutlined />} placeholder="邀请码（如有）" autoComplete="off" />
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
    </div>
  );
}