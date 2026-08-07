'use client';
import React from 'react';
import { Tabs } from 'antd';
import { useRouter, usePathname } from 'next/navigation';
import {
  DashboardOutlined,
  DeploymentUnitOutlined,
  ExperimentOutlined,
  SettingOutlined,
  AuditOutlined,
  ApartmentOutlined,
  AlertOutlined,
  FileTextOutlined,
  SaveOutlined,
  ExclamationCircleOutlined,
  AppstoreOutlined,
} from '@ant-design/icons';
import DashboardLayout from '@/app/layout-dashboard';

const items = [
  { key: '/ops/monitoring', label: <span><DashboardOutlined /> 运维监控</span> },
  { key: '/ops/alerts', label: <span><AlertOutlined /> 告警中心</span> },
  { key: '/ops/logs', label: <span><FileTextOutlined /> 日志搜索</span> },
  { key: '/ops/incident', label: <span><ExclamationCircleOutlined /> 事件管理</span> },
  { key: '/ops/trace', label: <span><ApartmentOutlined /> 对话链路追踪</span> },
  { key: '/ops/pipeline', label: <span><DeploymentUnitOutlined /> CI/CD 流水线</span> },
  { key: '/ops/tests', label: <span><ExperimentOutlined /> 自动化测试</span> },
  { key: '/ops/config', label: <span><SettingOutlined /> 配置中心</span> },
  { key: '/ops/audit', label: <span><AuditOutlined /> 审计日志</span> },
  { key: '/ops/backup', label: <span><SaveOutlined /> 备份管理</span> },
  { key: '/ops/monitor-panel', label: <span><AppstoreOutlined /> 自定义面板</span> },
];

/**
 * 模块 C：套用 DashboardLayout，保持与其他模块（智能对话/知识管理…）一致的左侧菜单栏布局。
 * 顶部 Tabs 保留，所有子路由（monitoring/alerts/logs/incident/pipeline/tests/config/audit/
 * trace/backup/monitor-panel）统一套用左侧菜单栏 + 顶部 Tabs，切换页签时左侧菜单栏保持显示。
 */
export default function OpsLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();

  const activeKey = items.find((it) => pathname.startsWith(it.key))?.key || '/ops/monitoring';

  return (
    <DashboardLayout>
      <h2 style={{ marginBottom: 16 }}>运维管控平台</h2>
      <Tabs
        activeKey={activeKey}
        onChange={(key) => router.push(key)}
        items={items}
        style={{ marginBottom: 16 }}
      />
      {children}
    </DashboardLayout>
  );
}
