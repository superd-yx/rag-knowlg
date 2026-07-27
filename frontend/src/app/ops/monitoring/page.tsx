'use client';
import React, { useEffect, useState } from 'react';
import { Card, Row, Col, Table, Tag, Tabs, Statistic, Button, message, Empty, Space, Tooltip, InputNumber } from 'antd';
import { ReloadOutlined, WarningOutlined, CheckCircleOutlined, CloseCircleOutlined, DownloadOutlined, RobotOutlined, InfoCircleOutlined } from '@ant-design/icons';
import { opsApi, API_BASE, authApi } from '@/services/api';
import ServiceDiagnoseModal from '@/components/ops/ServiceDiagnoseModal';

interface ServiceInstance {
  id: string;
  name: string;
  service: string;
  image: string;
  status: string;
  health: string;
  status_text: string;
  started_at: string | null;
  finished_at: string | null;
  ports: string[];
  health_label: string;
}

const HEALTH_LABEL_MAP: Record<string, { color: string; text: string }> = {
  running: { color: 'green', text: '运行中' },
  failed: { color: 'red', text: '启动失败/已停止' },
  unhealthy: { color: 'volcano', text: '健康检查失败' },
  starting: { color: 'blue', text: '启动中' },
  restarting: { color: 'orange', text: '重启中' },
  paused: { color: 'default', text: '已暂停' },
  created: { color: 'default', text: '已创建' },
};

function formatTime(t: string | null): string {
  if (!t) return '-';
  try {
    const d = new Date(t);
    return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'medium' }).format(d);
  } catch {
    return t;
  }
}

export default function MonitoringPage() {
  const [overview, setOverview] = useState<any>(null);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [dashboards, setDashboards] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);

  // 服务实例列表
  const [services, setServices] = useState<ServiceInstance[]>([]);
  const [servicesLoading, setServicesLoading] = useState(false);
  const [servicesError, setServicesError] = useState('');

  // 日志下载行数
  const [logTailMap, setLogTailMap] = useState<Record<string, number>>({});

  // AI 诊断 Modal
  const [diagnoseOpen, setDiagnoseOpen] = useState(false);
  const [diagnoseService, setDiagnoseService] = useState<string>('');
  const [diagnoseInfo, setDiagnoseInfo] = useState<any>(null);

  const [activeDashboard, setActiveDashboard] = useState('api-overview');

  /** 指标标题 + 说明 Tooltip 图标（与数据看板风格一致） */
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
      const [ov, al, db] = await Promise.all([
        opsApi.getMonitoringOverview(),
        opsApi.getAlerts(),
        opsApi.getGrafanaDashboards(),
      ]);
      setOverview(ov.data.data);
      setAlerts(al.data.data.items || []);
      setDashboards(db.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '监控数据加载失败');
    } finally {
      setLoading(false);
    }
  };

  const fetchServices = async () => {
    setServicesLoading(true);
    setServicesError('');
    try {
      const resp = await opsApi.getServices();
      const data = resp.data.data;
      setServices(data.items || []);
      if (data.error) setServicesError(data.error);
    } catch (err: any) {
      setServicesError(err.response?.data?.detail || '服务实例列表加载失败');
    } finally {
      setServicesLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
    fetchServices();
    const id = setInterval(() => {
      fetchData();
      fetchServices();
    }, 30000);
    return () => clearInterval(id);
  }, []);

  // 下载日志：先获取短期 file-token，再用 ?token= 拼接 URL 触发下载
  const handleDownloadLogs = async (record: ServiceInstance) => {
    const tail = logTailMap[record.name] ?? 1000;
    try {
      const tokenResp = await authApi.getFileToken();
      const fileToken = tokenResp.data.data.token;
      const url = `${API_BASE}/api/v1/ops/monitoring/services/${encodeURIComponent(record.name)}/logs?tail=${tail}&token=${encodeURIComponent(fileToken)}`;
      const a = document.createElement('a');
      a.href = url;
      a.download = `${record.service || record.name}_${Date.now()}.log`;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      message.success(`正在下载 ${record.service || record.name} 最近 ${tail} 行日志`);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '获取下载 token 失败');
    }
  };

  const handleDiagnose = (record: ServiceInstance) => {
    setDiagnoseService(record.name);
    setDiagnoseInfo({
      name: record.name,
      service: record.service,
      status: record.status_text,
      health_label: record.health_label,
      image: record.image,
    });
    setDiagnoseOpen(true);
  };

  const serviceColumns = [
    { title: '服务', dataIndex: 'service', key: 'service', width: 140, ellipsis: true,
      render: (v: string, r: ServiceInstance) => v || r.name },
    { title: '容器名', dataIndex: 'name', key: 'name', width: 220, ellipsis: true },
    { title: '镜像', dataIndex: 'image', key: 'image', width: 240, ellipsis: true,
      render: (v: string) => v ? <Tooltip title={v}><span>{v.split('/').pop()}</span></Tooltip> : '-' },
    { title: '健康状态', dataIndex: 'health_label', key: 'health_label', width: 130,
      render: (label: string) => {
        const info = HEALTH_LABEL_MAP[label] || { color: 'default', text: label };
        return <Tag color={info.color}>{info.text}</Tag>;
      } },
    { title: 'Status', dataIndex: 'status_text', key: 'status_text', width: 180, ellipsis: true },
    { title: '端口', dataIndex: 'ports', key: 'ports', width: 200, ellipsis: true,
      render: (ports: string[]) => ports && ports.length ? ports.join(', ') : '-' },
    { title: '启动时间', dataIndex: 'started_at', key: 'started_at', width: 160,
      render: (t: string | null) => formatTime(t) },
    {
      title: '操作', key: 'actions', width: 240, fixed: 'right' as const,
      render: (_: any, record: ServiceInstance) => (
        <Space size="small">
          <InputNumber
            size="small"
            min={50}
            max={10000}
            step={100}
            value={logTailMap[record.name] ?? 1000}
            onChange={(v) => setLogTailMap((m) => ({ ...m, [record.name]: v ?? 1000 }))}
            style={{ width: 90 }}
            addonBefore="行"
          />
          <Tooltip title="下载日志">
            <Button
              type="text"
              size="small"
              icon={<DownloadOutlined />}
              onClick={() => handleDownloadLogs(record)}
            />
          </Tooltip>
          <Tooltip title="AI 智能诊断">
            <Button
              type="text"
              size="small"
              icon={<RobotOutlined style={{ color: '#1677ff' }} />}
              onClick={() => handleDiagnose(record)}
            />
          </Tooltip>
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="服务健康" tip="Docker 容器健康状态聚合。up = status=running 且 health=healthy 的容器数；total = 所有容器数（含异常状态）。数据源：Docker socket" />}
              value={overview ? `${overview.services?.up || 0} / ${overview.services?.total || 0}` : '--'}
              prefix={overview?.services?.up === overview?.services?.total ? <CheckCircleOutlined style={{ color: '#52c41a' }} /> : <CloseCircleOutlined style={{ color: '#ff4d4f' }} />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="活跃告警" tip={`Alertmanager 中当前活跃告警总数。颜色：红色=critical>0，橙色=仅 warning。critical 数量：${overview?.critical_alerts ?? 0}`} />}
              value={overview?.active_alerts ?? 0}
              valueStyle={{ color: overview?.critical_alerts > 0 ? '#ff4d4f' : '#faad14' }}
              prefix={<WarningOutlined />}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="TTFT P95" tip="Time To First Token 第 95 百分位（毫秒）。计算：PERCENTILE_CONT(0.95) OVER chat_messages.ttft_ms，最近 24h，过滤 ttft_ms>0。数据源：PostgreSQL" />}
              value={overview?.ttft_p95_ms == null ? '暂无数据' : overview.ttft_p95_ms}
              suffix={overview?.ttft_p95_ms == null ? '' : 'ms'}
              precision={2}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic
              title={<StatisticTitle title="缓存命中率" tip="对话缓存命中率。计算：chat_traces 表中 cache_exact/cache_semantic 节点 status=success 的 trace 数 / 总 trace 数，最近 24h。数据源：PostgreSQL" />}
              value={overview?.cache_hit_rate == null ? '暂无数据' : (overview.cache_hit_rate * 100).toFixed(2)}
              suffix={overview?.cache_hit_rate == null ? '' : '%'}
            />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic title={<StatisticTitle title="Celery 积压" tip="Celery 任务队列中待处理任务数。数据源：Prometheus celery_queue_length 指标" />} value={overview?.celery_backlog ?? 0} />
          </Card>
        </Col>
        <Col span={4}>
          <Card>
            <Statistic title={<StatisticTitle title="DB 连接数" tip="PostgreSQL 当前活跃连接数。数据源：Prometheus db_active_connections 指标" />} value={overview?.db_connections ?? 0} />
          </Card>
        </Col>
      </Row>

      <Card
        title="服务实例列表"
        size="small"
        style={{ marginBottom: 16 }}
        extra={
          <Space>
            <span style={{ color: '#888', fontSize: 12 }}>
              共 {services.length} 个实例，
              运行中 {services.filter((s) => s.health_label === 'running').length}，
              异常 {services.filter((s) => ['failed', 'unhealthy', 'restarting'].includes(s.health_label)).length}
            </span>
            <Button icon={<ReloadOutlined />} onClick={fetchServices} loading={servicesLoading}>刷新</Button>
          </Space>
        }
      >
        {servicesError && (
          <div style={{ marginBottom: 12 }}>
            <Tag color="red">Docker 查询失败</Tag>
            <span style={{ color: '#888', marginLeft: 8, fontSize: 12 }}>{servicesError}</span>
          </div>
        )}
        <Table
          size="small"
          rowKey="name"
          dataSource={services}
          columns={serviceColumns}
          loading={servicesLoading}
          pagination={{ pageSize: 15, showTotal: (t) => `共 ${t} 条` }}
          scroll={{ x: 'max-content' }}
        />
      </Card>

      <Card
        title="活跃告警"
        size="small"
        style={{ marginBottom: 16 }}
        extra={<Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>刷新</Button>}
      >
        <Table
          size="small"
          rowKey={(r) => r.name + r.starts_at}
          dataSource={alerts}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: '告警名', dataIndex: 'name', key: 'name' },
            {
              title: '严重级别',
              dataIndex: 'severity',
              key: 'severity',
              render: (v: string) => (
                <Tag color={v === 'critical' ? 'red' : 'orange'}>{v}</Tag>
              ),
            },
            {
              title: '状态',
              dataIndex: 'state',
              key: 'state',
              render: (v: string) => <Tag color={v === 'active' ? 'red' : 'default'}>{v}</Tag>,
            },
            { title: '触发时间', dataIndex: 'starts_at', key: 'starts_at' },
            { title: '摘要', dataIndex: 'summary', key: 'summary', ellipsis: true },
          ]}
        />
      </Card>

      <Card title="Grafana 仪表盘" size="small">
        <Tabs
          activeKey={activeDashboard}
          onChange={setActiveDashboard}
          items={dashboards.map((d) => ({
            key: d.uid,
            label: d.title,
            children: (
              <iframe
                src={d.url}
                style={{ width: '100%', height: '600px', border: 'none' }}
                title={d.title}
              />
            ),
          }))}
        />
      </Card>

      <ServiceDiagnoseModal
        open={diagnoseOpen}
        serviceName={diagnoseService}
        serviceInfo={diagnoseInfo}
        onClose={() => setDiagnoseOpen(false)}
      />
    </div>
  );
}
