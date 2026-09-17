'use client';

import React from 'react';
import { Alert, Space, Typography } from 'antd';
import { useRouter } from 'next/navigation';
import {
  DashboardOutlined, ApartmentOutlined, ExperimentOutlined, DatabaseOutlined,
  FileSearchOutlined, LineChartOutlined, RightOutlined,
} from '@ant-design/icons';

const { Text } = Typography;

export interface DemoStoryStep {
  key: string;
  label: string;
  desc: string;
  icon: React.ReactNode;
  /** 目标路由：驾驶舱/治理链路两步指向 demo-center 页内 Tab，避免独立演示页重复 */
  path: string;
}

/**
 * 6 站演示故事线（唯一共享定义）。
 * 原 demo-cockpit / governance-demo / demo-center 三处 STORY_STEPS 已合并到此处。
 */
export const STORY_STEPS: DemoStoryStep[] = [
  { key: 'cockpit', label: '演示驾驶舱', desc: '全局运营态势一屏览', icon: <DashboardOutlined />, path: '/analytics?tab=demo&dtab=cockpit' },
  { key: 'pipeline', label: '治理链路', desc: '加工链路三视图可视化', icon: <ApartmentOutlined />, path: '/analytics?tab=demo&dtab=pipeline' },
  { key: 'sandbox', label: '权限沙盘', desc: '密级隔离对比演示', icon: <ExperimentOutlined />, path: '/governance/compliance-sandbox' },
  { key: 'livedata', label: '智能问数', desc: '自然语言问业务库 → 表格/图表', icon: <DatabaseOutlined />, path: '/governance/live-data' },
  { key: 'evidence', label: '证据链', desc: '检索/推理全链路追溯', icon: <FileSearchOutlined />, path: '/governance/evidence' },
  { key: 'roi', label: 'ROI 对比', desc: '效益量化与目标对比', icon: <LineChartOutlined />, path: '/governance/roi' },
];

/** 演示故事线卡片：activeKey 高亮当前站，点击跳转目标路由（含页内 Tab 深链） */
export function DemoStoryLine({ activeKey }: { activeKey?: string }) {
  const router = useRouter();

  return (
    <>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 'var(--space-3)' }}>
        {STORY_STEPS.map((step, i) => {
          const active = step.key === activeKey;
          return (
            <div
              key={step.key}
              role="button"
              tabIndex={0}
              onClick={() => router.push(step.path)}
              onKeyDown={(e) => { if (e.key === 'Enter') router.push(step.path); }}
              style={{
                border: `1px solid ${active ? 'var(--accent-primary)' : 'var(--border-default)'}`,
                borderRadius: 'var(--radius-card)',
                padding: 'var(--space-3) var(--space-4)',
                cursor: 'pointer',
                background: active ? 'var(--accent-primary-soft)' : 'var(--bg-surface)',
                transition: 'box-shadow var(--transition-fast), border-color var(--transition-fast)',
              }}
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Space>
                  <span
                    style={{
                      width: 22, height: 22, borderRadius: 'var(--radius-full)', fontSize: 'var(--text-sm)', fontWeight: 600,
                      display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
                      background: active ? 'var(--accent-primary)' : 'var(--bg-subtle)',
                      color: active ? 'var(--accent-on-primary)' : 'var(--text-tertiary)',
                    }}
                  >
                    {i + 1}
                  </span>
                  <span style={{ color: active ? 'var(--accent-primary)' : 'var(--text-primary)', fontSize: 'var(--text-md)', fontWeight: 600 }}>
                    {step.label}
                  </span>
                </Space>
                <Text type="secondary" style={{ fontSize: 'var(--text-sm)', minHeight: 34, display: 'block' }}>{step.desc}</Text>
                <Space size={4} style={{ color: active ? 'var(--accent-primary)' : 'var(--text-tertiary)', fontSize: 'var(--text-sm)' }}>
                  {active ? '当前站点' : '点击前往'} <RightOutlined style={{ fontSize: 'var(--text-xs)' }} />
                </Space>
              </Space>
            </div>
          );
        })}
      </div>
      <Alert
        type="info"
        showIcon
        style={{
          marginTop: 'var(--space-3)',
          background: 'rgb(232, 234, 240)',
          borderColor: 'rgb(214, 218, 228)',
        }}
        message="演示脚本建议（6 分钟）"
        description="① 演示驾驶舱展示运营态势（30s）→ ② 治理链路讲加工链路三视图与血缘（60s）→ ③ 权限沙盘用同一问题演示密级隔离（60s）→ ④ 智能问数直出表格/图表（60s）→ ⑤ 证据链展示检索/推理全链路（60s）→ ⑥ ROI 对比量化效益（60s）+ 互动问答（30s）。"
      />
    </>
  );
}
