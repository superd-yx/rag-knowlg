'use client';
import React, { useEffect, useState } from 'react';
import { ConfigProvider, theme, App } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import './globals.css';
import { useUIStore } from '@/stores';

/**
 * v2 设计系统主题（对应 design-redesign/design-system.css Token 迁移）
 * - 主色：深墨蓝 #2D3B5E（替代 Antd 默认蓝 #1677ff）
 * - 圆角：8px（替代 6px）
 * - 字体：Plus Jakarta Sans / Source Serif 4（经 CSS 变量在 globals.css 中声明，
 *   fallback 到系统字体，避免构建期 Google Fonts 网络依赖）
 */
const LIGHT_TOKEN = {
  colorPrimary: '#2D3B5E',
  colorInfo: '#2D3B5E',
  colorLink: '#2D4A7E',
  colorSuccess: '#2D6A4F',
  colorWarning: '#B7791F',
  colorError: '#B91C1C',
  colorText: '#1A1A2E',
  colorTextSecondary: '#5A5A6E',
  colorTextTertiary: '#8E8E9E',
  colorTextDisabled: '#B8B8C4',
  colorBgLayout: '#FAFAF8',
  colorBgContainer: '#FFFFFF',
  colorBorder: '#E8E6E1',
  colorBorderSecondary: '#F0EEE9',
  borderRadius: 8,
  fontSize: 14,
  fontFamily:
    "'Plus Jakarta Sans', 'Noto Sans SC', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
};

// 暗色模式 Token（迁移自 design-enhance.css）
const DARK_TOKEN = {
  ...LIGHT_TOKEN,
  colorPrimary: '#5C6FA8',
  colorInfo: '#5C6FA8',
  colorLink: '#8FA8D8',
  colorSuccess: '#6DBE93',
  colorWarning: '#D4A24C',
  colorError: '#E57373',
  colorText: '#E8E8F0',
  colorTextSecondary: '#A6A6B8',
  colorTextTertiary: '#77778C',
  colorTextDisabled: '#4A4A5C',
  colorBgLayout: '#14141F',
  colorBgContainer: '#1E1E2C',
  colorBorder: '#2E2E3E',
  colorBorderSecondary: '#262634',
};

const LIGHT_COMPONENTS = {
  Layout: {
    headerBg: '#FFFFFF',
    siderBg: '#F8F7F4',
    bodyBg: '#FAFAF8',
  },
  Menu: {
    itemBg: 'transparent',
    itemSelectedBg: '#E8EAF0',
    itemSelectedColor: '#2D3B5E',
    itemColor: '#5A5A6E',
    itemHoverBg: '#F0EFEB',
    itemHoverColor: '#1A1A2E',
    groupTitleColor: '#8E8E9E',
    darkItemBg: '#1A1A26',
  },
};

const DARK_COMPONENTS = {
  Layout: {
    headerBg: '#1E1E2C',
    siderBg: '#1A1A26',
    bodyBg: '#14141F',
  },
  Menu: {
    itemBg: 'transparent',
    itemSelectedBg: '#2A2A3A',
    itemSelectedColor: '#5C6FA8',
    itemColor: '#A6A6B8',
    itemHoverBg: '#262634',
    itemHoverColor: '#E8E8F0',
    groupTitleColor: '#77778C',
    darkItemBg: '#1A1A26',
  },
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  const themeName = useUIStore((s) => s.theme);
  const [mounted, setMounted] = useState(false);

  useEffect(() => {
    setMounted(true);
  }, []);

  // 仅在客户端挂载后读取真实主题，避免 SSR 与首次水合的主题状态不一致
  const isDark = mounted && themeName === 'dark';
  const appliedTheme = isDark ? 'dark' : 'light';

  useEffect(() => {
    const root = document.documentElement;
    root.classList.add('theme-transition');
    root.setAttribute('data-theme', appliedTheme);
    const meta = document.querySelector('meta[name="color-scheme"]');
    if (meta) meta.setAttribute('content', appliedTheme);
    const t = window.setTimeout(() => root.classList.remove('theme-transition'), 360);
    return () => window.clearTimeout(t);
  }, [appliedTheme]);

  const providerTheme = {
    token: isDark ? DARK_TOKEN : LIGHT_TOKEN,
    algorithm: isDark ? theme.darkAlgorithm : theme.defaultAlgorithm,
    components: isDark ? DARK_COMPONENTS : LIGHT_COMPONENTS,
  };

  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="theme-color" content="#2D3B5E" />
        <meta name="color-scheme" content="light" />
        <link rel="icon" href="/favicon.ico" />
        <title>企业智能助手 Agent 系统</title>
      </head>
      <body style={{ margin: 0 }}>
        <ConfigProvider locale={zhCN} theme={providerTheme}>
          <App>{children}</App>
        </ConfigProvider>
      </body>
    </html>
  );
}
