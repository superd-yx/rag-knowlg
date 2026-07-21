'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card,
  Table,
  Button,
  Input,
  Select,
  DatePicker,
  Space,
  Tag,
  message,
  Tooltip,
  Typography,
  Row,
  Col,
} from 'antd';
import {
  ReloadOutlined,
  SearchOutlined,
  ApartmentOutlined,
  FilterOutlined,
  ZoomInOutlined,
} from '@ant-design/icons';
import type { ColumnsType } from 'antd/es/table';
import dayjs from 'dayjs';
import { opsApi } from '@/services/api';
import type { ChatTraceSummary, ChatTraceNode } from '@/types';
import TraceFlowPanel from '@/components/ops/TraceFlowPanel';
import TraceFlowDrawer from '@/components/ops/TraceFlowDrawer';
import NodeDiagnoseModal from '@/components/ops/NodeDiagnoseModal';

const { RangePicker } = DatePicker;
const { Text } = Typography;

export default function TraceListPage() {
  // 列表数据
  const [data, setData] = useState<ChatTraceSummary[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 筛选条件
  const [fTraceId, setFTraceId] = useState('');
  const [fSessionId, setFSessionId] = useState('');
  const [fMessageId, setFMessageId] = useState('');
  const [fStatus, setFStatus] = useState<string | undefined>(undefined);
  const [fRange, setFRange] = useState<[dayjs.Dayjs, dayjs.Dayjs] | null>(null);

  // 顶部面板：当前选中的 traceId（默认加载最近一条）
  const [selectedTraceId, setSelectedTraceId] = useState<string | null>(null);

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
      if (fRange && fRange.length === 2) {
        params.start_time = fRange[0].toISOString();
        params.end_time = fRange[1].toISOString();
      }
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
  }, [page, pageSize, fTraceId, fSessionId, fMessageId, fStatus, fRange, selectedTraceId]);

  useEffect(() => {
    fetchData();
  }, [fetchData]);

  const handleSearch = () => {
    // 重新查询时清空当前选中，让 fetchData 自动选中第一条
    setSelectedTraceId(null);
    setPage(1);
    fetchData();
  };

  const handleReset = () => {
    setFTraceId('');
    setFSessionId('');
    setFMessageId('');
    setFStatus(undefined);
    setFRange(null);
    setSelectedTraceId(null);
    setPage(1);
    setTimeout(() => fetchData(), 0);
  };

  const handleSelectTrace = (traceId: string) => {
    setSelectedTraceId(traceId);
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

  const columns: ColumnsType<ChatTraceSummary> = [
    {
      title: 'Trace ID',
      dataIndex: 'trace_id',
      key: 'trace_id',
      width: 180,
      render: (v: string) => (
        <Tooltip title={v}>
          <Text copyable={{ text: v }} style={{ fontFamily: 'monospace', fontSize: 12 }}>
            {v?.slice(0, 8)}…
          </Text>
        </Tooltip>
      ),
    },
    {
      title: 'Session ID',
      dataIndex: 'session_id',
      key: 'session_id',
      width: 180,
      render: (v: string) => (
        <Tooltip title={v}>
          <Text style={{ fontFamily: 'monospace', fontSize: 12 }}>{v?.slice(0, 8)}…</Text>
        </Tooltip>
      ),
    },
    {
      title: 'Message ID',
      dataIndex: 'message_id',
      key: 'message_id',
      width: 180,
      render: (v?: string) =>
        v ? (
          <Tooltip title={v}>
            <Text style={{ fontFamily: 'monospace', fontSize: 12 }}>{v?.slice(0, 8)}…</Text>
          </Tooltip>
        ) : (
          <Text type="secondary">-</Text>
        ),
    },
    {
      title: '对话问题',
      dataIndex: 'user_query',
      key: 'user_query',
      width: 240,
      ellipsis: true,
      render: (v?: string) =>
        v ? (
          <Tooltip title={v}>
            <Text style={{ fontSize: 12 }}>{v}</Text>
          </Tooltip>
        ) : (
          <Text type="secondary">-</Text>
        ),
    },
    {
      title: '意图',
      dataIndex: 'intent',
      key: 'intent',
      width: 100,
      render: (v?: string) => {
        if (!v) return <Text type="secondary">-</Text>;
        const colorMap: Record<string, string> = {
          knowledge_qa: 'blue',
          chitchat: 'orange',
          data_query: 'cyan',
          calculation: 'purple',
          other: 'default',
        };
        return <Tag color={colorMap[v] || 'default'}>{v}</Tag>;
      },
    },
    {
      title: '节点数',
      dataIndex: 'node_count',
      key: 'node_count',
      width: 80,
      align: 'center',
      render: (v: number) => <Text strong>{v}</Text>,
    },
    {
      title: '失败数',
      dataIndex: 'failed_count',
      key: 'failed_count',
      width: 80,
      align: 'center',
      render: (v: number) =>
        v > 0 ? <Tag color="error">{v}</Tag> : <Tag color="success">0</Tag>,
    },
    {
      title: '总耗时',
      dataIndex: 'total_duration_ms',
      key: 'total_duration_ms',
      width: 100,
      align: 'right',
      render: (v?: number) => (v != null ? `${v}ms` : '-'),
    },
    {
      title: '状态分布',
      key: 'status_summary',
      width: 220,
      render: (_: any, row: ChatTraceSummary) => (
        <Space size={4}>
          <Tag color="success">成功 {row.status_summary?.success || 0}</Tag>
          <Tag color="error">失败 {row.status_summary?.failed || 0}</Tag>
          <Tag>跳过 {row.status_summary?.skipped || 0}</Tag>
        </Space>
      ),
    },
    {
      title: '创建时间',
      dataIndex: 'first_created_at',
      key: 'first_created_at',
      width: 170,
      sorter: true,
      defaultSortOrder: 'descend',
      render: (v: string) => {
        if (!v) return <Text type="secondary">-</Text>;
        try {
          return new Intl.DateTimeFormat('zh-CN', {
            dateStyle: 'short',
            timeStyle: 'medium',
          }).format(new Date(v));
        } catch {
          return v;
        }
      },
    },
    {
      title: '操作',
      key: 'action',
      width: 200,
      fixed: 'right',
      render: (_: any, row: ChatTraceSummary) => (
        <Space size={4}>
          <Button
            type={selectedTraceId === row.trace_id ? 'primary' : 'link'}
            size="small"
            icon={<ApartmentOutlined />}
            onClick={() => handleSelectTrace(row.trace_id)}
          >
            {selectedTraceId === row.trace_id ? '展示中' : '查看'}
          </Button>
          <Button
            type="link"
            size="small"
            icon={<ZoomInOutlined />}
            onClick={() => handleExpand(row.trace_id)}
          >
            放大
          </Button>
        </Space>
      ),
    },
  ];

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 顶部：节点流程图面板（默认自动展示最近一条 trace） */}
      <TraceFlowPanel
        traceId={selectedTraceId}
        title="对话链路节点图"
        onExpand={handleExpand}
        onDiagnoseNode={handleDiagnoseNode}
        height={440}
      />

      {/* 列表 Card */}
      <Card
        title={
          <Space>
            <FilterOutlined />
            <span>追踪记录列表</span>
            {selectedTraceId && (
              <Text type="secondary" style={{ fontSize: 12 }}>
                当前展示：{selectedTraceId.slice(0, 8)}…（点击列表"查看"可切换）
              </Text>
            )}
          </Space>
        }
        extra={
          <Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>
            刷新
          </Button>
        }
      >
        {/* 筛选区 */}
        <Row gutter={[12, 12]} style={{ marginBottom: 16 }}>
          <Col xs={24} sm={12} md={6}>
            <Input
              placeholder="Trace ID"
              value={fTraceId}
              onChange={(e) => setFTraceId(e.target.value)}
              allowClear
              prefix={<FilterOutlined />}
            />
          </Col>
          <Col xs={24} sm={12} md={6}>
            <Input
              placeholder="Session ID"
              value={fSessionId}
              onChange={(e) => setFSessionId(e.target.value)}
              allowClear
            />
          </Col>
          <Col xs={24} sm={12} md={4}>
            <Input
              placeholder="Message ID"
              value={fMessageId}
              onChange={(e) => setFMessageId(e.target.value)}
              allowClear
            />
          </Col>
          <Col xs={24} sm={12} md={3}>
            <Select
              placeholder="状态"
              value={fStatus}
              onChange={(v) => setFStatus(v)}
              allowClear
              style={{ width: '100%' }}
              options={[
                { value: 'success', label: '成功' },
                { value: 'failed', label: '失败' },
                { value: 'skipped', label: '跳过' },
              ]}
            />
          </Col>
          <Col xs={24} sm={24} md={3}>
            <RangePicker
              showTime
              value={fRange as any}
              onChange={(v) => setFRange(v as [dayjs.Dayjs, dayjs.Dayjs] | null)}
              style={{ width: '100%' }}
            />
          </Col>
        </Row>
        <Row style={{ marginBottom: 16 }}>
          <Space>
            <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch}>
              查询
            </Button>
            <Button onClick={handleReset}>重置</Button>
          </Space>
        </Row>

        <Table<ChatTraceSummary>
          rowKey="trace_id"
          columns={columns}
          dataSource={data}
          loading={loading}
          scroll={{ x: 1740 }}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            showTotal: (t) => `共 ${t} 条追踪`,
            onChange: (p, ps) => {
              setPage(p);
              setPageSize(ps);
            },
          }}
          size="middle"
          onRow={(row) => ({
            onClick: () => handleSelectTrace(row.trace_id),
            style: { cursor: 'pointer' },
          })}
        />
      </Card>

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
