'use client';
import React, { useEffect, useState } from 'react';
import { Layout, Menu, Button, Avatar, Dropdown, Typography, theme } from 'antd';
import {
  MessageOutlined, BookOutlined, AuditOutlined, DashboardOutlined,
  UserOutlined, SettingOutlined, LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined,
} from '@ant-design/icons';
import { useRouter, usePathname } from 'next/navigation';
import { useAuthStore } from '@/stores';
import { clearToken, authApi } from '@/services/api';

const { Header, Sider, Content } = Layout;
const { Text } = Typography;

const menuItems = [
  { key: '/chat', icon: <MessageOutlined />, label: '智能对话' },
  { key: '/knowledge', icon: <BookOutlined />, label: '知识管理' },
  { key: '/approval', icon: <AuditOutlined />, label: '审批工作台' },
  { key: '/analytics', icon: <DashboardOutlined />, label: '数据看板' },
  { key: '/admin', icon: <SettingOutlined />, label: '系统管理' },
];

export default function DashboardLayout({ children }: { children: React.ReactNode }) {
  const [collapsed, setCollapsed] = useState(false);
  const router = useRouter();
  const pathname = usePathname();
  const { user, setUser, logout: storeLogout } = useAuthStore();
  const { token: themeToken } = theme.useToken();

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
    router.push('/login');
  };

  const userMenuItems = [
    { key: 'profile', label: '个人信息', icon: <UserOutlined /> },
    { key: 'logout', label: '退出登录', icon: <LogoutOutlined />, danger: true, onClick: handleLogout },
  ];

  return (
    <Layout style={{ minHeight: '100vh' }}>
      <Sider trigger={null} collapsible collapsed={collapsed} breakpoint="lg" theme="dark">
        <div style={{ height: 64, display: 'flex', alignItems: 'center', justifyContent: 'center', borderBottom: '1px solid rgba(255,255,255,0.1)' }}>
          <Text strong style={{ color: '#fff', fontSize: collapsed ? 14 : 18, whiteSpace: 'nowrap' }}>
            {collapsed ? 'RAG' : '制造业知识库'}
          </Text>
        </div>
        <Menu
          theme="dark"
          mode="inline"
          selectedKeys={[pathname]}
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
          <Dropdown menu={{ items: userMenuItems }} placement="bottomRight">
            <button
              aria-label="用户菜单"
              style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, background: 'none', border: 'none', padding: 0 }}
            >
              <Avatar icon={<UserOutlined />} />
              <Text>{user?.username || '用户'}</Text>
            </button>
          </Dropdown>
        </Header>
        <Content style={{ margin: 24, padding: 24, background: themeToken.colorBgContainer, borderRadius: 8, overflow: 'auto' }}>
          <h1 style={{ position: 'absolute', width: 1, height: 1, overflow: 'hidden', clip: 'rect(0,0,0,0)' }}>知识库管理系统</h1>
          {children}
        </Content>
      </Layout>
    </Layout>
  );
}