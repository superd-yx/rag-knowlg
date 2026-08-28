'use client';
import React, { useEffect, useState } from 'react';
import { Card, Table, Tag, Select, Button, Space, message, Empty, Modal, Input, Popconfirm, Form, Alert } from 'antd';
import { ReloadOutlined, HistoryOutlined, ExperimentOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const SEVERITY_PILL: Record<string, { cls: string; text: string }> = {
  critical: { cls: 'error', text: '严重' },
  warning: { cls: 'warning', text: '重要' },
  info: { cls: 'info', text: '信息' },
};

const STATUS_PILL: Record<string, { cls: string; text: string }> = {
  open: { cls: 'warning', text: '未处理' },
  unresolved: { cls: 'warning', text: '未处理' },
  pending: { cls: 'warning', text: '未处理' },
  active: { cls: 'warning', text: '未处理' },
  acknowledged: { cls: 'info', text: '处理中' },
  resolved: { cls: 'success', text: '已解决' },
  suppressed: { cls: 'muted', text: '已抑制' },
};

const SOURCE_MAP: Record<string, { color: string; text: string }> = {
  prometheus: { color: 'volcano', text: 'Prometheus' },
  audit: { color: 'purple', text: '审计异常' },
};

export default function AlertCenterPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [severity, setSeverity] = useState<string | undefined>();
  const [status, setStatus] = useState<string | undefined>();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 消除/确认告警
  const [resolveModalOpen, setResolveModalOpen] = useState(false);
  const [resolvingAlert, setResolvingAlert] = useState<any>(null);
  const [resolveComment, setResolveComment] = useState('');
  const [resolveAction, setResolveAction] = useState<'resolve' | 'acknowledge'>('resolve');
  const [resolving, setResolving] = useState(false);

  // 告警历史
  const [historyModalOpen, setHistoryModalOpen] = useState(false);
  const [historyAlert, setHistoryAlert] = useState<any>(null);
  const [historyData, setHistoryData] = useState<any[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  // 测试告警表单
  const [testModalOpen, setTestModalOpen] = useState(false);
  const [testForm] = Form.useForm();
  const [testSubmitting, setTestSubmitting] = useState(false);

  const fetchData = async () => {
    setLoading(true);
    try {
      const resp = await opsApi.getAlertCenter({ severity, status, page, page_size: pageSize });
      setData(resp.data.data);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '告警数据加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
    const id = setInterval(fetchData, 30000);
    return () => clearInterval(id);
  }, [severity, status, page, pageSize]);

  const handleFilter = () => {
    setPage(1);
    fetchData();
  };

  const handleResolve = (alert: any, action: 'resolve' | 'acknowledge') => {
    setResolvingAlert(alert);
    setResolveAction(action);
    setResolveComment('');
    setResolveModalOpen(true);
  };

  const confirmResolve = async () => {
    if (!resolvingAlert) return;
    setResolving(true);
    try {
      await opsApi.resolveAlert(resolvingAlert.id, { action: resolveAction, comment: resolveComment, labels: resolvingAlert.labels });
      message.success(resolveAction === 'resolve' ? '告警已消除' : '告警已确认');
      setResolveModalOpen(false);
      fetchData();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    } finally {
      setResolving(false);
    }
  };

  const handleViewHistory = async (alert: any) => {
    setHistoryAlert(alert);
    setHistoryModalOpen(true);
    setHistoryLoading(true);
    try {
      const res = await opsApi.getAlertHistory(alert.id);
      setHistoryData(res.data?.data?.items || []);
    } catch {
      setHistoryData([]);
    } finally {
      setHistoryLoading(false);
    }
  };

  const confirmTestAlert = async () => {
    try {
      const values = await testForm.validateFields();
      setTestSubmitting(true);
      await opsApi.testAlert({
        severity: values.severity,
        title: values.title,
        content: values.content,
        source_service: values.source_service,
      });
      message.success('测试告警已推送到 Alertmanager，1-2 秒后刷新列表查看');
      setTestModalOpen(false);
      testForm.resetFields();
    } catch (err: any) {
      if (err?.errorFields) return; // 表单校验失败
      message.error(err.response?.data?.detail || '触发测试告警失败');
    } finally {
      setTestSubmitting(false);
    }
  };

  const columns = [
    {
      title: '来源',
      dataIndex: 'source',
      key: 'source',
      width: 110,
      render: (v: string) => {
        const info = SOURCE_MAP[v] || { color: 'default', text: v };
        return <Tag color={info.color}>{info.text}</Tag>;
      },
    },
    { title: '告警名称', dataIndex: 'name', key: 'name', width: 160, ellipsis: true,
      render: (v: string, r: any) => v || r.title || '-' },
    {
      title: '严重级别',
      dataIndex: 'severity',
      key: 'severity',
      width: 90,
      render: (v: string) => {
        const info = SEVERITY_PILL[v] || { cls: 'default', text: v };
        return <span className={`tag-pill ${info.cls}`}>{info.text}</span>;
      },
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 90,
      render: (v: string, r: any) => {
        // prometheus 来源用 state（active/suppressed），audit 来源用 status
        const st = v || r.state;
        const info = STATUS_PILL[st] || { cls: 'default', text: st };
        return <span className={`pill-status ${info.cls}`}>{info.text}</span>;
      },
    },
    { title: '摘要', dataIndex: 'summary', key: 'summary', ellipsis: true,
      render: (v: string, r: any) => v || r.description || '-' },
    { title: '触发时间', dataIndex: 'starts_at', key: 'starts_at', width: 170,
      render: (t: string) => t ? new Date(t).toLocaleString('zh-CN') : '-' },
    {
      title: '详情',
      dataIndex: 'description',
      key: 'description',
      ellipsis: true,
      render: (v: string, r: any) => {
        if (r.source === 'audit') return r.description || '-';
        return v || '-';
      },
    },
    {
      title: '操作',
      key: 'actions',
      width: 200,
      render: (_: any, r: any) => {
        // audit 已解决 / prometheus 已静默（已消除）：只显示历史；其余支持确认与消除
        const isHandled = (r.source === 'audit' && r.status === 'resolved') || (r.source === 'prometheus' && r.state === 'suppressed');
        if (isHandled) {
          return (
            <button type="button" className="btn-text" onClick={() => handleViewHistory(r)}>
              <HistoryOutlined /> 历史
            </button>
          );
        }
        return (
          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            {!(r.source === 'audit' && r.status === 'acknowledged') && (
              <Popconfirm
                title="确认该告警？"
                onConfirm={() => handleResolve(r, 'acknowledge')}
                okText="确定"
                cancelText="取消"
              >
                <button type="button" className="btn-text" style={{ color: '#b7791f' }}>确认</button>
              </Popconfirm>
            )}
            <button type="button" className="btn-text" style={{ color: '#b91c1c' }} onClick={() => handleResolve(r, 'resolve')}>
              消除
            </button>
            <button type="button" className="btn-text" onClick={() => handleViewHistory(r)}>
              <HistoryOutlined /> 历史
            </button>
          </div>
        );
      },
    },
  ];

  const items = data?.items || [];
  // 统计块优先读后端聚合的 data.stats（全量口径），缺失时降级用当前页 items 估算
  const stats = data?.stats || {};
  const criticalCount = stats.critical ?? items.filter((a: any) => (a.severity || '') === 'critical').length;
  const warningCount = stats.warning ?? items.filter((a: any) => (a.severity || '') === 'warning').length;
  const infoCount = stats.info ?? items.filter((a: any) => (a.severity || '') === 'info').length;
  const todayCount = stats.today_new ?? items.filter((a: any) => {
    const t = a.starts_at || a.created_at;
    if (!t) return false;
    const d = new Date(t);
    const n = new Date();
    return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
  }).length;

  return (
    <div>
      <div className="stat-row">
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot error sm" />严重</div>
          <div className="stat-block-value" style={{ color: '#b91c1c' }}>{criticalCount}</div>
          <div className="stat-block-sub">需立即处理</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot warn sm" />重要</div>
          <div className="stat-block-value" style={{ color: '#b7791f' }}>{warningCount}</div>
          <div className="stat-block-sub">建议尽快跟进</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot info sm" />信息</div>
          <div className="stat-block-value" style={{ color: '#2d4a7e' }}>{infoCount}</div>
          <div className="stat-block-sub">仅记录，无需处理</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot ok sm" />今日新增</div>
          <div className="stat-block-value">{todayCount}</div>
          <div className="stat-block-sub">按触发时间统计</div>
        </div>
      </div>

      <div className="panel-toolbar">
        <div className="panel-toolbar-left">
          <Select
            allowClear
            placeholder="严重级别"
            style={{ width: 110 }}
            value={severity}
            onChange={(v) => { setSeverity(v); setPage(1); }}
            options={[
              { label: '严重', value: 'critical' },
              { label: '重要', value: 'warning' },
              { label: '信息', value: 'info' },
            ]}
          />
          <Select
            allowClear
            placeholder="状态"
            style={{ width: 110 }}
            value={status}
            onChange={(v) => { setStatus(v); setPage(1); }}
            options={[
              { label: '未处理', value: 'open' },
              { label: '处理中', value: 'acknowledged' },
              { label: '已解决', value: 'resolved' },
              { label: '活跃', value: 'active' },
            ]}
          />
        </div>
        <div className="panel-toolbar-right">
          <Button type="primary" icon={<ExperimentOutlined />} onClick={() => setTestModalOpen(true)}>
            测试告警
          </Button>
          <Button icon={<ReloadOutlined />} onClick={handleFilter} loading={loading}>刷新</Button>
        </div>
      </div>

      <Card title="告警列表" size="small">
        {data?.items?.length > 0 ? (
          <Table
            size="small"
            rowKey={(r: any, i: number) => r.id || `${r.source}-${r.name}-${i}`}
            dataSource={data.items}
            columns={columns}
            loading={loading}
            pagination={{
              current: data.page,
              pageSize: data.page_size,
              total: data.total,
              showSizeChanger: true,
              pageSizeOptions: ['10', '20', '50'],
              onChange: (p, ps) => { setPage(p); setPageSize(ps); },
              showTotal: (t) => `共 ${t} 条告警`,
            }}
            scroll={{ x: 'max-content' }}
          />
        ) : (
          <Empty description="暂无告警，系统运行正常" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Card>

      {/* 消除/确认告警 Modal */}
      <Modal
        title={resolveAction === 'resolve' ? '消除告警' : '确认告警'}
        open={resolveModalOpen}
        onCancel={() => setResolveModalOpen(false)}
        onOk={confirmResolve}
        confirmLoading={resolving}
        okText={resolveAction === 'resolve' ? '消除' : '确认'}
        okButtonProps={{ danger: resolveAction === 'resolve' }}
      >
        <div style={{ marginBottom: 12 }}>
          <p><strong>告警名称：</strong>{resolvingAlert?.title || resolvingAlert?.name || '-'}</p>
          <p><strong>严重级别：</strong>{SEVERITY_PILL[resolvingAlert?.severity]?.text || resolvingAlert?.severity}</p>
          <p><strong>操作：</strong>{resolveAction === 'resolve' ? '消除告警' : '确认告警'}</p>
        </div>
        <Input.TextArea
          placeholder="处理备注（可选）"
          value={resolveComment}
          onChange={(e) => setResolveComment(e.target.value)}
          rows={3}
        />
      </Modal>

      {/* 告警处理历史 Modal */}
      <Modal
        title="告警处理历史"
        open={historyModalOpen}
        onCancel={() => setHistoryModalOpen(false)}
        footer={null}
        width={600}
      >
        <div style={{ marginBottom: 12 }}>
          <p><strong>告警名称：</strong>{historyAlert?.title || historyAlert?.name || '-'}</p>
        </div>
        <Table
          size="small"
          loading={historyLoading}
          dataSource={historyData}
          rowKey="id"
          pagination={false}
          columns={[
            { title: '操作', dataIndex: 'action', key: 'action', width: 120,
              render: (v: string) => {
                if (v === 'alert_resolve') return <Tag color="#2D6A4F">消除</Tag>;
                if (v === 'alert_acknowledge') return <Tag color="#B7791F">确认</Tag>;
                if (v === 'alert_created') return <Tag color="#B91C1C">触发</Tag>;
                return <Tag>{v}</Tag>;
              },
            },
            { title: '备注', dataIndex: 'detail', key: 'detail', ellipsis: true,
              render: (v: any) => v?.comment || v?.error || '-' },
            { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 170,
              render: (v: string) => v ? new Date(v).toLocaleString('zh-CN') : '-' },
          ]}
        />
      </Modal>

      {/* 测试告警表单 Modal */}
      <Modal
        title={<Space><ExperimentOutlined /> 测试告警</Space>}
        open={testModalOpen}
        onCancel={() => setTestModalOpen(false)}
        onOk={confirmTestAlert}
        confirmLoading={testSubmitting}
        okText="推送告警"
        cancelText="取消"
        width={520}
      >
        <Form
          form={testForm}
          layout="vertical"
          initialValues={{
            severity: 'warning',
            title: '测试告警',
            content: '运维控制台触发的测试告警，用于验证告警链路是否正常。',
            source_service: 'ops-console',
          }}
        >
          <Form.Item label="严重级别" name="severity" rules={[{ required: true, message: '请选择级别' }]}>
            <Select
              options={[
                { label: '严重（critical）', value: 'critical' },
                { label: '警告（warning）', value: 'warning' },
                { label: '信息（info）', value: 'info' },
              ]}
            />
          </Form.Item>
          <Form.Item label="标题" name="title" rules={[{ required: true, message: '请输入标题' }]}>
            <Input placeholder="如：测试告警 / 高错误率" maxLength={100} />
          </Form.Item>
          <Form.Item label="内容" name="content" rules={[{ required: true, message: '请输入内容' }]}>
            <Input.TextArea placeholder="告警摘要与描述" rows={3} maxLength={500} showCount />
          </Form.Item>
          <Form.Item label="来源服务" name="source_service" rules={[{ required: true, message: '请输入来源服务' }]}>
            <Input placeholder="如：ops-console / backend / celery-worker" maxLength={100} />
          </Form.Item>
        </Form>
        <Alert
          type="info"
          message="推送后约 1-2 秒出现在告警列表中，自动过期（TTL 60s），用于验证告警链路。"
          showIcon
        />
      </Modal>
    </div>
  );
}