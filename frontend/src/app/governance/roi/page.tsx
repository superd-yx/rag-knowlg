'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { Card, Row, Col, Spin, InputNumber, Space, Typography, Tag, Alert, Statistic, Empty } from 'antd';
import { Column, Line } from '@ant-design/charts';
import { RiseOutlined, ClockCircleOutlined, AimOutlined, TeamOutlined, CalculatorOutlined } from '@ant-design/icons';
import { analyticsApi } from '@/services/api';

const { Text, Title, Paragraph } = Typography;

// P1-17 Task 13.2：ROI / 效益对比页
// 检索时间 / 人工干预率 / 问答命中率 前后对比（基线 vs 当前），
// 「当前」全部来自真实运营指标（analytics overview/chat），基线为目标值（可配置，localStorage 持久化）。
// 图表复用 @ant-design/charts。

interface OverviewData {
  chat?: { total_sessions?: number; today_messages?: number };
  users?: { dau?: number; mau?: number };
  quality?: {
    hit_rate?: number;
    satisfaction_rate?: number;
    avg_latency_ms?: number;
    hallucination_rate?: number | null;
  };
}

interface ChatData {
  daily_messages?: Array<{ date: string; count: number }>;
  daily_ai_messages?: Array<{ date: string; count: number }>;
  total_messages?: number;
  avg_latency_ms?: number;
}

const readNum = (key: string, def: number) => {
  if (typeof window === 'undefined') return def;
  const v = Number(localStorage.getItem(key));
  return Number.isFinite(v) && v > 0 ? v : def;
};
const writeNum = (key: string, v: number) => {
  if (typeof window !== 'undefined') localStorage.setItem(key, String(v));
};

export default function RoiPage() {
  const [loading, setLoading] = useState(true);
  const [overview, setOverview] = useState<OverviewData | null>(null);
  const [chat, setChat] = useState<ChatData | null>(null);

  // 可配置基线（目标值）
  const [baselineManualMs, setBaselineManualMs] = useState(() => readNum('roi_baseline_manual_ms', 30000));   // 人工单次检索耗时 ms
  const [targetHitRate, setTargetHitRate] = useState(() => readNum('roi_target_hit_rate', 85));               // 目标命中率 %
  const [targetIntervention, setTargetIntervention] = useState(() => readNum('roi_target_intervention', 15)); // 目标人工干预率 %
  const [hourlyCost, setHourlyCost] = useState(() => readNum('roi_hourly_cost', 100));                        // 人力成本 元/小时

  useEffect(() => { writeNum('roi_baseline_manual_ms', baselineManualMs); }, [baselineManualMs]);
  useEffect(() => { writeNum('roi_target_hit_rate', targetHitRate); }, [targetHitRate]);
  useEffect(() => { writeNum('roi_target_intervention', targetIntervention); }, [targetIntervention]);
  useEffect(() => { writeNum('roi_hourly_cost', hourlyCost); }, [hourlyCost]);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [ovRes, chatRes] = await Promise.all([
        analyticsApi.getOverview({ days: 30 }),
        analyticsApi.getChat({ days: 30 }),
      ]);
      setOverview(ovRes.data?.data || {});
      setChat(chatRes.data?.data || {});
    } catch (err: any) {
      // 保持页面可用，指标按 0 展示
      console.error('ROI 数据加载失败', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  // ===== 当前真实指标 =====
  const currentLatencyMs = overview?.quality?.avg_latency_ms ?? 0;
  const currentHitRate = Math.round((overview?.quality?.hit_rate ?? 0) * 1000) / 10;
  const currentIntervention = Math.round((overview?.quality?.hallucination_rate ?? 0) * 1000) / 10;
  const messageCount = overview?.chat?.today_messages ?? chat?.total_messages ?? 0;
  const dau = overview?.users?.dau ?? 0;

  // ===== 对比计算 =====
  const latencyDelta = baselineManualMs > 0 ? Math.round(((baselineManualMs - currentLatencyMs) / baselineManualMs) * 1000) / 10 : 0;
  const hitDelta = Math.round((currentHitRate - targetHitRate) * 10) / 10;
  const interventionDelta = Math.round((targetIntervention - currentIntervention) * 10) / 10;

  // 节省检索时间（小时）= 问答量 × (人工耗时 - AI 耗时)
  const savedMs = Math.max(0, baselineManualMs - currentLatencyMs);
  const savedHours = (messageCount * savedMs) / 1000 / 3600;
  const savedCost = savedHours * hourlyCost;

  // ===== 图表数据 =====
  const latencyChartData = [
    { 指标: '人工检索（基线）', 检索耗时: Math.round(baselineManualMs / 100) / 10, 单位: '秒' },
    { 指标: 'AI 问答（当前）', 检索耗时: Math.round(currentLatencyMs / 100) / 10, 单位: '秒' },
  ];
  const rateChartData = [
    { 指标: '问答命中率', 类别: '目标基线', 值: targetHitRate },
    { 指标: '问答命中率', 类别: '当前实际', 值: currentHitRate },
    { 指标: '人工干预率', 类别: '目标基线', 值: targetIntervention },
    { 指标: '人工干预率', 类别: '当前实际', 值: currentIntervention },
  ];

  const trendData = (chat?.daily_ai_messages || []).map((d) => ({ date: d.date, count: d.count }));

  const metricCard = (
    title: string, icon: React.ReactNode, current: number | string, baseline: number | string,
    delta: number, good: boolean, unit?: string,
  ) => (
    <Card size="small" style={{ height: '100%' }}>
      <Space direction="vertical" size={8} style={{ width: '100%' }}>
        <Space>
          {icon}
          <Text strong>{title}</Text>
        </Space>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, flexWrap: 'wrap' }}>
          <Statistic value={current} valueStyle={{ fontSize: 26, fontWeight: 700, color: 'var(--brand, #4B3FE3)' }} suffix={unit} />
          <Tag color={good ? 'green' : 'red'} style={{ margin: 0 }}>
            {good ? '+' : ''}{delta}%
          </Tag>
        </div>
        <Text type="secondary" style={{ fontSize: 12 }}>基线 / 目标：{baseline}{unit || ''}</Text>
        <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>{title}对比</Paragraph>
      </Space>
    </Card>
  );

  if (loading) {
    return (
      <div style={{ textAlign: 'center', padding: 80 }}>
        <Spin tip="加载运营指标..." />
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1200, margin: '0 auto' }}>
      <Title level={4} style={{ marginTop: 0 }}>ROI / 效益对比</Title>
      <Paragraph type="secondary" style={{ marginBottom: 16 }}>
        「当前」数据来自数据看板真实运营指标（平均响应时间 / 命中率 / 反馈与 QA 统计）；
        「基线 / 目标值」可配置并本地持久化，用于演示 AI 知识库相对人工检索的投入产出。
      </Paragraph>

      {/* 基线配置 */}
      <Card size="small" title={<Space><CalculatorOutlined />基线 / 目标值配置（可编辑，自动持久化）</Space>} style={{ marginBottom: 16 }}>
        <Row gutter={[16, 12]}>
          <Col xs={12} md={6}>
            <Space direction="vertical" size={2}>
              <Text type="secondary" style={{ fontSize: 12 }}>人工单次检索耗时（ms）</Text>
              <InputNumber min={1000} max={3600000} step={1000} value={baselineManualMs} onChange={(v) => v != null && setBaselineManualMs(v)} style={{ width: '100%' }} />
            </Space>
          </Col>
          <Col xs={12} md={6}>
            <Space direction="vertical" size={2}>
              <Text type="secondary" style={{ fontSize: 12 }}>目标问答命中率（%）</Text>
              <InputNumber min={0} max={100} step={1} value={targetHitRate} onChange={(v) => v != null && setTargetHitRate(v)} style={{ width: '100%' }} />
            </Space>
          </Col>
          <Col xs={12} md={6}>
            <Space direction="vertical" size={2}>
              <Text type="secondary" style={{ fontSize: 12 }}>目标人工干预率（%）</Text>
              <InputNumber min={0} max={100} step={1} value={targetIntervention} onChange={(v) => v != null && setTargetIntervention(v)} style={{ width: '100%' }} />
            </Space>
          </Col>
          <Col xs={12} md={6}>
            <Space direction="vertical" size={2}>
              <Text type="secondary" style={{ fontSize: 12 }}>人力成本（元/小时）</Text>
              <InputNumber min={0} max={10000} step={10} value={hourlyCost} onChange={(v) => v != null && setHourlyCost(v)} style={{ width: '100%' }} />
            </Space>
          </Col>
        </Row>
      </Card>

      {/* 三指标对比卡 */}
      <Row gutter={16}>
        <Col xs={24} md={8}>
          {metricCard('平均检索 / 响应时间', <ClockCircleOutlined style={{ color: '#4B3FE3' }} />, Math.round(currentLatencyMs), Math.round(baselineManualMs), latencyDelta, true, 'ms')}
        </Col>
        <Col xs={24} md={8}>
          {metricCard('问答命中率', <AimOutlined style={{ color: '#2D6A6A' }} />, currentHitRate, targetHitRate, hitDelta, currentHitRate >= targetHitRate, '%')}
        </Col>
        <Col xs={24} md={8}>
          {metricCard('人工干预率', <TeamOutlined style={{ color: '#B7791F' }} />, currentIntervention, targetIntervention, interventionDelta, currentIntervention <= targetIntervention, '%')}
        </Col>
      </Row>

      {/* 投入产出估算 */}
      <Card size="small" style={{ marginTop: 16 }}>
        <Space direction="vertical" size={8}>
          <Space>
            <RiseOutlined style={{ color: '#2D6A6A' }} />
            <Text strong>投入产出估算（基于真实问答量）</Text>
            <Tag color="green" style={{ margin: 0 }}>周期内问答量 {messageCount} 条</Tag>
            <Tag color="blue" style={{ margin: 0 }}>日活 {dau} 人</Tag>
          </Space>
          <Text style={{ fontSize: 14 }}>
            若单次问答平均节省 {Math.round(savedMs / 100) / 10} 秒（{Math.round(baselineManualMs)}ms 人工检索 → {currentLatencyMs}ms AI 响应），
            周期内累计节省约 <Text strong style={{ color: '#2D6A6A' }}>{savedHours.toFixed(1)} 小时</Text>，
            按 {hourlyCost} 元/小时折算约 <Text strong style={{ color: '#2D6A6A' }}>{savedCost.toFixed(0)} 元</Text> 人力成本。
          </Text>
        </Space>
      </Card>

      {/* 图表 */}
      <Row gutter={16} style={{ marginTop: 16 }}>
        <Col xs={24} lg={12}>
          <Card size="small" title="检索耗时对比（基线 vs 当前）">
            <Column
              data={latencyChartData}
              xField="指标"
              yField="检索耗时"
              height={260}
              autoFit
              color={({ 指标 }: any) => (指标.startsWith('AI') ? '#4B3FE3' : '#B8B8C4')}
              label={{ position: 'top', style: { fontSize: 11 } }}
              columnStyle={{ radius: [4, 4, 0, 0] }}
            />
          </Card>
        </Col>
        <Col xs={24} lg={12}>
          <Card size="small" title="命中率 / 干预率对比（目标基线 vs 当前实际）">
            <Column
              data={rateChartData}
              xField="指标"
              yField="值"
              colorField="类别"
              group
              height={260}
              autoFit
              colors={['#B8B8C4', '#4B3FE3']}
              label={{ position: 'top', style: { fontSize: 10 } }}
              legend={{ position: 'top' }}
            />
          </Card>
        </Col>
      </Row>

      <Card size="small" title="智能问答量趋势（近 30 天，AI 回答消息数）" style={{ marginTop: 16 }}>
        {trendData.length < 2 ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="本周期暂无对话趋势数据" style={{ height: 260, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
        ) : (
          <Line
            data={trendData}
            xField="date"
            yField="count"
            height={260}
            autoFit
            color="#4B3FE3"
            point={{ size: 3, shape: 'circle' }}
            xAxis={{ label: { autoRotate: true, style: { fontSize: 10 } } }}
            smooth
          />
        )}
      </Card>

      <Alert
        type="info"
        showIcon
        style={{ marginTop: 16, background: 'rgb(232, 234, 240)', borderColor: 'rgb(214, 218, 228)' }}
        message="数据口径说明"
        description="平均响应时间来自 ChatMessage.latency_ms 均值；问答命中率 = 有引用来源的助手消息占比；人工干预率 = 无引用来源消息占比（需人工核实，近似口径）。所有指标与数据看板共用同一 analytics API 与统计口径。"
      />
    </div>
  );
}
