'use client';
import React, { useEffect, useState } from 'react';
import { Layout, Menu, Button, Avatar, Dropdown, Typography, theme, Modal, Form, Input, Upload, Descriptions, message, Tooltip } from 'antd';
import {
  MessageOutlined, BookOutlined, DashboardOutlined,
  UserOutlined, SettingOutlined, LogoutOutlined, MenuFoldOutlined, MenuUnfoldOutlined,
  KeyOutlined, UploadOutlined, SafetyCertificateOutlined,
  AppstoreOutlined, RobotOutlined, ApartmentOutlined,
  AlertOutlined, CarryOutOutlined, CodeOutlined,
  FileDoneOutlined, FileProtectOutlined, FileSearchOutlined, FileTextOutlined,
  FundProjectionScreenOutlined, ControlOutlined, ApiOutlined, NodeIndexOutlined,
  RiseOutlined, PlayCircleOutlined,
} from '@ant-design/icons';
import { useRouter, usePathname } from 'next/navigation';
import { useAuthStore, useChatStore, useUIStore } from '@/stores';
import { clearToken, authApi } from '@/services/api';
import { showErrorMessage } from '@/utils/errorMessage';
import GlobalSearch from '@/components/common/GlobalSearch';
import NotificationCenter from '@/components/common/NotificationCenter';
import TenantSwitcher from '@/components/common/TenantSwitcher';

const { Header, Sider, Content } = Layout;
const { Text } = Typography;

// 信息架构重构（整改方案 4.12.1 / restructure-governance-info-architecture）：侧边栏 6 组
// 工作台 → 知识中心 → 数据治理 → 能力中心 → 运营中心 → 运维管控
// 说明：
// - 带 query 的 key（如 /approval?view=todo）用于同页深链，避免与平级入口 key 重复；
// - 「开发者中心」为 P2 占位，disabled 不产生跳转、无 404；
// - 治理域统一收敛到 /governance 前缀，数据治理组固定 9 入口；
// - 审批工作台并入「工作台」组（与我的待办同路由，默认待办视图），系统管理入「运维管控」组；
// - 运营中心为 hub（/analytics 含 数据看板 + 演示中心 两 Tab）。
const menuItems = [
  {
    type: 'group' as const,
    label: '工作台',
    children: [
      { key: '/chat', icon: <MessageOutlined />, label: '智能对话' },
      { key: '/governance/evidence', icon: <FileSearchOutlined />, label: '证据链' },
      // 对话链路分析：工作台 · 证据链 之下（非数据治理组）
      { key: '/ops/trace', icon: <ApartmentOutlined />, label: '对话链路分析' },
      // 审批工作台（与「我的待办」合并，默认待办视图）
      { key: '/approval?view=todo', icon: <CarryOutOutlined />, label: '审批工作台' },
    ],
  },
  {
    type: 'group' as const,
    label: '知识中心',
    children: [
      { key: '/knowledge', icon: <BookOutlined />, label: '知识管理' },
    ],
  },
  {
    // 数据治理组固定 9 入口（加工确认→加工流水线、图谱探查并入图谱与血缘、QA治理新增）
    type: 'group' as const,
    label: '数据治理',
    children: [
      { key: '/governance', icon: <FundProjectionScreenOutlined />, label: '治理总览' },
      { key: '/governance/documents', icon: <FileTextOutlined />, label: '文档治理' },
      { key: '/governance/qa', icon: <FileDoneOutlined />, label: 'QA治理' },
      { key: '/governance/pipeline', icon: <PlayCircleOutlined />, label: '加工流水线' },
      { key: '/governance/rules', icon: <ControlOutlined />, label: '质量与规则' },
      { key: '/governance/connectors', icon: <ApiOutlined />, label: '数据源接入' },
      { key: '/governance/lineage-trace', icon: <NodeIndexOutlined />, label: '图谱与血缘' },
      { key: '/governance/audit', icon: <FileProtectOutlined />, label: '审计追溯' },
      { key: '/governance/effectiveness', icon: <RiseOutlined />, label: '成效度量' },
    ],
  },
  {
    type: 'group' as const,
    label: '能力中心',
    children: [
      { key: '/skill-market', icon: <AppstoreOutlined />, label: '技能市场' },
      { key: '/agent-market', icon: <RobotOutlined />, label: 'Agent 市场' },
      { key: '/developer', icon: <CodeOutlined />, label: '开发者中心' },
    ],
  },
  {
    // 运营中心 hub：/analytics 含 数据看板 + 演示中心 两 Tab（演示中心自 /governance/demo-center 迁入）
    type: 'group' as const,
    label: '运营中心',
    children: [
      { key: '/analytics', icon: <DashboardOutlined />, label: '运营中心' },
    ],
  },
  {
    type: 'group' as const,
    label: '运维管控',
    children: [
      // v12 方案 A：研发运维多维收敛为单一根入口，具体 11 Tab 由 OpsLayout 页内导航承载
      { key: '/ops/monitoring', icon: <AlertOutlined />, label: '运维管控' },
      // 系统管理（权限敏感，归入运维管控组）
      { key: '/admin', icon: <SettingOutlined />, label: '系统管理' },
    ],
  },
];

export default function DashboardLayout({ children, themeWrapper }: {
  children: React.ReactNode;
  themeWrapper?: (node: React.ReactNode) => React.ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(() => {
    if (typeof window === 'undefined') return false;
    return localStorage.getItem('sider_collapsed') === 'true';
  });
  const [profileModalOpen, setProfileModalOpen] = useState(false);
  const [passwordModalOpen, setPasswordModalOpen] = useState(false);
  const [footerTenantName, setFooterTenantName] = useState<string>('');
  const { user, setUser, logout: storeLogout, currentTenantId } = useAuthStore();
  const { theme: uiTheme, toggleTheme } = useUIStore();
  const { token: themeToken } = theme.useToken();
  const [passwordForm] = Form.useForm();
  const [passwordLoading, setPasswordLoading] = useState(false);
  const router = useRouter();
  const pathname = usePathname();

  // 模块 C：高亮匹配
  // - 优先精确匹配（含 query 的入口 key，如 /knowledge?tab=qa、/approval?view=todo）；
  // - 其次按最长路径前缀匹配（如 /ops/monitoring 高亮 /ops/monitoring 菜单项，/ops/trace/xxx 高亮 /ops/trace）
  const allMenuKeys = menuItems.flatMap((g) => (g as any).children?.map((c: any) => c.key) ?? []);
  const selectedKey = (() => {
    const full = pathname + (typeof window !== 'undefined' ? window.location.search : '');
    if (allMenuKeys.includes(full)) return full;
    const plainKeys = allMenuKeys.filter((k: string) => !k.includes('?')).sort((a: string, b: string) => b.length - a.length);
    // 带 query 的深链（如 /governance/documents?review_status=overdue）按去掉 query 后的最长前缀匹配，
    // 确保下钻到子页时侧边栏仍高亮对应菜单项
    const prefix = plainKeys.find((k: string) => full === k || full.startsWith(k + '/') || full.startsWith(k + '?'));
    if (prefix) return prefix;
    return '/' + (pathname.split('/')[1] || '');
  })();

  // 信息架构重构的面包屑：按当前分组显示（含带 query 的入口 key，按最长 key 优先匹配）
  // /governance 前缀统一归「数据治理」；证据链虽挂在 /governance/evidence，但归属「工作台」。
  const groupLabelMap: Record<string, string> = {
    '/chat': '工作台',
    '/chat?panel=evidence': '工作台',
    '/approval?view=todo': '工作台',
    '/approval': '工作台',
    '/governance/evidence': '工作台',
    '/knowledge': '知识中心',
    '/skill-market': '能力中心',
    '/agent-market': '能力中心',
    '/analytics': '运营中心',
    // 运营中心演示 Tab 深链 ?tab=demo → 运营中心
    '/analytics?tab=demo': '运营中心',
    '/governance': '数据治理',
    '/admin': '运维管控',
    '/ops': '运维管控',
  };
  const menuLabel = (() => {
    const entries = Object.entries(groupLabelMap).sort((a, b) => b[0].length - a[0].length);
    for (const [k, label] of entries) {
      if (selectedKey === k) return label;
      if (!k.includes('?') && selectedKey.startsWith(k + '/')) return label;
    }
    return '工作台';
  })();

  // 侧边栏各菜单项的自身名称（用于面包屑当前项）
  const currentNavLabel = (() => {
    for (const g of menuItems) {
      const found = (g as any).children?.find((c: any) => c.key === selectedKey);
      if (found) return found.label;
    }
    return menuLabel;
  })();

  // 所有子项均为平级叶子项，点击直接走 Menu onClick 跳转（disabled 项不触发）
  const sidebarMenuItems = menuItems;
  const avatarText = (user?.display_name || user?.username || 'U').charAt(0).toUpperCase();
  // 头像同名文件会被浏览器缓存，用版本号做缓存击穿，上传后实时刷新
  const [avatarVersion, setAvatarVersion] = useState(0);
  const avatarSrc = user?.avatar
    ? `${user.avatar}${user.avatar.includes('?') ? '&' : '?'}v=${avatarVersion}`
    : undefined;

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

  useEffect(() => {
    localStorage.setItem('sider_collapsed', String(collapsed));
  }, [collapsed]);

  // 侧边栏底部租户名（口径与 TenantSwitcher 一致）
  useEffect(() => {
    let active = true;
    authApi.getMyTenants()
      .then((res) => {
        if (!active) return;
        const items = (res.data?.data || []) as Array<{ id: string; name: string }>;
        const cur = currentTenantId ?? items[0]?.id;
        const found = items.find((t) => t.id === cur);
        if (found) setFooterTenantName(found.name);
      })
      .catch(() => {});
    return () => { active = false; };
  }, [currentTenantId]);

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
      setAvatarVersion((v) => v + 1); // 缓存击穿，立即刷新头像显示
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
      <Sider trigger={null} collapsible collapsed={collapsed} collapsedWidth={64} breakpoint="lg" theme="light" style={{ borderRight: '1px solid var(--border-default, #E8E6E1)', display: 'flex', flexDirection: 'column' }}>
        {/* 品牌区：主色圆角图标块 + 衬线标题；折叠仅居中图标 */}
        <div style={{ height: 56, display: 'flex', alignItems: 'center', justifyContent: 'center', borderBottom: '1px solid var(--border-subtle, #F0EEE9)', gap: 10, padding: collapsed ? 0 : '0 12px', flexShrink: 0 }}>
          <div style={{
            width: 28, height: 28, borderRadius: 8, flexShrink: 0,
            background: 'var(--brand, #4B3FE3)',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
            boxShadow: '0 2px 6px rgba(75,63,227,0.35)',
          }}>
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" aria-hidden="true">
              <path d="M4 6h16a1 1 0 0 1 1 1v11a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1Z" fill="#fff" fillOpacity="0.92" />
              <path d="M7 12h2m4 0h4" stroke="#4B3FE3" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </div>
          {!collapsed && (
            <Text strong style={{ color: 'var(--text-primary, #1A1A2E)', fontSize: 17, whiteSpace: 'nowrap', fontFamily: 'var(--font-display, Georgia, serif)' }}>
              企业智能助手
            </Text>
          )}
        </div>
        <Menu
          theme="light"
          mode="inline"
          selectedKeys={[selectedKey]}
          defaultOpenKeys={[]}
          items={sidebarMenuItems}
          onClick={({ key }) => router.push(key)}
          style={{ borderInlineEnd: 'none', flex: 1, overflowY: 'auto' }}
        />
        {/* 底部区：租户 + 用户；折叠仅留头像 */}
        <div style={{ borderTop: '1px solid var(--border-subtle, #F0EEE9)', padding: collapsed ? '10px 0' : '10px 12px', flexShrink: 0 }}>
          {collapsed ? (
            <Tooltip title={user?.display_name || user?.username}>
              <div style={{ display: 'flex', justifyContent: 'center' }}>
                <Avatar size={32} src={avatarSrc} style={{ background: 'var(--brand, #4B3FE3)' }}>{avatarText}</Avatar>
              </div>
            </Tooltip>
          ) : (
            <>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '4px 6px', borderRadius: 8, cursor: 'pointer', color: 'var(--text-secondary, #55556B)' }} onClick={() => router.push('/profile')}>
                <ApartmentOutlined style={{ color: '#4B3FE3' }} />
                <span style={{ fontSize: 13, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                  {footerTenantName || '切换租户'}
                </span>
              </div>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px', borderRadius: 8, marginTop: 2 }} onClick={() => router.push('/profile')}>
                <Avatar size={30} src={avatarSrc} icon={<UserOutlined />} style={{ background: 'var(--brand, #4B3FE3)' }} />
                <div style={{ minWidth: 0 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {user?.display_name || user?.username || '用户'}
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                    {user?.role || ''}
                  </div>
                </div>
              </div>
            </>
          )}
        </div>
      </Sider>
      <Layout>
        <Header style={{
          height: 56, lineHeight: '56px', padding: '0 24px',
          background: themeToken.colorBgContainer,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          borderBottom: '1px solid var(--border-default, #E8E6E1)',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <Button
              type="text"
              icon={collapsed ? <MenuUnfoldOutlined /> : <MenuFoldOutlined />}
              onClick={() => setCollapsed(!collapsed)}
              aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'}
            />
            {/* 顶栏面包屑（对齐 .topbar-breadcrumb）：分组 / 分隔图标 / 当前项 */}
            <div className="topbar-breadcrumb" style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 14, color: 'var(--text-secondary, #5A5A6E)' }}>
              <span>{menuLabel}</span>
              <span style={{ display: 'inline-flex', color: 'var(--text-disabled, #B8B8C4)' }}>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeLinecap="round" strokeLinejoin="round"><path d="m9 18 6-6-6-6" /></svg>
              </span>
              <span className="topbar-breadcrumb-current" style={{ color: 'var(--text-primary, #1A1A2E)', fontWeight: 500 }}>{currentNavLabel}</span>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <GlobalSearch />
            <TenantSwitcher />
            <NotificationCenter />
            <button
              type="button"
              onClick={toggleTheme}
              aria-label={uiTheme === 'dark' ? '切换到浅色模式' : '切换到暗色模式'}
              title={uiTheme === 'dark' ? '切换到浅色模式' : '切换到暗色模式'}
              className="theme-toggle-btn"
              style={{
                width: 32, height: 32, border: 'none', background: 'transparent',
                borderRadius: 8, color: 'var(--text-tertiary, #8E8E9E)', cursor: 'pointer',
                display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0,
                transition: 'background 120ms, color 120ms',
              }}
              onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)'; e.currentTarget.style.color = 'var(--text-primary, #1A1A2E)'; }}
              onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.color = 'var(--text-tertiary, #8E8E9E)'; }}
            >
              {uiTheme === 'dark' ? (
                // 太阳（暗色模式时点击切换为浅色）
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41"/></svg>
              ) : (
                // 月亮（浅色模式时点击切换为暗色）
                <svg width="17" height="17" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M12 3a6 6 0 0 0 9 9 9 9 0 1 1-9-9Z"/></svg>
              )}
            </button>
            <Dropdown menu={{ items: userMenuItems }} placement="bottomRight">
              <button className="user-avatar" aria-label="用户菜单" style={{ cursor: 'pointer', display: 'flex', alignItems: 'center', gap: 8, background: 'transparent', border: 'none', padding: '6px 8px', borderRadius: 8, transition: 'background 120ms' }}
                onMouseEnter={(e) => (e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)')}
                onMouseLeave={(e) => (e.currentTarget.style.background = 'transparent')}
              >
                <span style={{ width: 28, height: 28, borderRadius: '50%', background: 'var(--brand, #2D3B5E)', color: 'var(--text-inverse, #fff)', display: 'flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 600, flexShrink: 0 }}>
                  {avatarText}
                </span>
                <Text style={{ fontSize: 12, fontWeight: 500, color: 'var(--text-primary, #1A1A2E)' }}>{user?.display_name || user?.username || '用户'}</Text>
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
          <Avatar size={80} src={avatarSrc} icon={<UserOutlined />} />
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