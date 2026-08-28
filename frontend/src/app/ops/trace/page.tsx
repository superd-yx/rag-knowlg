'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Button,
  Input,
  Select,
  Space,
  Tag,
  message,
  Tooltip,
  Typography,
  Spin,
  Empty,
} from 'antd';
import {
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { opsApi } from '@/services/api';
import type { ChatTraceSummary, ChatTraceNode } from '@/types';
import TraceFlowDiagram from '@/components/ops/TraceFlowDiagram';
import TraceFlowDrawer from '@/components/ops/TraceFlowDrawer';
import NodeDiagnoseModal from '@/components/ops/NodeDiagnoseModal';

const { Text } = Typography;

/** 时间范围快捷选项（对齐 ops.html 时间下拉） */
const RANGE_OPTIONS = [
  { label: '最近 15 分钟', value: 15 * 60 * 1000 },
  { label: '最近 1 小时', value: 60 * 60 * 1000 },
  { label: '最近 6 小时', value: 6 * 60 * 60 * 1000 },
  { label: '最近 24 小时', value: 24 * 60 * 60 * 1000 },
  { label: '最近 7 天', value: 7 * 24 * 60 * 60 * 1000 },
  { label: '最近 30 天', value: 30 * 24 * 60 * 60 * 1000 },
];

export default function TraceListPage() {
  // 列表数据
  const [data, setData] = useState<ChatTraceSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 顶部工具栏筛选：会话 ID + 时间范围
  const [fSessionId, setFSessionId] = useState('');
  const [fRangeMs, setFRangeMs] = useState<number>(60 * 60 * 1000);

  // 列表筛选条件
  const [fTraceId, setFTraceId] = useState('');
  const [fMessageId, setFMessageId] = useState('');
  const [fStatus, setFStatus] = useState<string | undefined>(undefined);

  // 当前选中的 traceId（默认加载最近一条）
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);
  // 重新加载流程图用
  const [reloadKey, setReloadKey] = useState(0);

  // 抽屉（放大查看） + 诊断 Modal
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerTraceId, setDrawerTraceId] = useState<string | null>(null);
  const [diagOpen, setDiagOpen] = useState(false);
  const [diagNodeName, setDiagNodeName] = useState<string | null>(null);
  const [diagNodeInfo, setDiagNodeInfo] = useState<ChatTraceNode | null>(null);

  const fetchData = useCallback(async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: pageSize };
      if (fTraceId.trim()) params.trace_id = fTraceId.trim();
      if (fSessionId.trim()) params.session_id = fSessionId.trim();
      if (fMessageId.trim()) params.message_id = fMessageId.trim();
      if (fStatus) params.status = fStatus;
      const now = Date.now();
      params.start_time = new Date(now - fRangeMs).toISOString();
      params.end_time = new Date(now).toISOString();
      const resp = await opsApi.getChatTraces(params);
      const d = resp.data?.data || {};
      const items: ChatTraceSummary[] = d.items || [];
      setData(items);
      setTotal(d.total || 0);
      // 默认选中第一条 trace（若当前未选中）
      if (items.length > 0 && !selectedTraceId) {
        setSelectedTraceId(items[0].trace_id);
      }
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载链路追踪列表失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fTraceId, fSessionId, fMessageId, fStatus, fRangeMs, selectedTraceId]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleSearch = () => {
    setSelectedTraceId(null);
    setPage(1);
    fetchData();
  };

  const handleReset = () => {
    setFTraceId('');
    setFSessionId('');
    setFMessageId('');
    setFStatus(undefined);
    setFRangeMs(60 * 60 * 1000);
    setSelectedTraceId(null);
    setPage(1);
    setTimeout(() => fetchData(), 0);
  };

  const handleSelectTrace = (traceId: string) => {
    setSelectedTraceId(traceId);
    setReloadKey((k) => k + 1);
  };

  const handleExpand = (traceId: string) => {
    setDrawerTraceId(traceId);
    setDrawerOpen(true);
  };

  const handleDiagnoseNode = (nodeName: string, node: ChatTraceNode) => {
    setDiagNodeName(nodeName);
    setDiagNodeInfo(node);
    setDiagOpen(true);
  };

  // 当前选中 trace 的汇总（用于工具栏"总耗时"tag）
  const selectedSummary = data.find((r) => r.trace_id === selectedTraceId) || null;

  const intentColorMap: Record<string, string> = {
    knowledge_qa: 'blue',
    chitchat: 'orange',
    data_query: 'cyan',
    calculation: 'purple',
    other: 'default',
  };

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 顶部工具栏：会话 ID + 时间范围 + 查询链路 + 总耗时 */}
      <div className="panel-toolbar">
        <div className="panel-toolbar-left">
          <Input
            className="search-box-input"
            placeholder="会话 ID，如 abc123"
            value={fSessionId}
            onChange={(e) => setFSessionId(e.target.value)}
            allowClear
            prefix={<SearchOutlined />}
            style={{ width: 240 }}
          />
          <Select
            value={fRangeMs}
            onChange={(v) => setFRangeMs(v)}
            options={RANGE_OPTIONS}
            style={{ width: 150 }}
          />
          <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={loading}>
            查询链路
          </Button>
        </div>
        <div className="panel-toolbar-right">
          {selectedSummary?.total_duration_ms != null && (
            <span className="tag tag-primary">
              总耗时 {selectedSummary.total_duration_ms} ms
            </span>
          )}
          {!selectedSummary && <span className="tag tag-default">总耗时 -- ms</span>}
        </div>
      </div>

      {/* 链路流程 + 耗时分解 */}
      <TraceFlowDiagram
        traceId={selectedTraceId}
        onExpand={handleExpand}
        onDiagnoseNode={handleDiagnoseNode}
        reloadKey={reloadKey}
      />

      {/* 追踪记录列表 */}
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ width: 15, height: 15 }}>
              <path d="M10 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V3h-4" />
              <path d="M8 7h8" />
              <path d="M8 11h8" />
              <path d="M8 15h5" />
            </svg>
            <span>追踪记录列表</span>
          </div>
          <Space size={8}>
            <span className="tag tag-default">共 {total} 条</span>
            <Button size="small" icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>
              刷新
            </Button>
          </Space>
        </div>

        {/* 筛选栏 */}
        <div className="trace-filter-bar" style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', padding: '12px 20px', borderBottom: '1px solid var(--border-default)' }}>
          <Input
            placeholder="Trace ID"
            value={fTraceId}
            onChange={(e) => setFTraceId(e.target.value)}
            allowClear
            style={{ width: 180 }}
          />
          <Input
            placeholder="Message ID"
            value={fMessageId}
            onChange={(e) => setFMessageId(e.target.value)}
            allowClear
            style={{ width: 180 }}
          />
          <Select
            placeholder="全部状态"
            value={fStatus}
            onChange={(v) => setFStatus(v)}
            allowClear
            style={{ width: 120 }}
            options={[
              { value: 'success', label: '成功' },
              { value: 'failed', label: '失败' },
              { value: 'skipped', label: '跳过' },
            ]}
          />
          <Button type="primary" size="small" icon={<SearchOutlined />} onClick={handleSearch}>
            查询
          </Button>
          <Button size="small" onClick={handleReset}>
            重置
          </Button>
        </div>

        {/* 列表 */}
        <div style={{ overflowX: 'auto' }}>
          <table className="data-table">
            <thead>
              <tr>
                <th>Trace ID</th>
                <th>Session ID</th>
                <th>Message ID</th>
                <th>对话问题</th>
                <th>意图</th>
                <th>节点数</th>
                <th>失败数</th>
                <th>总耗时</th>
                <th>状态分布</th>
                <th>创建时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {loading ? (
                <tr>
                  <td colSpan={11} style={{ textAlign: 'center', padding: 32 }}>
                    <Spin />
                  </td>
                </tr>
              ) : data.length === 0 ? (
                <tr>
                  <td colSpan={11} style={{ textAlign: 'center', padding: 32 }}>
                    <Empty description="暂无追踪记录" />
                  </td>
                </tr>
              ) : (
                data.map((row) => (
                  <tr
                    key={row.trace_id}
                    onClick={() => handleSelectTrace(row.trace_id)}
                    style={{ cursor: 'pointer', background: selectedTraceId === row.trace_id ? 'var(--accent-primary-soft, #e8eaf0)' : undefined }}
                  >
                    <td>
                      <Tooltip title={row.trace_id}>
                        <Text copyable={{ text: row.trace_id }} style={{ fontFamily: 'monospace', fontSize: 12 }}>
                          {row.trace_id.slice(0, 8)}…
                        </Text>
                      </Tooltip>
                    </td>
                    <td className="font-mono text-sm">{row.session_id?.slice(0, 8)}…</td>
                    <td className="font-mono text-sm">{row.message_id ? `${row.message_id.slice(0, 8)}…` : '-'}</td>
                    <td style={{ maxWidth: 220 }}>
                      <Tooltip title={row.user_query}>
                        <Text style={{ fontSize: 12 }} ellipsis>
                          {row.user_query || '-'}
                        </Text>
                      </Tooltip>
                    </td>
                    <td>
                      {row.intent ? (
                        <Tag color={intentColorMap[row.intent] || 'default'}>{row.intent}</Tag>
                      ) : (
                        <Text type="secondary">-</Text>
                      )}
                    </td>
                    <td className="font-medium">{row.node_count}</td>
                    <td className="font-medium" style={{ color: (row.failed_count || 0) > 0 ? 'var(--status-error, #b91c1c)' : 'var(--status-success, #2d6a4f)' }}>
                      {row.failed_count ?? 0}
                    </td>
                    <td className="font-mono">{row.total_duration_ms != null ? `${row.total_duration_ms}ms` : '-'}</td>
                    <td>
                      <Space size={4}>
                        <Tag color="#2D6A4F">成功 {row.status_summary?.success || 0}</Tag>
                        <Tag color="#B91C1C">失败 {row.status_summary?.failed || 0}</Tag>
                        <Tag>跳过 {row.status_summary?.skipped || 0}</Tag>
                      </Space>
                    </td>
                    <td className="font-mono text-sm">
                      {row.first_created_at
                        ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium' }).format(new Date(row.first_created_at))
                        : '-'}
                    </td>
                    <td>
                      <Button
                        type="link"
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleExpand(row.trace_id);
                        }}
                      >
                        放大
                      </Button>
                      <Button
                        type="link"
                        size="small"
                        onClick={(e) => {
                          e.stopPropagation();
                          handleSelectTrace(row.trace_id);
                        }}
                      >
                        {selectedTraceId === row.trace_id ? '展示中' : '查看'}
                      </Button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>

        {/* 分页 */}
        <div className="pagination-bar" style={{ padding: '12px 20px' }}>
          <span className="pagination-info">共 {total} 条追踪</span>
          <div className="pagination-ctrl">
            <button className="page-btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
            <span className="pagination-info">第 {page} / {Math.max(1, Math.ceil(total / pageSize))} 页</span>
            <button className="page-btn" disabled={page >= Math.ceil(total / pageSize)} onClick={() => setPage(page + 1)}>下一页</button>
            <select
              className="page-size-select"
              value={pageSize}
              onChange={(e) => {
                setPageSize(Number(e.target.value));
                setPage(1);
              }}
            >
              {[10, 20, 50].map((n) => (
                <option key={n} value={n}>{n} 条/页</option>
              ))}
            </select>
          </div>
        </div>
      </div>

      {/* 放大抽屉 */}
      <TraceFlowDrawer
        open={drawerOpen}
        traceId={drawerTraceId}
        onClose={() => setDrawerOpen(false)}
        onDiagnoseNode={handleDiagnoseNode}
      />

      {/* 节点 AI 诊断 Modal */}
      <NodeDiagnoseModal
        open={diagOpen}
        traceId={selectedTraceId || drawerTraceId}
        nodeName={diagNodeName}
        nodeInfo={diagNodeInfo}
        onClose={() => setDiagOpen(false)}
      />
    </Space>
  );
}
