'use client';

import React from 'react';
import { Card, Space, Tabs, Typography } from 'antd';
import { useRouter, useSearchParams } from 'next/navigation';
import { DashboardOutlined } from '@ant-design/icons';
import { DemoStoryLine } from '@/components/governance/DemoStoryLine';
import DemoCockpitTab from '@/components/governance/DemoCockpitTab';
import DemoPipelineTab from '@/components/governance/DemoPipelineTab';
import DemoXinchuangTab from '@/components/governance/DemoXinchuangTab';

const { Text } = Typography;

// 信息架构重构（C4.5）：演示中心由 /governance/demo-center 迁入「运营中心」hub（/analytics?tab=demo）页内 Tab。
// 演示项收敛为页内 Tab（演示总览 / 驾驶舱 / 治理链路 / 信创适配），应用内不另设独立演示页面。
const TAB_KEYS = ['overview', 'cockpit', 'pipeline', 'xinchuang'] as const;
type TabKey = typeof TAB_KEYS[number];

/** 演示总览：6 站演示故事线入口 */
function OverviewTab() {
  return (
    <Card size="small" title={<Space><DashboardOutlined />5 分钟演示故事线</Space>}>
      <DemoStoryLine />
    </Card>
  );
}

/**
 * 演示中心 Tab（运营中心 hub 内嵌）：
 * 演示总览 / 驾驶舱 / 治理链路 / 信创适配 四演示槽收敛于此。
 * 支持 `?tab=demo&dtab={key}` 深链定位到具体演示槽；tab 切换同步 URL 内 dtab 参数便于回退。
 */
export default function DemoCenterTab() {
  const router = useRouter();
  const searchParams = useSearchParams();

  const rawDtab = searchParams.get('dtab');
  const activeTab: TabKey = (TAB_KEYS as readonly string[]).includes(rawDtab || '')
    ? (rawDtab as TabKey)
    : 'overview';

  const handleTabChange = (key: string) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set('tab', 'demo');
    if (key === 'overview') params.delete('dtab');
    else params.set('dtab', key);
    router.replace(`/analytics?${params.toString()}`);
  };

  return (
    <>
      <div style={{ marginBottom: 'var(--space-4)' }}>
        <Text className="page-subtitle" style={{ display: 'block' }}>
          行业演示价值统一承载于此（侧边栏仅保留「运营中心」单一入口）；驾驶舱 / 治理链路 / 信创适配为页内演示 Tab。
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
    </>
  );
}