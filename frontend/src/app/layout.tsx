'use client';
import React from 'react';
import { ConfigProvider, theme, App } from 'antd';
import zhCN from 'antd/locale/zh_CN';

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <head>
        <meta name="viewport" content="width=device-width, initial-scale=1" />
        <meta name="theme-color" content="#1677ff" />
        <meta name="color-scheme" content="light" />
        <link rel="icon" href="/favicon.ico" />
        <title>制造业知识库 Agent 系统</title>
      </head>
      <body style={{ margin: 0 }}>
        <ConfigProvider
          locale={zhCN}
          theme={{
            token: {
              colorPrimary: '#1677ff',
              borderRadius: 6,
            },
            algorithm: theme.defaultAlgorithm,
          }}
        >
          <App>{children}</App>
        </ConfigProvider>
      </body>
    </html>
  );
}