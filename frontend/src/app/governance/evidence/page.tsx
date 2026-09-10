'use client';
import React, { useState, useEffect, useCallback } from 'react';
import {
  Card, Table, Input, Button, Space, Tag, Drawer, Typography, Spin, Empty, DatePicker, message, Tooltip, Alert,
} from 'antd';
import {
  SearchOutlined, ReloadOutlined, FileSearchOutlined, RobotOutlined,
  PartitionOutlined, FileTextOutlined, SafetyCertificateOutlined,
} from '@ant-design/icons';
import dayjs from 'dayjs';
import { analyticsApi } from '@/services/api';
import { useAuthStore } from '@/stores';
import type { QARecord } from '@/types';
import { fmtTime } from '@/lib/time';
import { ChainTraceView } from '@/components/chat/EvidenceChainDrawer';

const { Text, Paragraph } = Typography;
const { RangePicker } = DatePicker;

const INTENT_COLORS: Record<string, string> = {
  knowledge_qa: 'blue', chitchat: 'orange', data_query: 'cyan',
  calculation: 'purple', other: 'default', cache: 'green', negative_cache: 'magenta',
};

/**
 * 证据链列表页（P0-03）
 *
 * 与审计追溯同源（/analytics/qa-records）：
 * - 系统管理员（super_admin/admin）：查看当前租户下所有用户提问的证据链
 * - 其他角色：仅查看自己提问的问题证据链（后端强制隔离）
 * 详情抽屉复用 ChainTraceView 展示 问题→路由→召回→融合→重排→生成 全链路。
 */
export default function EvidencePage() {
  const authUser = useAuthStore((s) => s.user);
  const isAdmin = authUser?.role === 'super_admin' || authUser?.role === 'admin';

  const [data, setData] = useState<QARecord[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [fKeyword, setFKeyword] = useState('');
  const [fRange, setFRange] = useState<[dayjs.Dayjs | null, dayjs.Dayjs | null] | null>(null);

  const [detailOpen, setDetailOpen] = useState(false);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detail, setDetail] = useState<QARecord | null>(null);

  const fetchList = useCallback(async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: pageSize };
      if (fKeyword.trim()) params.keyword = fKeyword.trim();
      if (fRange && fRange[0]) params.start_date = fRange[0].format('YYYY-MM-DD');
      if (fRange && fRange[1]) params.end_date = fRange[1].format('YYYY-MM-DD');
      const resp = await analyticsApi.listQARecords(params);
      const d = resp.data?.data || {};
      setData(d.items || []);
      setTotal(d.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载证据链列表失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fKeyword, fRange]);

  useEffect(() => { fetchList(); }, [fetchList]);

  const handleSearch = () => { setPage(1); fetchList(); };
  const handleReset = () => {
    setFKeyword(''); setFRange(null); setPage(1);
    setTimeout(() => fetchList(), 0);
  };

  const openDetail = async (record: QARecord) => {
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const resp = await analyticsApi.getQARecord(record.id);
      setDetail(resp.data?.data || record);
    } catch {
      message.error('加载证据链详情失败');
    } finally {
      setDetailLoading(false);
    }
  };

  const hasChain = (r: QARecord) => !!(r.chain_trace && Object.keys(r.chain_trace || {}).length);

  const columns = [
    { title: '问题', key: 'question', width: 320,
      render: (_: any, r: QARecord) => (
        <Text style={{ fontSize: 13 }} ellipsis={{ tooltip: r.question }}>{r.question || '-'}</Text>
      ),
    },
    { title: '提问人', key: 'user', width: 120,
      render: (_: any, r: QARecord) => <Text type="secondary" style={{ fontSize: 12 }}>{r.user_name || r.user_id?.slice(0, 8) || '-'}</Text>,
    },
    { title: '时间', key: 'created_at', width: 160,
      render: (_: any, r: QARecord) => <Text type="secondary" style={{ fontSize: 12 }}>{fmtTime(r.created_at, 'YYYY-MM-DD HH:mm')}</Text>,
    },
    { title: '路由', key: 'intent_route', width: 110,
      render: (_: any, r: QARecord) => r.intent_route
        ? <Tag color={INTENT_COLORS[r.intent_route] || 'default'} style={{ margin: 0, fontSize: 11 }}>{r.intent_route}</Tag>
        : <Text type="secondary" style={{ fontSize: 12 }}>-</Text>,
    },
    { title: '命中文档', key: 'hits', width: 100,
      render: (_: any, r: QARecord) => <Text style={{ fontSize: 12 }}>{r.hit_documents?.length ?? 0}</Text>,
    },
    { title: '证据链', key: 'chain', width: 110,
      render: (_: any, r: QARecord) => hasChain(r)
        ? <Tag color="green" icon={<FileSearchOutlined />} style={{ margin: 0, fontSize: 11 }}>完整链路</Tag>
        : <Tag style={{ margin: 0, fontSize: 11 }}>无检索链路</Tag>,
    },
    { title: '操作', key: 'actions', width: 110,
      render: (_: any, r: QARecord) => (
        <Button type="link" size="small" icon={<PartitionOutlined />} disabled={!hasChain(r)}
          onClick={(e) => { e.stopPropagation(); openDetail(r); }}>
          查看证据链
        </Button>
      ),
    },
  ];

  return (
    <div style={{ padding: 24, maxWidth: 1200, margin: '0 auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
        <div>
          <Typography.Title level={4} style={{ marginBottom: 4 }}>证据链</Typography.Title>
          <Text type="secondary" style={{ fontSize: 12 }}>
            {isAdmin ? '系统管理员：可查看当前租户下所有用户提问的证据链' : '仅展示您本人提问的问题证据链'}
          </Text>
        </div>
        <Button size="small" icon={<ReloadOutlined />} onClick={fetchList} loading={loading}>刷新</Button>
      </div>

      <Alert
        type="info"
        showIcon
        icon={<SafetyCertificateOutlined />}
        message={`数据来源：问答级审计（qa-records）。${isAdmin ? '当前为管理员视角，可筛选全部用户。' : '当前为非管理员视角，仅可见本人记录。'}`}
        style={{ marginBottom: 12 }}
      />

      <Card size="small" style={{ marginBottom: 12 }}>
        <Space wrap>
          <Input
            allowClear placeholder="搜索问题 / 答案…" value={fKeyword}
            onChange={(e) => setFKeyword(e.target.value)} prefix={<SearchOutlined />}
            style={{ width: 260 }} onPressEnter={handleSearch}
          />
          <RangePicker value={fRange} onChange={(v) => setFRange(v)} allowClear placeholder={['开始日期', '结束日期']} />
          <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={loading}>查询</Button>
          <Button onClick={handleReset}>重置</Button>
        </Space>
      </Card>

      <Card size="small">
        <Table
          rowKey="id"
          columns={columns}
          dataSource={data}
          loading={loading}
          scroll={{ x: 'max-content' }}
          onRow={(record) => ({ onClick: () => hasChain(record) && openDetail(record), style: hasChain(record) ? { cursor: 'pointer' } : undefined })}
          pagination={{
            current: page, pageSize, total, showSizeChanger: true, showQuickJumper: true,
            showTotal: (t) => `共 ${t} 条`,
            onChange: (p, ps) => { setPage(p); setPageSize(ps); },
          }}
          locale={{ emptyText: loading ? <Spin size="small" /> : <Empty description="暂无证据链记录" /> }}
        />
      </Card>

      <Drawer
        title="证据链详情"
        placement="right"
        open={detailOpen}
        onClose={() => { setDetailOpen(false); setDetail(null); }}
        width={680}
        styles={{ body: { padding: 16, background: 'var(--bg-canvas, #FAFAF8)', overflowY: 'auto' } }}
      >
        {detailLoading ? (
          <div style={{ textAlign: 'center', padding: 60 }}><Spin /></div>
        ) : detail ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
            {/* 问题 + 回答 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: 14 }}>
              <div style={{ marginBottom: 8, display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>提问人 {detail.user_name || detail.user_id?.slice(0, 8) || '-'}</Tag>
                <Tag style={{ margin: 0, fontSize: 11 }}>{fmtTime(detail.created_at, 'YYYY-MM-DD HH:mm:ss')}</Tag>
                {detail.intent_route && <Tag color={INTENT_COLORS[detail.intent_route] || 'default'} style={{ margin: 0, fontSize: 11 }}>路由: {detail.intent_route}</Tag>}
              </div>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>问题</div>
              <Paragraph style={{ marginBottom: 8, fontSize: 13 }}>{detail.question || '-'}</Paragraph>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 4 }}>回答</div>
              <Paragraph style={{ marginBottom: 0, fontSize: 13, color: 'var(--text-secondary, #5A5A6E)' }}>{detail.answer || '-'}</Paragraph>
            </div>

            {/* 命中文档（版本） */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                <FileTextOutlined style={{ marginRight: 6 }} />命中文档（版本）({detail.hit_documents?.length ?? 0})
              </div>
              {(detail.hit_documents || []).length === 0 ? (
                <Text type="secondary" style={{ fontSize: 12 }}>无</Text>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(detail.hit_documents || []).map((d, i) => (
                    <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px' }}>
                      <span style={{ fontSize: 13 }}>{d.title || '-'}</span>
                      {d.version != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>v{d.version}</Tag>}
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 检索/推理链可视化 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                <RobotOutlined style={{ marginRight: 6 }} />检索 / 推理链
              </div>
              <ChainTraceView chain={detail.chain_trace} questionFallback={detail.question} />
            </div>
          </div>
        ) : null}
      </Drawer>
    </div>
  );
}
