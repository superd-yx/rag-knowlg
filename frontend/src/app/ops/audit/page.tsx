'use client';
import React from 'react';
import { Tabs } from 'antd';
import { useSearchParams, useRouter } from 'next/navigation';
import LogQueryTab from './LogQueryTab';
import RealtimeTab from './RealtimeTab';
import AnomalyTab from './AnomalyTab';
import ReplayTab from './ReplayTab';
import ReportsTab from './ReportsTab';
import RetentionTab from './RetentionTab';
import SecretAccessTab from './SecretAccessTab';

export default function AuditPage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const activeKey = searchParams.get('tab') || 'logs';

  const onChange = (key: string) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set('tab', key);
    router.push(`/ops/audit?${params.toString()}`);
  };

  return (
    <Tabs
      activeKey={activeKey}
      onChange={onChange}
      destroyInactiveTabPane={false}
      items={[
        { key: 'logs', label: '日志查询', children: <LogQueryTab /> },
        { key: 'realtime', label: '实时监控', children: <RealtimeTab /> },
        { key: 'anomaly', label: '异常检测', children: <AnomalyTab /> },
        { key: 'replay', label: '操作回放', children: <ReplayTab /> },
        { key: 'reports', label: '合规报表', children: <ReportsTab /> },
        { key: 'retention', label: '保留策略', children: <RetentionTab /> },
        { key: 'secret', label: '密级维度', children: <SecretAccessTab /> },
      ]}
    />
  );
}
