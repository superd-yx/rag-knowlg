'use client';
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { Alert, Button, Card, DatePicker, Empty, Select, Space, Spin, Table, Tooltip, Typography, message } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import dayjs, { type Dayjs } from 'dayjs';
import utc from 'dayjs/plugin/utc';
import { governanceApi } from '@/services/api';
import type { ReviewActionRecord } from '@/types';
import { DOCUMENT_ACTION_LABELS, REVIEW_ACTION_LABELS } from '@/types';
import { fmtTime } from '@/lib/time';
import ReviewActionDiffView from './ReviewActionDiffView';

dayjs.extend(utc);

const { Text } = Typography;
const { RangePicker } = DatePicker;

/** 留痕查询入参（复用 api 层签名，避免 any） */
type TraceQuery = NonNullable<Parameters<typeof governanceApi.listReviewActions>[0]>;

/** 处置对象类型中文标签（对齐后端 VALID_ITEM_TYPES） */
const ITEM_TYPE_LABELS: Record<string, string> = {
  qa: '知识问答',
  graph: '图谱确认',
  document_issue: '文档问题',
  conflict: '冲突处置',
};

/** 处置动作中文标签（复用既有枚举常量，补充审计口径文案） */
const ACTION_LABELS: Record<string, string> = {
  approve: REVIEW_ACTION_LABELS.approve,
  reject: REVIEW_ACTION_LABELS.reject,
  edit_approve: '编辑后确认',
  to_approval: '转审批',
  reprocess: DOCUMENT_ACTION_LABELS.reprocess,
  return_revision: DOCUMENT_ACTION_LABELS.return_revision,
  mark_reviewed: DOCUMENT_ACTION_LABELS.mark_reviewed,
  archive: DOCUMENT_ACTION_LABELS.archive,
};

/** 动作 → .tag-pill 语义色（复用既有语义 token 类） */
const ACTION_TONES: Record<string, string> = {
  approve: 'success',
  edit_approve: 'primary',
  reject: 'error',
  to_approval: 'info',
  reprocess: 'warning',
  return_revision: 'warning',
  mark_reviewed: 'success',
  archive: 'default',
};

const ITEM_TYPE_OPTIONS = Object.entries(ITEM_TYPE_LABELS).map(([value, label]) => ({ value, label }));
const ACTION_OPTIONS = Object.entries(ACTION_LABELS).map(([value, label]) => ({ value, label }));

/** 耗时展示：「1.2s」/「450ms」，空值 — */
const fmtDuration = (ms?: number | null): string => {
  if (ms == null) return '—';
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
};

/** 时间范围 → 后端 naive UTC 字符串（后端按 UTC naive 存储） */
const toUtcParam = (d: Dayjs, endOfDay: boolean): string =>
  dayjs.utc(endOfDay ? d.endOf('day') : d.startOf('day')).format('YYYY-MM-DD HH:mm:ss');

/**
 * 治理处置留痕（审计追溯 Tab）
 *
 * 消费 GET /governance/review-actions：加工确认（确认/驳回/编辑后确认/转审批）与
 * 文档处置（重新加工/退回修订/复核完成/归档）的留痕，支持对象类型/动作/时间范围筛选、
 * 分页与编辑前后差异展开。403（非治理角色）降级为只读提示，不反复弹错。
 */
export default function ReviewActionTraceTab() {
  const [items, setItems] = useState<ReviewActionRecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  const [fItemType, setFItemType] = useState<string | undefined>(undefined);
  const [fAction, setFAction] = useState<string | undefined>(undefined);
  const [fRange, setFRange] = useState<[Dayjs, Dayjs] | null>(null);

  const [forbidden, setForbidden] = useState(false);
  const forbiddenNotified = useRef(false);

  /** 命中 403 → 只读提示，仅首次提示，避免反复弹错 */
  const markForbidden = useCallback((detail?: string) => {
    setForbidden(true);
    if (!forbiddenNotified.current) {
      forbiddenNotified.current = true;
      message.error(detail || '需治理角色，处置留痕仅治理角色可见');
    }
  }, []);

  const fetchList = useCallback(async () => {
    setLoading(true);
    try {
      const params: TraceQuery = { page, page_size: pageSize };
      if (fItemType) params.source_type = fItemType;
      if (fAction) params.action = fAction;
      if (fRange?.[0]) params.start = toUtcParam(fRange[0], false);
      if (fRange?.[1]) params.end = toUtcParam(fRange[1], true);
      const resp = await governanceApi.listReviewActions(params);
      const d = resp.data?.data || {};
      setItems(d.items || []);
      setTotal(d.total || 0);
    } catch (err: any) {
      const status = err.response?.status;
      const detail = err.response?.data?.detail || '加载处置留痕失败';
      setItems([]);
      setTotal(0);
      if (status === 403) markForbidden(detail);
      else message.error(detail);
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fItemType, fAction, fRange, markForbidden]);

  useEffect(() => {
    fetchList();
  }, [fetchList]);

  const resetFilters = () => {
    setFItemType(undefined);
    setFAction(undefined);
    setFRange(null);
    setPage(1);
  };

  const columns: ColumnsType<ReviewActionRecord> = [
    {
      title: '处置时间',
      key: 'created_at',
      width: 160,
      render: (_: unknown, r: ReviewActionRecord) => (
        <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)' }}>{fmtTime(r.created_at, 'YYYY-MM-DD HH:mm:ss')}</span>
      ),
    },
    {
      title: '对象类型',
      key: 'item_type',
      width: 110,
      render: (_: unknown, r: ReviewActionRecord) => (
        <span className="tag-pill default">{ITEM_TYPE_LABELS[r.item_type] || r.item_type}</span>
      ),
    },
    {
      title: '对象 ID',
      key: 'item_id',
      width: 220,
      ellipsis: true,
      render: (_: unknown, r: ReviewActionRecord) => (
        <Tooltip title={r.item_id}>
          <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>{r.item_id}</span>
        </Tooltip>
      ),
    },
    {
      title: '处置动作',
      key: 'action',
      width: 120,
      render: (_: unknown, r: ReviewActionRecord) => (
        <span className={`tag-pill ${ACTION_TONES[r.action] || 'default'}`}>{ACTION_LABELS[r.action] || r.action}</span>
      ),
    },
    {
      title: '处置人',
      key: 'actor_id',
      width: 180,
      ellipsis: true,
      render: (_: unknown, r: ReviewActionRecord) =>
        r.actor_id ? (
          <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)', color: 'var(--text-secondary)' }}>{r.actor_id}</span>
        ) : (
          <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>系统</Text>
        ),
    },
    {
      title: '耗时',
      key: 'duration_ms',
      width: 90,
      render: (_: unknown, r: ReviewActionRecord) => (
        <span style={{ fontSize: 'var(--text-sm)', fontFamily: 'var(--font-mono)', color: r.duration_ms == null ? 'var(--text-tertiary)' : 'var(--text-secondary)' }}>
          {fmtDuration(r.duration_ms)}
        </span>
      ),
    },
    {
      title: '备注',
      key: 'note',
      ellipsis: true,
      render: (_: unknown, r: ReviewActionRecord) =>
        r.note ? (
          <Tooltip title={r.note}>
            <Text style={{ fontSize: 'var(--text-sm)' }} ellipsis>{r.note}</Text>
          </Tooltip>
        ) : (
          <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>—</Text>
        ),
    },
  ];

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 'var(--space-3)', marginBottom: 'var(--space-3)' }}>
        <div>
          <h1 className="page-title">治理处置留痕</h1>
          <div className="page-subtitle" style={{ marginTop: 'var(--space-1)' }}>
            加工确认与文档处置动作的审计留痕：记录处置对象、动作、处置人、耗时与编辑前后差异，供合规追溯。
          </div>
        </div>
        <Button size="small" icon={<ReloadOutlined />} onClick={fetchList} loading={loading}>刷新</Button>
      </div>

      {forbidden && (
        <Alert
          type="warning"
          showIcon
          message="需治理角色"
          description="当前账号无治理角色权限（admin / 治理角色），处置留痕仅治理角色可见。"
          style={{ marginBottom: 'var(--space-3)' }}
        />
      )}

      <Card size="small" style={{ marginBottom: 'var(--space-3)' }}>
        <Space wrap>
          <Select
            allowClear
            placeholder="对象类型"
            style={{ width: 160 }}
            value={fItemType}
            onChange={(v) => { setFItemType(v); setPage(1); }}
            options={ITEM_TYPE_OPTIONS}
          />
          <Select
            allowClear
            placeholder="处置动作"
            style={{ width: 160 }}
            value={fAction}
            onChange={(v) => { setFAction(v); setPage(1); }}
            options={ACTION_OPTIONS}
          />
          <RangePicker
            value={fRange}
            onChange={(v) => { setFRange(v && v[0] && v[1] ? [v[0], v[1]] : null); setPage(1); }}
            allowClear
            placeholder={['开始日期', '结束日期']}
          />
          <Button type="primary" icon={<ReloadOutlined />} onClick={() => { setPage(1); fetchList(); }} loading={loading}>
            查询
          </Button>
          <Button onClick={resetFilters}>重置</Button>
        </Space>
      </Card>

      <Card size="small">
        <Table
          rowKey="id"
          size="small"
          columns={columns}
          dataSource={items}
          loading={loading}
          scroll={{ x: 'max-content' }}
          expandable={{
            rowExpandable: (r: ReviewActionRecord) => !!r.edit_diff,
            expandedRowRender: (r: ReviewActionRecord) => (r.edit_diff ? <ReviewActionDiffView diff={r.edit_diff} /> : null),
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
            emptyText: loading ? (
              <Spin size="small" />
            ) : (
              <Empty
                description={
                  forbidden
                    ? '需治理角色，暂无留痕数据'
                    : '暂无处置留痕：留痕来自「加工确认」队列的确认/驳回/编辑后确认/转审批，以及「文档治理」的重新加工/退回修订/复核完成/归档处置；完成一次处置后即在此展示。'
                }
              />
            ),
          }}
        />
      </Card>
    </div>
  );
}
