'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { Card, Table, Input, Button, Space, Tag, Drawer, Typography, Spin, Empty, Tooltip, DatePicker, message, Tabs, Timeline } from 'antd';
import { SearchOutlined, ReloadOutlined, FileProtectOutlined, ApartmentOutlined, AuditOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { analyticsApi, governanceApi } from '@/services/api';
import type { QARecord, QARecordHitChunk, QARecordCitation, LineageData, QualityDashboard } from '@/types';
import { fmtTime } from '@/lib/time';
import { ChainTraceView } from '@/components/chat/EvidenceChainDrawer';

const { Text, Paragraph } = Typography;
const { RangePicker } = DatePicker;

/** 意图路由标签颜色 */
const INTENT_COLORS: Record<string, string> = {
  knowledge_qa: 'blue',
  chitchat: 'orange',
  data_query: 'cyan',
  calculation: 'purple',
  other: 'default',
  cache: 'green',
  negative_cache: 'magenta',
};

const SOURCE_LABELS: Record<string, string> = {
  vector: '向量检索',
  keyword: '关键词检索',
  graph: '知识图谱',
  document: '文档检索',
  qa_pair: '问答对',
};

/** 命中段落来源标签 */
const renderSourceTag = (src?: string | null) => {
  const label = (src && SOURCE_LABELS[src]) || src || '文档';
  const color = src === 'vector' ? 'blue' : src === 'keyword' ? 'geekblue' : src === 'graph' ? 'purple' : 'default';
  return <Tag color={color} style={{ margin: 0, fontSize: 11 }}>{label}</Tag>;
};

/** 保留标记 */
const renderRetentionTag = (hold?: boolean, until?: string | null) => {
  if (!hold) return <Text type="secondary" style={{ fontSize: 12 }}>-</Text>;
  return (
    <Tag color="gold" style={{ margin: 0, fontSize: 11 }}>
      保留{until ? `至 ${fmtTime(until, 'YYYY-MM-DD')}` : ''}
    </Tag>
  );
};

/**
 * 审计追溯页（P0-04）
 *
 * QA 记录列表（问题/提问人/时间/命中数/意图路由/保留标记）+ 过滤（关键词/时间/用户）
 * + 详情抽屉（完整回溯链路：提问人→问题→命中文档(版本)→段落→答案→证据链引用→chain_trace）
 * 数据来自 GET /api/v1/analytics/qa-records 与 /{id}。
 */
export default function GovernanceAuditPage() {
  // 列表数据
  const [data, setData] = useState<QARecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 过滤条件
  const [fKeyword, setFKeyword] = useState('');
  const [fRange, setFRange] = useState<[dayjs.Dayjs | null, dayjs.Dayjs | null] | null>(null);
  const [fUserId, setFUserId] = useState('');

  // 详情抽屉
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detail, setDetail] = useState<QARecord | null>(null);

  // 血缘视图（P1-16 Task 12.6 / 方案 4.13.5）
  const [fAsset, setFAsset] = useState('');
  const [lineage, setLineage] = useState<LineageData | null>(null);
  const [lineageLoading, setLineageLoading] = useState(false);
  const [quality, setQuality] = useState<QualityDashboard | null>(null);

  const fetchList = useCallback(async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: pageSize };
      if (fKeyword.trim()) params.keyword = fKeyword.trim();
      if (fUserId.trim()) params.user_id = fUserId.trim();
      if (fRange && fRange[0]) params.start_date = fRange[0].format('YYYY-MM-DD');
      if (fRange && fRange[1]) params.end_date = fRange[1].format('YYYY-MM-DD');
      const resp = await analyticsApi.listQARecords(params);
      const d = resp.data?.data || {};
      setData(d.items || []);
      setTotal(d.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载审计记录失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fKeyword, fRange, fUserId]);

  useEffect(() => {
    fetchList();
  }, [fetchList]);

  const handleSearch = () => {
    setPage(1);
    fetchList();
  };

  const handleReset = () => {
    setFKeyword('');
    setFRange(null);
    setFUserId('');
    setPage(1);
    setTimeout(() => fetchList(), 0);
  };

  const openDetail = async (record: QARecord) => {
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const resp = await analyticsApi.getQARecord(record.id);
      setDetail(resp.data?.data || null);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载审计详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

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
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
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
        <Card size="small"><div style={{ textAlign: 'center', padding: 60 }}><Spin tip="加载血缘链…" /></div></Card>
      ) : !lineage ? (
        <Card size="small">
          <Empty description="输入资产 ID（或文档标题对应的知识条目 ID），按资产回卷 源 → 版本 → 段落 → 质量分 → 同步记录 血缘链" />
        </Card>
      ) : (
        <>
          <Card size="small" title={<Space><ApartmentOutlined />资产血缘链：{lineage.title || lineage.asset_id}</Space>} extra={<Space><Tag>v{lineage.version ?? '-'}</Tag><Tag color="blue">共 {lineage.chain.length} 条记录</Tag></Space>}>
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
                          <Tag style={{ margin: 0, fontSize: 11 }}>{c.source_type === 'sync' ? '同步记录' : c.source_type === 'document' ? '文件' : c.source_type === 'api' ? '接口' : c.source_type || '-'}</Tag>
                          <Tag style={{ margin: 0, fontSize: 11 }}>v{c.version ?? '-'}</Tag>
                          {score != null && (
                            <Tag color={score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 11 }}>
                              质量 {Math.round(score * 100)}%
                            </Tag>
                          )}
                          <Text type="secondary" style={{ fontSize: 11 }}>{fmtTime(c.created_at, 'YYYY-MM-DD HH:mm:ss')}</Text>
                        </Space>
                        <div className="font-mono" style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>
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
                { title: 'Run ID', key: 'run_id', width: 180, render: (_: any, c: any) => <span className="font-mono" style={{ fontSize: 12 }}>{c.run_id}</span> },
                { title: '来源', key: 'source_type', width: 100, render: (_: any, c: any) => <Tag style={{ margin: 0, fontSize: 11 }}>{c.source_type === 'sync' ? '同步记录' : c.source_type === 'document' ? '文件' : c.source_type === 'api' ? '接口' : c.source_type || '-'}</Tag> },
                { title: '版本', key: 'version', width: 70, render: (_: any, c: any) => <span style={{ fontSize: 12 }}>v{c.version ?? '-'}</span> },
                { title: '段落哈希', key: 'paragraph_hash', ellipsis: true, render: (_: any, c: any) => <Tooltip title={c.paragraph_hash}><span className="font-mono" style={{ fontSize: 12 }}>{c.paragraph_hash ? c.paragraph_hash.slice(0, 16) + '…' : '-'}</span></Tooltip> },
                { title: '质量分', key: 'quality_score', width: 100, render: (_: any, c: any) => c.quality_score != null ? (
                  <Tag color={c.quality_score >= 0.9 ? 'green' : c.quality_score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 11 }}>{Math.round(c.quality_score * 100)}%</Tag>
                ) : <Text type="secondary" style={{ fontSize: 12 }}>-</Text> },
                { title: '记录时间', key: 'created_at', width: 150, render: (_: any, c: any) => <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)' }}>{fmtTime(c.created_at, 'MM-DD HH:mm:ss')}</span> },
              ]}
            />
          </Card>
        </>
      )}
    </div>
  );

  const columns = [
    { title: '问题', key: 'question', ellipsis: true,
      render: (_: any, record: QARecord) => (
        <Tooltip title={record.question}>
          <Text style={{ fontSize: 13 }} ellipsis>{record.question || '-'}</Text>
        </Tooltip>
      ),
    },
    { title: '提问人', key: 'user_name', width: 120, ellipsis: true,
      render: (_: any, record: QARecord) => record.user_name || <Text type="secondary" style={{ fontSize: 12 }}>-</Text>,
    },
    { title: '时间', key: 'created_at', width: 150,
      render: (_: any, record: QARecord) => (
        <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)' }}>{fmtTime(record.created_at, 'YYYY-MM-DD HH:mm')}</span>
      ),
    },
    { title: '命中数', key: 'hit_count', width: 80,
      render: (_: any, record: QARecord) => {
        const n = record.hit_chunks?.length ?? 0;
        return <span style={{ fontWeight: 500 }}>{n}</span>;
      },
    },
    { title: '意图路由', key: 'intent_route', width: 120,
      render: (_: any, record: QARecord) =>
        record.intent_route ? (
          <Tag color={INTENT_COLORS[record.intent_route] || 'default'} style={{ margin: 0, fontSize: 11 }}>{record.intent_route}</Tag>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
    },
    { title: '保留标记', key: 'retention_hold', width: 130,
      render: (_: any, record: QARecord) => renderRetentionTag(record.retention_hold, record.retention_until),
    },
    { title: '操作', key: 'actions', width: 90,
      render: (_: any, record: QARecord) => (
        <Button
          type="link"
          size="small"
          onClick={(e) => { e.stopPropagation(); openDetail(record); }}
        >
          追溯
        </Button>
      ),
    },
  ];

  const renderQATab = () => (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>审计追溯</h1>
        <Space>
          <Button size="small" icon={<ReloadOutlined />} onClick={fetchList} loading={loading}>刷新</Button>
        </Space>
      </div>

      <Card style={{ marginBottom: 16 }}>
        <Space wrap>
          <Input
            allowClear
            placeholder="搜索问题 / 答案 / 提问人…"
            value={fKeyword}
            onChange={(e) => setFKeyword(e.target.value)}
            prefix={<SearchOutlined />}
            style={{ width: 260 }}
            onPressEnter={handleSearch}
          />
          <RangePicker
            value={fRange}
            onChange={(v) => setFRange(v)}
            allowClear
            placeholder={['开始日期', '结束日期']}
          />
          <Input
            allowClear
            placeholder="用户 ID（UUID）"
            value={fUserId}
            onChange={(e) => setFUserId(e.target.value)}
            style={{ width: 200 }}
            onPressEnter={handleSearch}
          />
          <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={loading}>
            查询
          </Button>
          <Button onClick={handleReset}>重置</Button>
        </Space>
      </Card>

      <Card>
        <Table
          rowKey="id"
          columns={columns}
          dataSource={data}
          loading={loading}
          scroll={{ x: 'max-content' }}
          onRow={(record) => ({
            onClick: () => openDetail(record),
            style: { cursor: 'pointer' },
          })}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            showQuickJumper: true,
            showTotal: (t) => `共 ${t} 条`,
            onChange: (p, ps) => { setPage(p); setPageSize(ps); },
          }}
          locale={{
            emptyText: loading ? <Spin size="small" /> : <Empty description="暂无 QA 审计记录" />,
          }}
        />
      </Card>

      {/* 详情抽屉：完整回溯链路 */}
      <Drawer
        title="审计追溯详情"
        placement="right"
        open={detailOpen}
        onClose={() => { setDetailOpen(false); setDetail(null); }}
        width={640}
        styles={{ body: { padding: 16, background: 'var(--bg-canvas, #FAFAF8)', overflowY: 'auto' } }}
      >
        {detailLoading ? (
          <div style={{ textAlign: 'center', padding: 60 }}>
            <Spin />
          </div>
        ) : detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 提问人 / 问题 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ marginBottom: 10, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>提问人 {detail.user_name || detail.user_id || '-'}</Tag>
                <Tag style={{ margin: 0, fontSize: 11 }}>{fmtTime(detail.created_at, 'YYYY-MM-DD HH:mm:ss')}</Tag>
                {detail.intent_route && (
                  <Tag color={INTENT_COLORS[detail.intent_route] || 'default'} style={{ margin: 0, fontSize: 11 }}>路由: {detail.intent_route}</Tag>
                )}
                {renderRetentionTag(detail.retention_hold, detail.retention_until)}
              </div>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 4 }}>问题</div>
              <Paragraph style={{ marginBottom: 0, fontSize: 13, color: 'var(--text-secondary, #5A5A6E)' }}>{detail.question || '-'}</Paragraph>
            </div>

            {/* 命中文档（版本） */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 8 }}>
                命中文档（版本） ({detail.hit_documents?.length ?? 0})
              </div>
              {(detail.hit_documents || []).length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>无</Text>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail.hit_documents || []).map((d, i) => (
                    <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px' }}>
                      <span style={{ fontSize: 13, color: 'var(--text-primary, #1A1A2E)' }}>{d.title || '-'}</span>
                      {d.version != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>v{d.version}</Tag>}
                      {d.item_id && (
                        <Tooltip title="点击复制资产 ID，可在「血缘视图」按此 ID 查询血缘链">
                          <Text
                            type="secondary"
                            style={{ fontSize: 11, fontFamily: 'var(--font-mono)', cursor: 'pointer', wordBreak: 'break-all' }}
                            onClick={() => {
                              navigator.clipboard?.writeText(String(d.item_id));
                              message.success('已复制资产 ID，可在「血缘视图」查询');
                            }}
                          >
                            {d.item_id}
                          </Text>
                        </Tooltip>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 命中段落 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 8 }}>
                命中段落 ({detail.hit_chunks?.length ?? 0})
              </div>
              {(detail.hit_chunks || []).length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>无</Text>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {(detail.hit_chunks || []).map((c: QARecordHitChunk, i: number) => (
                    <div key={i} style={{ border: '1px solid var(--border-subtle, #E8E6E1)', borderRadius: 6, padding: 10 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 6 }}>
                        {renderSourceTag(c.source)}
                        {c.start_line != null && c.end_line != null && (
                          <Tag style={{ margin: 0, fontSize: 11 }}>第 {c.start_line}-{c.end_line} 行</Tag>
                        )}
                        {c.relevance_score != null && (
                          <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--accent-primary, #2D3B5E)' }}>
                            {Math.round(c.relevance_score * 100)}%
                          </span>
                        )}
                        {c.chunk_id && <Text type="secondary" style={{ fontSize: 11, fontFamily: 'var(--font-mono)' }}>{c.chunk_id.slice(0, 12)}…</Text>}
                      </div>
                      <Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 12, color: 'var(--text-secondary, #5A5A6E)' }} ellipsis={{ rows: 3, expandable: true, symbol: '展开' }}>
                        {c.paragraph || '-'}
                      </Paragraph>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 答案 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 8 }}>答案</div>
              <div style={{ maxHeight: 200, overflowY: 'auto', overscrollBehavior: 'contain', fontSize: 13, lineHeight: 1.7, color: 'var(--text-secondary, #5A5A6E)', whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                {detail.answer || '无'}
              </div>
            </div>

            {/* 证据链引用 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 8 }}>
                证据链引用 ({detail.citations?.length ?? 0})
              </div>
              {(detail.citations || []).length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>无</Text>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail.citations || []).map((c: QARecordCitation, i: number) => (
                    <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px' }}>
                      <span style={{ fontSize: 12, color: 'var(--text-primary, #1A1A2E)' }}>{c.title || '-'}</span>
                      {c.version != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>v{c.version}</Tag>}
                      {renderSourceTag(c.source)}
                      {c.start_line != null && c.end_line != null && (
                        <Tag style={{ margin: 0, fontSize: 11 }}>第 {c.start_line}-{c.end_line} 行</Tag>
                      )}
                      {c.relevance_score != null && (
                        <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--accent-primary, #2D3B5E)' }}>
                          {Math.round(c.relevance_score * 100)}%
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 推理链 chain_trace */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, color: 'var(--text-primary, #1A1A2E)', marginBottom: 12 }}>
                <FileProtectOutlined style={{ marginRight: 6 }} />推理链（chain_trace）
              </div>
              <ChainTraceView chain={detail.chain_trace} questionFallback={detail.question} />
            </div>
          </div>
        ) : (
          <Empty description="无详情数据" />
        )}
      </Drawer>
    </div>
  );

  return (
    <Tabs
      defaultActiveKey="qa"
      items={[
        { key: 'qa', label: '审计追溯', children: renderQATab() },
        { key: 'lineage', label: '血缘视图', children: renderLineageTab() },
      ]}
    />
  );
}
