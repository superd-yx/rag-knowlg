'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { Card, Row, Col, Spin, Space, Typography, Tag, Empty, Button, Select, Input, Alert, Timeline, message } from 'antd';
import { Pie, Column } from '@ant-design/charts';
import {
  DashboardOutlined, ApartmentOutlined, FundOutlined, SafetyCertificateOutlined,
  DatabaseOutlined, FileSearchOutlined, LineChartOutlined, RightOutlined, AimOutlined, AuditOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { governanceApi } from '@/services/api';
import type { GovernancePipelineRun, LineageData, QualityDashboard } from '@/types';
import { fmtTime } from '@/lib/time';
import PipelineFlowDiagram from '@/components/governance/PipelineFlowDiagram';

const { Text, Title } = Typography;

/** 演示故事线（与 demo-cockpit 串联，治理链路为新增一站） */
const STORY_STEPS = [
  { key: 'cockpit', label: '演示驾驶舱', desc: '全局运营态势一屏览', icon: <DashboardOutlined />, path: '/governance/demo-cockpit' },
  { key: 'govtrace', label: '治理链路', desc: '加工链路三视图可视化', icon: <ApartmentOutlined />, path: '/governance/governance-demo', active: true },
  { key: 'sandbox', label: '权限沙盘', desc: '密级隔离对比演示', icon: <SafetyCertificateOutlined />, path: '/governance/compliance-sandbox' },
  { key: 'livedata', label: '活数据问答', desc: '自然语言问业务库', icon: <DatabaseOutlined />, path: '/governance/live-data' },
  { key: 'evidence', label: '证据链', desc: '检索/推理全链路追溯', icon: <FileSearchOutlined />, path: '/governance/evidence' },
  { key: 'roi', label: 'ROI 对比', desc: '效益量化与目标对比', icon: <LineChartOutlined />, path: '/governance/roi' },
];

const SOURCE_LABELS: Record<string, string> = { document: '文件', sync: '同步', api: '接口' };

const KpiCard: React.FC<{ title: string; tip?: string; value: React.ReactNode; unit?: string; icon: React.ReactNode; color: string }> = ({ title, tip, value, unit, icon, color }) => (
  <Card size="small" style={{ height: '100%' }}>
    <Space direction="vertical" size={6}>
      <Space>
        <span style={{ color }}>{icon}</span>
        <Text type="secondary" style={{ fontSize: 13 }}>{title}</Text>
      </Space>
      <div>
        <Text style={{ fontSize: 28, fontWeight: 700, color: 'var(--text-primary, #1A1A2E)' }}>{value}</Text>
        {unit && <Text type="secondary" style={{ fontSize: 13, marginLeft: 4 }}>{unit}</Text>}
      </div>
      {tip && <Text type="secondary" style={{ fontSize: 11 }}>{tip}</Text>}
    </Space>
  </Card>
);

/**
 * 数据治理工作台（P1-16 Task 12.3 演示视图）
 *
 * 引导式大屏：链路图（复用 PipelineFlowDiagram）+ 质量分聚合 + 血缘故事线串成演示，
 * 底部嵌入「演示故事线」引导（可跳转 demo-cockpit / 权限沙盘 / 活数据问答 / 证据链 / ROI）。
 */
export default function GovernanceDemoPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);

  // 批次选择（复用 PipelineRun 列表数据源）
  const [runs, setRuns] = useState<GovernancePipelineRun[]>([]);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);

  // 质量分聚合
  const [quality, setQuality] = useState<QualityDashboard | null>(null);

  // 血缘故事线
  const [lineage, setLineage] = useState<LineageData | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);
  const [assetKeyword, setAssetKeyword] = useState('');

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const [runRes, qRes] = await Promise.all([
        governanceApi.listPipelineRuns({ page_size: 10 }),
        governanceApi.getQuality().catch(() => null),
      ]);
      const items: GovernancePipelineRun[] = runRes.data?.data?.items || [];
      setRuns(items);
      setQuality(qRes?.data?.data || null);
      if (items.length > 0) setSelectedRunId(items[0].run_id);
    } catch (err) {
      console.error('治理工作台数据加载失败', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  const fetchLineage = useCallback(async (assetId: string) => {
    setLineageLoading(true);
    try {
      const resp = await governanceApi.getLineage(assetId);
      setLineage(resp.data?.data || null);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载血缘故事线失败');
      setLineage(null);
    } finally {
      setLineageLoading(false);
    }
  }, []);

  const handleLineageSearch = () => {
    const kw = assetKeyword.trim();
    if (!kw) { message.warning('请输入资产 ID 或标题关键词'); return; }
    // 优先匹配列表中的 source_id；否则视为资产 ID 直接查询
    const hit = runs.find((r) => r.run_id === kw || (r.source_title || '').includes(kw));
    const assetId = hit?.source_id || kw;
    fetchLineage(assetId);
  };

  const bucketData = quality ? [
    { type: '高 ≥0.9', value: quality.buckets.high_ge_0_9 },
    { type: '中 0.6-0.9', value: quality.buckets.medium_0_6_0_9 },
    { type: '低 <0.6', value: quality.buckets.low_lt_0_6 },
    { type: '无评分', value: quality.buckets.none },
  ] : [];

  const bySourceData = (quality?.by_source_type || []).map((b) => ({
    type: SOURCE_LABELS[b.source_type] || b.source_type,
    批次: b.count,
    平均分: b.avg_quality_score != null ? Math.round(b.avg_quality_score * 100) : 0,
  }));

  return (
    <div style={{ maxWidth: 1280, margin: '0 auto' }}>
      {/* 演示横幅 */}
      <div style={{
        background: 'linear-gradient(120deg, #1A1A2E 0%, #2D3B5E 55%, #4B3FE3 100%)',
        borderRadius: 12, padding: '20px 24px', color: '#fff', marginBottom: 16,
        display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 12,
      }}>
        <div>
          <Title level={4} style={{ color: '#fff', margin: 0 }}>数据治理工作台（引导式演示）</Title>
          <Text style={{ color: 'rgba(255,255,255,0.75)', fontSize: 13 }}>
            加工链路三视图 · 质量分聚合 · 血缘故事线 —— 同一底层 PipelineRun 数据，一屏讲清治理链路
          </Text>
        </div>
        <Tag color="gold" style={{ margin: 0, fontSize: 12 }}>演示模式</Tag>
      </div>

      {loading ? (
        <div style={{ textAlign: 'center', padding: 80 }}><Spin tip="加载治理工作台数据..." /></div>
      ) : (
        <>
          {/* 质量分 KPI */}
          <Row gutter={[16, 16]}>
            <Col xs={12} md={6}>
              <KpiCard title="累计加工批次" value={quality?.total_runs ?? runs.length} unit="批" icon={<FundOutlined />} color="#4B3FE3" tip="LineageRecord 血缘记录数" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="平均质量分" value={quality?.avg_quality_score != null ? Math.round(quality.avg_quality_score * 100) : '-'} unit="/100" icon={<AimOutlined />} color="#2D6A6A" tip="全部血缘记录质量分均值" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="高质资产" value={quality?.buckets.high_ge_0_9 ?? 0} unit="条" icon={<SafetyCertificateOutlined />} color="#B7791F" tip="质量分 ≥0.9 的血缘记录" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="低质资产" value={quality?.buckets.low_lt_0_6 ?? 0} unit="条" icon={<AuditOutlined />} color="#B91C1C" tip="质量分 <0.6，需人工复核" />
            </Col>
          </Row>

          {/* 链路图 + 批次选择 */}
          <Card
            size="small"
            title={<Space><ApartmentOutlined />治理链路图（三视图共用 PipelineRun 数据）</Space>}
            style={{ marginTop: 16 }}
            extra={
              <Space>
                <Select
                  placeholder="选择批次"
                  style={{ width: 260 }}
                  value={selectedRunId ?? undefined}
                  onChange={(v) => setSelectedRunId(v)}
                  options={runs.map((r) => ({ value: r.run_id, label: `${r.source_title || r.run_id}（${r.run_id.slice(0, 8)}）` }))}
                  showSearch
                  optionFilterProp="label"
                />
                <Button size="small" onClick={() => router.push('/governance/lineage-trace')}>进入运维视图 →</Button>
              </Space>
            }
          >
            {selectedRunId ? (
              <PipelineFlowDiagram runId={selectedRunId} filterMode="all" compact />
            ) : (
              <Empty description="暂无治理批次数据" />
            )}
          </Card>

          {/* 质量分聚合图表 */}
          <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
            <Col xs={24} lg={10}>
              <Card size="small" title="质量分分布">
                {bucketData.every((b) => b.value === 0) ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无质量分数据" style={{ height: 260, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <Pie
                    data={bucketData}
                    angleField="value"
                    colorField="type"
                    height={260}
                    autoFit
                    innerRadius={0.6}
                    radius={0.9}
                    label={{ text: (d: any) => `${d.type} ${d.value}` }}
                    legend={{ position: 'bottom' }}
                    colors={['#2D6A4F', '#B7791F', '#B91C1C', '#C9C6BF']}
                  />
                )}
              </Card>
            </Col>
            <Col xs={24} lg={14}>
              <Card size="small" title="分来源批次与平均质量分">
                {bySourceData.length === 0 ? (
                  <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无分来源统计" style={{ height: 260, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
                ) : (
                  <Column
                    data={bySourceData}
                    xField="type"
                    yField="批次"
                    height={260}
                    autoFit
                    color="#4B3FE3"
                    label={{ position: 'top', style: { fontSize: 11 } }}
                    columnStyle={{ radius: [4, 4, 0, 0] }}
                  />
                )}
              </Card>
            </Col>
          </Row>

          {/* 血缘故事线 */}
          <Card
            size="small"
            title={<Space><LineChartOutlined />血缘故事线（源 → 版本 → 段落 → 质量分）</Space>}
            style={{ marginTop: 16 }}
            extra={
              <Space>
                <Input
                  allowClear
                  placeholder="资产 ID 或标题关键词…"
                  value={assetKeyword}
                  onChange={(e) => setAssetKeyword(e.target.value)}
                  onPressEnter={handleLineageSearch}
                  style={{ width: 240 }}
                />
                <Button size="small" type="primary" onClick={handleLineageSearch} loading={lineageLoading}>查询血缘</Button>
              </Space>
            }
          >
            {lineageLoading ? (
              <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
            ) : !lineage ? (
              <Empty description="输入资产 ID 或选择批次来源资产，查看该资产的血缘故事线" />
            ) : (
              <div>
                <Space wrap style={{ marginBottom: 14 }}>
                  <Tag color="geekblue">资产 {lineage.title || lineage.asset_id.slice(0, 8)}</Tag>
                  <Tag>v{lineage.version ?? '-'}</Tag>
                  <Tag color={lineage.status === 'approved' ? 'green' : 'default'}>{lineage.status || '-'}</Tag>
                  <Text type="secondary" style={{ fontSize: 12 }}>共 {lineage.chain.length} 条血缘记录</Text>
                </Space>
                {lineage.chain.length === 0 ? (
                  <Empty description="该资产暂无血缘记录（尚未经治理链路发布）" />
                ) : (
                  <Timeline
                    items={lineage.chain.map((c, i) => {
                      const score = c.quality_score;
                      return {
                        color: score == null ? 'gray' : score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red',
                        children: (
                          <div key={i} style={{ background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 8, padding: '10px 12px' }}>
                            <Space wrap style={{ marginBottom: 4 }}>
                              <span className="font-mono" style={{ fontSize: 12, fontWeight: 600 }}>{c.run_id}</span>
                              <Tag style={{ margin: 0, fontSize: 11 }}>{SOURCE_LABELS[c.source_type || ''] || c.source_type || '文件'}</Tag>
                              <Tag style={{ margin: 0, fontSize: 11 }}>v{c.version ?? '-'}</Tag>
                              {score != null && (
                                <Tag color={score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 11 }}>
                                  质量 {Math.round(score * 100)}%
                                </Tag>
                              )}
                            </Space>
                            <div className="font-mono" style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>
                              段落哈希 {c.paragraph_hash ? `${c.paragraph_hash.slice(0, 12)}…` : '-'} · {fmtTime(c.created_at, 'MM-DD HH:mm:ss')}
                            </div>
                          </div>
                        ),
                      };
                    })}
                  />
                )}
              </div>
            )}
          </Card>

          {/* 演示故事线引导 */}
          <Card size="small" title={<Space><FundOutlined />演示故事线（6 站串联）</Space>} style={{ marginTop: 16 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(160px, 1fr))', gap: 12 }}>
              {STORY_STEPS.map((step, i) => (
                <div
                  key={step.key}
                  onClick={() => router.push(step.path)}
                  style={{
                    border: `1px solid ${step.active ? '#4B3FE3' : 'var(--border-default, #E8E6E1)'}`,
                    borderRadius: 10, padding: '12px 14px', cursor: 'pointer',
                    background: step.active ? 'rgba(75,63,227,0.06)' : '#fff',
                  }}
                >
                  <Space direction="vertical" size={4} style={{ width: '100%' }}>
                    <Space>
                      <span style={{ width: 22, height: 22, borderRadius: '50%', background: step.active ? '#4B3FE3' : '#E8E6E1', color: step.active ? '#fff' : 'var(--text-tertiary, #8E8E9E)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 12, fontWeight: 600 }}>
                        {i + 1}
                      </span>
                      <span style={{ color: step.active ? '#4B3FE3' : 'var(--text-primary, #1A1A2E)', fontSize: 13, fontWeight: 600 }}>{step.label}</span>
                    </Space>
                    <Text type="secondary" style={{ fontSize: 11, minHeight: 30, display: 'block' }}>{step.desc}</Text>
                    <Space size={4} style={{ color: step.active ? '#4B3FE3' : 'var(--text-tertiary, #8E8E9E)', fontSize: 11 }}>
                      {step.active ? '当前页面' : '点击前往'} <RightOutlined style={{ fontSize: 10 }} />
                    </Space>
                  </Space>
                </div>
              ))}
            </div>
            <Alert
              type="info"
              showIcon
              style={{ marginTop: 12, background: 'rgb(232, 234, 240)', borderColor: 'rgb(214, 218, 228)' }}
              message="演示脚本（治理专题 3 分钟）"
              description="① 治理链路图：批次状态着色 + 「仅显示失败/低质量」过滤定位短板（60s）→ ② 质量分聚合：分布桶 + 分来源平均分（30s）→ ③ 血缘故事线：按资产回卷 源→版本→段落→质量分（60s）→ ④ 跳转审计追溯或证据链延伸（30s）。"
            />
          </Card>
        </>
      )}
    </div>
  );
}
