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
  FileSearchOutlined,
} from '@ant-design/icons';
import DashboardLayout from '@/app/layout-dashboard';

const items = [
  { key: '/ops/monitoring', label: <span><DashboardOutlined /> 运维监控</span> },
  { key: '/ops/pipeline', label: <span><DeploymentUnitOutlined /> CI/CD 流水线</span> },
  { key: '/ops/tests', label: <span><ExperimentOutlined /> 自动化测试</span> },
  { key: '/ops/test-cases', label: <span><FileSearchOutlined /> 测试用例</span> },
  { key: '/ops/config', label: <span><SettingOutlined /> 配置中心</span> },
  { key: '/ops/audit', label: <span><AuditOutlined /> 审计日志</span> },
  { key: '/ops/trace', label: <span><ApartmentOutlined /> 对话链路追踪</span> },
];

/**
 * 模块 C：套用 DashboardLayout，保持与其他模块（智能对话/知识管理…）一致的左侧菜单栏布局。
 * 顶部 Tabs 保留，子路由（monitoring/pipeline/tests/config/audit）通过 router.push 跳转。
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
