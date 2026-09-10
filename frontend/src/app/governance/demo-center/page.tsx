'use client';
import React from 'react';
import { Card, Typography, Space, Alert } from 'antd';
import { useRouter } from 'next/navigation';
import {
  DashboardOutlined, ApartmentOutlined, ExperimentOutlined, DatabaseOutlined,
  FileSearchOutlined, LineChartOutlined, RightOutlined,
} from '@ant-design/icons';

const { Text, Title } = Typography;

// v12 方案 A 更新：演示中心由"页内 Tab"升级为「5 分钟演示故事线」卡片。
// - 每张卡片对应一个既有演示路由，点击跳转原 URL，深链/面包屑/高亮不变；
// - 顺序即推荐演示动线（对齐 demo-cockpit STORY_STEPS：驾驶舱→治理工作台→权限沙盘→活数据→证据链→ROI）。
const STORY_STEPS = [
  { key: 'cockpit', label: '驾驶舱首屏', desc: '全局运营态势一目了然', icon: <DashboardOutlined />, path: '/governance/demo-cockpit' },
  { key: 'govdemo', label: '治理工作台', desc: '加工链路三视图可视化', icon: <ApartmentOutlined />, path: '/governance/governance-demo' },
  { key: 'sandbox', label: '权限沙盘', desc: '密级隔离对比演示', icon: <ExperimentOutlined />, path: '/governance/compliance-sandbox' },
  { key: 'livedata', label: '活数据问答', desc: '自然语言问业务库 → 表格/图表', icon: <DatabaseOutlined />, path: '/governance/live-data' },
  { key: 'evidence', label: '证据链', desc: '检索/推理全链路追溯', icon: <FileSearchOutlined />, path: '/governance/evidence' },
  { key: 'roi', label: 'ROI 对比', desc: '效益量化与目标对比', icon: <LineChartOutlined />, path: '/governance/roi' },
];

export default function DemoCenterPage() {
  const router = useRouter();

  return (
    <>
      <h2 style={{ marginBottom: 4 }}>演示中心</h2>
      <Text type="secondary" style={{ display: 'block', marginBottom: 12 }}>
        行业演示价值承载于此，侧边栏仅保留单一入口；点击卡片进入对应演示页。
      </Text>

      <Card
        size="small"
        title={<Space><DashboardOutlined />5 分钟演示故事线</Space>}
      >
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12 }}>
          {STORY_STEPS.map((step, i) => (
            <div
              key={step.key}
              onClick={() => router.push(step.path)}
              style={{
                border: '1px solid var(--border-default, #E8E6E1)',
                borderRadius: 10,
                padding: '12px 14px',
                cursor: 'pointer',
                background: '#fff',
                transition: 'box-shadow 120ms, border-color 120ms',
              }}
              onMouseEnter={(e) => { e.currentTarget.style.boxShadow = '0 4px 12px rgba(26,26,46,0.10)'; e.currentTarget.style.borderColor = '#4B3FE3'; }}
              onMouseLeave={(e) => { e.currentTarget.style.boxShadow = 'none'; e.currentTarget.style.borderColor = 'var(--border-default, #E8E6E1)'; }}
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Space>
                  <span style={{ width: 22, height: 22, borderRadius: '50%', background: '#4B3FE3', color: '#fff', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 600 }}>
                    {i + 1}
                  </span>
                  <span style={{ color: 'var(--text-primary, #1A1A2E)', fontSize: 14, fontWeight: 600 }}>
                    {step.label}
                  </span>
                </Space>
                <Text type="secondary" style={{ fontSize: 12, minHeight: 34, display: 'block' }}>{step.desc}</Text>
                <Space size={4} style={{ color: 'var(--text-tertiary, #8E8E9E)', fontSize: 12 }}>
                  点击前往 <RightOutlined style={{ fontSize: 10 }} />
                </Space>
              </Space>
            </div>
          ))}
        </div>
        <Alert
          type="info"
          showIcon
          style={{ marginTop: 12 }}
          message="演示脚本建议（6 分钟）"
          description="① 驾驶舱首屏展示运营态势（30s）→ ② 治理工作台讲加工链路三视图与血缘故事线（60s）→ ③ 权限沙盘用同一问题演示密级隔离（60s）→ ④ 活数据问答直出表格/图表（60s）→ ⑤ 证据链展示检索/推理全链路（60s）→ ⑥ ROI 对比量化效益（60s）+ 互动问答（30s）。"
        />
      </Card>
    </>
  );
}