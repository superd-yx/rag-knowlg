'use client';

import React from 'react';
import { Alert, Card, Space, Tabs, Typography } from 'antd';
import { useRouter, useSearchParams } from 'next/navigation';
import { DashboardOutlined } from '@ant-design/icons';
import { DemoStoryLine } from '@/components/governance/DemoStoryLine';
import DemoCockpitTab from '@/components/governance/DemoCockpitTab';
import DemoPipelineTab from '@/components/governance/DemoPipelineTab';
import DemoXinchuangTab from '@/components/governance/DemoXinchuangTab';

const { Text } = Typography;

// v12 方案 A：演示项收敛到 demo-center 页内 Tab（演示总览 / 驾驶舱 / 治理链路 / 信创适配）。
// 原独立演示页 /governance/demo-cockpit、/governance/governance-demo、/governance/xinchuang
// 已改为重定向到对应 Tab，避免重复维护与孤儿页。
const TAB_KEYS = ['overview', 'cockpit', 'pipeline', 'xinchuang'] as const;
type TabKey = typeof TAB_KEYS[number];

/** 演示总览：6 站演示故事线入口 */
function OverviewTab() {
  return (
    <>
      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 'var(--space-4)' }}
        message="演示模式"
        description="本页为产品演示专用入口，非正式生产功能；「驾驶舱 / 治理链路 / 信创适配」均为本页页内 Tab，应用内不另设独立的「治理工作台」页面。"
      />
      <Card size="small" title={<Space><DashboardOutlined />5 分钟演示故事线</Space>}>
        <DemoStoryLine />
      </Card>
    </>
  );
}

export default function DemoCenterPage() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawTab = searchParams.get('tab');
  const activeTab: TabKey = (TAB_KEYS as readonly string[]).includes(rawTab || '') ? (rawTab as TabKey) : 'overview';

  const handleTabChange = (key: string) => {
    const params = new URLSearchParams(searchParams.toString());
    if (key === 'overview') params.delete('tab');
    else params.set('tab', key);
    router.push(`/governance/demo-center${params.toString() ? '?' + params.toString() : ''}`);
  };

  return (
    <div style={{ maxWidth: 1280 }}>
      <div style={{ marginBottom: 'var(--space-4)' }}>
        <h2 className="page-title">演示中心</h2>
        <Text className="page-subtitle" style={{ display: 'block', marginTop: 'var(--space-1)' }}>
          行业演示价值统一承载于此（侧边栏仅保留单一入口）；驾驶舱 / 治理链路 / 信创适配为页内演示 Tab。
        </Text>
      </div>

      <Tabs
        activeKey={activeTab}
        onChange={handleTabChange}
        items={[
          { key: 'overview', label: '演示总览', children: <OverviewTab /> },
          { key: 'cockpit', label: '驾驶舱', children: <DemoCockpitTab /> },
          { key: 'pipeline', label: '治理链路', children: <DemoPipelineTab /> },
          { key: 'xinchuang', label: '信创适配', children: <DemoXinchuangTab /> },
        ]}
      />
    </div>
  );
}
