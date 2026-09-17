'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Card, Row, Col, Spin, Space, Typography, Tag, Empty, Button, Select, Input, Timeline, message, Segmented } from 'antd';
import { Pie, Column } from '@ant-design/charts';
import {
  ApartmentOutlined, FundOutlined, SafetyCertificateOutlined, AimOutlined,
  AuditOutlined, LineChartOutlined, PlayCircleOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { governanceApi } from '@/services/api';
import type { GovernancePipelineRun, LineageData, PipelineTemplate, QualityDashboard } from '@/types';
import { fmtTime } from '@/lib/time';
import PipelineFlowDiagram, { FALLBACK_TEMPLATES } from './PipelineFlowDiagram';
import { DemoStoryLine } from './DemoStoryLine';
import { useThemeTokens } from './useThemeTokens';

const { Text, Title } = Typography;

const SOURCE_LABELS: Record<string, string> = { document: '文件', sync: '同步', api: '接口' };

const KpiCard: React.FC<{ title: string; tip?: string; value: React.ReactNode; unit?: string; icon: React.ReactNode; color: string }> = ({ title, tip, value, unit, icon, color }) => (
  <Card size="small" style={{ height: '100%' }}>
    <Space direction="vertical" size={6}>
      <Space>
        <span style={{ color }}>{icon}</span>
        <Text type="secondary" style={{ fontSize: 'var(--text-base)' }}>{title}</Text>
      </Space>
      <div>
        <Text style={{ fontSize: 28, fontWeight: 700, color: 'var(--text-primary)' }}>{value}</Text>
        {unit && <Text type="secondary" style={{ fontSize: 'var(--text-base)', marginLeft: 4 }}>{unit}</Text>}
      </div>
      {tip && <Text type="secondary" style={{ fontSize: 'var(--text-xs)' }}>{tip}</Text>}
    </Space>
  </Card>
);

/**
 * 治理链路演示（原 /governance/governance-demo，已收敛为 demo-center 页内 Tab）。
 *
 * 引导式大屏：链路图（复用 PipelineFlowDiagram）+ 质量分聚合 + 血缘故事线串成演示，
 * 底部嵌入「演示故事线」引导（共享定义，可跳转驾驶舱 / 权限沙盘 / 智能问数 / 证据链 / ROI）。
 */
export default function DemoPipelineTab() {
  const router = useRouter();
  const tokens = useThemeTokens();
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

  // 信息架构重构 3.1：链路模板动态化（demo 按数据类型预览模板；有真实批次按实际步骤渲染）
  const [templates, setTemplates] = useState<PipelineTemplate[]>(FALLBACK_TEMPLATES);
  const [templateKey, setTemplateKey] = useState<string>('document');

  const fetchTemplates = useCallback(async () => {
    try {
      const res = await governanceApi.getPipelineTemplates();
      const list = res.data?.data?.templates;
      if (Array.isArray(list) && list.length > 0) setTemplates(list);
    } catch { /* 接口不可用 → 回退内置常量 */ }
  }, []);

  useEffect(() => { fetchTemplates(); }, [fetchTemplates]);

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
      console.error('治理链路演示数据加载失败', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { fetchData(); }, [fetchData]);

  const fetchLineage = useCallback(async (assetId: string) => {
    setLineageLoading(true);
    try {
      const resp = await governanceApi.getLineage({ asset_id: assetId });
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

  /** 当前数据类型对应的模板（前端唯一数据源，接口不可用回退内置常量） */
  const selectedTemplate = templates.find((t) => t.key === templateKey) || FALLBACK_TEMPLATES.find((t) => t.key === templateKey) || null;

  /** 有真实批次被选中 → 按该批次 source_type/实际步骤渲染（PipelineFlowDiagram 内部按 run.pipeline_template 推导） */
  const previewTemplate = selectedRunId ? undefined : selectedTemplate;

  const handleSelectRun = (v: string) => {
    setSelectedRunId(v);
    const hit = runs.find((r) => r.run_id === v);
    if (hit) setTemplateKey(hit.pipeline_template || (hit.source_type === 'qa' || hit.source_type === 'qa_generate' ? 'qa_generate' : hit.source_type === 'qa_import' ? 'qa_import' : 'document'));
  };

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
          <Title level={4} style={{ color: 'var(--accent-on-primary)', margin: 0 }}>治理链路（引导式演示）</Title>
          <Text style={{ color: 'var(--accent-on-primary)', opacity: 0.75, fontSize: 'var(--text-base)' }}>
            加工链路三视图 · 质量分聚合 · 血缘故事线 —— 同一底层 PipelineRun 数据，一屏讲清治理链路
          </Text>
        </div>
        <Tag color="gold" style={{ margin: 0, fontSize: 'var(--text-sm)' }}>演示模式</Tag>
      </div>

      {loading ? (
        <div className="loading-state"><span className="loading-spinner" /><span className="loading-text">加载治理链路数据…</span></div>
      ) : (
        <>
          {/* 质量分 KPI */}
          <Row gutter={[16, 16]}>
            <Col xs={12} md={6}>
              <KpiCard title="累计加工批次" value={quality?.total_runs ?? runs.length} unit="批" icon={<FundOutlined />} color="var(--accent-primary)" tip="LineageRecord 血缘记录数" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="平均质量分" value={quality?.avg_quality_score != null ? Math.round(quality.avg_quality_score * 100) : '-'} unit="/100" icon={<AimOutlined />} color="var(--accent-teal)" tip="全部血缘记录质量分均值" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="高质资产" value={quality?.buckets.high_ge_0_9 ?? 0} unit="条" icon={<SafetyCertificateOutlined />} color="var(--accent-gold)" tip="质量分 ≥0.9 的血缘记录" />
            </Col>
            <Col xs={12} md={6}>
              <KpiCard title="低质资产" value={quality?.buckets.low_lt_0_6 ?? 0} unit="条" icon={<AuditOutlined />} color="var(--status-error)" tip="质量分 <0.6，需人工复核" />
            </Col>
          </Row>

          {/* 链路图 + 批次选择（按数据类型动态模板） */}
          <Card
            size="small"
            title={<Space><ApartmentOutlined />治理链路图（三视图共用 PipelineRun 数据）</Space>}
            style={{ marginTop: 16 }}
            extra={
              <Space wrap>
                <Segmented
                  size="small"
                  value={templateKey}
                  onChange={(v) => { setTemplateKey(String(v)); setSelectedRunId(null); }}
                  options={templates.length ? templates.map((t) => ({ label: t.label, value: t.key })) : undefined}
                />
                <Select
                  placeholder="选择真实批次"
                  style={{ width: 240 }}
                  value={selectedRunId ?? undefined}
                  onChange={handleSelectRun}
                  options={runs.map((r) => ({ value: r.run_id, label: `${r.source_title || r.run_id}（${r.run_id.slice(0, 8)}）` }))}
                  showSearch
                  optionFilterProp="label"
                />
                <Button size="small" onClick={() => router.push('/governance/pipeline?tab=trace')}>加工流水线 →</Button>
              </Space>
            }
          >
            {selectedRunId ? (
              <PipelineFlowDiagram runId={selectedRunId} filterMode="all" compact />
            ) : previewTemplate ? (
              <PipelineFlowDiagram template={previewTemplate} compact />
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
                    colors={[tokens.success, tokens.warning, tokens.error, tokens.borderStrong]}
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
                    color={tokens.brand}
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
                  <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>共 {lineage.chain.length} 条血缘记录</Text>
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
                          <div key={i} style={{ background: 'var(--bg-subtle)', borderRadius: 'var(--radius-md)', padding: 'var(--space-2) var(--space-3)' }}>
                            <Space wrap style={{ marginBottom: 4 }}>
                              <span className="font-mono" style={{ fontSize: 'var(--text-sm)', fontWeight: 600 }}>{c.run_id}</span>
                              <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{SOURCE_LABELS[c.source_type || ''] || c.source_type || '文件'}</Tag>
                              <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>v{c.version ?? '-'}</Tag>
                              {score != null && (
                                <Tag color={score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
                                  质量 {Math.round(score * 100)}%
                                </Tag>
                              )}
                            </Space>
                            <div className="font-mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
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

          {/* 演示故事线引导（共享定义） */}
          <Card size="small" title={<Space><PlayCircleOutlined />演示故事线（6 站串联）</Space>} style={{ marginTop: 16 }}>
            <DemoStoryLine activeKey="pipeline" />
          </Card>
        </>
      )}
    </div>
  );
}
