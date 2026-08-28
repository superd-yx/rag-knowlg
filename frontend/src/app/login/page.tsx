'use client';
import React, { useEffect, useState } from 'react';
import { Form, Input, Button, Card, message, Typography, Space, Divider } from 'antd';
import { UserOutlined, LockOutlined, SafetyOutlined, SyncOutlined, RobotOutlined, BookOutlined, ThunderboltOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi, setToken } from '@/services/api';
import { useAuthStore, useChatStore } from '@/stores';
import { showErrorMessage } from '@/utils/errorMessage';

const { Text } = Typography;

// v2 分屏登录左侧品牌区（对齐 register.html：主色纯色 + 网格光晕几何装饰 + Logo/标语/价值点/证言）
function BrandPanel({ version = 'v1.0.0' }: { version?: string }) {
  const features = [
    { icon: <BookOutlined />, title: '统一知识资产', desc: '文档、QA、结构化数据一处沉淀' },
    { icon: <ThunderboltOutlined />, title: '智能问答引擎', desc: 'RAG 检索增强，秒级定位答案' },
    { icon: <SafetyCertificateOutlined />, title: '企业级安全', desc: '密级管控、审批流转、审计追溯' },
  ];
  return (
    <div style={{
      position: 'relative',
      flex: '0 0 55%',
      display: 'flex',
      flexDirection: 'column',
      justifyContent: 'center',
      padding: 48,
      color: '#fff',
      background: 'var(--accent-primary, #2D3B5E)',
      overflowY: 'auto',
      overflowX: 'hidden',
    }}>
      {/* 装饰层：主色光晕 + 几何网格纹理 */}
      <div style={{
        position: 'absolute',
        inset: 0,
        pointerEvents: 'none',
        backgroundImage:
          'radial-gradient(circle at 120% -10%, rgba(91,118,178,0.42) 0%, rgba(45,59,94,0.12) 45%, transparent 70%),' +
          'linear-gradient(rgba(255,255,255,0.035) 1px, transparent 1px),' +
          'linear-gradient(90deg, rgba(255,255,255,0.035) 1px, transparent 1px)',
        backgroundSize: 'auto, 40px 40px, 40px 40px',
        backgroundRepeat: 'no-repeat, repeat, repeat',
      }} />
      {/* 几何图形装饰 */}
      <svg
        viewBox="0 0 800 600"
        fill="none"
        xmlns="http://www.w3.org/2000/svg"
        aria-hidden="true"
        style={{ position: 'absolute', top: 0, left: 0, width: '100%', height: '100%', opacity: 0.6, pointerEvents: 'none' }}
      >
        <circle cx="720" cy="80" r="180" fill="rgba(255,255,255,0.05)" />
        <circle cx="60" cy="560" r="140" fill="rgba(255,255,255,0.04)" />
        <path d="M-40 420 L160 300 L360 420 L160 540 Z" fill="rgba(255,255,255,0.03)" />
        <path d="M620 520 L740 440 L860 520 L740 600 Z" fill="rgba(255,255,255,0.05)" />
        <circle cx="640" cy="330" r="6" fill="rgba(255,255,255,0.25)" />
        <circle cx="120" cy="180" r="4" fill="rgba(255,255,255,0.2)" />
      </svg>

      {/* 品牌内容 */}
      <div style={{ position: 'relative', zIndex: 1, maxWidth: 520 }}>
        {/* 品牌标识 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 40 }}>
          <span style={{
            width: 28,
            height: 28,
            display: 'inline-flex',
            alignItems: 'center',
            justifyContent: 'center',
            borderRadius: 8,
            background: 'var(--accent-primary, #2D3B5E)',
            color: '#fff',
            boxShadow: '0 0 0 1px rgba(255,255,255,0.10), 0 6px 16px rgba(45,59,94,0.45)',
          }}>
            <RobotOutlined style={{ fontSize: 16 }} />
          </span>
          <span style={{ fontFamily: 'var(--font-display, Georgia, serif)', fontSize: 18, fontWeight: 600, color: '#fff', letterSpacing: '0.01em' }}>
            企业智能助手
          </span>
        </div>

        {/* 品牌标语 */}
        <h1 style={{
          fontFamily: 'var(--font-display, Georgia, serif)',
          fontSize: 36,
          fontWeight: 600,
          lineHeight: 1.2,
          color: '#fff',
          letterSpacing: '0.01em',
          marginBottom: 14,
        }}>
          让知识流动起来
        </h1>
        <p style={{ fontSize: 14, color: 'rgba(255,255,255,0.6)', lineHeight: 1.65, maxWidth: 460, marginBottom: 36 }}>
          基于 RAG 技术的企业级智能知识管理与问答平台，为团队构建统一、安全、可检索的协作底座。
        </p>

        {/* 产品价值点 */}
        <ul style={{ listStyle: 'none', display: 'flex', flexDirection: 'column', gap: 18, margin: 0, padding: 0, marginBottom: 40 }}>
          {features.map((f) => (
            <li key={f.title} style={{ display: 'flex', alignItems: 'flex-start', gap: 14 }}>
              <span style={{
                width: 36,
                height: 36,
                borderRadius: 8,
                background: 'rgba(255,255,255,0.08)',
                border: '1px solid rgba(255,255,255,0.06)',
                display: 'inline-flex',
                alignItems: 'center',
                justifyContent: 'center',
                flexShrink: 0,
                color: 'rgba(255,255,255,0.92)',
              }}>
                {f.icon}
              </span>
              <span>
                <div style={{ fontSize: 15, fontWeight: 600, color: 'rgba(255,255,255,0.95)', marginBottom: 2, lineHeight: 1.4 }}>{f.title}</div>
                <div style={{ fontSize: 13, color: 'rgba(255,255,255,0.55)', lineHeight: 1.5 }}>{f.desc}</div>
              </span>
            </li>
          ))}
        </ul>

        {/* 客户证言 */}
        <div style={{
          background: 'rgba(255,255,255,0.07)',
          border: '1px solid rgba(255,255,255,0.10)',
          borderRadius: 16,
          padding: '20px 22px',
          maxWidth: 460,
        }}>
          <p style={{ fontSize: 14, lineHeight: 1.7, color: 'rgba(255,255,255,0.9)', marginBottom: 14 }}>
            「接入平台三个月，团队文档检索效率提升 60%，跨部门协作显著提速，数据资产终于被真正用起来了。」
          </p>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <span style={{
              width: 36,
              height: 36,
              borderRadius: '50%',
              background: 'var(--accent-gold, #C9A34E)',
              color: '#fff',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
              fontSize: 15,
              fontWeight: 600,
              flexShrink: 0,
            }}>李</span>
            <span>
              <div style={{ fontSize: 15, fontWeight: 600, color: 'rgba(255,255,255,0.95)', lineHeight: 1.3 }}>李远航</div>
              <div style={{ fontSize: 12, color: 'rgba(255,255,255,0.5)', lineHeight: 1.4 }}>某制造集团 CIO · 数字化中心</div>
            </span>
          </div>
        </div>
      </div>

      {/* 底部版本与版权 */}
      <div style={{
        position: 'absolute',
        bottom: 24,
        left: 48,
        right: 48,
        zIndex: 1,
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        fontSize: 12,
        color: 'rgba(255,255,255,0.42)',
        letterSpacing: '0.08em',
      }}>
        <span style={{ fontFamily: 'var(--font-mono, monospace)' }}>版本 {version}</span>
        <span>© 2026 企业智能助手</span>
      </div>
    </div>
  );
}

export default function LoginPage() {
  const [loading, setLoading] = useState(false);
  const [authType, setAuthType] = useState<'local' | 'ldap'>('local');
  // 版本号（读取系统基础配置版本，随发布实时更新）
  const [appVersion, setAppVersion] = useState('v1.0.0');
  // Task 16: SSO 配置 (是否显示 SSO 登录按钮)
  const [ssoEnabled, setSsoEnabled] = useState(false);
  // Task 15: MFA 二步验证状态
  const [mfaRequired, setMfaRequired] = useState(false);
  const [mfaToken, setMfaToken] = useState('');
  const [mfaCode, setMfaCode] = useState('');
  const [mfaUsername, setMfaUsername] = useState('');
  const router = useRouter();
  const setUser = useAuthStore((s) => s.setUser);

  // Task 16: 启动时查询 SSO 是否启用 + 读取基础配置版本号（登录页展示）
  useEffect(() => {
    authApi.ssoConfig().then((res) => {
      setSsoEnabled(!!res.data?.data?.enabled);
    }).catch(() => {
      // 查询失败默认不显示 SSO 按钮
    });
    authApi.appInfo().then((res) => {
      const v = res.data?.data?.version;
      if (v) setAppVersion(v);
    }).catch(() => {
      // 读取失败保留默认版本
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
        display: 'flex',
        minHeight: '100vh',
        touchAction: 'manipulation',
      }}>
        <BrandPanel version={appVersion} />
        <div style={{
          flex: '0 0 45%',
          minWidth: 0,
          overflow: 'auto',
          display: 'flex',
          justifyContent: 'center',
          alignItems: 'center',
          background: 'var(--bg-canvas, #FAFAF8)',
        }}>
          <Card style={{ width: 420, boxShadow: 'var(--shadow-lg, 0 8px 24px rgba(0,0,0,0.08))', borderRadius: 12 }}>
            <div style={{ textAlign: 'center', marginBottom: 24 }}>
              <SafetyOutlined style={{ fontSize: 40, color: 'var(--accent-primary, #2D3B5E)' }} />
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
      </div>
    );
  }

  return (
    <div style={{
      display: 'flex',
      minHeight: '100vh',
      touchAction: 'manipulation',
    }}>
      <BrandPanel version={appVersion} />
      <div style={{
        flex: 1,
        display: 'flex',
        justifyContent: 'center',
        alignItems: 'center',
        background: 'var(--bg-canvas, #FAFAF8)',
      }}>
        <Card style={{ width: 420, boxShadow: 'var(--shadow-lg, 0 8px 24px rgba(0,0,0,0.08))', borderRadius: 12 }}>
          <div style={{ textAlign: 'center', marginBottom: 32 }}>
            <h1 style={{ fontSize: 24, fontWeight: 600, marginBottom: 4, color: 'var(--text-primary, #1A1A2E)' }}>企业智能助手</h1>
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
    </div>
  );
}
