'use client';
import React from 'react';
import { Tabs } from 'antd';
import { useSearchParams, useRouter } from 'next/navigation';
import TestRunsTab from './TestRunsTab';
import TestCaseTab from './TestCaseTab';

export default function TestsPage() {
  const searchParams = useSearchParams();
  const router = useRouter();
  const activeKey = searchParams.get('tab') || 'runs';

  const onChange = (key: string) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set('tab', key);
    router.push(`/ops/tests?${params.toString()}`);
  };

  return (
    <Tabs
      activeKey={activeKey}
      onChange={onChange}
      destroyInactiveTabPane={false}
      items={[
        { key: 'runs', label: '测试运行', children: <TestRunsTab /> },
        { key: 'cases', label: '测试用例', children: <TestCaseTab /> },
      ]}
    />
  );
}
