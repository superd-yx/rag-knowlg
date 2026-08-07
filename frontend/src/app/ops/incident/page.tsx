'use client';
import React, { useState, useEffect } from 'react';
import {
  Card, Table, Button, Space, message, Tag, Modal, Typography, Select, Input,
  Form, Timeline, Descriptions, Statistic, Row, Col, Drawer, Popconfirm, Empty,
} from 'antd';
import {
  ExclamationCircleOutlined, PlusOutlined, ReloadOutlined, ClockCircleOutlined,
  CheckCircleOutlined, CloseCircleOutlined, SearchOutlined, EyeOutlined,
  EditOutlined, DeleteOutlined, WarningOutlined,
} from '@ant-design/icons';
import { opsApi } from '@/services/api';
import dayjs from 'dayjs';

const { Text, Paragraph } = Typography;
const { TextArea } = Input;

const SEVERITY_COLORS: Record<string, string> = {
  critical: 'red', major: 'orange', minor: 'blue', warning: 'gold',
};
const SEVERITY_LABELS: Record<string, string> = {
  critical: '严重', major: '重要', minor: '一般', warning: '警告',
};
const STATUS_COLORS: Record<string, string> = {
  open: 'red', investigating: 'processing', resolved: 'green', closed: 'default',
};
const STATUS_LABELS: Record<string, string> = {
  open: '待处理', investigating: '调查中', resolved: '已解决', closed: '已关闭',
};

export default function IncidentPage() {
  const [incidents, setIncidents] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [severityFilter, setSeverityFilter] = useState<string | undefined>(undefined);
  const [stats, setStats] = useState<any>({});
  const [statsLoading, setStatsLoading] = useState(false);

  // 创建/编辑 Modal
  const [modalOpen, setModalOpen] = useState(false);
  const [editingIncident, setEditingIncident] = useState<any>(null);
  const [form] = Form.useForm();
  const [submitting, setSubmitting] = useState(false);

  // 详情 Drawer
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailIncident, setDetailIncident] = useState<any>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [timelineText, setTimelineText] = useState('');

  const loadIncidents = async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: 20 };
      if (statusFilter) params.status = statusFilter;
      if (severityFilter) params.severity = severityFilter;
      const res = await opsApi.getIncidents(params);
      const data = res.data?.data || res.data || {};
      setIncidents(data.items || []);
      setTotal(data.total || 0);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载事件列表失败');
    } finally {
      setLoading(false);
    }
  };

  const loadStats = async () => {
    setStatsLoading(true);
    try {
      const res = await opsApi.getIncidentStats();
      setStats(res.data?.data || res.data || {});
    } catch {
      // ignore
    } finally {
      setStatsLoading(false);
    }
  };

  useEffect(() => {
    loadIncidents();
    loadStats();
  }, [page, statusFilter, severityFilter]);

  const handleCreate = () => {
    setEditingIncident(null);
    form.resetFields();
    setModalOpen(true);
  };

  const handleEdit = (record: any) => {
    setEditingIncident(record);
    form.setFieldsValue({
      title: record.title,
      description: record.description,
      severity: record.severity,
      status: record.status,
      affected_services: record.affected_services?.join(', ') || '',
      root_cause: record.root_cause,
      resolution: record.resolution,
      postmortem: record.postmortem,
    });
    setModalOpen(true);
  };

  const handleSubmit = async () => {
    try {
      const values = await form.validateFields();
      setSubmitting(true);
      const payload = {
        ...values,
        affected_services: values.affected_services
          ? values.affected_services.split(',').map((s: string) => s.trim()).filter(Boolean)
          : [],
      };
      if (editingIncident) {
        await opsApi.updateIncident(editingIncident.id, payload);
        message.success('事件更新成功');
      } else {
        await opsApi.createIncident(payload);
        message.success('事件创建成功');
      }
      setModalOpen(false);
      loadIncidents();
      loadStats();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '操作失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await opsApi.deleteIncident(id);
      message.success('事件已删除');
      loadIncidents();
      loadStats();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '删除失败');
    }
  };

  const handleViewDetail = async (record: any) => {
    setDetailIncident(record);
    setDetailOpen(true);
    setDetailLoading(true);
    try {
      const res = await opsApi.getIncident(record.id);
      setDetailIncident(res.data?.data || res.data || record);
    } catch {
      // use list data
    } finally {
      setDetailLoading(false);
    }
  };

  const handleAddTimeline = async () => {
    if (!timelineText.trim() || !detailIncident) return;
    try {
      await opsApi.addIncidentTimeline(detailIncident.id, { action: timelineText });
      message.success('时间线已添加');
      setTimelineText('');
      const res = await opsApi.getIncident(detailIncident.id);
      setDetailIncident(res.data?.data || res.data || detailIncident);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '添加失败');
    }
  };

  const columns = [
    {
      title: '标题',
      dataIndex: 'title',
      key: 'title',
      ellipsis: true,
      render: (v: string, record: any) => (
        <a onClick={() => handleViewDetail(record)}>{v}</a>
      ),
    },
    {
      title: '严重程度',
      dataIndex: 'severity',
      key: 'severity',
      width: 90,
      render: (v: string) => (
        <Tag color={SEVERITY_COLORS[v] || 'default'}>{SEVERITY_LABELS[v] || v}</Tag>
      ),
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (v: string) => (
        <Tag color={STATUS_COLORS[v] || 'default'}>{STATUS_LABELS[v] || v}</Tag>
      ),
    },
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 80,
      render: (v: string) => v || '-',
    },
    {
      title: '报告人',
      dataIndex: 'reported_by_name',
      key: 'reported_by_name',
      width: 100,
      render: (v: string) => v || '-',
    },
    {
      title: '处理人',
      dataIndex: 'assigned_to_name',
      key: 'assigned_to_name',
      width: 100,
      render: (v: string) => v || '-',
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 170,
      render: (v: string) => v ? dayjs(v).format('YYYY-MM-DD HH:mm:ss') : '-',
    },
    {
      title: '操作',
      key: 'actions',
      width: 140,
      render: (_: any, record: any) => (
        <Space size="small">
          <Button type="link" size="small" icon={<EyeOutlined />} onClick={() => handleViewDetail(record)}>
            详情
          </Button>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => handleEdit(record)}>
            编辑
          </Button>
          <Popconfirm title="确认删除此事件？" onConfirm={() => handleDelete(record.id)}>
            <Button type="link" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <React.Fragment>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>
          <ExclamationCircleOutlined style={{ marginRight: 8 }} />
          事件管理
        </h1>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={() => { loadIncidents(); loadStats(); }}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate}>
            新建事件
          </Button>
        </Space>
      </div>

      {/* 统计卡片 */}
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card size="small" loading={statsLoading}>
            <Statistic title="事件总数" value={stats.total || 0} />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" loading={statsLoading}>
            <Statistic
              title="待处理"
              value={stats.by_status?.open || 0}
              valueStyle={{ color: '#cf1322' }}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" loading={statsLoading}>
            <Statistic
              title="调查中"
              value={stats.by_status?.investigating || 0}
              valueStyle={{ color: '#1890ff' }}
              prefix={<ClockCircleOutlined />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card size="small" loading={statsLoading}>
            <Statistic
              title="已解决"
              value={stats.by_status?.resolved || 0}
              valueStyle={{ color: '#52c41a' }}
              prefix={<CheckCircleOutlined />}
            />
          </Card>
        </Col>
      </Row>

      {/* 筛选 */}
      <Card style={{ borderRadius: 12, marginBottom: 16 }}>
        <Space wrap>
          <Select
            allowClear
            placeholder="状态筛选"
            style={{ width: 130 }}
            value={statusFilter}
            onChange={(v) => { setStatusFilter(v); setPage(1); }}
            options={Object.entries(STATUS_LABELS).map(([k, v]) => ({ label: v, value: k }))}
          />
          <Select
            allowClear
            placeholder="严重程度"
            style={{ width: 130 }}
            value={severityFilter}
            onChange={(v) => { setSeverityFilter(v); setPage(1); }}
            options={Object.entries(SEVERITY_LABELS).map(([k, v]) => ({ label: v, value: k }))}
          />
        </Space>
        <Table
          style={{ marginTop: 16 }}
          columns={columns}
          dataSource={incidents}
          rowKey="id"
          loading={loading}
          size="small"
          pagination={{
            current: page,
            pageSize: 20,
            total,
            onChange: (p) => setPage(p),
            showTotal: (t) => `共 ${t} 条`,
          }}
          locale={{ emptyText: <Empty description="暂无事件记录" /> }}
        />
      </Card>

      {/* 创建/编辑 Modal */}
      <Modal
        title={editingIncident ? '编辑事件' : '新建事件'}
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={handleSubmit}
        confirmLoading={submitting}
        width={640}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item name="title" label="事件标题" rules={[{ required: true, message: '请输入事件标题' }]}>
            <Input placeholder="请输入事件标题" />
          </Form.Item>
          <Form.Item name="description" label="事件描述">
            <TextArea rows={3} placeholder="请描述事件详情" />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="severity" label="严重程度" rules={[{ required: true }]}>
                <Select
                  options={Object.entries(SEVERITY_LABELS).map(([k, v]) => ({ label: v, value: k }))}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              {editingIncident && (
                <Form.Item name="status" label="状态">
                  <Select
                    options={Object.entries(STATUS_LABELS).map(([k, v]) => ({ label: v, value: k }))}
                  />
                </Form.Item>
              )}
            </Col>
          </Row>
          <Form.Item name="affected_services" label="受影响服务（逗号分隔）">
            <Input placeholder="例如: api-gateway, chat-service" />
          </Form.Item>
          {editingIncident && (
            <>
              <Form.Item name="root_cause" label="根因分析">
                <TextArea rows={3} placeholder="根因分析" />
              </Form.Item>
              <Form.Item name="resolution" label="解决方案">
                <TextArea rows={3} placeholder="解决方案" />
              </Form.Item>
              <Form.Item name="postmortem" label="复盘总结">
                <TextArea rows={3} placeholder="复盘总结" />
              </Form.Item>
            </>
          )}
        </Form>
      </Modal>

      {/* 详情 Drawer */}
      <Drawer
        title="事件详情"
        placement="right"
        width={640}
        open={detailOpen}
        onClose={() => { setDetailOpen(false); setDetailIncident(null); }}
        loading={detailLoading}
      >
        {detailIncident && (
          <div>
            <Descriptions column={2} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label="标题" span={2}>
                <Text strong>{detailIncident.title}</Text>
              </Descriptions.Item>
              <Descriptions.Item label="严重程度">
                <Tag color={SEVERITY_COLORS[detailIncident.severity]}>
                  {SEVERITY_LABELS[detailIncident.severity] || detailIncident.severity}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={STATUS_COLORS[detailIncident.status]}>
                  {STATUS_LABELS[detailIncident.status] || detailIncident.status}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="来源">{detailIncident.source || '-'}</Descriptions.Item>
              <Descriptions.Item label="报告人">{detailIncident.reported_by_name || '-'}</Descriptions.Item>
              <Descriptions.Item label="处理人">{detailIncident.assigned_to_name || '-'}</Descriptions.Item>
              <Descriptions.Item label="创建时间">
                {detailIncident.created_at ? dayjs(detailIncident.created_at).format('YYYY-MM-DD HH:mm:ss') : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="解决时间">
                {detailIncident.resolved_at ? dayjs(detailIncident.resolved_at).format('YYYY-MM-DD HH:mm:ss') : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="受影响服务" span={2}>
                {(detailIncident.affected_services || []).map((s: string) => (
                  <Tag key={s}>{s}</Tag>
                )) || '-'}
              </Descriptions.Item>
            </Descriptions>

            {detailIncident.description && (
              <Card size="small" title="描述" style={{ marginBottom: 16 }}>
                <Paragraph>{detailIncident.description}</Paragraph>
              </Card>
            )}

            {detailIncident.root_cause && (
              <Card size="small" title="根因分析" style={{ marginBottom: 16 }}>
                <Paragraph>{detailIncident.root_cause}</Paragraph>
              </Card>
            )}

            {detailIncident.resolution && (
              <Card size="small" title="解决方案" style={{ marginBottom: 16 }}>
                <Paragraph>{detailIncident.resolution}</Paragraph>
              </Card>
            )}

            {detailIncident.postmortem && (
              <Card size="small" title="复盘总结" style={{ marginBottom: 16 }}>
                <Paragraph>{detailIncident.postmortem}</Paragraph>
              </Card>
            )}

            {/* 处理时间线 */}
            <Card
              size="small"
              title="处理时间线"
              style={{ marginBottom: 16 }}
              extra={
                <Space>
                  <Input
                    size="small"
                    placeholder="添加进展..."
                    value={timelineText}
                    onChange={(e) => setTimelineText(e.target.value)}
                    onPressEnter={handleAddTimeline}
                    style={{ width: 200 }}
                  />
                  <Button size="small" type="primary" onClick={handleAddTimeline}>
                    添加
                  </Button>
                </Space>
              }
            >
              {(detailIncident.timeline || []).length > 0 ? (
                <Timeline
                  items={(detailIncident.timeline || []).map((entry: any) => ({
                    children: (
                      <div>
                        <Text>{entry.action}</Text>
                        <div style={{ fontSize: 12, color: '#999' }}>
                          {entry.operator ? `${entry.operator} · ` : ''}
                          {entry.time ? dayjs(entry.time).format('MM-DD HH:mm') : ''}
                        </div>
                      </div>
                    ),
                  }))}
                />
              ) : (
                <Empty description="暂无时间线记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
              )}
            </Card>
          </div>
        )}
      </Drawer>
    </React.Fragment>
  );
}