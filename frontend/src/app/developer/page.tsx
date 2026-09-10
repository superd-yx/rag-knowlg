'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Row, Col, Table, Button, Input, Tag, Space, Typography, message,
  Modal, Descriptions, Progress, Tabs, Alert, Tooltip,
} from 'antd';
import { PlusOutlined, KeyOutlined, CodeOutlined, SafetyCertificateOutlined, CopyOutlined, StopOutlined } from '@ant-design/icons';
import { openApi } from '@/services/api';

const { Text, Paragraph } = Typography;

interface ApiKeyItem {
  id: string;
  name: string;
  key_prefix: string;
  status: string;
  quota_per_day: number;
  used_today: number;
  last_used_at: string | null;
  expires_at: string | null;
  created_at: string;
}

/** API 文档示例（curl + 响应说明） */
const API_DOCS = [
  {
    key: 'retrieve',
    title: '混合检索',
    desc: '向量 + 关键词 + 图谱融合检索，按调用者租户/密级/知识库成员资格过滤。',
    method: 'GET',
    endpoint: '/api/v1/open/retrieve?query=RAG是什么&top_k=5',
    curl: `curl -H "Authorization: Bearer sk-你的APIKey" \\
  "https://你的域名/api/v1/open/retrieve?query=RAG是什么&top_k=5"`,
  },
  {
    key: 'graph',
    title: '图谱实体探查',
    desc: '查询实体在知识图谱中的一跳邻域关联与命中知识项。',
    method: 'GET',
    endpoint: '/api/v1/open/graph/explore?entity=知识图谱',
    curl: `curl -H "Authorization: Bearer sk-你的APIKey" \\
  "https://你的域名/api/v1/open/graph/explore?entity=知识图谱"`,
  },
  {
    key: 'approval',
    title: '审批查询',
    desc: '查询调用者租户范围内的审批请求（待办/历史）。',
    method: 'GET',
    endpoint: '/api/v1/open/approvals?status=pending',
    curl: `curl -H "Authorization: Bearer sk-你的APIKey" \\
  "https://你的域名/api/v1/open/approvals?status=pending"`,
  },
];

const MCP_INTRO = `# MCP 接入
本系统已提供标准 MCP Server（SSE 传输，挂载于 /mcp），可将检索/图谱/审批能力接入 Claude Desktop、Cursor 等支持 MCP 的客户端：

  mcpServers:
    rag-knowlg:
      type: http
      url: https://你的域名/mcp
      headers:
        Authorization: Bearer <你的API Key>

工具清单：retrieve（混合检索）、graph_explore（图谱探查）、approval_list（审批查询）。
每个工具需传入 api_key 参数完成鉴权与审计。`;

export default function DeveloperPage() {
  const [keys, setKeys] = useState<ApiKeyItem[]>([]);
  const [usage, setUsage] = useState<{ total_quota: number; total_used: number; remaining: number; key_count: number } | null>(null);
  const [loading, setLoading] = useState(false);
  const [name, setName] = useState('');
  const [createOpen, setCreateOpen] = useState(false);
  const [createdKey, setCreatedKey] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = async () => {
    setLoading(true);
    try {
      const [k, u] = await Promise.all([openApi.listKeys(), openApi.getUsage()]);
      setKeys(k.data?.data?.items || []);
      setUsage(u.data?.data || null);
    } catch {
      message.error('加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  const handleCreate = async () => {
    setCreating(true);
    try {
      const res = await openApi.createKey({ name: name || '默认凭证', quota_per_day: 1000 });
      setCreatedKey(res.data?.data?.api_key || null);
      setCreateOpen(false);
      setName('');
      await load();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '创建失败');
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (id: string) => {
    Modal.confirm({
      title: '吊销 API Key',
      content: '吊销后该凭证将立即失效，且不可恢复。确定继续？',
      okText: '吊销',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: async () => {
        try {
          await openApi.revokeKey(id);
          message.success('已吊销');
          load();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '吊销失败');
        }
      },
    });
  };

  const columns = [
    {
      title: '名称',
      dataIndex: 'name',
      key: 'name',
      render: (v: string, r: ApiKeyItem) => (
        <Space>
          <KeyOutlined style={{ color: 'var(--accent-primary)' }} />
          <Text strong>{v}</Text>
          {r.status === 'revoked' && <Tag color="default">已吊销</Tag>}
        </Space>
      ),
    },
    {
      title: 'Key',
      dataIndex: 'key_prefix',
      key: 'key_prefix',
      render: (v: string) => <Text code>{v}</Text>,
    },
    {
      title: '每日配额',
      key: 'quota',
      render: (_: any, r: ApiKeyItem) => (
        <span>
          <Progress
            percent={r.quota_per_day ? Math.min(100, Math.round((r.used_today / r.quota_per_day) * 100)) : 0}
            size="small"
            format={() => `${r.used_today}/${r.quota_per_day}`}
          />
        </span>
      ),
    },
    { title: '最近使用', dataIndex: 'last_used_at', key: 'last_used_at', render: (v: string | null) => v ? new Date(v).toLocaleString() : '--' },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', render: (v: string) => new Date(v).toLocaleString() },
    {
      title: '操作',
      key: 'action',
      render: (_: any, r: ApiKeyItem) =>
        r.status === 'active' ? (
          <Button size="small" danger icon={<StopOutlined />} onClick={() => handleRevoke(r.id)}>吊销</Button>
        ) : <Text type="secondary">已吊销</Text>,
    },
  ];

  const docTabs = API_DOCS.map((d) => ({
    key: d.key,
    label: d.title,
    children: (
      <div style={{ padding: '4px 0' }}>
        <Paragraph type="secondary">{d.desc}</Paragraph>
        <Space direction="vertical" style={{ width: '100%' }}>
          <div>
            <Tag color={d.method === 'GET' ? 'blue' : 'green'}>{d.method}</Tag>
            <Text code>{d.endpoint}</Text>
          </div>
          <div style={{ background: '#0d1117', color: '#e6edf3', borderRadius: 8, padding: 12, overflowX: 'auto' }}>
            <pre style={{ margin: 0, fontSize: 12 }}>{d.curl}</pre>
          </div>
        </Space>
      </div>
    ),
  }));

  return (
    <div style={{ padding: 24, maxWidth: 1200, margin: '0 auto' }}>
      <div style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ marginBottom: 4 }}>开发者中心</Typography.Title>
        <Text type="secondary">通过标准 API / MCP 协议接入知识检索、图谱探查与审批能力，全部调用受租户隔离与审计保护。</Text>
      </div>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Card size="small">
            <Text type="secondary">活跃凭证</Text>
            <div style={{ fontSize: 24, fontWeight: 600 }}>{usage?.key_count ?? '--'}</div>
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small">
            <Text type="secondary">今日已用额度</Text>
            <div style={{ fontSize: 24, fontWeight: 600 }}>{usage?.total_used ?? '--'}</div>
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small">
            <Text type="secondary">今日剩余额度</Text>
            <div style={{ fontSize: 24, fontWeight: 600, color: 'var(--status-success)' }}>{usage?.remaining ?? '--'}</div>
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card size="small">
            <Text type="secondary">总配额</Text>
            <div style={{ fontSize: 24, fontWeight: 600 }}>{usage?.total_quota ?? '--'}</div>
          </Card>
        </Col>
      </Row>

      <Card
        title={<span><KeyOutlined /> API 凭证管理</span>}
        extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateOpen(true)}>创建 API Key</Button>}
        style={{ marginBottom: 16 }}
      >
        <Table rowKey="id" loading={loading} dataSource={keys} columns={columns} pagination={false} size="middle" />
      </Card>

      <Card
        title={<span><CodeOutlined /> 接入文档</span>}
        style={{ marginBottom: 16 }}
      >
        <Tabs items={docTabs} />
      </Card>

      <Card title={<span><SafetyCertificateOutlined /> MCP Server 接入</span>}>
        <div style={{ background: '#0d1117', color: '#e6edf3', borderRadius: 8, padding: 12, overflowX: 'auto' }}>
          <pre style={{ margin: 0, fontSize: 12 }}>{MCP_INTRO}</pre>
        </div>
      </Card>

      {/* 创建弹窗 */}
      <Modal
        title="创建 API Key"
        open={createOpen}
        onCancel={() => setCreateOpen(false)}
        footer={null}
        destroyOnClose
      >
        {createdKey ? (
          <div>
            <Alert type="success" showIcon message="创建成功" description="API Key 明文仅显示这一次，请立即复制保存，关闭后无法再次查看。" />
            <div style={{ marginTop: 12, display: 'flex', gap: 8, alignItems: 'center', background: '#0d1117', color: '#e6edf3', borderRadius: 8, padding: 12 }}>
              <Text code copyable style={{ flex: 1, wordBreak: 'break-all' }}>{createdKey}</Text>
            </div>
            <Button type="primary" block style={{ marginTop: 16 }} onClick={() => setCreatedKey(null)}>完成</Button>
          </div>
        ) : (
          <Space direction="vertical" style={{ width: '100%' }}>
            <div>
              <Text>凭证名称</Text>
              <Input
                placeholder="如：生产环境 / 数据分析师"
                value={name}
                onChange={(e) => setName(e.target.value)}
                maxLength={100}
                style={{ marginTop: 4 }}
              />
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-secondary)' }}>
              默认每日配额 1000 次，超出后返回 429。所有调用计入审计日志。
            </div>
            <Button type="primary" block loading={creating} onClick={handleCreate}>生成</Button>
          </Space>
        )}
      </Modal>
    </div>
  );
}
