'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Button, Typography, Tag, Space, Input, message, Descriptions, Spin, Modal, Image,
} from 'antd';
import {
  SafetyCertificateOutlined, CheckCircleTwoTone, ExclamationCircleTwoTone, ReloadOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi } from '@/services/api';
import { useAuthStore } from '@/stores';

const { Text, Title } = Typography;

type MfaStep = 'idle' | 'setup' | 'verify' | 'enabled';

export default function ProfilePage() {
  const router = useRouter();
  const { user, setUser } = useAuthStore();
  const [loading, setLoading] = useState(true);
  const [mfaEnabled, setMfaEnabled] = useState(false);
  // Task 15: 启用 MFA 流程状态
  const [mfaStep, setMfaStep] = useState<MfaStep>('idle');
  const [qrCode, setQrCode] = useState<string | null>(null);
  const [otpauthUri, setOtpauthUri] = useState<string>('');
  const [secret, setSecret] = useState<string>('');
  const [verifyCode, setVerifyCode] = useState('');
  const [actionLoading, setActionLoading] = useState(false);
  // 禁用 MFA
  const [disableModalOpen, setDisableModalOpen] = useState(false);
  const [disableCode, setDisableCode] = useState('');

  const loadMfaStatus = async () => {
    setLoading(true);
    try {
      const res = await authApi.mfaStatus();
      const enabled = !!res.data?.data?.mfa_enabled;
      setMfaEnabled(enabled);
      setMfaStep(enabled ? 'enabled' : 'idle');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载 MFA 状态失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
    if (!token) {
      router.push('/login');
      return;
    }
    if (!user) {
      authApi.getMe().then((res) => setUser(res.data.data)).catch(() => router.push('/login'));
    }
    loadMfaStatus();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // Task 15: 启用 MFA 第一步 - 调用 /auth/mfa/setup 生成二维码
  const startMfaSetup = async () => {
    setActionLoading(true);
    try {
      const res = await authApi.mfaSetup();
      const data = res.data?.data || {};
      setQrCode(data.qr_code || null);
      setOtpauthUri(data.otpauth_uri || '');
      setSecret(data.secret || '');
      setVerifyCode('');
      setMfaStep('setup');
      message.success('已生成二维码, 请用 Authenticator 扫码');
    } catch (err: any) {
      message.error(err.response?.data?.detail || 'MFA 初始化失败');
    } finally {
      setActionLoading(false);
    }
  };

  // Task 15: 启用 MFA 第二步 - 验证 6 位码
  const verifyMfaCode = async () => {
    if (verifyCode.length !== 6) {
      message.warning('请输入 6 位验证码');
      return;
    }
    setActionLoading(true);
    try {
      await authApi.mfaVerify(verifyCode);
      setMfaEnabled(true);
      setMfaStep('enabled');
      setQrCode(null);
      setOtpauthUri('');
      setSecret('');
      setVerifyCode('');
      message.success('MFA 已成功启用');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '验证码不正确');
    } finally {
      setActionLoading(false);
    }
  };

  const cancelSetup = () => {
    setMfaStep('idle');
    setQrCode(null);
    setOtpauthUri('');
    setSecret('');
    setVerifyCode('');
  };

  // Task 15: 禁用 MFA
  const openDisableModal = () => {
    setDisableCode('');
    setDisableModalOpen(true);
  };

  const confirmDisableMfa = async () => {
    if (disableCode.length !== 6) {
      message.warning('请输入 6 位验证码');
      return;
    }
    setActionLoading(true);
    try {
      await authApi.mfaDisable(disableCode);
      setMfaEnabled(false);
      setMfaStep('idle');
      setDisableModalOpen(false);
      setDisableCode('');
      message.success('MFA 已禁用');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '验证码不正确, 禁用失败');
    } finally {
      setActionLoading(false);
    }
  };

  return (
    <div style={{ maxWidth: 720, margin: '0 auto' }}>
      <Title level={3}>个人设置</Title>

      {/* 基本信息卡片 */}
      <Card title="基本信息" style={{ marginBottom: 16 }}>
        <Descriptions column={1}>
          <Descriptions.Item label="用户名">{user?.username || '-'}</Descriptions.Item>
          <Descriptions.Item label="姓名">{user?.display_name || '-'}</Descriptions.Item>
          <Descriptions.Item label="邮箱">{user?.email || '-'}</Descriptions.Item>
          <Descriptions.Item label="角色">{user?.role || '-'}</Descriptions.Item>
        </Descriptions>
      </Card>

      {/* Task 15: MFA 多因子认证管理卡片 */}
      <Card
        title={
          <Space>
            <SafetyCertificateOutlined />
            <span>多因子认证 (MFA)</span>
          </Space>
        }
        extra={
          <Button size="small" icon={<ReloadOutlined />} onClick={loadMfaStatus} loading={loading}>
            刷新
          </Button>
        }
      >
        <Spin spinning={loading}>
          {/* 状态展示 */}
          <div style={{ marginBottom: 16 }}>
            {mfaEnabled ? (
              <Space>
                <CheckCircleTwoTone twoToneColor="#52c41a" />
                <Text strong>MFA 已启用</Text>
                <Tag color="success">已开启二步验证</Tag>
              </Space>
            ) : (
              <Space>
                <ExclamationCircleTwoTone twoToneColor="#faad14" />
                <Text strong>MFA 未启用</Text>
                <Tag color="warning">建议开启以提升账号安全</Tag>
              </Space>
            )}
          </div>

          {/* idle: 未启用, 显示启用按钮 */}
          {mfaStep === 'idle' && !mfaEnabled && (
            <Button type="primary" onClick={startMfaSetup} loading={actionLoading}>
              启用 MFA
            </Button>
          )}

          {/* enabled: 已启用, 显示禁用按钮 */}
          {mfaStep === 'enabled' && mfaEnabled && (
            <Button danger onClick={openDisableModal} loading={actionLoading}>
              禁用 MFA
            </Button>
          )}

          {/* setup: 扫码步骤 */}
          {mfaStep === 'setup' && (
            <div>
              <Text type="secondary">1. 使用 Google Authenticator / Microsoft Authenticator 扫描下方二维码：</Text>
              <div style={{ textAlign: 'center', margin: '16px 0' }}>
                {qrCode ? (
                  <Image
                    src={qrCode}
                    alt="MFA 二维码"
                    width={220}
                    height={220}
                    placeholder
                  />
                ) : (
                  <Card size="small" style={{ display: 'inline-block', padding: 12 }}>
                    <Text type="secondary">无法生成二维码图片, 请手动添加密钥：</Text>
                    <div style={{ marginTop: 8 }}>
                      <Text code copyable>{secret}</Text>
                    </div>
                  </Card>
                )}
              </div>
              {secret && (
                <div style={{ marginBottom: 16 }}>
                  <Text type="secondary">或手动输入密钥：</Text>{' '}
                  <Text code copyable>{secret}</Text>
                </div>
              )}
              <Text type="secondary">2. 输入 Authenticator 中显示的 6 位验证码完成绑定：</Text>
              <div style={{ textAlign: 'center', margin: '16px 0' }}>
                <Input.OTP
                  length={6}
                  value={verifyCode}
                  onChange={(val: string) => setVerifyCode(val)}
                  autoFocus
                  inputMode="numeric"
                />
              </div>
              <Space>
                <Button type="primary" onClick={verifyMfaCode} loading={actionLoading}>
                  验证并启用
                </Button>
                <Button onClick={cancelSetup} disabled={actionLoading}>
                  取消
                </Button>
              </Space>
            </div>
          )}
        </Spin>
      </Card>

      {/* 禁用 MFA 确认弹窗 */}
      <Modal
        title="禁用 MFA 确认"
        open={disableModalOpen}
        onOk={confirmDisableMfa}
        onCancel={() => setDisableModalOpen(false)}
        confirmLoading={actionLoading}
        okText="确认禁用"
        cancelText="取消"
        okButtonProps={{ danger: true }}
      >
        <Text>为安全起见, 请输入当前 Authenticator 中的 6 位验证码以确认禁用 MFA：</Text>
        <div style={{ textAlign: 'center', margin: '16px 0' }}>
          <Input.OTP
            length={6}
            value={disableCode}
            onChange={(val: string) => setDisableCode(val)}
            autoFocus
            inputMode="numeric"
          />
        </div>
      </Modal>
    </div>
  );
}
