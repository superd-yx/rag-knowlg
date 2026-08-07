'use client';
import React, { useEffect, useState, useMemo } from 'react';
import { Card, Row, Col, Table, Tag, Tabs, Statistic, Button, message, Empty, Space, Tooltip, InputNumber, Modal, Progress, Descriptions, Badge } from 'antd';
import { ReloadOutlined, WarningOutlined, CheckCircleOutlined, CloseCircleOutlined, DownloadOutlined, RobotOutlined, InfoCircleOutlined, ApartmentOutlined, MedicineBoxOutlined } from '@ant-design/icons';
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

/** 拓扑分组顺序：自上而下分层（流量入口 → 应用 → 数据/依赖） */
const GROUP_ORDER = [
  'gateway', 'frontend', 'application', 'worker',
  'database', 'cache', 'vector', 'search', 'graph', 'storage',
  'llm', 'monitoring', 'infrastructure', 'other',
];
const GROUP_LABELS: Record<string, string> = {
  gateway: '网关', frontend: '前端', application: '应用服务', worker: '异步任务',
  database: '数据库', cache: '缓存', vector: '向量检索', search: '搜索引擎',
  graph: '图数据库', storage: '对象存储', llm: 'LLM 服务', monitoring: '监控',
  infrastructure: '基础设施', other: '其他',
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

  // 拓扑图
  const [topology, setTopology] = useState<{ nodes: any[]; edges: any[] } | null>(null);
  const [topologyLoading, setTopologyLoading] = useState(false);

  // 拓扑节点详情 Modal
  const [topoDetail, setTopoDetail] = useState<{ node: any; svc: ServiceInstance | null } | null>(null);
  const [topoDetailOpen, setTopoDetailOpen] = useState(false);

  // 诊断报告
  const [diagnoseReport, setDiagnoseReport] = useState<any>(null);
  const [diagnoseReportOpen, setDiagnoseReportOpen] = useState(false);
  const [diagnoseReportLoading, setDiagnoseReportLoading] = useState(false);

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
      const [ov, db] = await Promise.all([
        opsApi.getMonitoringOverview(),
        opsApi.getGrafanaDashboards(),
      ]);
      setOverview(ov.data.data);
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

  const fetchTopology = async () => {
    setTopologyLoading(true);
    try {
      const resp = await opsApi.getTopology();
      setTopology(resp.data.data || resp.data);
    } catch {
      setTopology(null);
    } finally {
      setTopologyLoading(false);
    }
  };

  const generateDiagnoseReport = async () => {
    setDiagnoseReportLoading(true);
    try {
      const resp = await opsApi.generateDiagnoseReport();
      setDiagnoseReport(resp.data.data || resp.data);
      setDiagnoseReportOpen(true);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '生成诊断报告失败');
    } finally {
      setDiagnoseReportLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
    fetchServices();
    fetchTopology();
    const id = setInterval(() => {
      fetchData();
      fetchServices();
      fetchTopology();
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

  // 点击拓扑节点：从已加载的服务实例中查找容器详情并弹出
  const handleTopologyNodeClick = (node: any) => {
    const svc = services.find((s) => s.name === node.id) || services.find((s) => s.service === node.label);
    setTopoDetail({ node, svc: svc || null });
    setTopoDetailOpen(true);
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

      <Card title={<span><ApartmentOutlined /> 服务拓扑图</span>} size="small" style={{ marginBottom: 16 }}
        extra={
          <Space size="middle">
            <Space size={4}>
              <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', background: '#52c41a' }} />
              <span style={{ fontSize: 12, color: '#666' }}>健康</span>
            </Space>
            <Space size={4}>
              <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', background: '#faad14' }} />
              <span style={{ fontSize: 12, color: '#666' }}>启动中</span>
            </Space>
            <Space size={4}>
              <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', background: '#ff4d4f' }} />
              <span style={{ fontSize: 12, color: '#666' }}>异常</span>
            </Space>
            <Space size={4}>
              <span style={{ display: 'inline-block', width: 10, height: 10, borderRadius: '50%', background: '#d9d9d9' }} />
              <span style={{ fontSize: 12, color: '#666' }}>未知</span>
            </Space>
            <Button icon={<MedicineBoxOutlined />} size="small" type="primary" onClick={generateDiagnoseReport} loading={diagnoseReportLoading}>
              一键诊断报告
            </Button>
            <Button icon={<ReloadOutlined />} size="small" onClick={fetchTopology} loading={topologyLoading}>刷新</Button>
          </Space>
        }
      >
        {(() => {
          // 计算拓扑布局：按分组分行，组内节点横向排列
          if (!topology || !topology.nodes || topology.nodes.length === 0) return null;
          const ROW_H = 64, COL_W = 190, START_X = 130, START_Y = 36, MAX_COLS = 8;
          const groups = GROUP_ORDER.filter((g) => topology.nodes.some((n: any) => n.group === g));
          const pos: Record<string, { x: number; y: number }> = {};
          groups.forEach((g, gi) => {
            const members = topology.nodes.filter((n: any) => n.group === g);
            members.forEach((n: any, mi: number) => {
              const col = mi % MAX_COLS;
              const rowOff = Math.floor(mi / MAX_COLS);
              pos[n.id] = { x: START_X + col * COL_W, y: START_Y + gi * ROW_H + rowOff * ROW_H };
            });
          });
          const width = START_X + MAX_COLS * COL_W + 30;
          const height = START_Y + groups.length * ROW_H + 20;
          return (
            <div style={{ overflowX: 'auto', padding: '12px 0' }}>
              <div style={{ position: 'relative', minWidth: width, minHeight: height }}>
                <svg width="100%" height={height} viewBox={`0 0 ${width} ${height}`}>
                  <defs>
                    <marker id="topo-arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                      <path d="M0,0 L8,4 L0,8 Z" fill="#bfbfbf" />
                    </marker>
                  </defs>

                  {/* 分组行标题 */}
                  {groups.map((g) => {
                    const first = topology.nodes.find((n: any) => n.group === g);
                    const py = first ? pos[first.id]?.y : 0;
                    return (
                      <text key={g} x={10} y={(py || 0) + 5} fontSize={11} fill="#8c8c8c" fontWeight="bold">
                        {GROUP_LABELS[g] || g}
                      </text>
                    );
                  })}

                  {/* 边：从源节点右侧指向目标节点左侧，颜色跟随目标健康状态 */}
                  {topology.edges?.map((e: any, i: number) => {
                    const srcNode = topology.nodes.find((n: any) => n.id === e.source);
                    const tgtNode = topology.nodes.find((n: any) => n.id === e.target);
                    const srcPos = srcNode ? pos[srcNode.id] : null;
                    const tgtPos = tgtNode ? pos[tgtNode.id] : null;
                    if (!srcPos || !tgtPos) return null;
                    const x1 = srcPos.x + 60;
                    const y1 = srcPos.y;
                    const x2 = tgtPos.x - 60;
                    const y2 = tgtPos.y;
                    // 边颜色跟随目标节点状态（复用后端已算好的 color）
                    const edgeColor = tgtNode.color || '#d9d9d9';
                    return (
                      <path key={`edge-${i}`}
                        d={`M ${x1} ${y1} C ${x1 + 50} ${y1}, ${x2 - 50} ${y2}, ${x2} ${y2}`}
                        stroke={edgeColor} strokeWidth={1.2} fill="none" strokeDasharray="5,3"
                        markerEnd="url(#topo-arrow)" opacity={0.85} />
                    );
                  })}

                  {/* 节点：可点击弹出详情，带原生 title 提示 */}
                  {topology.nodes?.map((n: any) => {
                    const p = pos[n.id];
                    if (!p) return null;
                    // health 为 Docker API 对象（{Status, FailingStreak}），以 status/color 为准
                    const healthText = n.status === 'running' ? '运行中'
                      : (n.status === 'exited' ? '已停止'
                        : (n.status === 'restarting' ? '重启中' : (n.status || n.health?.Status || '未知')));
                    return (
                      <g key={n.id} onClick={() => handleTopologyNodeClick(n)} style={{ cursor: 'pointer' }}>
                        <title>{`${n.label}\n镜像: ${n.image || '-'}\n状态: ${n.status || '-'}\n健康: ${healthText}`}</title>
                        <rect x={p.x - 60} y={p.y - 18} width={120} height={36} rx={8}
                          fill="#fff" stroke={n.color} strokeWidth={2} />
                        <circle cx={p.x - 45} cy={p.y} r={5} fill={n.color} />
                        <text x={p.x - 30} y={p.y + 5} fontSize={10} fontWeight="bold" fill="#333">
                          {n.label?.length > 14 ? n.label.slice(0, 14) + '..' : n.label}
                        </text>
                      </g>
                    );
                  })}
                </svg>
              </div>
            </div>
          );
        })()}
        {(!topology || !topology.nodes || topology.nodes.length === 0) && (
          <Empty description="拓扑数据加载中..." image={Empty.PRESENTED_IMAGE_SIMPLE} />
        )}
      </Card>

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

      {/* 拓扑节点详情 Modal */}
      <Modal
        title={<span><ApartmentOutlined /> 服务详情</span>}
        open={topoDetailOpen}
        onCancel={() => setTopoDetailOpen(false)}
        footer={null}
        width={560}
      >
        {topoDetail && (
          <Descriptions column={1} size="small" bordered>
            <Descriptions.Item label="服务名称">{topoDetail.node.label}</Descriptions.Item>
            <Descriptions.Item label="容器名">{topoDetail.node.id}</Descriptions.Item>
            <Descriptions.Item label="镜像">{topoDetail.node.image || topoDetail.svc?.image || '-'}</Descriptions.Item>
            <Descriptions.Item label="健康状态">
              {topoDetail.node.status === 'running' ? <Tag color="green">运行中</Tag>
                : topoDetail.node.status === 'exited' ? <Tag color="red">已停止</Tag>
                  : topoDetail.node.status === 'restarting' ? <Tag color="orange">重启中</Tag>
                    : <Tag>{topoDetail.node.status || topoDetail.node.health?.Status || '未知'}</Tag>}
            </Descriptions.Item>
            <Descriptions.Item label="分组">{GROUP_LABELS[topoDetail.node.group] || topoDetail.node.group}</Descriptions.Item>
            {topoDetail.svc && (
              <>
                <Descriptions.Item label="运行状态">{topoDetail.svc.status_text}</Descriptions.Item>
                <Descriptions.Item label="端口">
                  {topoDetail.svc.ports?.length ? topoDetail.svc.ports.join(', ') : '-'}
                </Descriptions.Item>
                <Descriptions.Item label="启动时间">{formatTime(topoDetail.svc.started_at)}</Descriptions.Item>
              </>
            )}
          </Descriptions>
        )}
      </Modal>

      {/* 诊断报告 Modal */}
      <Modal
        title={<span><MedicineBoxOutlined /> 一键诊断报告</span>}
        open={diagnoseReportOpen}
        onCancel={() => setDiagnoseReportOpen(false)}
        footer={null}
        width={750}
      >
        {diagnoseReport ? (
          <div>
            {/* 综合评分 */}
            <div style={{ textAlign: 'center', marginBottom: 20 }}>
              <Progress
                type="dashboard"
                percent={diagnoseReport.summary?.score || 0}
                format={() => (
                  <div>
                    <div style={{ fontSize: 28, fontWeight: 'bold' }}>
                      {diagnoseReport.summary?.score || 0}
                    </div>
                    <div style={{ fontSize: 12, color: '#999' }}>综合评分</div>
                  </div>
                )}
                strokeColor={
                  (diagnoseReport.summary?.level === 'good') ? '#52c41a' :
                  (diagnoseReport.summary?.level === 'warning') ? '#faad14' : '#ff4d4f'
                }
                size={120}
              />
              <div style={{ marginTop: 8 }}>
                <Badge
                  status={
                    diagnoseReport.summary?.level === 'good' ? 'success' :
                    diagnoseReport.summary?.level === 'warning' ? 'warning' : 'error'
                  }
                  text={
                    diagnoseReport.summary?.level === 'good' ? '系统运行正常' :
                    diagnoseReport.summary?.level === 'warning' ? '需要关注' : '需要立即处理'
                  }
                />
              </div>
            </div>

            {/* 健康状态 */}
            {diagnoseReport.health && !diagnoseReport.health.error && (
              <Card size="small" title="服务健康" style={{ marginBottom: 12 }}>
                <Descriptions column={3} size="small">
                  <Descriptions.Item label="总计">{diagnoseReport.health.total}</Descriptions.Item>
                  <Descriptions.Item label="健康">
                    <Badge status="success" text={diagnoseReport.health.healthy} />
                  </Descriptions.Item>
                  <Descriptions.Item label="异常">
                    <Badge status="error" text={diagnoseReport.health.unhealthy} />
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            )}

            {/* 告警 */}
            {diagnoseReport.alerts && !diagnoseReport.alerts.error && (
              <Card size="small" title="活跃告警" style={{ marginBottom: 12 }}>
                <Descriptions column={3} size="small">
                  <Descriptions.Item label="总计">{diagnoseReport.alerts.total}</Descriptions.Item>
                  <Descriptions.Item label="活跃">
                    <Badge status="warning" text={diagnoseReport.alerts.active ?? 0} />
                  </Descriptions.Item>
                  <Descriptions.Item label="严重">
                    <Badge status="error" text={diagnoseReport.alerts.critical ?? 0} />
                  </Descriptions.Item>
                  <Descriptions.Item label="警告">
                    <Badge status="processing" text={diagnoseReport.alerts.warning ?? 0} />
                  </Descriptions.Item>
                  <Descriptions.Item label="信息">
                    <Badge status="default" text={diagnoseReport.alerts.info ?? 0} />
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            )}

            {/* 资源 */}
            {diagnoseReport.resources && !diagnoseReport.resources.error && (
              <Card size="small" title="资源使用" style={{ marginBottom: 12 }}>
                <Descriptions column={3} size="small">
                  <Descriptions.Item label="CPU">{diagnoseReport.resources.cpu_percent}%</Descriptions.Item>
                  <Descriptions.Item label="内存">{diagnoseReport.resources.memory_percent}%</Descriptions.Item>
                  <Descriptions.Item label="磁盘">{diagnoseReport.resources.disk_percent}%</Descriptions.Item>
                </Descriptions>
              </Card>
            )}

            {/* 审计 */}
            {diagnoseReport.audit && !diagnoseReport.audit.error && (
              <Card size="small" title="审计异常" style={{ marginBottom: 12 }}>
                <Descriptions column={1} size="small">
                  <Descriptions.Item label="近1小时异常">
                    {diagnoseReport.audit.anomaly_count_1h} 条
                  </Descriptions.Item>
                </Descriptions>
              </Card>
            )}

            {/* 建议 */}
            {diagnoseReport.summary && (
              <Card size="small" title="问题与建议">
                {diagnoseReport.summary.issues?.map((issue: string, i: number) => (
                  <div key={i} style={{ marginBottom: 4 }}>
                    <Tag color="orange" style={{ borderRadius: 10 }}>问题 {i + 1}</Tag>
                    <span>{issue}</span>
                  </div>
                ))}
                {diagnoseReport.summary.suggestions?.map((sug: string, i: number) => (
                  <div key={`sug-${i}`} style={{ marginBottom: 4 }}>
                    <Tag color="blue" style={{ borderRadius: 10 }}>建议 {i + 1}</Tag>
                    <span>{sug}</span>
                  </div>
                ))}
              </Card>
            )}

            <div style={{ textAlign: 'center', marginTop: 12, color: '#999', fontSize: 12 }}>
              生成时间：{diagnoseReport.generated_at ? new Date(diagnoseReport.generated_at).toLocaleString() : '-'}
            </div>
          </div>
        ) : (
          <Empty description="诊断报告加载中..." />
        )}
      </Modal>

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
