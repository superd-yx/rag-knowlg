'use client';
import React, { useState, useEffect } from 'react';
import {
  Card, Button, Space, message, Tag, Modal, Typography, Select, Input,
  Form, Timeline, Descriptions, Statistic, Row, Col, Drawer, Popconfirm, Empty, Spin,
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

// 卡片视图：tag-pill / pill-status 样式映射
const SEVERITY_PILL_CLS: Record<string, string> = {
  critical: 'error', major: 'warning', warning: 'warning', minor: 'info',
};
const STATUS_PILL: Record<string, { cls: string; text: string }> = {
  open: { cls: 'warning', text: '处理中' },
  investigating: { cls: 'warning', text: '处理中' },
  resolved: { cls: 'success', text: '已解决' },
  closed: { cls: 'default', text: '已关闭' },
  pending: { cls: 'info', text: '待处理' },
  failed: { cls: 'error', text: '失败' },
};

const getIncidentId = (r: any) =>
  r.code || (r.id ? `INC-${String(r.id).slice(0, 8).toUpperCase()}` : '--');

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
        <Spin spinning={loading}>
          {incidents.length > 0 ? (
            <div className="incident-list" style={{ marginTop: 16 }}>
              {incidents.map((r: any) => (
                <div className="incident-card" key={r.id}>
                  <div className="incident-card-top">
                    <span className="incident-id mono muted">{getIncidentId(r)}</span>
                    <span className="incident-title">{r.title}</span>
                    <span className={`tag-pill ${SEVERITY_PILL_CLS[r.severity] || 'default'}`}>
                      {SEVERITY_LABELS[r.severity] || r.severity}
                    </span>
                    <span className={`pill-status ${STATUS_PILL[r.status]?.cls || 'default'}`}>
                      {STATUS_PILL[r.status]?.text || r.status}
                    </span>
                    <span style={{ marginLeft: 'auto', display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                      <button type="button" className="btn-text" onClick={() => handleViewDetail(r)}>
                        <EyeOutlined /> 详情
                      </button>
                      <button type="button" className="btn-text" onClick={() => handleEdit(r)}>
                        <EditOutlined /> 编辑
                      </button>
                      <Popconfirm title="确认删除此事件？" onConfirm={() => handleDelete(r.id)}>
                        <button type="button" className="btn-text" style={{ color: '#b91c1c' }}>
                          <DeleteOutlined /> 删除
                        </button>
                      </Popconfirm>
                    </span>
                  </div>
                  <div className="incident-desc">
                    {r.description || (r.affected_services?.length ? `受影响服务：${r.affected_services.join(', ')}` : '暂无事件描述')}
                  </div>
                  <div className="incident-meta">
                    <span className="incident-meta-item">
                      <span className="muted">影响范围:</span> {r.affected_services?.join(', ') || r.scope || r.impact || '-'}
                    </span>
                    <span className="incident-meta-item">
                      <span className="muted">处理人:</span> {r.assigned_to_name || r.assignee || '-'}
                    </span>
                    <span className="incident-meta-item">
                      <span className="muted">创建:</span> <span className="mono">{r.created_at ? dayjs(r.created_at).format('YYYY-MM-DD HH:mm') : '-'}</span>
                    </span>
                    <span className="incident-meta-item">
                      <span className="muted">更新:</span> <span className="mono">{r.updated_at || r.resolved_at ? dayjs(r.updated_at || r.resolved_at).format('YYYY-MM-DD HH:mm') : '-'}</span>
                    </span>
                  </div>
                </div>
              ))}
            </div>
          ) : (
            <Empty description="暂无事件记录" image={Empty.PRESENTED_IMAGE_SIMPLE} style={{ marginTop: 24 }} />
          )}
        </Spin>

        <div className="pagination-bar">
          <div className="pagination-info">
            共 <strong>{total}</strong> 条事件，第 <strong>{page}</strong> / <strong>{Math.max(1, Math.ceil(total / 20))}</strong> 页
          </div>
          <div className="pagination-ctrl">
            <button className="page-btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>上一页</button>
            <button className="page-btn" disabled={page >= Math.max(1, Math.ceil(total / 20))} onClick={() => setPage(page + 1)}>下一页</button>
          </div>
        </div>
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