'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { Card, Row, Col, Spin, Space, Typography, Tag, Empty, Alert, Button } from 'antd';
import { Line, Column, Pie } from '@ant-design/charts';
import {
  DashboardOutlined, ExperimentOutlined, DatabaseOutlined, FileSearchOutlined,
  LineChartOutlined, FireOutlined, TeamOutlined, MessageOutlined, AimOutlined,
  SmileOutlined, RightOutlined, ApartmentOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { analyticsApi, chatApi } from '@/services/api';

const { Text, Title, Paragraph } = Typography;

// P1-17 Task 13.4：AI 指挥驾驶舱（演示首屏）
// 复用数据看板同一 analytics 数据源（不新造指标），聚合为演示首屏：
// 日活 / 对话量 / 命中率 / 满意度 KPI + 对话趋势 + 热门问答 TOP + 低质量分布。
// P1-17 Task 13.6：5 分钟演示故事线落地（步骤导航卡，点击跳转对应页）。

const STORY_STEPS = [
  { key: 'cockpit', label: '驾驶舱首屏', desc: '全局运营态势一目了然', icon: <DashboardOutlined />, path: '/governance/demo-cockpit', active: true },
  // P1-16 Task 12.3：治理工作台（加工链路三视图 + 血缘故事线）接入演示故事线
  { key: 'govdemo', label: '治理工作台', desc: '加工链路三视图可视化', icon: <ApartmentOutlined />, path: '/governance/governance-demo' },
  { key: 'sandbox', label: '权限沙盘', desc: '密级隔离对比演示', icon: <ExperimentOutlined />, path: '/governance/compliance-sandbox' },
  { key: 'livedata', label: '活数据问答', desc: '自然语言问业务库 → 表格/图表', icon: <DatabaseOutlined />, path: '/governance/live-data' },
  { key: 'evidence', label: '证据链', desc: '检索/推理全链路追溯', icon: <FileSearchOutlined />, path: '/governance/evidence' },
  { key: 'roi', label: 'ROI 对比', desc: '效益量化与目标对比', icon: <LineChartOutlined />, path: '/governance/roi' },
];

interface OverviewData {
  chat?: { total_sessions?: number; today_messages?: number; avg_rating?: number };
  users?: { dau?: number; wau?: number; mau?: number };
  quality?: { hit_rate?: number; satisfaction_rate?: number; avg_latency_ms?: number; satisfaction_score?: number };
  knowledge?: { total_bases?: number; total_items?: number };
}

interface ChatData {
  daily_messages?: Array<{ date: string; count: number }>;
  daily_ai_messages?: Array<{ date: string; count: number }>;
}

interface HotItem { question: string; count?: number; usage_count?: number; ask_count?: number; }

const pct = (v?: number) => Math.round((v ?? 0) * 1000) / 10;

const KpiCard: React.FC<{ title: string; tip?: string; value: React.ReactNode; unit?: string; icon: React.ReactNode; color: string }> = ({ title, tip, value, unit, icon, color }) => (
  <Card size="small" style={{ height: '100%' }}>
    <Space direction="vertical" size={6}>
      <Space>
        <span style={{ color }}>{icon}</span>
        <Text type="secondary" style={{ fontSize: 13 }}>{title}</Text>
      </Space>
      <div>
        <Text style={{ fontSize: 30, fontWeight: 700, color: 'var(--text-primary, #1A1A2E)' }}>{value}</Text>
        {unit && <Text type="secondary" style={{ fontSize: 13, marginLeft: 4 }}>{unit}</Text>}
      </div>
      {tip && <Text type="secondary" style={{ fontSize: 11 }}>{tip}</Text>}
    </Space>
  </Card>
);

export default function DemoCockpitPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [chat, setChat] = useState<ChatData | null>(null);
  const [hot, setHot] = useState<HotItem[]>([]);
  const [lowQuality, setLowQuality] = useState<Array<{ rating: number; count: number }>>([]);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [ovRes, chatRes, hotRes, lowRes] = await Promise.all([
        analyticsApi.getOverview({ days: 30 }),
        analyticsApi.getChat({ days: 30 }),
        chatApi.getHotQuestions({ limit: 10 }),
        analyticsApi.getLowQualityDist({ days: 30 }),
      ]);
      setOverview(ovRes.data?.data || {});
      setChat(chatRes.data?.data || {});
      setHot(hotRes.data?.data?.items || []);
      setLowQuality(lowRes.data?.data?.items || []);
    } catch (err) {
      console.error('驾驶舱数据加载失败', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  const trendData = (chat?.daily_ai_messages || []).map((d) => ({ date: d.date, 对话量: d.count }));
  const lowQualityData = lowQuality.map((d) => ({ 评分: `${d.rating} 分`, 数量: d.count }));

  const hotRankMax = Math.max(...hot.map((h) => h.count ?? h.ask_count ?? h.usage_count ?? 0), 1);

  return (
    <div style={{ maxWidth: 1280, margin: '0 auto' }}>
      {/* 演示横幅 */}
      <div style={{
        background: 'linear-gradient(120deg, #1A1A2E 0%, #2D3B5E 55%, #4B3FE3 100%)',
        borderRadius: 12, padding: '20px 24px', color: '#fff', marginBottom: 16,
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12,
      }}>
        <div>
          <Title level={4} style={{ color: '#fff', margin: 0 }}>AI 指挥驾驶舱（演示首屏）</Title>
          <Text style={{ color: 'rgba(255,255,255,0.75)', fontSize: 13 }}>
            运营态势 · 对话质量 · 热门问答 · 质量短板，一屏览尽（数据源与数据看板一致）
          </Text>
        </div>
        <Tag color="gold" style={{ margin: 0, fontSize: 12 }}>演示模式</Tag>
      </div>

      {loading ? (
        <div style={{ textAlign: 'center', padding: 80 }}><Spin tip="加载驾驶舱数据..." /></div>
      ) : (
        <>
          {/* KPI 卡片 */}
          <Row gutter={[16, 16]}>
            <Col xs={12} md={6}>
              <KpiCard title="日活用户" value={overview?.users?.dau ?? 0} unit="人" icon={<TeamOutlined />} color="#4B3FE3" tip={`周活 ${overview?.users?.wau ?? 0} · 月活 ${overview?.users?.mau ?? 0}`} />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="周期对话量" value={overview?.chat?.today_messages ?? 0} unit="条" icon={<MessageOutlined />} color="#2D6A6A" tip={`会话总数 ${overview?.chat?.total_sessions ?? 0}`} />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="问答命中率" value={pct(overview?.quality?.hit_rate)} unit="%" icon={<AimOutlined />} color="#B7791F" tip="有引用来源的助手消息占比" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="满意度" value={pct(overview?.quality?.satisfaction_rate)} unit="%" icon={<SmileOutlined />} color="#B91C1C" tip={`评分 ${overview?.quality?.satisfaction_score ?? 0}/5 · 平均响应 ${overview?.quality?.avg_latency_ms ?? 0}ms`} />
            </Col>
          </Row>

          {/* 图表区 */}
          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} lg={14}>
              <Card size="small" title="智能对话量趋势（近 30 天）">
                {trendData.length < 2 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本周期暂无趋势数据" style={{ height: 280, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <Line
                    data={trendData}
                    xField="date"
                    yField="对话量"
                    height={280}
                    autoFit
                    color="#4B3FE3"
                    smooth
                    point={{ size: 3, shape: 'circle' }}
                    xAxis={{ label: { autoRotate: true, style: { fontSize: 10 } } }}
                  />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={10}>
              <Card size="small" title={<Space><FireOutlined style={{ color: '#E8590C' }} />热门问答 TOP</Space>}>
                {hot.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无热门问答" style={{ height: 280, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflow: 'auto' }}>
                    {hot.map((h, i) => {
                      const c = h.count ?? h.usage_count ?? 0;
                      return (
                        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ width: 20, textAlign: 'center', fontWeight: 700, color: i < 3 ? '#E8590C' : 'var(--text-tertiary, #8E8E9E)' }}>{i + 1}</span>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontSize: 13, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{h.question}</div>
                            <div style={{ height: 6, background: '#F0EFEB', borderRadius: 3, marginTop: 3 }}>
                              <div style={{ width: `${Math.round((c / hotRankMax) * 100)}%`, height: 6, background: '#4B3FE3', borderRadius: 3 }} />
                            </div>
                          </div>
                          <Text type="secondary" style={{ fontSize: 12 }}>{c}</Text>
                        </div>
                      );
                    })}
                  </div>
                )}
              </Card>
            </Col>
          </Row>

          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} lg={10}>
              <Card size="small" title="低质量反馈分布（评分 1-5）">
                {lowQualityData.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无评分反馈" style={{ height: 260, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <Column
                    data={lowQualityData}
                    xField="评分"
                    yField="数量"
                    height={260}
                    autoFit
                    color={({ 评分 }: any) => {
                      const r = Number(评分.replace('分', ''));
                      return r <= 2 ? '#B91C1C' : r === 3 ? '#B7791F' : '#2D6A6A';
                    }}
                    label={{ position: 'top', style: { fontSize: 11 } }}
                    columnStyle={{ radius: [4, 4, 0, 0] }}
                  />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={14}>
              <Card size="small" title="知识库规模">
                <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', marginBottom: 12 }}>
                  <Tag color="blue">知识库 {overview?.knowledge?.total_bases ?? 0} 个</Tag>
                  <Tag color="geekblue">知识条目 {overview?.knowledge?.total_items ?? 0} 条</Tag>
                  <Tag color="cyan">会话 {overview?.chat?.total_sessions ?? 0} 个</Tag>
                </div>
                <Pie
                  data={[
                    { type: '命中（有来源）', value: Math.max(0, pct(overview?.quality?.hit_rate)) },
                    { type: '未命中（无来源）', value: Math.max(0, 100 - pct(overview?.quality?.hit_rate)) },
                  ]}
                  angleField="value"
                  colorField="type"
                  height={240}
                  autoFit
                  innerRadius={0.6}
                  radius={0.9}
                  statistic={{ title: false, content: { formatter: () => `${pct(overview?.quality?.hit_rate)}%`, style: { fontSize: 18, fontWeight: 600 } } }}
                  label={{ text: (d: any) => `${d.type} ${d.value}%` }}
                  legend={{ position: 'bottom' }}
                  colors={['#4B3FE3', '#E8E6E1']}
                />
              </Card>
            </Col>
          </Row>
        </>
      )}

      {/* 5 分钟演示故事线 */}
      <Card
        size="small"
        title={<Space><DashboardOutlined />5 分钟演示故事线</Space>}
        style={{ marginTop: 16 }}
      >
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: 12 }}>
          {STORY_STEPS.map((step, i) => (
            <div
              key={step.key}
              onClick={() => router.push(step.path)}
              style={{
                border: `1px solid ${step.active ? '#4B3FE3' : 'var(--border-default, #E8E6E1)'}`,
                borderRadius: 10,
                padding: '12px 14px',
                cursor: 'pointer',
                background: step.active ? 'rgba(75,63,227,0.06)' : '#fff',
                transition: 'box-shadow 120ms, border-color 120ms',
              }}
              onMouseEnter={(e) => { e.currentTarget.style.boxShadow = '0 4px 12px rgba(26,26,46,0.10)'; }}
              onMouseLeave={(e) => { e.currentTarget.style.boxShadow = 'none'; }}
            >
              <Space direction="vertical" size={4} style={{ width: '100%' }}>
                <Space>
                  <span style={{ width: 22, height: 22, borderRadius: '50%', background: step.active ? '#4B3FE3' : '#E8E6E1', color: step.active ? '#fff' : 'var(--text-tertiary, #8E8E9E)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 600 }}>
                    {i + 1}
                  </span>
                  <span style={{ color: step.active ? '#4B3FE3' : 'var(--text-primary, #1A1A2E)', fontSize: 14, fontWeight: 600 }}>
                    {step.label}
                  </span>
                </Space>
                <Text type="secondary" style={{ fontSize: 12, minHeight: 34, display: 'block' }}>{step.desc}</Text>
                <Space size={4} style={{ color: step.active ? '#4B3FE3' : 'var(--text-tertiary, #8E8E9E)', fontSize: 12 }}>
                  {step.active ? '当前页面' : '点击前往'} <RightOutlined style={{ fontSize: 10 }} />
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
    </div>
  );
}
