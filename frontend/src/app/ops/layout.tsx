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

/**
 * v2 信息架构：Ops 11 Tab 重组为 3 组（监控 / 诊断 / 管理）
 * - URL 全部不变（/ops/monitoring 等），无重定向、无 404
 * - activeKey 匹配逻辑不变（startsWith）
 */
const GROUPS: { label: string; items: { key: string; label: React.ReactNode }[] }[] = [
  {
    label: '监控',
    items: [
      { key: '/ops/monitoring', label: <span><DashboardOutlined /> 运维监控</span> },
      { key: '/ops/alerts', label: <span><AlertOutlined /> 告警中心</span> },
      { key: '/ops/incident', label: <span><ExclamationCircleOutlined /> 事件管理</span> },
    ],
  },
  {
    label: '诊断',
    items: [
      { key: '/ops/logs', label: <span><FileTextOutlined /> 日志搜索</span> },
      { key: '/ops/trace', label: <span><ApartmentOutlined /> 对话链路追踪</span> },
      { key: '/ops/tests', label: <span><ExperimentOutlined /> 自动化测试</span> },
    ],
  },
  {
    label: '管理',
    items: [
      { key: '/ops/pipeline', label: <span><DeploymentUnitOutlined /> CI/CD 流水线</span> },
      { key: '/ops/config', label: <span><SettingOutlined /> 配置中心</span> },
      { key: '/ops/audit', label: <span><AuditOutlined /> 审计日志</span> },
      { key: '/ops/backup', label: <span><SaveOutlined /> 备份管理</span> },
      { key: '/ops/monitor-panel', label: <span><AppstoreOutlined /> 自定义面板</span> },
    ],
  },
];

const allItems = GROUPS.flatMap((g) => g.items);

export default function OpsLayout({ children }: { children: React.ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();

  const activeKey = allItems.find((it) => pathname.startsWith(it.key))?.key || '/ops/monitoring';

  return (
    <DashboardLayout>
      <h2 style={{ marginBottom: 16 }}>运维管控平台</h2>
      {/* v2 分组导航：监控 / 诊断 / 管理（对齐设计稿 ops.html .tabs-grouped） */}
      <div className="tabs-grouped">
        {GROUPS.map((group, gi) => {
          const groupActive = group.items.some((it) => it.key === activeKey);
          return (
            <React.Fragment key={group.label}>
              {gi > 0 && <div className="tab-group-divider" />}
              <div className={`tab-group${groupActive ? ' active' : ' inactive'}`}>
                <span className="tab-group-label">{group.label}</span>
                <Tabs
                  activeKey={groupActive ? activeKey : group.items[0].key}
                  onChange={(key) => router.push(key)}
                  items={group.items}
                  style={{ display: 'inline-flex', marginBottom: 0 }}
                  tabBarStyle={{ marginBottom: 0 }}
                />
              </div>
            </React.Fragment>
          );
        })}
      </div>
      {children}
    </DashboardLayout>
  );
}
