'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Button, Typography, Tag, Space, Input, Form, message, Spin, Modal, Image, Upload, Avatar,
  Table, Popconfirm, Divider,
} from 'antd';
import {
  SafetyCertificateOutlined, CheckCircleTwoTone, ExclamationCircleTwoTone, ReloadOutlined,
  UserOutlined, BellOutlined, SlidersOutlined, UploadOutlined, SaveOutlined, UndoOutlined,
  DesktopOutlined, LaptopOutlined, MobileOutlined, TabletOutlined, LogoutOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { authApi } from '@/services/api';
import { useAuthStore } from '@/stores';

const { Text, Title } = Typography;

type MfaStep = 'idle' | 'setup' | 'verify' | 'enabled';

// v2 个人中心左侧导航（对齐 profile.html：资料/安全/通知/偏好）
const NAV_ITEMS = [
  { key: 'profile', label: '个人资料', icon: <UserOutlined /> },
  { key: 'security', label: '安全设置', icon: <SafetyCertificateOutlined /> },
  { key: 'notifications', label: '通知偏好', icon: <BellOutlined /> },
  { key: 'preferences', label: '我的偏好', icon: <SlidersOutlined /> },
];

export default function ProfilePage() {
  const router = useRouter();
  const { user, setUser } = useAuthStore();
  const [activeNav, setActiveNav] = useState('profile');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [avatarUrl, setAvatarUrl] = useState<string>('');
  const [avatarVersion, setAvatarVersion] = useState(0);
  const avatarDisplaySrc = avatarUrl
    ? `${avatarUrl}${avatarUrl.includes('?') ? '&' : '?'}v=${avatarVersion}`
    : undefined;
  const [form] = Form.useForm();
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

  // 安全设置：设备会话管理
  const [sessions, setSessions] = useState<any[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [revokingId, setRevokingId] = useState<string | null>(null);

  const loadSessions = async () => {
    setSessionsLoading(true);
    try {
      const res = await authApi.listMySessions();
      setSessions(res.data?.data || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载设备会话失败');
    } finally {
      setSessionsLoading(false);
    }
  };

  const handleRevokeSession = async (session: any) => {
    setRevokingId(session.id);
    try {
      await authApi.revokeSession(session.id);
      message.success('该设备已下线');
      loadSessions();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '下线失败');
    } finally {
      setRevokingId(null);
    }
  };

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
    } else {
      form.setFieldsValue({
        username: user.username,
        display_name: user.display_name,
        email: user.email,
        employee_no: user.employee_no,
        department: user.department,
        phone: user.phone,
        position: user.position,
      });
      setAvatarUrl(user.avatar || '');
    }
    loadMfaStatus();
    loadSessions();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // v2 头像上传（PNG/JPG，对齐 profile.html）
  const beforeUpload = async (file: File) => {
    const isImage = file.type === 'image/png' || file.type === 'image/jpeg';
    if (!isImage) {
      message.error('仅支持 PNG / JPG 图片');
      return Upload.LIST_IGNORE;
    }
    try {
      const res = await authApi.uploadAvatar(file);
      const url = res.data?.data?.avatar || res.data?.data?.avatar_url || '';
      setAvatarUrl(url);
      setAvatarVersion((v) => v + 1); // 同名文件缓存击穿，上传后立即刷新
      if (user) setUser({ ...user, avatar: url || user.avatar });
      message.success('头像已更新');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '头像上传失败');
    }
    return false; // 不自动上传，预览用
  };

  // v2 保存基本信息（对齐 profile.html 保存/重置）
  const onSave = async (values: any) => {
    setSaving(true);
    try {
      await authApi.updateProfile({
        display_name: values.display_name,
        email: values.email,
        phone: values.phone,
        department: values.department,
        position: values.position,
      });
      message.success('资料已保存');
      if (user) setUser({ ...user, display_name: values.display_name, email: values.email, phone: values.phone, department: values.department, position: values.position });
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const onReset = () => {
    form.setFieldsValue({
      username: user?.username,
      display_name: user?.display_name,
      email: user?.email,
      employee_no: user?.employee_no,
      department: user?.department,
      phone: user?.phone,
      position: user?.position,
    });
    setAvatarUrl(user?.avatar || '');
  };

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
    <div style={{ display: 'flex', gap: 24, maxWidth: 1080, margin: '0 auto', alignItems: 'flex-start' }}>
      {/* 左侧个人导航（对齐 profile.html） */}
      <Card style={{ width: 220, flexShrink: 0 }}>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', padding: '8px 0 16px', borderBottom: '1px solid var(--border-color, #F0EFEC)' }}>
          <Avatar size={64} src={avatarUrl || null} icon={!avatarUrl ? <UserOutlined /> : undefined}
            style={{ background: 'var(--accent-primary, #2D3B5E)' }} />
          <Text strong style={{ marginTop: 8 }}>{user?.display_name || user?.username || '-'}</Text>
          <Text type="secondary" style={{ fontSize: 12 }}>{user?.email || ''}</Text>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginTop: 12 }}>
          {NAV_ITEMS.map(({ key, label, icon }) => (
            <Button
              key={key}
              type="text"
              block
              style={{
                textAlign: 'left',
                borderRadius: 8,
                ...(activeNav === key ? {
                  background: 'var(--accent-primary, #2D3B5E)',
                  color: '#fff',
                } : {}),
              }}
              icon={icon}
              onClick={() => setActiveNav(key)}
            >
              {label}
            </Button>
          ))}
        </div>
      </Card>

      {/* 右侧内容面板 */}
      <div style={{ flex: 1, minWidth: 0 }}>
        {/* 个人资料 */}
        {activeNav === 'profile' && (
          <>
            <Title level={3}>个人资料</Title>
            <Card title={(
              <Space>
                <UserOutlined />
                <span>基本信息</span>
              </Space>
            )} style={{ marginBottom: 16 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 16, marginBottom: 24 }}>
                <Avatar size={72} src={avatarDisplaySrc} icon={!avatarUrl ? <UserOutlined /> : undefined}
                  style={{ background: 'var(--accent-primary, #2D3B5E)' }} />
                <Upload showUploadList={false} beforeUpload={beforeUpload} accept="image/png,image/jpeg">
                  <Button icon={<UploadOutlined />}>上传头像</Button>
                </Upload>
              </div>
              <Form form={form} layout="vertical" onFinish={onSave}>
                <Form.Item label="用户名" name="username">
                  <Input prefix={<UserOutlined />} disabled />
                </Form.Item>
                <Form.Item label="员工姓名" name="display_name" rules={[{ required: true, message: '请输入姓名' }]}>
                  <Input placeholder="请输入员工姓名" autoComplete="name" />
                </Form.Item>
                <Form.Item label="邮箱" name="email" rules={[{ type: 'email', message: '请输入有效邮箱' }]}>
                  <Input placeholder="邮箱…" autoComplete="email" />
                </Form.Item>
                <Form.Item label="工号" name="employee_no">
                  <Input placeholder="工号…" disabled />
                </Form.Item>
                <Form.Item label="手机号" name="phone" rules={[{ pattern: /^1[3-9]\d{9}$/, message: '请输入 11 位大陆手机号' }]}>
                  <Input placeholder="手机号…" maxLength={11} autoComplete="tel" />
                </Form.Item>
                <Form.Item label="部门" name="department" rules={[{ required: true, message: '请输入部门' }]}>
                  <Input placeholder="所属部门…" />
                </Form.Item>
                <Form.Item label="职位" name="position" rules={[{ required: true, message: '请输入职位' }]}>
                  <Input placeholder="职位…" />
                </Form.Item>
                <Space>
                  <Button type="primary" htmlType="submit" icon={<SaveOutlined />} loading={saving}>
                    保存
                  </Button>
                  <Button icon={<UndoOutlined />} onClick={onReset}>重置</Button>
                </Space>
              </Form>
            </Card>
          </>
        )}

        {/* 安全设置：复用 MFA 流程 */}
        {activeNav === 'security' && (
          <>
            <Title level={3}>安全设置</Title>
            <Card
              title={(
                <Space>
                  <SafetyCertificateOutlined />
                  <span>多因子认证 (MFA)</span>
                </Space>
              )}
              extra={
                <Button size="small" icon={<ReloadOutlined />} onClick={loadMfaStatus} loading={loading}>
                  刷新
                </Button>
              }
            >
              <Spin spinning={loading}>
                <div style={{ marginBottom: 16 }}>
                  {mfaEnabled ? (
                    <Space>
                      <CheckCircleTwoTone twoToneColor="#52c41a" />
                      <Text strong>MFA 已启用</Text>
                      <Tag color="#2D6A4F">已开启二步验证</Tag>
                    </Space>
                  ) : (
                    <Space>
                      <ExclamationCircleTwoTone twoToneColor="#faad14" />
                      <Text strong>MFA 未启用</Text>
                      <Tag color="#B7791F">建议开启以提升账号安全</Tag>
                    </Space>
                  )}
                </div>

                {mfaStep === 'idle' && !mfaEnabled && (
                  <Button type="primary" onClick={startMfaSetup} loading={actionLoading}>
                    启用 MFA
                  </Button>
                )}

                {mfaStep === 'enabled' && mfaEnabled && (
                  <Button danger onClick={openDisableModal} loading={actionLoading}>
                    禁用 MFA
                  </Button>
                )}

                {mfaStep === 'setup' && (
                  <div>
                    <Text type="secondary">1. 使用 Google Authenticator / Microsoft Authenticator 扫描下方二维码：</Text>
                    <div style={{ textAlign: 'center', margin: '16px 0' }}>
                      {qrCode ? (
                        <Image src={qrCode} alt="MFA 二维码" width={220} height={220} placeholder />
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
                      <Input.OTP length={6} value={verifyCode} onChange={(val: string) => setVerifyCode(val)} autoFocus inputMode="numeric" />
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

            {/* 安全设置：设备会话管理（当前用户所有登录设备） */}
            <Card
              title={(
                <Space>
                  <DesktopOutlined />
                  <span>登录设备</span>
                  {sessions.length > 0 && <Tag color="blue">{sessions.length}</Tag>}
                </Space>
              )}
              style={{ marginTop: 16 }}
              extra={
                <Space>
                  {sessions.some((s) => !s.is_current) && (
                    <Tag color="volcano">存在其他设备登录，请注意检查</Tag>
                  )}
                  <Button size="small" icon={<ReloadOutlined />} onClick={loadSessions} loading={sessionsLoading}>
                    刷新
                  </Button>
                </Space>
              }
            >
              <Spin spinning={sessionsLoading}>
                {sessions.length === 0 ? (
                  <Text type="secondary">暂无设备会话记录。</Text>
                ) : (
                  <Table
                    rowKey="id"
                    dataSource={sessions}
                    pagination={false}
                    size="middle"
                    columns={[
                      {
                        title: '设备',
                        dataIndex: 'device_name',
                        width: 220,
                        render: (v: string, row: any) => {
                          const ua = (row.user_agent || '').toLowerCase();
                          let icon = <LaptopOutlined />;
                          if (ua.includes('iphone') || ua.includes('android') || ua.includes('mobile')) {
                            icon = <MobileOutlined />;
                          } else if (ua.includes('ipad') || ua.includes('tablet')) {
                            icon = <TabletOutlined />;
                          }
                          return (
                            <Space>
                              {icon}
                              <Text>
                                {v || '未知设备'}
                                {row.is_current && <Tag color="green" style={{ marginLeft: 6 }}>当前设备</Tag>}
                              </Text>
                            </Space>
                          );
                        },
                      },
                      {
                        title: 'IP / 位置',
                        dataIndex: 'ip_address',
                        width: 180,
                        render: (v: string, row: any) => (
                          <Space direction="vertical" size={0}>
                            <Text>{v || '未知 IP'}</Text>
                            <Text type="secondary" style={{ fontSize: 12 }}>
                              {row.user_agent ? (row.user_agent.length > 40 ? `${row.user_agent.slice(0, 40)}…` : row.user_agent) : ''}
                            </Text>
                          </Space>
                        ),
                      },
                      {
                        title: '最近活跃',
                        dataIndex: 'last_active_at',
                        width: 200,
                        render: (v: string) => (v ? new Date(v).toLocaleString() : '-'),
                      },
                      {
                        title: '状态',
                        dataIndex: 'is_revoked',
                        width: 90,
                        render: (v: boolean) => (
                          <Tag color={v ? 'default' : 'green'}>{v ? '已下线' : '在线'}</Tag>
                        ),
                      },
                      {
                        title: '操作',
                        key: 'action',
                        width: 110,
                        render: (_: any, row: any) =>
                          row.is_current ? (
                            <Text type="secondary">当前登录</Text>
                          ) : (
                          <Popconfirm
                            title="确定将该设备下线？"
                            onConfirm={() => handleRevokeSession(row)}
                            okText="确认下线"
                            cancelText="取消"
                          >
                            <Button
                              size="small"
                              danger
                              icon={<LogoutOutlined />}
                              loading={revokingId === row.id}
                            >
                              下线
                            </Button>
                          </Popconfirm>
                        ),
                      },
                    ]}
                  />
                )}
              </Spin>
            </Card>
          </>
        )}

        {/* 通知偏好 / 我的偏好 占位（对齐 profile.html 导航） */}
        {activeNav === 'notifications' && (
          <>
            <Title level={3}>通知偏好</Title>
            <Card title="通知偏好">
              <Text type="secondary">配置通知渠道（站内 / 邮件 / 消息推送）敬请期待。</Text>
            </Card>
          </>
        )}
        {activeNav === 'preferences' && (
          <>
            <Title level={3}>我的偏好</Title>
            <Card title="我的偏好">
              <Text type="secondary">个性化偏好设置（语言 / 时区 / 界面密度）敬请期待。</Text>
            </Card>
          </>
        )}
      </div>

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
          <Input.OTP length={6} value={disableCode} onChange={(val: string) => setDisableCode(val)} autoFocus inputMode="numeric" />
        </div>
      </Modal>
    </div>
  );
}
