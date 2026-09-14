'use client';
import React, { useCallback, useState } from 'react';
import { Card, Table, Button, Space, Tag, Typography, Spin, Empty, Tooltip, Input, message, Tabs, Timeline } from 'antd';
import { SearchOutlined, ReloadOutlined, ApartmentOutlined, AuditOutlined } from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type { LineageData, QualityDashboard } from '@/types';
import { fmtTime } from '@/lib/time';
import QARecordList from '@/components/governance/QARecordList';
import ReviewActionTraceTab from '@/components/governance/ReviewActionTraceTab';

const { Text } = Typography;

/**
 * 审计追溯页（P0-04 / Task 0.3.2 消费端）
 *
 * 合规审计视角，三个 Tab：
 * 1) 审计追溯：QA 记录检索（复用共享 QARecordList，含提问人筛选 / 保留标记 / 证据链引用）
 * 2) 血缘视图：按资产回卷 源 → 版本 → 段落 → 质量分 → 同步记录
 * 3) 治理处置留痕：加工确认与文档处置动作的留痕（GET /governance/review-actions）
 *
 * 「证据链」页（/governance/evidence）复用同一 QARecordList，但面向单次问答的可解释性。
 */
export default function GovernanceAuditPage() {
  // 血缘视图（P1-16 Task 12.6 / 方案 4.13.5）
  const [fAsset, setFAsset] = useState('');
  const [lineage, setLineage] = useState<LineageData | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);
  const [quality, setQuality] = useState<QualityDashboard | null>(null);

  // 血缘视图：按资产（asset_id / 标题关键词）查询血缘链
  const loadQuality = useCallback(async () => {
    try {
      const resp = await governanceApi.getQuality();
      setQuality(resp.data?.data || null);
    } catch {
      // 无治理权限时静默降级，血缘视图仍可单独查询
    }
  }, []);

  const fetchLineage = useCallback(async (assetId: string) => {
    setLineageLoading(true);
    try {
      const resp = await governanceApi.getLineage(assetId);
      setLineage(resp.data?.data || null);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载血缘失败');
      setLineage(null);
    } finally {
      setLineageLoading(false);
    }
  }, []);

  const handleLineageSearch = async () => {
    const kw = fAsset.trim();
    if (!kw) { message.warning('请输入资产 ID 或文档标题'); return; }
    // 兼容标题/资产 ID：先尝试直接按 asset_id 查询，失败再按标题模糊检索
    setLineageLoading(true);
    setLineage(null);
    try {
      const resp = await governanceApi.getLineage(kw);
      setLineage(resp.data?.data || null);
    } catch (err: any) {
      if (err.response?.status === 404) {
        message.warning('未找到该资产，请输入准确的知识条目 ID（UUID）');
      } else {
        message.error(err.response?.data?.detail || '加载血缘失败');
      }
    } finally {
      setLineageLoading(false);
    }
  };

  const renderLineageTab = () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {/* 资产检索 + 质量聚合快照 */}
      <Card size="small">
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <Input
              allowClear
              placeholder="资产 ID（UUID）或文档标题…"
              value={fAsset}
              onChange={(e) => setFAsset(e.target.value)}
              onPressEnter={handleLineageSearch}
              prefix={<SearchOutlined />}
              style={{ width: 280 }}
            />
            <Button type="primary" icon={<SearchOutlined />} onClick={handleLineageSearch} loading={lineageLoading}>
              查询血缘
            </Button>
            <Button size="small" icon={<AuditOutlined />} onClick={() => loadQuality()} disabled={!!quality}>
              加载质量快照
            </Button>
          </Space>
          {quality && (
            <Space wrap size={8}>
              <Tag color="blue">累计批次 {quality.total_runs}</Tag>
              <Tag color={quality.avg_quality_score != null && quality.avg_quality_score >= 0.6 ? 'green' : 'orange'}>
                平均质量分 {quality.avg_quality_score != null ? Math.round(quality.avg_quality_score * 100) : '-'}/100
              </Tag>
              <Tag color="green">高 ≥0.9: {quality.buckets.high_ge_0_9}</Tag>
              <Tag color="orange">中: {quality.buckets.medium_0_6_0_9}</Tag>
              <Tag color="red">低 &lt;0.6: {quality.buckets.low_lt_0_6}</Tag>
            </Space>
          )}
        </Space>
      </Card>

      {lineageLoading ? (
        <Card size="small"><div style={{ textAlign: 'center', padding: 'var(--space-6)' }}><Spin tip="加载血缘链…" /></div></Card>
      ) : !lineage ? (
        <Card size="small">
          <Empty description="输入资产 ID（或文档标题对应的知识条目 ID），按资产回卷 源 → 版本 → 段落 → 质量分 → 同步记录 血缘链" />
        </Card>
      ) : (
        <>
          <Card
            size="small"
            title={<Space><ApartmentOutlined />资产血缘链：{lineage.title || lineage.asset_id}</Space>}
            extra={<Space><Tag>v{lineage.version ?? '-'}</Tag><Tag color="blue">共 {lineage.chain.length} 条记录</Tag></Space>}
          >
            {lineage.chain.length === 0 ? (
              <Empty description="该资产暂无血缘记录（尚未经治理链路发布）" />
            ) : (
              <Timeline
                items={lineage.chain.map((c, i) => {
                  const score = c.quality_score;
                  return {
                    color: score == null ? 'gray' : score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red',
                    children: (
                      <div key={i} style={{ background: 'var(--bg-subtle)', borderRadius: 'var(--radius-sm)', padding: 'var(--space-2) var(--space-3)' }}>
                        <Space wrap style={{ marginBottom: 'var(--space-1)' }}>
                          <span className="font-mono" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--font-semibold)' }}>{c.run_id}</span>
                          <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{c.source_type === 'sync' ? '同步记录' : c.source_type === 'document' ? '文件' : c.source_type === 'api' ? '接口' : c.source_type || '-'}</Tag>
                          <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>v{c.version ?? '-'}</Tag>
                          {score != null && (
                            <Tag color={score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
                              质量 {Math.round(score * 100)}%
                            </Tag>
                          )}
                          <Text type="secondary" style={{ fontSize: 'var(--text-xs)' }}>{fmtTime(c.created_at, 'YYYY-MM-DD HH:mm:ss')}</Text>
                        </Space>
                        <div className="font-mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                          段落哈希 {c.paragraph_hash ? c.paragraph_hash : '-'}
                        </div>
                      </div>
                    ),
                  };
                })}
              />
            )}
          </Card>

          <Card size="small" title="血缘明细表" extra={<Button size="small" icon={<ReloadOutlined />} onClick={() => fetchLineage(lineage.asset_id)}>刷新</Button>}>
            <Table
              rowKey={(_, i) => String(i)}
              size="small"
              dataSource={lineage.chain}
              pagination={{ pageSize: 10, showSizeChanger: true, showTotal: (t) => `共 ${t} 条` }}
              columns={[
                { title: 'Run ID', key: 'run_id', width: 180, render: (_: any, c: any) => <span className="font-mono" style={{ fontSize: 'var(--text-sm)' }}>{c.run_id}</span> },
                { title: '来源', key: 'source_type', width: 100, render: (_: any, c: any) => <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{c.source_type === 'sync' ? '同步记录' : c.source_type === 'document' ? '文件' : c.source_type === 'api' ? '接口' : c.source_type || '-'}</Tag> },
                { title: '版本', key: 'version', width: 70, render: (_: any, c: any) => <span style={{ fontSize: 'var(--text-sm)' }}>v{c.version ?? '-'}</span> },
                { title: '段落哈希', key: 'paragraph_hash', ellipsis: true, render: (_: any, c: any) => <Tooltip title={c.paragraph_hash}><span className="font-mono" style={{ fontSize: 'var(--text-sm)' }}>{c.paragraph_hash ? c.paragraph_hash.slice(0, 16) + '…' : '-'}</span></Tooltip> },
                { title: '质量分', key: 'quality_score', width: 100, render: (_: any, c: any) => c.quality_score != null ? (
                  <Tag color={c.quality_score >= 0.9 ? 'green' : c.quality_score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{Math.round(c.quality_score * 100)}%</Tag>
                ) : <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>-</Text> },
                { title: '记录时间', key: 'created_at', width: 150, render: (_: any, c: any) => <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)' }}>{fmtTime(c.created_at, 'MM-DD HH:mm:ss')}</span> },
              ]}
            />
          </Card>
        </>
      )}
    </div>
  );

  return (
    <Tabs
      defaultActiveKey="qa"
      items={[
        {
          key: 'qa',
          label: '审计追溯',
          children: (
            <QARecordList
              variant="audit"
              title="审计追溯"
              subtitle="合规审计视角：按提问人 / 时间 / 关键词检索问答记录，并回溯命中文档、命中段落、证据链引用与推理链。"
              scopeNotice="数据来源：问答级审计（qa-records）。审计追溯用于合规核查，可按提问人筛选并查看保留标记；如需从单次问答的可解释性视角查看证据链，请前往「证据链」页。"
              keywordPlaceholder="搜索问题 / 答案 / 提问人…"
              emptyText="暂无 QA 审计记录"
            />
          ),
        },
        { key: 'lineage', label: '血缘视图', children: renderLineageTab() },
        { key: 'trace', label: '治理处置留痕', children: <ReviewActionTraceTab /> },
      ]}
    />
  );
}
