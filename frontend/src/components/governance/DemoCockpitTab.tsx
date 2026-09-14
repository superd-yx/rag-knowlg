'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Card, Row, Col, Spin, Space, Typography, Tag, Empty } from 'antd';
import { Line, Column, Pie } from '@ant-design/charts';
import {
  DashboardOutlined, TeamOutlined, MessageOutlined, AimOutlined, SmileOutlined, FireOutlined,
} from '@ant-design/icons';
import { analyticsApi, chatApi } from '@/services/api';
import { DemoStoryLine } from './DemoStoryLine';
import { useThemeTokens } from './useThemeTokens';

const { Text, Title } = Typography;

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
        <Text type="secondary" style={{ fontSize: 'var(--text-base)' }}>{title}</Text>
      </Space>
      <div>
        <Text style={{ fontSize: 30, fontWeight: 700, color: 'var(--text-primary)' }}>{value}</Text>
        {unit && <Text type="secondary" style={{ fontSize: 'var(--text-base)', marginLeft: 4 }}>{unit}</Text>}
      </div>
      {tip && <Text type="secondary" style={{ fontSize: 'var(--text-xs)' }}>{tip}</Text>}
    </Space>
  </Card>
);

/**
 * 演示驾驶舱（原 /governance/demo-cockpit，已收敛为 demo-center 页内 Tab）。
 * 复用数据看板同一 analytics 数据源（不新造指标）：日活 / 对话量 / 命中率 / 满意度 KPI
 * + 对话趋势 + 热门问答 TOP + 低质量分布。
 */
export default function DemoCockpitTab() {
  const tokens = useThemeTokens();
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
    <div>
      {/* 演示横幅 */}
      <div style={{
        background: 'linear-gradient(120deg, var(--accent-primary) 0%, var(--accent-primary-hover) 100%)',
        borderRadius: 'var(--radius-lg)', padding: 'var(--space-5) var(--space-6)', color: 'var(--accent-on-primary)',
        marginBottom: 'var(--space-4)', display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        flexWrap: 'wrap', gap: 'var(--space-3)',
      }}>
        <div>
          <Title level={4} style={{ color: 'var(--accent-on-primary)', margin: 0 }}>AI 指挥驾驶舱（演示首屏）</Title>
          <Text style={{ color: 'var(--accent-on-primary)', opacity: 0.75, fontSize: 'var(--text-base)' }}>
            运营态势 · 对话质量 · 热门问答 · 质量短板，一屏览尽（数据源与数据看板一致）
          </Text>
        </div>
        <Tag color="gold" style={{ margin: 0, fontSize: 'var(--text-sm)' }}>演示模式</Tag>
      </div>

      {loading ? (
        <div className="loading-state"><span className="loading-spinner" /><span className="loading-text">加载驾驶舱数据…</span></div>
      ) : (
        <>
          {/* KPI 卡片 */}
          <Row gutter={[16, 16]}>
            <Col xs={12} md={6}>
              <KpiCard title="日活用户" value={overview?.users?.dau ?? 0} unit="人" icon={<TeamOutlined />} color="var(--accent-primary)" tip={`周活 ${overview?.users?.wau ?? 0} · 月活 ${overview?.users?.mau ?? 0}`} />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="周期对话量" value={overview?.chat?.today_messages ?? 0} unit="条" icon={<MessageOutlined />} color="var(--accent-teal)" tip={`会话总数 ${overview?.chat?.total_sessions ?? 0}`} />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="问答命中率" value={pct(overview?.quality?.hit_rate)} unit="%" icon={<AimOutlined />} color="var(--accent-gold)" tip="有文档来源或数据库查询命中的助手消息占比" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="满意度" value={pct(overview?.quality?.satisfaction_rate)} unit="%" icon={<SmileOutlined />} color="var(--status-error)" tip={`评分 ${overview?.quality?.satisfaction_score ?? 0}/5 · 平均响应 ${overview?.quality?.avg_latency_ms ?? 0}ms`} />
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
                    color={tokens.brand}
                    smooth
                    point={{ size: 3, shape: 'circle' }}
                    xAxis={{ label: { autoRotate: true, style: { fontSize: 10 } } }}
                  />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={10}>
              <Card size="small" title={<Space><FireOutlined style={{ color: 'var(--status-warning)' }} />热门问答 TOP</Space>}>
                {hot.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无热门问答" style={{ height: 280, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 8, maxHeight: 280, overflow: 'auto' }}>
                    {hot.map((h, i) => {
                      const c = h.count ?? h.usage_count ?? 0;
                      return (
                        <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                          <span style={{ width: 20, textAlign: 'center', fontWeight: 700, color: i < 3 ? 'var(--status-warning)' : 'var(--text-tertiary)' }}>{i + 1}</span>
                          <div style={{ flex: 1, minWidth: 0 }}>
                            <div style={{ fontSize: 'var(--text-base)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{h.question}</div>
                            <div style={{ height: 6, background: 'var(--bg-subtle)', borderRadius: 'var(--radius-sm)', marginTop: 3 }}>
                              <div style={{ width: `${Math.round((c / hotRankMax) * 100)}%`, height: 6, background: 'var(--accent-primary)', borderRadius: 'var(--radius-sm)' }} />
                            </div>
                          </div>
                          <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>{c}</Text>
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
                      return r <= 2 ? tokens.error : r === 3 ? tokens.warning : tokens.teal;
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
                    { type: '命中（有来源/数据查询）', value: Math.max(0, pct(overview?.quality?.hit_rate)) },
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
                  colors={[tokens.brand, tokens.border]}
                />
              </Card>
            </Col>
          </Row>
        </>
      )}

      {/* 演示故事线（共享定义） */}
      <Card size="small" title={<Space><DashboardOutlined />5 分钟演示故事线</Space>} style={{ marginTop: 'var(--space-4)' }}>
        <DemoStoryLine activeKey="cockpit" />
      </Card>
    </div>
  );
}
