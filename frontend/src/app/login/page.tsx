'use client';
import React, { useEffect, useState } from 'react';
import { Form, Input, Button, Card, message, Typography, Space, Divider } from 'antd';
import { UserOutlined, LockOutlined, SafetyOutlined, SyncOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi, setToken } from '@/services/api';
import { useAuthStore, useChatStore } from '@/stores';
import { showErrorMessage } from '@/utils/errorMessage';

const { Text } = Typography;

export default function LoginPage() {
  const [loading, setLoading] = useState(false);
  const [authType, setAuthType] = useState<'local' | 'ldap'>('local');
  // Task 16: SSO 配置 (是否显示 SSO 登录按钮)
  const [ssoEnabled, setSsoEnabled] = useState(false);
  // Task 15: MFA 二步验证状态
  const [mfaRequired, setMfaRequired] = useState(false);
  const [mfaToken, setMfaToken] = useState('');
  const [mfaCode, setMfaCode] = useState('');
  const [mfaUsername, setMfaUsername] = useState('');
  const router = useRouter();
  const setUser = useAuthStore((s) => s.setUser);

  // Task 16: 启动时查询 SSO 是否启用
  useEffect(() => {
    authApi.ssoConfig().then((res) => {
      setSsoEnabled(!!res.data?.data?.enabled);
    }).catch(() => {
      // 查询失败默认不显示 SSO 按钮
    });
  }, []);

  const finishLogin = (data: any) => {
    const { access_token, refresh_token, user } = data;
    setToken(access_token);
    localStorage.setItem('refresh_token', refresh_token);
    setUser(user);
    // 新登录：清空上一个账号遗留的租户选择缓存，避免过期 current_tenant_id 使后续请求全部 400
    useAuthStore.getState().setCurrentTenantId(null);
    useChatStore.getState().reset(); // 新账号登录：清空上一个账号的聊天会话/消息/输入，回到智能对话欢迎页
    message.success('登录成功');
    router.push('/chat');
  };

  const onFinish = async (values: { username: string; password: string }) => {
    setLoading(true);
    try {
      const res = await authApi.login(values.username, values.password, authType);
      const data = res.data?.data || {};
      // Task 15: 后端要求 MFA 二步验证
      if (data.mfa_required) {
        setMfaToken(data.mfa_token);
        setMfaUsername(data.username || values.username);
        setMfaRequired(true);
        setMfaCode('');
        message.info('请输入 Authenticator 中的 6 位验证码');
        return;
      }
      finishLogin(data);
    } catch (err: any) {
      showErrorMessage(err, '登录失败');
    } finally {
      setLoading(false);
    }
  };

  // Task 15: 提交 MFA 验证码完成登录
  const onMfaSubmit = async () => {
    if (mfaCode.length !== 6) {
      message.warning('请输入 6 位验证码');
      return;
    }
    setLoading(true);
    try {
      const res = await authApi.loginWithMfa(mfaToken, mfaCode);
      const data = res.data?.data || {};
      setMfaRequired(false);
      setMfaToken('');
      setMfaCode('');
      finishLogin(data);
    } catch (err: any) {
      showErrorMessage(err, 'MFA 验证失败');
    } finally {
      setLoading(false);
    }
  };

  // Task 16: 跳转 SSO IdP
  const onSsoLogin = () => {
    // 后端 /auth/sso/{provider} 会 302 重定向到 IdP, 这里直接跳转
    window.location.href = authApi.ssoLoginUrl('saml');
  };

  // ===== Task 15: MFA 验证步骤 =====
  if (mfaRequired) {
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
          <div style={{ textAlign: 'center', marginBottom: 24 }}>
            <SafetyOutlined style={{ fontSize: 40, color: '#1677ff' }} />
            <h1 style={{ fontSize: 22, fontWeight: 600, marginTop: 12, marginBottom: 4 }}>多因子验证</h1>
            <Text type="secondary">用户 {mfaUsername} 已启用 MFA, 请输入 Authenticator 中的 6 位验证码</Text>
          </div>
          <div style={{ textAlign: 'center', marginBottom: 24 }}>
            <Input.OTP
              length={6}
              value={mfaCode}
              onChange={(val: string) => setMfaCode(val)}
              autoFocus
              inputMode="numeric"
            />
          </div>
          <Space direction="vertical" style={{ width: '100%' }}>
            <Button type="primary" block loading={loading} onClick={onMfaSubmit}>
              验证并登录
            </Button>
            <Button
              block
              onClick={() => {
                setMfaRequired(false);
                setMfaToken('');
                setMfaCode('');
              }}
            >
              返回登录
            </Button>
          </Space>
        </Card>
      </div>
    );
  }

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
          <h1 style={{ fontSize: 24, fontWeight: 600, marginBottom: 4 }}>企业智能助手</h1>
          <Text type="secondary">智能知识管理 Agent 系统</Text>
        </div>
        <Form name="login" onFinish={onFinish} size="large" initialValues={{}}>
          <Form.Item name="username" rules={[{ required: true, message: '请输入用户名' }]}>
            <Input prefix={<UserOutlined />} placeholder="用户名…" autoComplete="username" />
          </Form.Item>
          <Form.Item name="password" rules={[{ required: true, message: '请输入密码' }]}>
            <Input.Password prefix={<LockOutlined />} placeholder="密码…" autoComplete="current-password" />
          </Form.Item>
          <Form.Item>
            <Button type="primary" htmlType="submit" loading={loading} block>
              {authType === 'ldap' ? '域账号登录' : '登录'}
            </Button>
          </Form.Item>
        </Form>

        {/* Task 17: 本地 / 域账号 登录方式切换 */}
        <div style={{ textAlign: 'center', marginBottom: 8 }}>
          <Button
            type="link"
            size="small"
            icon={<SyncOutlined />}
            onClick={() => {
              setAuthType((prev) => (prev === 'local' ? 'ldap' : 'local'));
              message.info(authType === 'local' ? '已切换到域账号登录' : '已切换到本地账号登录');
            }}
          >
            {authType === 'local' ? '使用域账号登录' : '使用本地账号登录'}
          </Button>
        </div>

        {ssoEnabled && (
          <>
            <Divider plain style={{ margin: '12px 0' }}>或</Divider>
            {/* Task 16: SSO 单点登录按钮 */}
            <Button block size="large" onClick={onSsoLogin}>
              SSO 单点登录
            </Button>
          </>
        )}

        {authType === 'local' && (
          <div style={{ textAlign: 'center', marginTop: 8 }}>
            <Button type="link" onClick={() => router.push('/register')}>注册账号</Button>
          </div>
        )}
      </Card>
    </div>
  );
}
