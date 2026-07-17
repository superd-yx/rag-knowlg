'use client';
import React from 'react';
import { Tabs, Card } from 'antd';

/**
 * 系统设置页（Task 19.7）
 * 占位实现，包含通用设置/邮件通知/SSO配置/LDAP配置四个 Tab。
 */
export default function SettingsPage() {
  return (
    <div>
      <h1 style={{ fontSize: 20, fontWeight: 600, marginBottom: 24 }}>系统设置 - 待实现</h1>
      <Card>
        <Tabs
          defaultActiveKey="general"
          items={[
            { key: 'general', label: '通用设置', children: <div style={{ color: '#999', padding: 24 }}>通用设置 - 待实现</div> },
            { key: 'email', label: '邮件通知', children: <div style={{ color: '#999', padding: 24 }}>邮件通知配置 - 待实现</div> },
            { key: 'sso', label: 'SSO配置', children: <div style={{ color: '#999', padding: 24 }}>SSO 单点登录配置 - 待实现</div> },
            { key: 'ldap', label: 'LDAP配置', children: <div style={{ color: '#999', padding: 24 }}>LDAP 目录认证配置 - 待实现</div> },
          ]}
        />
      </Card>
    </div>
  );
}
