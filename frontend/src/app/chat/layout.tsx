'use client';

import React from 'react';
import { ConfigProvider } from 'antd';
import DashboardLayout from '@/app/layout-dashboard';
import { CHAT_ANTD_TOKEN } from '@/components/chat/theme';

/**
 * 聊天模块布局：ConfigProvider 仅包 Content 内的 chat 页面组件（圆角8/危险红 #FF4040），
 * Header/Sider/全局菜单保持全局主题 #1677ff，菜单选中色与其他模块一致。
 */
export default function ChatLayout({ children }: { children: React.ReactNode }) {
  return (
    <DashboardLayout
      themeWrapper={(node) => (
        <ConfigProvider theme={{ token: CHAT_ANTD_TOKEN }}>{node}</ConfigProvider>
      )}
    >
      {children}
    </DashboardLayout>
  );
}
