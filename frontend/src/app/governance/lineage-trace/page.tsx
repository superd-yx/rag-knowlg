'use client';
import React, { useCallback, useEffect, useState } from 'react';
import {
  Card, Table, Input, Button, Space, Tag, Typography, Spin, Empty, message, Tabs, Timeline, Tooltip, Alert, Select,
} from 'antd';
import { SearchOutlined, ReloadOutlined, ApartmentOutlined, AuditOutlined, BranchesOutlined } from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type { LineageData, LineageChainItem, QualityDashboard } from '@/types';
import { fmtTime } from '@/lib/time';
import GraphExplorePanel from '../graph-explore/GraphExplorePanel';

const { Text } = Typography;

/** 血缘候选（GET /governance/lineage?title= 多条命中时返回） */
interface LineageCandidate {
  asset_id: string;
  title: string;
  version?: number | null;
  status?: string | null;
}

/** lineage 响应：既是血缘链，也可能是标题候选列表 */
type LineageResp = LineageData | (LineageData & { search: string; keyword: string; candidates: LineageCandidate[] });

/** 查询键三态自动识别：UUID → asset_id；pl-* → run_id；其余 → 标题模糊 */
function detectQueryKey(val: string): 'asset_id' | 'run_id' | 'title' {
  const v = val.trim();
  if (/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(v)) return 'asset_id';
  if (/^pl-[0-9a-f]{4,}$/i.test(v)) return 'run_id';
  return 'title';
}

function isCandidatesResp(d: LineageResp): d is LineageData & { keyword: string; candidates: LineageCandidate[] } {
  return Array.isArray((d as { candidates?: unknown }).candidates);
}

const SOURCE_LABELS: Record<string, string> = {
  sync: '同步记录', document: '文件', api: '接口',
};

/**
 * 图谱与血缘（信息架构重构 C3）
 *
 * 原「治理链路追踪」已迁往加工流水线 trace Tab；本页重塑为「图谱与血缘」双页签：
 * 1) 血缘视图：资产搜索（支持 资产ID / run_id / 标题 三态自动识别）+ 血缘链 Timeline + 质量分看板；
 *    从 URL 读取 asset_id / run_id / title 可自动定位并高亮（供文档质量详情 / QA 治理出链）。
 * 2) 图谱探查：迁入原 /governance/graph-explore（实体邻域 / 多跳路径 / 图谱健康度）。
 */
export default function LineageTracePage() {
  // 双页签
  const [activeTab, setActiveTab] = useState<'lineage' | 'graph'>('lineage');

  // 血缘视图状态
  const [fAsset, setFAsset] = useState('');
  const [lineage, setLineage] = useState<LineageData | null>(null);
  const [candidates, setCandidates] = useState<LineageCandidate[] | null>(null);
  const [keyword, setKeyword] = useState('');
  const [lineageLoading, setLineageLoading] = useState(false);
  const [quality, setQuality] = useState<QualityDashboard | null>(null);
  const [highlightRunId, setHighlightRunId] = useState<string | null>(null);

  const loadQuality = useCallback(async () => {
    try {
      const resp = await governanceApi.getQuality();
      setQuality(resp.data?.data || null);
    } catch {
      // 无治理权限时静默降级，血缘视图仍可单独查询
    }
  }, []);

  const runLineage = useCallback(
    async (params: { asset_id?: string; run_id?: string; title?: string }, hlRun?: string | null) => {
      setLineageLoading(true);
      setLineage(null);
      setCandidates(null);
      setKeyword('');
      setHighlightRunId(hlRun ?? null);
      try {
        const resp = await governanceApi.getLineage(params);
        const d = resp.data?.data as LineageResp | undefined;
        if (!d) {
          message.warning('血缘响应为空');
          return;
        }
        if (isCandidatesResp(d)) {
          setCandidates(d.candidates || []);
          setKeyword(d.keyword || '');
          return;
        }
        setLineage(d);
      } catch (err: any) {
        if (err.response?.status === 404) {
          message.warning(String(err.response?.data?.detail || '未找到该资产 / 批次的血缘记录'));
        } else {
          message.error(err.response?.data?.detail || '加载血缘失败');
        }
      } finally {
        setLineageLoading(false);
      }
    },
    [],
  );

  const handleSearch = () => {
    const kw = fAsset.trim();
    if (!kw) { message.warning('请输入 资产 ID / run_id / 标题'); return; }
    const key = detectQueryKey(kw);
    if (key === 'asset_id') runLineage({ asset_id: kw });
    else if (key === 'run_id') runLineage({ run_id: kw }, kw);
    else runLineage({ title: kw });
  };

  // 进入页面：解析 URL（tab / asset_id / run_id / title）自动定位血缘
  useEffect(() => {
    loadQuality();
    const q = new URLSearchParams(window.location.search);
    const tab = q.get('tab');
    if (tab === 'graph') setActiveTab('graph');
    const asset = q.get('asset_id');
    const run = q.get('run_id');
    const title = q.get('title');
    if (asset) {
      setFAsset(asset);
      runLineage({ asset_id: asset }, run ?? undefined);
    } else if (run) {
      setFAsset(run);
      runLineage({ run_id: run }, run);
    } else if (title) {
      setFAsset(title);
      runLineage({ title });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const chainScore = (c: LineageChainItem): 'null' | 'low' | 'mid' | 'high' => {
    if (c.quality_score == null) return 'null';
    if (c.quality_score >= 0.9) return 'high';
    if (c.quality_score >= 0.6) return 'mid';
    return 'low';
  };
  const scoreColor: Record<string, string> = { high: 'green', mid: 'orange', low: 'red', null: 'gray' };
  const sourceLabel = (s?: string | null) => (s ? SOURCE_LABELS[s] || s : '-');

  const renderLineageTab = () => (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {/* 资产检索（三态）+ 质量聚合快照 */}
      <Card size="small">
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <Input
              allowClear
              placeholder="资产 ID（UUID）/ run_id / 标题（自动识别）…"
              value={fAsset}
              onChange={(e) => setFAsset(e.target.value)}
              onPressEnter={handleSearch}
              prefix={<SearchOutlined />}
              style={{ width: 320 }}
            />
            <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={lineageLoading}>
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
      ) : candidates ? (
        <Card
          size="small"
          title={<Space><BranchesOutlined />按标题「{keyword}」检索到多条资产</Space>}
          extra={<span className="tag tag-default">共 {candidates.length} 条，请选择以回卷血缘</span>}
        >
          {candidates.length === 0 ? (
            <Empty description={`未找到标题含「${keyword}」的资产`} />
          ) : (
            <Table
              rowKey="asset_id"
              size="small"
              dataSource={candidates}
              pagination={false}
              onRow={(c) => ({
                onClick: () => { setFAsset(c.asset_id); setHighlightRunId(null); runLineage({ asset_id: c.asset_id }); },
                style: { cursor: 'pointer' },
              })}
              columns={[
                { title: '标题', key: 'title', ellipsis: true, render: (_: unknown, c: LineageCandidate) => <Text style={{ fontWeight: 500 }}>{c.title}</Text> },
                { title: '版本', key: 'version', width: 80, render: (_: unknown, c: LineageCandidate) => <span>v{c.version ?? '-'}</span> },
                {
                  title: '状态', key: 'status', width: 100,
                  render: (_: unknown, c: LineageCandidate) => <Tag color={c.status === 'published' ? 'green' : c.status === 'processing' ? 'blue' : 'default'} style={{ margin: 0 }}>{c.status || '-'}</Tag>,
                },
                { title: '资产 ID', key: 'asset_id', width: 320, render: (_: unknown, c: LineageCandidate) => <span className="font-mono" style={{ fontSize: 'var(--text-sm)' }}>{c.asset_id}</span> },
              ]}
            />
          )}
        </Card>
      ) : !lineage ? (
        <Card size="small">
          <Empty description="输入 资产 ID / run_id / 标题（三态自动识别），按资产回卷 源 → 版本 → 段落 → 质量分 → 同步记录 血缘链" />
        </Card>
      ) : (
        <>
          {/* 血缘链 Timeline + 明细表 */}
          <Card
            size="small"
            title={<Space><ApartmentOutlined />资产血缘链：{lineage.title || lineage.asset_id}</Space>}
            extra={<Space><Tag>v{lineage.version ?? '-'}</Tag><Tag>状态 {lineage.status || '-'}</Tag><Tag color="blue">共 {lineage.chain.length} 条记录</Tag></Space>}
          >
            {lineage.chain.length === 0 ? (
              <Empty description="该资产暂无血缘记录（尚未经治理链路发布）" />
            ) : (
              <Timeline
                items={lineage.chain.map((c, i) => {
                  const sk = chainScore(c);
                  const active = highlightRunId != null && c.run_id === highlightRunId;
                  return {
                    color: highlightRunId == null ? scoreColor[sk] : active ? 'blue' : 'gray',
                    children: (
                      <div
                        key={i}
                        style={{
                          background: active ? 'rgba(75,63,227,0.08)' : 'var(--bg-subtle)',
                          borderRadius: 'var(--radius-sm)',
                          padding: 'var(--space-2) var(--space-3)',
                          border: active ? '1px solid #4B3FE3' : '1px solid transparent',
                        }}
                      >
                        <Space wrap style={{ marginBottom: 'var(--space-1)' }}>
                          <span className="font-mono" style={{ fontSize: 'var(--text-sm)', fontWeight: 'var(--font-semibold)' }}>{c.run_id}</span>
                          <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{sourceLabel(c.source_type)}</Tag>
                          <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>v{c.version ?? '-'}</Tag>
                          {c.quality_score != null && (
                            <Tag color={scoreColor[sk]} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
                              质量 {Math.round(c.quality_score * 100)}%
                            </Tag>
                          )}
                          <Text type="secondary" style={{ fontSize: 'var(--text-xs)' }}>{fmtTime(c.created_at, 'YYYY-MM-DD HH:mm:ss')}</Text>
                          {active && <Tag color="blue" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>本批次</Tag>}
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

          <Card size="small" title="血缘明细表" extra={<Button size="small" icon={<ReloadOutlined />} onClick={() => runLineage({ asset_id: lineage.asset_id }, highlightRunId)}>刷新</Button>}>
            <Table
              rowKey={(_, i) => String(i)}
              size="small"
              dataSource={lineage.chain}
              pagination={{ pageSize: 10, showSizeChanger: true, showTotal: (t) => `共 ${t} 条` }}
              rowClassName={(c) => (highlightRunId != null && c.run_id === highlightRunId ? 'row-highlight' : '')}
              columns={[
                { title: 'Run ID', key: 'run_id', width: 180, render: (_: unknown, c: LineageChainItem) => <span className="font-mono" style={{ fontSize: 'var(--text-sm)' }}>{c.run_id}</span> },
                { title: '来源', key: 'source_type', width: 100, render: (_: unknown, c: LineageChainItem) => <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{sourceLabel(c.source_type)}</Tag> },
                { title: '版本', key: 'version', width: 70, render: (_: unknown, c: LineageChainItem) => <span style={{ fontSize: 'var(--text-sm)' }}>v{c.version ?? '-'}</span> },
                { title: '段落哈希', key: 'paragraph_hash', ellipsis: true, render: (_: unknown, c: LineageChainItem) => <Tooltip title={c.paragraph_hash}><span className="font-mono" style={{ fontSize: 'var(--text-sm)' }}>{c.paragraph_hash ? c.paragraph_hash.slice(0, 16) + '…' : '-'}</span></Tooltip> },
                { title: '质量分', key: 'quality_score', width: 100, render: (_: unknown, c: LineageChainItem) => c.quality_score != null ? (
                  <Tag color={scoreColor[chainScore(c)]} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{Math.round(c.quality_score * 100)}%</Tag>
                ) : <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>-</Text> },
                { title: '记录时间', key: 'created_at', width: 150, render: (_: unknown, c: LineageChainItem) => <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)' }}>{fmtTime(c.created_at, 'MM-DD HH:mm:ss')}</span> },
              ]}
            />
          </Card>
        </>
      )}
    </div>
  );

  return (
    <Tabs
      activeKey={activeTab}
      onChange={(k) => setActiveTab(k as 'lineage' | 'graph')}
      items={[
        { key: 'lineage', label: '血缘视图', children: renderLineageTab() },
        { key: 'graph', label: '图谱探查', children: <GraphExplorePanel /> },
      ]}
    />
  );
}