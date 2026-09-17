'use client';
import React, { useCallback, useEffect, useState } from 'react';
import { Card, Table, Input, Button, Space, Tag, Typography, Spin, Empty, Tooltip, DatePicker, message } from 'antd';
import { SearchOutlined, ReloadOutlined, FileSearchOutlined, PartitionOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import dayjs from 'dayjs';
import { analyticsApi } from '@/services/api';
import GovernanceInfoBanner from '@/components/governance/GovernanceInfoBanner';
import type { QARecord } from '@/types';
import { fmtTime } from '@/lib/time';
import QARecordDetailDrawer, { QA_INTENT_COLORS, renderQARetentionTag } from './QARecordDetailDrawer';

const { Text } = Typography;
const { RangePicker } = DatePicker;

/** 列表查询入参（复用 api 层签名，避免 any） */
type QAQuery = NonNullable<Parameters<typeof analyticsApi.listQARecords>[0]>;

export interface QARecordListProps {
  /**
   * 视角：
   * - audit：合规审计（支持按提问人筛选，展示保留标记，详情含证据链引用）
   * - evidence：可解释性（仅检索本人在/全租户问答，详情聚焦命中切片与推理链）
   */
  variant: 'audit' | 'evidence';
  /** 页面标题 */
  title: string;
  /** 标题下方口径说明 */
  subtitle?: string;
  /** 顶部数据范围 / 权限提示（两页共用同一 Alert 形态） */
  scopeNotice?: string;
  /** 关键词输入占位 */
  keywordPlaceholder?: string;
  /** 空状态文案 */
  emptyText?: string;
  /** 是否仅在有推理链时允许打开详情（证据链视角） */
  requireChainToOpen?: boolean;
}

/**
 * QA 记录列表（审计追溯 / 证据链共用）
 *
 * 同源同一接口（GET /analytics/qa-records）：关键词 / 时间范围（审计页额外支持提问人）筛选、
 * 分页、详情抽屉。差异通过 variant 与 props（标题 / 口径说明 / 权限提示 / 空状态）注入，
 * 两页不再各自维护一份列表实现。
 */
export default function QARecordList({
  variant,
  title,
  subtitle,
  scopeNotice,
  keywordPlaceholder = '搜索问题 / 答案 / 提问人…',
  emptyText,
  requireChainToOpen = false,
}: QARecordListProps) {
  const isAudit = variant === 'audit';

  const [data, setData] = useState<QARecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  const [fKeyword, setFKeyword] = useState('');
  const [fRange, setFRange] = useState<[dayjs.Dayjs | null, dayjs.Dayjs | null] | null>(null);
  const [fUserId, setFUserId] = useState('');

  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detail, setDetail] = useState<QARecord | null>(null);

  const fetchList = useCallback(async () => {
    setLoading(true);
    try {
      const params: QAQuery = { page, page_size: pageSize };
      if (fKeyword.trim()) params.keyword = fKeyword.trim();
      if (isAudit && fUserId.trim()) params.user_id = fUserId.trim();
      if (fRange && fRange[0]) params.start_date = fRange[0].format('YYYY-MM-DD');
      if (fRange && fRange[1]) params.end_date = fRange[1].format('YYYY-MM-DD');
      const resp = await analyticsApi.listQARecords(params);
      const d = resp.data?.data || {};
      setData(d.items || []);
      setTotal(d.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || (isAudit ? '加载审计记录失败' : '加载证据链列表失败'));
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fKeyword, fRange, fUserId, isAudit]);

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
    if (requireChainToOpen && !hasChain(record)) return;
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const resp = await analyticsApi.getQARecord(record.id);
      setDetail(resp.data?.data || record);
    } catch (err: any) {
      message.error(err.response?.data?.detail || (isAudit ? '加载审计详情失败' : '加载证据链详情失败'));
      setDetail(record);
    } finally {
      setDetailLoading(false);
    }
  };

  const hasChain = (r: QARecord) => !!(r.chain_trace && Object.keys(r.chain_trace || {}).length);

  const textMuted = (v?: string | null) => <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>{v || '-'}</Text>;

  const columns: ColumnsType<QARecord> = isAudit
    ? [
        {
          title: '问题',
          key: 'question',
          ellipsis: true,
          render: (_: unknown, record: QARecord) => (
            <Tooltip title={record.question}>
              <Text style={{ fontSize: 'var(--text-base)' }} ellipsis>{record.question || '-'}</Text>
            </Tooltip>
          ),
        },
        { title: '提问人', key: 'user_name', width: 120, ellipsis: true, render: (_: unknown, r: QARecord) => textMuted(r.user_name) },
        {
          title: '时间',
          key: 'created_at',
          width: 150,
          render: (_: unknown, r: QARecord) => (
            <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)' }}>{fmtTime(r.created_at, 'YYYY-MM-DD HH:mm')}</span>
          ),
        },
        {
          title: '命中数',
          key: 'hit_count',
          width: 80,
          render: (_: unknown, r: QARecord) => <span style={{ fontWeight: 'var(--font-medium)' }}>{r.hit_chunks?.length ?? 0}</span>,
        },
        {
          title: '意图路由',
          key: 'intent_route',
          width: 120,
          render: (_: unknown, r: QARecord) =>
            r.intent_route ? (
              <Tag color={QA_INTENT_COLORS[r.intent_route] || 'default'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{r.intent_route}</Tag>
            ) : (
              textMuted(null)
            ),
        },
        {
          title: '保留标记',
          key: 'retention_hold',
          width: 130,
          render: (_: unknown, r: QARecord) => renderQARetentionTag(r.retention_hold, r.retention_until),
        },
        {
          title: '操作',
          key: 'actions',
          width: 90,
          render: (_: unknown, r: QARecord) => (
            <Button type="link" size="small" onClick={(e) => { e.stopPropagation(); openDetail(r); }}>
              追溯
            </Button>
          ),
        },
      ]
    : [
        {
          title: '问题',
          key: 'question',
          width: 240,
          ellipsis: true,
          render: (_: unknown, r: QARecord) => (
            <Text style={{ fontSize: 'var(--text-base)' }} ellipsis={{ tooltip: r.question }}>{r.question || '-'}</Text>
          ),
        },
        {
          title: '提问人',
          key: 'user',
          width: 120,
          render: (_: unknown, r: QARecord) => textMuted(r.user_name || r.user_id?.slice(0, 8)),
        },
        {
          title: '时间',
          key: 'created_at',
          width: 160,
          render: (_: unknown, r: QARecord) => textMuted(fmtTime(r.created_at, 'YYYY-MM-DD HH:mm')),
        },
        {
          title: '路由',
          key: 'intent_route',
          width: 110,
          render: (_: unknown, r: QARecord) =>
            r.intent_route ? (
              <Tag color={QA_INTENT_COLORS[r.intent_route] || 'default'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{r.intent_route}</Tag>
            ) : (
              textMuted(null)
            ),
        },
        {
          title: '命中文档',
          key: 'hits',
          width: 100,
          render: (_: unknown, r: QARecord) => <Text style={{ fontSize: 'var(--text-sm)' }}>{r.hit_documents?.length ?? 0}</Text>,
        },
        {
          title: '证据链',
          key: 'chain',
          width: 110,
          render: (_: unknown, r: QARecord) =>
            hasChain(r) ? (
              <Tag color="green" icon={<FileSearchOutlined />} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>完整链路</Tag>
            ) : (
              <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>无检索链路</Tag>
            ),
        },
        {
          title: '操作',
          key: 'actions',
          width: 110,
          render: (_: unknown, r: QARecord) => (
            <Button
              type="link"
              size="small"
              icon={<PartitionOutlined />}
              disabled={!hasChain(r)}
              onClick={(e) => { e.stopPropagation(); openDetail(r); }}
            >
              查看证据链
            </Button>
          ),
        },
      ];

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-3)' }}>
        <div>
          <h1 className="page-title">{title}</h1>
          {subtitle && <div className="page-subtitle" style={{ marginTop: 'var(--space-1)' }}>{subtitle}</div>}
        </div>
        <Button size="small" icon={<ReloadOutlined />} onClick={fetchList} loading={loading}>刷新</Button>
      </div>

      {scopeNotice && (
        <GovernanceInfoBanner
          message={scopeNotice}
          icon={<SafetyCertificateOutlined />}
          style={{ marginBottom: 'var(--space-3)' }}
        />
      )}

      <Card size="small" style={{ marginBottom: 'var(--space-3)' }}>
        <Space wrap>
          <Input
            allowClear
            placeholder={keywordPlaceholder}
            value={fKeyword}
            onChange={(e) => setFKeyword(e.target.value)}
            prefix={<SearchOutlined />}
            style={{ width: 260 }}
            onPressEnter={handleSearch}
          />
          <RangePicker value={fRange} onChange={(v) => setFRange(v)} allowClear placeholder={['开始日期', '结束日期']} />
          {isAudit && (
            <Input
              allowClear
              placeholder="用户 ID（UUID）"
              value={fUserId}
              onChange={(e) => setFUserId(e.target.value)}
              style={{ width: 200 }}
              onPressEnter={handleSearch}
            />
          )}
          <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={loading}>
            查询
          </Button>
          <Button onClick={handleReset}>重置</Button>
        </Space>
      </Card>

      <Card size="small">
        <Table
          rowKey="id"
          size={isAudit ? 'middle' : 'small'}
          columns={columns}
          dataSource={data}
          loading={loading}
          scroll={{ x: 860 }}
          onRow={(record) => {
            const clickable = !requireChainToOpen || hasChain(record);
            return {
              onClick: () => clickable && openDetail(record),
              style: clickable ? { cursor: 'pointer' } : undefined,
            };
          }}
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
            emptyText: loading ? <Spin size="small" /> : <Empty description={emptyText || (isAudit ? '暂无 QA 审计记录' : '暂无证据链记录')} />,
          }}
        />
      </Card>

      <QARecordDetailDrawer
        open={detailOpen}
        loading={detailLoading}
        record={detail}
        variant={variant}
        onClose={() => { setDetailOpen(false); setDetail(null); }}
      />
    </div>
  );
}
