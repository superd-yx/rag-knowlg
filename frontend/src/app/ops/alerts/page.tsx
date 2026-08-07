'use client';
import React, { useEffect, useState } from 'react';
import { Card, Table, Tag, Statistic, Row, Col, Select, Button, Space, message, Empty, Tooltip, Modal, Input, Popconfirm } from 'antd';
import { ReloadOutlined, WarningOutlined, CheckCircleOutlined, AlertOutlined, SafetyOutlined, InfoCircleOutlined, HistoryOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const SEVERITY_MAP: Record<string, { color: string; text: string }> = {
  critical: { color: 'red', text: '严重' },
  warning: { color: 'orange', text: '警告' },
  info: { color: 'blue', text: '信息' },
};

const STATUS_MAP: Record<string, { color: string; text: string }> = {
  open: { color: 'red', text: '未处理' },
  acknowledged: { color: 'orange', text: '已确认' },
  resolved: { color: 'green', text: '已解决' },
  active: { color: 'red', text: '活跃' },
  suppressed: { color: 'default', text: '已抑制' },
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

  const StatisticTitle: React.FC<{ title: string; tip: string }> = ({ title, tip }) => (
    <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
      {title}
      <Tooltip title={tip}>
        <InfoCircleOutlined style={{ color: '#999', fontSize: 12 }} />
      </Tooltip>
    </div>
  );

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
        const info = SEVERITY_MAP[v] || { color: 'default', text: v };
        return <Tag color={info.color}>{info.text}</Tag>;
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
        const info = STATUS_MAP[st] || { color: 'default', text: st };
        return <Tag color={info.color}>{info.text}</Tag>;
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
            <Button
              type="text"
              size="small"
              icon={<HistoryOutlined />}
              onClick={() => handleViewHistory(r)}
            >
              历史
            </Button>
          );
        }
        return (
          <Space size="small">
            {!(r.source === 'audit' && r.status === 'acknowledged') && (
              <Popconfirm
                title="确认该告警？"
                onConfirm={() => handleResolve(r, 'acknowledge')}
                okText="确定"
                cancelText="取消"
              >
                <Button type="text" size="small" style={{ color: '#faad14' }}>确认</Button>
              </Popconfirm>
            )}
            <Button
              type="text"
              size="small"
              danger
              onClick={() => handleResolve(r, 'resolve')}
            >
              消除
            </Button>
            <Button
              type="text"
              size="small"
              icon={<HistoryOutlined />}
              onClick={() => handleViewHistory(r)}
            />
          </Space>
        );
      },
    },
  ];

  const health = data?.system_health;

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="活跃告警" tip="Prometheus + 审计异常中非 info 级别且未处理的数量（info 信息类告警不计入）" />}
              value={data?.active_total ?? 0}
              valueStyle={{ color: (data?.active_total ?? 0) > 0 ? '#ff4d4f' : '#52c41a' }}
              prefix={<AlertOutlined />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="Prometheus" tip="Alertmanager 活跃告警数量" />}
              value={data?.prometheus_alerts_count ?? 0}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="审计异常" tip="审计规则触发的异常告警数量" />}
              value={data?.audit_anomalies_count ?? 0}
              prefix={<SafetyOutlined />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="健康容器" tip="Docker 健康状态为 running 的容器数" />}
              value={health ? `${health.healthy} / ${health.total}` : '--'}
              prefix={<CheckCircleOutlined style={{ color: '#52c41a' }} />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="异常容器" tip="Docker 健康状态为 unhealthy/restarting 的容器数" />}
              value={health?.unhealthy ?? 0}
              valueStyle={{ color: health?.unhealthy > 0 ? '#ff4d4f' : '#52c41a' }}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="故障容器" tip="Docker 状态为 failed 的容器数" />}
              value={health?.failed ?? 0}
              valueStyle={{ color: health?.failed > 0 ? '#ff4d4f' : '#52c41a' }}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
      </Row>

      <Card
        title="告警列表"
        size="small"
        extra={
          <Space>
            <Select
              allowClear
              placeholder="严重级别"
              style={{ width: 110 }}
              value={severity}
              onChange={(v) => { setSeverity(v); setPage(1); }}
              options={[
                { label: '严重', value: 'critical' },
                { label: '警告', value: 'warning' },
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
                { label: '已确认', value: 'acknowledged' },
                { label: '已解决', value: 'resolved' },
                { label: '活跃', value: 'active' },
              ]}
            />
            <Button icon={<ReloadOutlined />} onClick={handleFilter} loading={loading}>刷新</Button>
          </Space>
        }
      >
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
          <p><strong>严重级别：</strong>{SEVERITY_MAP[resolvingAlert?.severity]?.text || resolvingAlert?.severity}</p>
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
                if (v === 'alert_resolve') return <Tag color="green">消除</Tag>;
                if (v === 'alert_acknowledge') return <Tag color="orange">确认</Tag>;
                if (v === 'alert_created') return <Tag color="red">触发</Tag>;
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
    </div>
  );
}