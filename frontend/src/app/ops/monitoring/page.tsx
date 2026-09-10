'use client';
import React, { useEffect, useState, useMemo } from 'react';
import { Card, Tag, Tabs, Button, message, Empty, Space, Tooltip, Modal, Progress, Descriptions, Badge } from 'antd';
import { ReloadOutlined, RobotOutlined, InfoCircleOutlined, ApartmentOutlined, MedicineBoxOutlined, DashboardOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';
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

/** 迷你趋势线（对齐 ops.html .metric-sparkline），无数据时显示虚线占位 */
function Sparkline({ data, color = '#2d6a4f', height = 36 }: { data?: number[] | null; color?: string; height?: number }) {
  const w = 120;
  const h = 36;
  const points = data && data.length > 1 ? data : null;
  const geo = React.useMemo(() => {
    if (!points) return null;
    const min = Math.min(...points);
    const max = Math.max(...points);
    const span = max - min || 1;
    const step = w / (points.length - 1);
    const coords = points.map((v, i) => [i * step, h - 4 - ((v - min) / span) * (h - 8)]);
    const line = coords.map((c, i) => `${i === 0 ? 'M' : 'L'}${c[0].toFixed(1)},${c[1].toFixed(1)}`).join(' ');
    return { line, area: `${line} L${w},${h} L0,${h} Z` };
  }, [data]);
  const gid = `spark-${color.replace('#', '')}`;
  return (
    <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ width: '100%', height }}>
      <defs>
        <linearGradient id={gid} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity="0.18" />
          <stop offset="100%" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      {geo ? (
        <>
          <path d={geo.area} fill={`url(#${gid})`} />
          <path d={geo.line} fill="none" stroke={color} strokeWidth="1.5" strokeLinejoin="round" strokeLinecap="round" />
        </>
      ) : (
        <path d={`M0,${h - 12} L${w},${h - 12}`} fill="none" stroke="#d1cfc8" strokeWidth="1" strokeDasharray="4 4" opacity="0.8" />
      )}
    </svg>
  );
}

/** 从资源趋势序列（[{timestamp,value}]）计算变化方向与文案 */
function trendOf(series?: { value: number }[]): { dir: 'up' | 'down' | 'flat'; text: string } {
  if (!series || series.length < 2) return { dir: 'flat', text: '--' };
  const first = series[0].value;
  const last = series[series.length - 1].value;
  const delta = last - first;
  if (Math.abs(delta) < 1e-9) return { dir: 'flat', text: '持平' };
  if (delta > 0) return { dir: 'up', text: `+${delta.toFixed(1)}` };
  return { dir: 'down', text: `${delta.toFixed(1)}` };
}

/** 资源使用率单项（对齐 ops.html .resource-item / .progress-bar），pct 为空时显示"等待数据"占位 */
function ResourceItem({ icon, name, pct, used, total, trend }: {
  icon: 'cpu' | 'mem' | 'disk' | 'net' | 'gpu';
  name: string;
  pct: number | null;
  used?: string;
  total?: string;
  trend?: { dir: 'up' | 'down' | 'flat'; text: string };
}) {
  const iconSvg: Record<string, React.ReactNode> = {
    cpu: <><rect width="16" height="16" x="4" y="4" rx="2" /><rect width="6" height="6" x="9" y="9" rx="1" /></>,
    mem: <><ellipse cx="12" cy="5" rx="9" ry="3" /><path d="M3 5v14a9 3 0 0 0 18 0V5" /><path d="M3 12a9 3 0 0 0 18 0" /></>,
    disk: <><line x1="22" x2="2" y1="12" y2="12" /><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z" /></>,
    net: <path d="M22 12h-2.48a2 2 0 0 0-1.93 1.46l-2.35 8.36a.25.25 0 0 1-.48 0L9.24 2.18a.25.25 0 0 0-.48 0l-2.35 8.36A2 2 0 0 1 4.49 12H2" />,
    gpu: <><rect width="14" height="10" x="5" y="7" rx="2" /><path d="M9 10v4M12 10v4M15 10v4" /><path d="M3 9v6M21 9v6" /></>,
  };
  const ok = pct != null;
  const hasUsed = used != null;
  const level = pct != null ? (pct >= 80 ? 'error' : pct >= 60 ? 'warn' : 'ok') : 'ok';
  const trendArrow = trend?.dir === 'up' ? <path d="m6 15 6-6 6 6" /> : trend?.dir === 'down' ? <path d="m6 9 6 6 6-6" /> : <path d="M5 12h14" />;
  return (
    <div className="resource-item">
      <div className="resource-header">
        <div className="resource-icon"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">{iconSvg[icon]}</svg></div>
        <span className="resource-name">{name}</span>
        <span className={`resource-pct ${level === 'warn' ? 'warn' : level === 'error' ? 'error' : ''}`}>
          {ok ? `${pct}%` : hasUsed ? `${used}` : '--'}
        </span>
      </div>
      <div className="progress-bar"><div className={`progress-bar-fill ${level}`} style={{ width: ok ? `${pct}%` : '0%' }} /></div>
      <div className="resource-detail">
        <span>{ok ? `${used || '-'} / ${total || '-'}` : hasUsed ? `${used}` : '等待资源数据'}</span>
        <span className={`resource-trend ${trend?.dir || 'flat'}`}>
          {trend && <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">{trendArrow}</svg>}
          {trend ? trend.text : '--'}
        </span>
      </div>
    </div>
  );
}

export default function MonitoringPage() {
  const [overview, setOverview] = useState<any>(null);
  const [dashboards, setDashboards] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);

  // 资源使用率（B 批：后端补齐 current pct/用量 + 趋势序列）
  const [resources, setResources] = useState<any>(null);

  // 服务实例列表
  const [services, setServices] = useState<ServiceInstance[]>([]);
  const [servicesLoading, setServicesLoading] = useState(false);
  const [servicesError, setServicesError] = useState('');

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

  /** 服务状态聚合：按逻辑服务名分组，统计实例数 / 健康数（对齐设计稿"服务状态"列表） */
  const serviceAggs = useMemo(() => {
    const map = new Map<string, { name: string; total: number; healthy: number; instances: ServiceInstance[] }>();
    services.forEach((s) => {
      const name = s.service || '其他';
      const cur = map.get(name) || { name, total: 0, healthy: 0, instances: [] };
      cur.total += 1;
      if (s.health_label === 'running' || s.health_label === 'healthy' || s.health_label === 'created') cur.healthy += 1;
      cur.instances.push(s);
      map.set(name, cur);
    });
    const list = Array.from(map.values());
    list.sort((a, b) => b.total - a.total || a.name.localeCompare(b.name, 'zh'));
    return list;
  }, [services]);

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

  const fetchResources = async () => {
    try {
      const resp = await opsApi.getResourceMetrics({ hours: 6 });
      setResources(resp.data.data);
    } catch {
      // 资源数据缺失时保持占位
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
    fetchResources();
    // 概览/服务/拓扑 15s 刷新；资源使用率（含 GPU 利用率/显存）10s 单独刷新，
    // 与内存利用率保持同步、更快捕获推理负载变化
    const id = setInterval(() => {
      fetchData();
      fetchServices();
      fetchTopology();
    }, 15000);
    const rid = setInterval(fetchResources, 10000);
    return () => { clearInterval(id); clearInterval(rid); };
  }, []);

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

  return (
    <div>
      {/* KPI 指标卡（对齐设计稿 ops.html .metric-card） */}
      <div className="metric-grid">
        {/* 服务健康 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="服务健康" tip="Docker 容器健康状态聚合。up = status=running 且 health=healthy 的容器数；total = 所有容器数（含异常状态）。数据源：Docker socket" /></span>
            <span className={`metric-status ${overview?.services?.up === overview?.services?.total ? 'up' : 'down'}`}>
              <span className={`status-dot ${overview?.services?.up === overview?.services?.total ? 'ok' : 'error'} sm`} />
              {overview?.services?.up === overview?.services?.total ? '全部健康' : '存在异常'}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview ? `${overview.services?.up || 0} / ${overview.services?.total || 0}` : '--'}</span>
            <span className="metric-unit">个容器</span>
          </div>
          {overview?.services_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.services_trend} color="#2d6a4f" /></div>
          )}
        </div>
        {/* 活跃告警 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="活跃告警" tip={`Alertmanager 中当前活跃告警总数。颜色：红色=critical>0，橙色=仅 warning。critical 数量：${overview?.critical_alerts ?? 0}`} /></span>
            <span className={`metric-status ${(overview?.critical_alerts ?? 0) > 0 ? 'down' : 'flat'}`}>
              <span className={`status-dot ${(overview?.critical_alerts ?? 0) > 0 ? 'error' : 'warn'} sm`} />
              {(overview?.critical_alerts ?? 0) > 0 ? '有 critical' : '仅 warning/无'}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value" style={{ color: (overview?.critical_alerts ?? 0) > 0 ? '#b91c1c' : '#b7791f' }}>{overview?.active_alerts ?? 0}</span>
            <span className="metric-unit">条</span>
          </div>
          {overview?.alerts_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.alerts_trend} color="#b7791f" /></div>
          )}
        </div>
        {/* TTFT P95 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="TTFT P95" tip="Time To First Token 第 95 百分位（毫秒）。计算：PERCENTILE_CONT(0.95) OVER chat_messages.ttft_ms，最近 24h，过滤 ttft_ms>0。数据源：PostgreSQL" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />正常</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.ttft_p95_ms == null ? '暂无数据' : overview.ttft_p95_ms}</span>
            {overview?.ttft_p95_ms != null && <span className="metric-unit">ms</span>}
          </div>
          {overview?.ttft_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.ttft_trend} color="#2d3b5e" /></div>
          )}
        </div>
        {/* 缓存命中率 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="缓存命中率" tip="对话缓存命中率。计算：chat_traces 表中 cache_exact/cache_semantic 节点 status=success 的 trace 数 / 总 trace 数，最近 24h。数据源：PostgreSQL" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />正常</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.cache_hit_rate == null ? '暂无数据' : (overview.cache_hit_rate * 100).toFixed(2)}</span>
            {overview?.cache_hit_rate != null && <span className="metric-unit">%</span>}
          </div>
          {overview?.cache_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.cache_trend} color="#2d6a6a" /></div>
          )}
        </div>
        {/* Celery 积压 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="Celery 积压" tip="Celery 任务队列中待处理任务数。数据源：Prometheus celery_queue_length 指标" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />正常</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.celery_backlog ?? 0}</span>
            <span className="metric-unit">任务</span>
          </div>
          {overview?.celery_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.celery_trend} color="#2d4a7e" /></div>
          )}
        </div>
        {/* DB 连接数 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="DB 连接数" tip="PostgreSQL 当前活跃连接数。数据源：Prometheus db_active_connections 指标" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />正常</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.db_connections ?? 0}</span>
            <span className="metric-unit">个</span>
          </div>
          {overview?.db_trend?.length && (
            <div className="metric-sparkline"><Sparkline data={overview.db_trend} color="#2d3b5e" /></div>
          )}
        </div>
        {/* QPS */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="QPS" tip="每秒请求数（Queries Per Second）。计算：sum(rate(http_requests_total[5m]))，5 分钟瞬时速率。数据源：Prometheus" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />实时</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.qps != null ? overview.qps : '--'}</span>
            <span className="metric-unit">req/s</span>
          </div>
          {overview?.qps_trend?.length ? (
            <div className="metric-sparkline"><Sparkline data={overview.qps_trend} color="#2d4a7e" /></div>
          ) : (
            <div className="metric-sparkline"><Sparkline data={null} color="#2d4a7e" /></div>
          )}
        </div>
        {/* 平均响应时间 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="平均响应时间" tip="HTTP 请求平均响应时间（毫秒）。计算：sum(rate(http_request_duration_seconds_sum[5m])) / sum(rate(http_request_duration_seconds_count[5m]))。数据源：Prometheus" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />正常</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.avg_response_time_ms != null ? overview.avg_response_time_ms : '暂无数据'}</span>
            {overview?.avg_response_time_ms != null && <span className="metric-unit">ms</span>}
          </div>
          {overview?.resp_time_trend?.length ? (
            <div className="metric-sparkline"><Sparkline data={overview.resp_time_trend} color="#6b4a7e" /></div>
          ) : (
            <div className="metric-sparkline"><Sparkline data={null} color="#6b4a7e" /></div>
          )}
        </div>
        {/* 错误率 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="错误率" tip="HTTP 5xx 错误占总请求比例。计算：sum(rate(http_requests_total{status=~5..}[5m])) / sum(rate(http_requests_total[5m]))。数据源：Prometheus" /></span>
            <span className={`metric-status ${(overview?.error_rate ?? 0) > 0.05 ? 'down' : 'flat'}`}>
              <span className={`status-dot ${(overview?.error_rate ?? 0) > 0.05 ? 'error' : 'ok'} sm`} />
              {(overview?.error_rate ?? 0) > 0.05 ? '告警' : '正常'}
            </span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value" style={{ color: (overview?.error_rate ?? 0) > 0.05 ? '#b91c1c' : '#1a1a2e' }}>
              {overview?.error_rate != null ? (overview.error_rate * 100).toFixed(2) : '--'}
            </span>
            {overview?.error_rate != null && <span className="metric-unit">%</span>}
          </div>
          {overview?.error_rate_trend?.length ? (
            <div className="metric-sparkline"><Sparkline data={overview.error_rate_trend} color="#b91c1c" /></div>
          ) : (
            <div className="metric-sparkline"><Sparkline data={null} color="#b91c1c" /></div>
          )}
        </div>
        {/* 活跃对话 */}
        <div className="metric-card">
          <div className="metric-header">
            <span className="metric-label"><StatisticTitle title="活跃对话" tip="最近 5 分钟有消息交互的对话会话数（按 session_id 去重）。数据源：PostgreSQL chat_messages" /></span>
            <span className="metric-status flat"><span className="status-dot ok sm" />实时</span>
          </div>
          <div className="metric-value-row">
            <span className="metric-value">{overview?.active_conversations ?? 0}</span>
            <span className="metric-unit">个会话</span>
          </div>
          {overview?.conv_trend?.length ? (
            <div className="metric-sparkline"><Sparkline data={overview.conv_trend} color="#2d6a4f" /></div>
          ) : (
            <div className="metric-sparkline"><Sparkline data={null} color="#2d6a4f" /></div>
          )}
        </div>
      </div>

      {/* 服务状态 + 资源使用率（对齐 ops.html .ops-grid-2） */}
      <div className="ops-grid-2" style={{ marginBottom: 16 }}>
        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title"><ApartmentOutlined /> 服务状态</div>
            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
              <span className="tag-pill default">{serviceAggs.length} 个服务 · {serviceAggs.filter((s) => s.healthy < s.total).length} 个降级</span>
              <Button icon={<ReloadOutlined />} size="small" onClick={fetchServices} loading={servicesLoading}>刷新</Button>
            </span>
          </div>
          <div className="section-card-body">
            {serviceAggs.length === 0 && (
              <div className="muted" style={{ padding: '16px 0', fontSize: 12, textAlign: 'center' }}>
                {servicesLoading ? '加载中...' : '暂无服务数据'}
              </div>
            )}
            {serviceAggs.length > 0 && (
              <>
                <div className="service-row service-row-header">
                  <span>服务名称</span>
                  <span>状态</span>
                  <span>可用性</span>
                  <span>平均响应</span>
                  <span>实例</span>
                  <span />
                </div>
                {serviceAggs.map((s) => {
                  const degraded = s.healthy < s.total;
                  const availability = s.total ? ((s.healthy / s.total) * 100).toFixed(2) : '0.00';
                  const inst = s.instances[0];
                  return (
                    <div className="service-row" key={s.name}>
                      <div className="service-name">{s.name}</div>
                      <div className="service-status-cell">
                        <span className={`status-dot ${degraded ? 'warn' : 'ok'}`} />
                        <span style={{ marginLeft: 6, fontSize: 12, color: degraded ? '#b7791f' : '#2d6a4f' }}>
                          {degraded ? '降级' : '正常'}
                        </span>
                      </div>
                      <div className="service-metric" style={{ fontSize: 12, color: '#5a5a6e' }}>{availability}%</div>
                      <div className="service-metric" style={{ fontSize: 12, color: '#8e8e9e' }}>-</div>
                      <div className="service-metric" style={{ fontSize: 12, color: '#5a5a6e' }}>{s.healthy}/{s.total}</div>
                      <span className="service-actions" style={{ display: 'inline-flex', gap: 6, alignItems: 'center' }}>
                        <button className="service-diag-btn" type="button" onClick={() => inst && handleDiagnose(inst)}>诊断</button>
                        <button
                          className="service-detail-btn"
                          type="button"
                          title="查看详情"
                          onClick={() => inst && handleTopologyNodeClick({ id: inst.name, label: s.name, status: inst.status, image: inst.image })}
                        >
                          <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M5 12h14"/><path d="m12 5 7 7-7 7"/></svg>
                        </button>
                      </span>
                    </div>
                  );
                })}
              </>
            )}
          </div>
        </div>

        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title"><DashboardOutlined /> 资源使用率</div>
            <Tooltip title="当前为单机部署，资源指标取本机 node-exporter 汇总">
              <span className="tag-pill default">单机部署</span>
            </Tooltip>
          </div>
          <div className="section-card-body">
            <ResourceItem icon="cpu" name="CPU" pct={resources?.current?.cpu?.pct ?? null} used={resources?.current?.cpu?.used} total={resources?.current?.cpu?.total} trend={trendOf(resources?.cpu_trend)} />
            <ResourceItem icon="mem" name="内存" pct={resources?.current?.memory?.pct ?? null} used={resources?.current?.memory?.used} total={resources?.current?.memory?.total} trend={trendOf(resources?.memory_trend)} />
            <ResourceItem icon="disk" name="磁盘" pct={resources?.current?.disk?.pct ?? null} used={resources?.current?.disk?.used} total={resources?.current?.disk?.total} trend={trendOf(resources?.disk_trend)} />
            <ResourceItem icon="net" name="网络" pct={resources?.current?.network?.pct ?? null} used={resources?.current?.network?.used} total={resources?.current?.network?.total} trend={trendOf(resources?.network_trend)} />
            <ResourceItem icon="gpu" name="GPU" pct={resources?.current?.gpu?.pct ?? null} used={resources?.current?.gpu?.used} total={resources?.current?.gpu?.total} trend={trendOf(resources?.gpu_trend)} />
          </div>
        </div>
      </div>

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
              {topoDetail.node.status === 'running' ? <Tag color="#2D6A4F">运行中</Tag>
                : topoDetail.node.status === 'exited' ? <Tag color="#B91C1C">已停止</Tag>
                  : topoDetail.node.status === 'restarting' ? <Tag color="#B7791F">重启中</Tag>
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
                    <Tag color="#2D4A7E" style={{ borderRadius: 10 }}>建议 {i + 1}</Tag>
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
