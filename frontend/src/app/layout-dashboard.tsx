'use client';
import React, { useEffect, useState } from 'react';
import { Layout, Menu, Button, Avatar, Dropdown, Typography, theme, Modal, Form, Input, Upload, Descriptions, message } from 'antd';
import {
  MessageOutlined, BookOutlined, AuditOutlined, DashboardOutlined,
  UserOutlined, SettingOutlined, LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined,
  KeyOutlined, UploadOutlined, SafetyCertificateOutlined, ControlOutlined,
  AppstoreOutlined, RobotOutlined,
} from '@ant-design/icons';
import { useRouter, usePathname } from 'next/navigation';
import { useAuthStore, useChatStore } from '@/stores';
import { clearToken, authApi } from '@/services/api';
import { showErrorMessage } from '@/utils/errorMessage';
import GlobalSearch from '@/components/common/GlobalSearch';
import NotificationCenter from '@/components/common/NotificationCenter';
import TenantSwitcher from '@/components/common/TenantSwitcher';

const { Header, Sider, Content } = Layout;
const { Text } = Typography;

const menuItems = [
  { key: '/chat', icon: <MessageOutlined />, label: '智能对话' },
  { key: '/knowledge', icon: <BookOutlined />, label: '知识管理' },
  { key: '/skill-market', icon: <AppstoreOutlined />, label: '技能市场' },
  { key: '/agent-market', icon: <RobotOutlined />, label: 'Agent 市场' },
  { key: '/approval', icon: <AuditOutlined />, label: '审批工作台' },
  { key: '/analytics', icon: <DashboardOutlined />, label: '数据看板' },
  { key: '/admin', icon: <SettingOutlined />, label: '系统管理' },
  { key: '/ops', icon: <ControlOutlined />, label: '运维管控' },
];

export default function DashboardLayout({ children, themeWrapper }: {
  children: React.ReactNode;
  themeWrapper?: (node: React.ReactNode) => React.ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [profileModalOpen, setProfileModalOpen] = useState(false);
  const [passwordModalOpen, setPasswordModalOpen] = useState(false);
  const router = useRouter();
  const pathname = usePathname();
  const { user, setUser, logout: storeLogout } = useAuthStore();
  const { token: themeToken } = theme.useToken();
  const [passwordForm] = Form.useForm();
  const [passwordLoading, setPasswordLoading] = useState(false);

  // 模块 C：取 pathname 第一段作为 selectedKey，确保子路由（如 /ops/monitoring）也能高亮父菜单（/ops）
  const selectedKey = '/' + (pathname.split('/')[1] || '');

  useEffect(() => {
    const token = localStorage.getItem('access_token');
    if (!token) {
      router.push('/login');
      return;
    }
    if (!user) {
      authApi.getMe().then((res) => {
        setUser(res.data.data);
      }).catch(() => {
        router.push('/login');
      });
    }
  }, []);

  const handleLogout = () => {
    clearToken();
    storeLogout();
    useChatStore.getState().reset(); // 切换账号：清空聊天会话/消息/输入，回到欢迎页
    router.push('/login');
  };

  const handleAvatarUpload = async (file: File) => {
    try {
      const res = await authApi.uploadAvatar(file);
      const newAvatar = res.data.data.avatar;
      if (user) {
        setUser({ ...user, avatar: newAvatar });
      }
      message.success('头像上传成功');
    } catch (err: any) {
      showErrorMessage(err, '头像上传失败');
    }
  };

  const handlePasswordChange = async () => {
    try {
      const values = await passwordForm.validateFields();
      setPasswordLoading(true);
      await authApi.changePassword({
        old_password: values.old_password,
        new_password: values.new_password,
      });
      message.success('密码修改成功');
      setPasswordModalOpen(false);
      passwordForm.resetFields();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        showErrorMessage(err, '密码修改失败');
      }
    } finally {
      setPasswordLoading(false);
    }
  };

  const userMenuItems = [
    { key: 'profile', label: '个人信息', icon: <UserOutlined />, onClick: () => setProfileModalOpen(true) },
    { key: 'settings', label: '个人设置', icon: <SafetyCertificateOutlined />, onClick: () => router.push('/profile') },
    { key: 'password', label: '修改密码', icon: <KeyOutlined />, onClick: () => setPasswordModalOpen(true) },
    { key: 'logout', label: '退出登录', icon: <LogoutOutlined />, danger: true, onClick: handleLogout },
  ];

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider trigger={null} collapsible collapsed={collapsed} breakpoint="lg" theme="dark">
        <div style={{ height: 64, display: 'flex', alignItems: 'center', justifyContent: 'center', borderBottom: '1px solid rgba(255,255,255,0.1)' }}>
          <Text strong style={{ color: '#fff', fontSize: collapsed ? 14 : 18, whiteSpace: 'nowrap' }}>
            {collapsed ? 'RAG' : '企业智能助手'}
          </Text>
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[selectedKey]}
          items={menuItems}
          onClick={({ key }) => router.push(key)}
        />
      </Sider>
      <Layout>
        <Header style={{
          padding: '0 24px',
          background: themeToken.colorBgContainer,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          borderBottom: '1px solid #f0f0f0',
        }}>
          <Button
            type="text"
            icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
            onClick={() => setCollapsed(!collapsed)}
            aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <TenantSwitcher />
            <GlobalSearch />
            <NotificationCenter />
            <Dropdown menu={{ items: userMenuItems }} placement="bottomRight">
            <button
              aria-label="用户菜单"
              style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, background: 'none', border: 'none', padding: 0 }}
            >
              <Avatar src={user?.avatar || undefined} icon={<UserOutlined />} />
              <Text>{user?.display_name || user?.username || '用户'}</Text>
            </button>
          </Dropdown>
          </div>
        </Header>
        <Content style={{ margin: 24, padding: 24, background: themeToken.colorBgContainer, borderRadius: 8, overflow: 'auto' }}>
          <h1 style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0,0,0,0)' }}>知识库管理系统</h1>
          {themeWrapper ? themeWrapper(children) : children}
        </Content>
      </Layout>
      {/* 个人信息 Modal */}
      <Modal
        title="个人信息"
        open={profileModalOpen}
        onCancel={() => setProfileModalOpen(false)}
        footer={null}
      >
        <div style={{ marginBottom: 24, textAlign: 'center' }}>
          <Avatar size={80} src={user?.avatar || undefined} icon={<UserOutlined />} />
          <div style={{ marginTop: 12 }}>
            <Upload
              showUploadList={false}
              beforeUpload={(file) => {
                handleAvatarUpload(file);
                return false;
              }}
              accept="image/jpeg,image/png,image/gif,image/webp"
            >
              <Button size="small" icon={<UploadOutlined />}>更换头像</Button>
            </Upload>
          </div>
        </div>
        <Descriptions column={1} size="small">
          <Descriptions.Item label="工号">{user?.username}</Descriptions.Item>
          <Descriptions.Item label="姓名">{user?.display_name || '-'}</Descriptions.Item>
          <Descriptions.Item label="邮箱">{user?.email || '-'}</Descriptions.Item>
          <Descriptions.Item label="角色">{user?.role}</Descriptions.Item>
        </Descriptions>
      </Modal>

      {/* 修改密码 Modal */}
      <Modal
        title="修改密码"
        open={passwordModalOpen}
        onCancel={() => setPasswordModalOpen(false)}
        onOk={handlePasswordChange}
        confirmLoading={passwordLoading}
      >
        <Form form={passwordForm} layout="vertical">
          <Form.Item label="原密码" name="old_password" rules={[{ required: true, message: '请输入原密码' }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item label="新密码" name="new_password" rules={[{ required: true, message: '请输入新密码' }, { min: 6, message: '密码至少6位' }]}>
            <Input.Password />
          </Form.Item>
          <Form.Item label="确认新密码" name="confirm_password" rules={[
            { required: true, message: '请确认新密码' },
            ({ getFieldValue }) => ({
              validator(_, value) {
                if (!value || getFieldValue('new_password') === value) return Promise.resolve();
                return Promise.reject(new Error('两次密码不一致'));
              },
            }),
          ]}>
            <Input.Password />
          </Form.Item>
        </Form>
      </Modal>
    </Layout>
  );
}