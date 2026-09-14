'use client';
/**
 * 自定义看板（Analytics 第 6 Tab）
 *
 * v3 S5/M3 整改：react-grid-layout 自由布局替代「仅上移/下移」。
 * - 组件库 → 画布：HTML5 拖拽添加 + 网格内拖拽排序/调节尺寸（react-grid-layout）
 * - 组件级参数：每个 widget 可独立配置 timeRange / 筛选 / 分页 / TOP n（简单弹窗）
 * - 服务端保存：按 用户/租户 持久化（dashboardApi CRUD），跨设备/角色共享；localStorage 仅离线兜底
 * - 空值语义：无数据显示 `--`（复用 metricsRegistry.resolveValue），KPI 不再默认 0
 * - 保留预设（PRESETS）与组件库；删除「仅上移/下移」（拖拽取代）
 */
import React, { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import {
  Card, Row, Col, Tag, Button, Space, message, Empty, Dropdown, Typography,
  Statistic, Skeleton, Modal, DatePicker, InputNumber, Input, Switch,
} from 'antd';
import {
  DashboardOutlined, LineChartOutlined, BarChartOutlined, PieChartOutlined,
  FireOutlined, QuestionCircleOutlined, PlusOutlined, DeleteOutlined,
  ClearOutlined, SaveOutlined, FolderOpenOutlined,
  CloudServerOutlined, CopyOutlined, SettingOutlined,
  DownloadOutlined, FileTextOutlined,
} from '@ant-design/icons';
import { Line, Column, Pie } from '@ant-design/charts';
import * as ReactGridLayout from 'react-grid-layout/legacy';
import 'react-grid-layout/css/styles.css';
import 'react-resizable/css/styles.css';
import { analyticsApi, dashboardApi, CustomDashboard, DashboardWidget } from '@/services/api';
import dayjs, { Dayjs } from 'dayjs';
import { resolveValue } from '@/constants/metricsRegistry';

const { Text } = Typography;
const { RangePicker } = DatePicker;

// react-grid-layout 运行时以命名导出提供 Responsive/WidthProvider，但 @types 未完整导出 WidthProvider，此处作宽松类型化
const { Responsive, WidthProvider } = ReactGridLayout as any;

type WidgetType = 'kpi' | 'line' | 'bar' | 'pie' | 'hot' | 'missed';
type TimeRange = [Dayjs, Dayjs];

interface WidgetDef {
  type: WidgetType;
  name: string;
  icon: React.ReactNode;
  desc: string;
  grid: { w: number; h: number };
}

const WIDGET_LIBRARY: WidgetDef[] = [
  { type: 'kpi', name: 'KPI 指标卡', icon: <DashboardOutlined />, desc: '总对话 / 消息 / 活跃用户', grid: { w: 12, h: 5 } },
  { type: 'line', name: '对话趋势', icon: <LineChartOutlined />, desc: '每日对话量折线图', grid: { w: 6, h: 7 } },
  { type: 'bar', name: '知识增长', icon: <BarChartOutlined />, desc: '每日新增知识柱状图', grid: { w: 6, h: 7 } },
  { type: 'pie', name: '文档类型分布', icon: <PieChartOutlined />, desc: '知识条目类型构成', grid: { w: 6, h: 7 } },
  { type: 'hot', name: '热门知识 TOP', icon: <FireOutlined />, desc: '引用最多知识条目排行', grid: { w: 6, h: 7 } },
  { type: 'missed', name: '未命中问题 TOP', icon: <QuestionCircleOutlined />, desc: '未命中检索问题排行', grid: { w: 6, h: 7 } },
];

const PRESETS: Record<string, { name: string; widgets: WidgetType[] }> = {
  '运营概览': { name: '运营概览', widgets: ['kpi', 'line', 'bar', 'hot'] },
  '对话洞察': { name: '对话洞察', widgets: ['kpi', 'line', 'hot', 'missed'] },
  '质量体检': { name: '质量体检', widgets: ['kpi', 'pie', 'hot', 'missed'] },
};

const LS_DASHBOARDS = 'analytics_custom_dashboards_v3';
const LS_ACTIVE = 'analytics_custom_dashboards_v3_active';

const ResponsiveGridLayout = WidthProvider(Responsive);

const rangeToParams = (range: TimeRange) => ({
  start_date: range[0].format('YYYY-MM-DD'),
  end_date: range[1].format('YYYY-MM-DD'),
});

const uid = () => `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;

/** 由一组组件类型构建初始网格布局（自动纵向排布） */
function buildLayout(types: WidgetType[]): DashboardWidget[] {
  let y = 0;
  return types.map((t) => {
    const def = WIDGET_LIBRARY.find((w) => w.type === t)!;
    const item: DashboardWidget = {
      key: `${t}-${uid()}`,
      type: t,
      x: 0,
      y,
      w: def.grid.w,
      h: def.grid.h,
      params: {
        timeRange: null,
        filter: '',
        page: 1,
        topN: t === 'hot' || t === 'missed' ? 10 : undefined,
      },
    };
    y += def.grid.h + 1;
    return item;
  });
}

/** 兼容旧 localStorage 结构（Record<name, WidgetType[]>），迁移到新布局格式 */
function migrateLegacy(saved: Record<string, WidgetType[]>): CustomDashboard[] {
  return Object.entries(saved || {}).map(([name, types]) => ({
    id: `local-${uid()}`,
    name,
    owner_id: null,
    user_id: null,
    tenant_id: null,
    layout: buildLayout(types),
    is_shared: false,
  }));
}

function loadOfflineList(): CustomDashboard[] {
  try {
    const raw = localStorage.getItem(LS_DASHBOARDS);
    if (raw) return JSON.parse(raw) as CustomDashboard[];
  } catch { /* ignore */ }
  // 迁移：读取旧版 localStorage
  try {
    const legacy = localStorage.getItem('analytics_custom_dashboards');
    if (legacy) {
      const migrated = migrateLegacy(JSON.parse(legacy) as Record<string, WidgetType[]>);
      if (migrated.length) {
        localStorage.setItem(LS_DASHBOARDS, JSON.stringify(migrated));
        return migrated;
      }
    }
  } catch { /* ignore */ }
  return [];
}

export default function CustomDashboardTab({ timeRange, refreshKey, manualRefreshSeq }: { timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number }) {
  const router = useRouter();
  // 手动刷新时旁路后端 Redis 缓存，强制拉取最新数据
  const lastSeqRef = React.useRef(manualRefreshSeq);
  const manualRefresh = manualRefreshSeq !== lastSeqRef.current;
  lastSeqRef.current = manualRefreshSeq;
  const forceParams = manualRefresh ? { refresh: 1 } : {};

  const [mode, setMode] = useState<'server' | 'offline'>('offline');
  const [dashboards, setDashboards] = useState<CustomDashboard[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [layout, setLayout] = useState<DashboardWidget[]>(() => buildLayout(['kpi', 'line', 'hot']));
  const [dashName, setDashName] = useState<string>('我的看板');
  const [isShared, setIsShared] = useState(false);
  const [dataMap, setDataMap] = useState<Record<string, any>>({});
  const [loading, setLoading] = useState(true);
  const [dragType, setDragType] = useState<WidgetType | null>(null);
  const [editingKey, setEditingKey] = useState<string | null>(null);
  const [booted, setBooted] = useState(false);

  // ---------- 启动：优先服务端，离线回退 localStorage ----------
  useEffect(() => {
    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
    if (!token) {
      const offline = loadOfflineList();
      setDashboards(offline);
      const activeRaw = localStorage.getItem(LS_ACTIVE);
      const active = offline.find((d) => d.id === activeRaw) || offline[0];
      if (active) {
        setActiveId(active.id);
        setDashName(active.name);
        setIsShared(active.is_shared);
        setLayout(active.layout && active.layout.length ? active.layout : buildLayout(['kpi', 'line', 'hot']));
      }
      setMode('offline');
      setBooted(true);
      return;
    }
    setMode('server');
    dashboardApi
      .getDashboards({ include_shared: true })
      .then((res: any) => {
        const items: CustomDashboard[] = (res.data?.data?.items || []).map((d: any) => ({
          ...d,
          layout: Array.isArray(d.layout) ? d.layout : [],
        }));
        setDashboards(items);
        const activeIdRaw = localStorage.getItem(LS_ACTIVE);
        const active = items.find((d) => d.id === activeIdRaw) || items[0];
        if (active) {
          setActiveId(active.id);
          setDashName(active.name);
          setIsShared(active.is_shared);
          setLayout(active.layout && active.layout.length ? active.layout : buildLayout(['kpi', 'line', 'hot']));
        }
      })
      .catch(() => {
        // 服务端不可用 → 离线兜底
        setMode('offline');
        const offline = loadOfflineList();
        setDashboards(offline);
        const active = offline[0];
        if (active) {
          setActiveId(active.id);
          setDashName(active.name);
          setIsShared(active.is_shared);
          setLayout(active.layout && active.layout.length ? active.layout : buildLayout(['kpi', 'line', 'hot']));
        }
      })
      .finally(() => setBooted(true));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // ---------- 持久化 ----------
  const persist = useCallback((l: DashboardWidget[], name: string, shared: boolean) => {
    const payload = { name, layout: l, is_shared: shared };
    if (mode === 'server') {
      if (activeId && activeId.startsWith('local-')) {
        // 本地遗留项 → 提升为服务端看板
        dashboardApi.createDashboard({ name, layout: l, is_shared: shared }).then((res: any) => {
          const created = res.data?.data;
          if (created) {
            setDashboards((prev) => [...prev.filter((d) => d.id !== activeId), created]);
            setActiveId(created.id);
            try { localStorage.setItem(LS_ACTIVE, created.id); } catch {}
          }
        });
      } else if (activeId) {
        dashboardApi.updateDashboard(activeId, payload);
      } else {
        dashboardApi.createDashboard({ name, layout: l, is_shared: shared }).then((res: any) => {
          const created = res.data?.data;
          if (created) {
            setDashboards((prev) => [...prev, created]);
            setActiveId(created.id);
            try { localStorage.setItem(LS_ACTIVE, created.id); } catch {}
          }
        });
      }
    } else {
      const updated: CustomDashboard[] = activeId ? dashboards.map((d) => (d.id === activeId ? { ...d, name, layout: l, is_shared: shared } : d)) : [...dashboards, { id: `local-${uid()}`, name, layout: l, is_shared: shared, owner_id: null, user_id: null, tenant_id: null }];
      setDashboards(updated);
      try {
        localStorage.setItem(LS_DASHBOARDS, JSON.stringify(updated));
        localStorage.setItem(LS_ACTIVE, activeId || updated[updated.length - 1].id);
      } catch {}
    }
  }, [mode, activeId, dashboards]);

  // ---------- 数据拉取：按组件类型 + 组件级参数 ----------
  const effRange = useCallback((w: DashboardWidget) => {
    if (w.params?.timeRange && w.params.timeRange[0] && w.params.timeRange[1]) {
      return {
        start_date: w.params.timeRange[0],
        end_date: w.params.timeRange[1],
      };
    }
    return rangeToParams(timeRange);
  }, [timeRange]);

  const fetchWidget = useCallback(async (w: DashboardWidget): Promise<any> => {
    const p = effRange(w);
    const topN = w.params?.topN ?? 10;
    const page = w.params?.page ?? 1;
    const common = { ...p, refresh: forceParams.refresh };
    switch (w.type) {
      case 'kpi':
        return {
          overview: (await analyticsApi.getOverview({ ...p, ...forceParams })).data?.data || null,
          chat: (await analyticsApi.getChat({ ...p, ...forceParams })).data?.data || null,
        };
      case 'line':
        return { chat: (await analyticsApi.getChat({ ...p, ...forceParams })).data?.data || null };
      case 'bar':
        return { knowledge: (await analyticsApi.getKnowledge({ ...p, ...forceParams })).data?.data || null };
      case 'pie':
        return { knowledge: (await analyticsApi.getKnowledge({ ...p, ...forceParams })).data?.data || null };
      case 'hot':
        return (await analyticsApi.getHotKnowledge({ ...common, limit: topN, page })).data?.data?.items || [];
      case 'missed':
        return (await analyticsApi.getMissedQuestions({ ...common, limit: topN, page })).data?.data?.items || [];
      default:
        return null;
    }
  }, [effRange, forceParams]);

  useEffect(() => {
    if (!booted) return;
    const widgets = layout.filter((w) => w);
    if (widgets.length === 0) { setDataMap({}); setLoading(false); return; }
    let cancelled = false;
    setLoading(true);
    (async () => {
      try {
        const entries = await Promise.all(
          widgets.map(async (w) => [w.key, await fetchWidget(w)] as [string, any]),
        );
        if (!cancelled) setDataMap(Object.fromEntries(entries));
      } catch { /* ignore */ } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [booted, refreshKey, timeRange[0].format('YYYY-MM-DD'), timeRange[1].format('YYYY-MM-DD'), layout.map((w) => `${w.key}:${w.type}:${w.params?.topN}:${w.params?.page}:${w.params?.timeRange?.[0] || ''}:${w.params?.timeRange?.[1] || ''}`).join('|'), layout.length]);

  // ---------- 布局事件 ----------
  const onLayoutChange = useCallback((next: any[]) => {
    setLayout((cur) => cur.map((w) => {
      const g = next.find((n) => n.i === w.key);
      return g ? { ...w, x: g.x, y: g.y, w: g.w, h: g.h } : w;
    }));
  }, []);

  // RGL 由鼠标拖拽触发的变更不必反复落库，这里在 onDragStop/onResizeStop 时保存一次
  const saveOnStop = useCallback(() => {
    persist(layout, dashName, isShared);
  }, [persist, layout, dashName, isShared]);

  // ---------- 组件库操作 ----------
  const addWidget = useCallback((type: WidgetType) => {
    const def = WIDGET_LIBRARY.find((w) => w.type === type)!;
    const maxY = layout.reduce((m, w) => Math.max(m, w.y + w.h), 0);
    const item: DashboardWidget = {
      key: `${type}-${uid()}`,
      type,
      x: 0,
      y: maxY,
      w: def.grid.w,
      h: def.grid.h,
      params: { timeRange: null, filter: '', page: 1, topN: type === 'hot' || type === 'missed' ? 10 : undefined },
    };
    const next = [...layout, item];
    setLayout(next);
    persist(next, dashName, isShared);
  }, [layout, dashName, isShared, persist]);

  const removeWidget = useCallback((key: string) => {
    const next = layout.filter((w) => w.key !== key);
    setLayout(next);
    persist(next, dashName, isShared);
  }, [layout, dashName, isShared, persist]);

  const updateWidgetParams = useCallback((key: string, patch: Partial<DashboardWidget['params']>) => {
    const next = layout.map((w) => (w.key === key ? { ...w, params: { ...(w.params || {}), ...patch } } : w));
    setLayout(next);
    setEditingKey(null);
    persist(next, dashName, isShared);
  }, [layout, dashName, isShared, persist]);

  const applyPreset = useCallback((name: string) => {
    const preset = PRESETS[name];
    if (!preset) return;
    const next = buildLayout(preset.widgets);
    setLayout(next);
    persist(next, dashName, isShared);
    message.success(`已套用预设「${preset.name}」`);
  }, [dashName, isShared, persist]);

  const saveAs = useCallback(() => {
    const name = window.prompt('请输入看板名称（覆盖同名）', dashName);
    if (!name) return;
    setDashName(name);
    if (activeId) {
      // 另存为新看板
      const created: CustomDashboard = {
        id: mode === 'server' ? activeId : `local-${uid()}`,
        name, layout, is_shared: isShared, owner_id: null, user_id: null, tenant_id: null,
      };
      if (mode === 'server') {
        dashboardApi.createDashboard({ name, layout, is_shared: isShared });
      } else {
        const updated = [...dashboards.filter((d) => d.name !== name), created];
        setDashboards(updated);
        try { localStorage.setItem(LS_DASHBOARDS, JSON.stringify(updated)); } catch {}
      }
      message.success(`看板「${name}」已保存`);
    } else {
      persist(layout, name, isShared);
      message.success(`看板「${name}」已保存`);
    }
  }, [dashName, layout, isShared, activeId, mode, dashboards, persist]);

  const loadDash = useCallback((d: CustomDashboard) => {
    setActiveId(d.id);
    setDashName(d.name);
    setIsShared(d.is_shared);
    setLayout(d.layout && d.layout.length ? d.layout : buildLayout(['kpi', 'line', 'hot']));
    try { localStorage.setItem(LS_ACTIVE, d.id); } catch {}
  }, []);

  const clearAll = useCallback(() => {
    const next: DashboardWidget[] = [];
    setLayout(next);
    persist(next, dashName, isShared);
    message.success('画布已清空');
  }, [dashName, isShared, persist]);

  const copyDash = useCallback((d: CustomDashboard) => {
    const newName = `${d.name} 副本`;
    if (mode === 'server') {
      dashboardApi.createDashboard({ name: newName, layout: d.layout, is_shared: false });
    } else {
      const created: CustomDashboard = { ...d, id: `local-${uid()}`, name: newName, is_shared: false };
      const updated = [...dashboards, created];
      setDashboards(updated);
      try { localStorage.setItem(LS_DASHBOARDS, JSON.stringify(updated)); } catch {}
    }
  }, [mode, dashboards]);

  const deleteDash = useCallback((d: CustomDashboard) => {
    if (mode === 'server') {
      dashboardApi.deleteDashboard(d.id);
    }
    const updated = dashboards.filter((x) => x.id !== d.id);
    setDashboards(updated);
    if (activeId === d.id) {
      const next = updated[0];
      setActiveId(next?.id || null);
      setDashName(next?.name || '我的看板');
      setIsShared(next?.is_shared || false);
      setLayout(next ? (next.layout.length ? next.layout : buildLayout(['kpi', 'line', 'hot'])) : buildLayout(['kpi', 'line', 'hot']));
      try { localStorage.setItem(LS_ACTIVE, next?.id || ''); } catch {}
    }
    if (mode === 'offline') { try { localStorage.setItem(LS_DASHBOARDS, JSON.stringify(updated)); } catch {} }
  }, [mode, dashboards, activeId]);

  // ---------- S8/M4：导出当前布局 + 加入周报（联动） ----------
  const buildLayoutPayload = useCallback(() => ({
    time_range: {
      start_date: timeRange[0].format('YYYY-MM-DD'),
      end_date: timeRange[1].format('YYYY-MM-DD'),
    },
    widgets: layout.map((w) => ({ key: w.key, type: w.type, params: w.params || {} })),
  }), [layout, timeRange]);

  const handleExportLayout = useCallback(() => {
    if (!layout.length) { message.warning('当前看板布局为空，请先添加组件再导出'); return; }
    const payload = buildLayoutPayload();
    analyticsApi.exportData({
      start_date: timeRange[0].format('YYYY-MM-DD'),
      end_date: timeRange[1].format('YYYY-MM-DD'),
      tabs: 'knowledge,chat,quality,users',
      layout: JSON.stringify(payload),
    }).then((res: any) => {
      const blob = new Blob([res.data]);
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = `analytics-${dashName}-${timeRange[0].format('YYYYMMDD')}-${timeRange[1].format('YYYYMMDD')}.xlsx`;
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      message.success('已导出当前布局');
    }).catch(() => message.error('导出失败'));
  }, [layout, buildLayoutPayload, timeRange, dashName]);

  const handleAddToReport = useCallback(() => {
    if (!layout.length) { message.warning('当前看板布局为空，请先添加组件再加入周报'); return; }
    const payload = buildLayoutPayload();
    analyticsApi.generateReport({
      report_type: 'weekly',
      start_date: timeRange[0].format('YYYY-MM-DD'),
      end_date: timeRange[1].format('YYYY-MM-DD'),
      format: 'docx',
      template_name: 'standard',
      layout: JSON.stringify(payload),
    }).then((res: any) => {
      const rid = res.data?.data?.report_id;
      message.success(rid ? `周报任务已创建（#${rid.slice(0, 8)}），生成后到周报列表查看` : '已加入周报生成队列');
    }).catch(() => message.error('加入周报失败'));
  }, [layout, buildLayoutPayload, timeRange]);

  const editingWidget = layout.find((w) => w.key === editingKey);

  const days = Math.max(1, timeRange[1].diff(timeRange[0], 'day') + 1);

  // ---------- 渲染各组件 ----------
  const renderWidget = (w: DashboardWidget) => {
    const d = dataMap[w.key];
    const def = WIDGET_LIBRARY.find((x) => x.type === w.type);
    switch (w.type) {
      case 'kpi': {
        const ov = d?.overview;
        const chat = d?.chat;
        const totalMsg = chat?.total_messages;
        const avgMsg = totalMsg != null ? Math.round(totalMsg / days) : undefined;
        const kpis = [
          { title: '总对话', value: resolveValue(ov?.chat?.total_sessions) },
          { title: '总消息', value: resolveValue(totalMsg) },
          { title: '日均消息', value: resolveValue(avgMsg) },
          { title: '活跃用户', value: resolveValue(ov?.users?.total_users) },
          { title: '知识总量', value: resolveValue(ov?.knowledge?.total_items) },
          {
            title: '满意度',
            value: ov?.quality?.satisfaction_rate != null ? `${(ov.quality.satisfaction_rate * 100).toFixed(1)}%` : '--',
          },
        ];
        return (
          <Row gutter={[12, 12]}>
            {kpis.map((k) => (
              <Col span={8} key={k.title}>
                <Card size="small" styles={{ body: { padding: 12 } }}>
                  <Statistic title={k.title} value={k.value as number} valueStyle={{ fontSize: 20 }} />
                </Card>
              </Col>
            ))}
          </Row>
        );
      }
      case 'line': {
        const daily = ((d?.chat?.daily_messages) || []).map((x: any) => ({ date: x.date, count: x.count }));
        return (
          <div style={{ height: '100%' }}>
            {daily.length > 0
              ? <Line data={daily} xField="date" yField="count" height={220} smooth autoFit />
              : <Empty description="暂无对话数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'bar': {
        const dailyNew = ((d?.knowledge?.daily_new) || []).map((x: any) => ({ date: x.date, count: x.count }));
        return (
          <div style={{ height: '100%' }}>
            {dailyNew.length > 0
              ? <Column data={dailyNew} xField="date" yField="count" height={220} autoFit />
              : <Empty description="暂无知识数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'pie': {
        const typeDist = ((d?.knowledge?.type_distribution) || []).map((t: any) => ({ type: t.type || '未知', count: t.count }));
        return (
          <div style={{ height: '100%' }}>
            {typeDist.length > 0
              ? <Pie data={typeDist} angleField="count" colorField="type" height={220} autoFit />
              : <Empty description="暂无类型数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'hot':
      case 'missed': {
        const items = d || [];
        const isHot = w.type === 'hot';
        return (
          <div style={{ maxHeight: '100%', overflow: 'auto' }}>
            {items.length > 0 ? items.map((it: any, i: number) => (
              <div key={it.key || i} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '6px 0', borderBottom: '1px solid #f5f5f5' }}>
                <Tag color={isHot ? (i <= 2 ? 'blue' : 'default') : (i <= 2 ? 'red' : 'default')} style={{ width: 34, textAlign: 'center', marginInlineEnd: 0 }}>{i + 1}</Tag>
                <Text ellipsis style={{ flex: 1 }}>{it.title || it.question}</Text>
                <Tag color={isHot ? undefined : 'orange'}>{isHot ? (it.ref_count ?? 0) : (it.count || 1)} 次</Tag>
              </div>
            )) : <Empty description="暂无数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      default:
        return <div style={{ color: '#8E8E9E' }}>未支持的组件</div>;
    }
  };

  const widgetName = (type: string) => WIDGET_LIBRARY.find((w) => w.type === type)?.name || type;

  const gridLayout = layout.map((w) => ({ i: w.key, x: w.x, y: w.y, w: w.w, h: w.h, minW: 3, minH: 3 }));

  return (
    <div>
      <Card
        title={
          <Space>
            <DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />
            自定义看板
            <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>
              拖拽左侧组件到画布 · 网格内拖拽排序/缩放 · {mode === 'server' ? '服务端保存（多端共享）' : '本地保存（离线）'}
            </Text>
          </Space>
        }
        extra={
          <Space wrap>
            <Button size="small" icon={<CloudServerOutlined />} onClick={() => router.push('/ops/monitor-panel')}>
              前往运维监控面板
            </Button>
            {Object.values(PRESETS).map((p) => (
              <Button key={p.name} size="small" onClick={() => applyPreset(p.name)}>{p.name}</Button>
            ))}
            <Dropdown
              menu={{
                items: dashboards.map((d) => ({
                  key: d.id,
                  label: `${d.name}${d.is_shared ? '（共享）' : ''}${d.owner_id && dashboards.findIndex((x) => x.id === d.id) >= 0 ? '' : ''}`,
                  onClick: () => loadDash(d),
                })),
              }}
            >
              <Button size="small" icon={<FolderOpenOutlined />}>{dashName}</Button>
            </Dropdown>
            <Switch checked={isShared} checkedChildren="共享" unCheckedChildren="私密" size="small" onChange={(v) => { setIsShared(v); persist(layout, dashName, v); }} />
            <Button size="small" icon={<SaveOutlined />} onClick={saveAs}>保存看板</Button>
            <Button size="small" icon={<DownloadOutlined />} onClick={handleExportLayout}>导出当前布局</Button>
            <Button size="small" type="primary" ghost icon={<FileTextOutlined />} onClick={handleAddToReport}>加入周报</Button>
            <Button size="small" danger icon={<ClearOutlined />} onClick={clearAll}>清空</Button>
          </Space>
        }
      >
        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          {/* 组件库 */}
          <div style={{ width: 180, flexShrink: 0, border: '1px dashed #d9d9d9', borderRadius: 8, padding: 12, background: '#fafafa' }}>
            <Text strong style={{ fontSize: 12, color: '#8E8E9E' }}>组件库（拖拽到画布）</Text>
            {WIDGET_LIBRARY.map((w) => (
              <div
                key={w.type}
                draggable
                onDragStart={() => setDragType(w.type)}
                onDragEnd={() => setDragType(null)}
                style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '8px 10px', marginTop: 8, background: 'var(--bg-surface, #FFFFFF)', border: '1px solid var(--border-subtle, #F0F0F0)', borderRadius: 6, cursor: 'grab', transition: 'all .18s' }}
              >
                <span style={{ fontSize: 15, color: 'var(--accent-primary, #2D3B5E)' }}>{w.icon}</span>
                <span>
                  <span style={{ display: 'block', fontSize: 12.5, fontWeight: 500 }}>{w.name}</span>
                  <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{w.desc}</span>
                </span>
              </div>
            ))}
          </div>

          {/* 画布（react-grid-layout） */}
          <div
            style={{
              flex: 1, minWidth: 0, minHeight: 420,
              border: dragType ? '2px dashed var(--accent-primary, #2D3B5E)' : '1px solid var(--border-subtle, #F0F0F0)',
              borderRadius: 8, padding: 12, background: 'var(--bg-surface, #FFFFFF)', transition: 'all .18s',
            }}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => { e.preventDefault(); if (dragType) { addWidget(dragType); setDragType(null); } }}
          >
            {loading && layout.length > 0 ? (
              <Skeleton active paragraph={{ rows: 4 }} />
            ) : layout.length === 0 ? (
              <Empty description="从左侧组件库拖拽组件到这里，或点击「运营概览」等预设快速搭建" />
            ) : (
              <ResponsiveGridLayout
                className="layout"
                layouts={{ lg: gridLayout, md: gridLayout, sm: gridLayout, xs: gridLayout, xxs: gridLayout }}
                breakpoints={{ lg: 1200, md: 996, sm: 768, xs: 480, xxs: 0 }}
                cols={{ lg: 12, md: 12, sm: 8, xs: 6, xxs: 4 }}
                rowHeight={40}
                margin={[12, 12]}
                onLayoutChange={onLayoutChange}
                onDragStop={saveOnStop}
                onResizeStop={saveOnStop}
                draggableHandle=".widget-drag-handle"
                isResizable
              >
                {layout.map((w) => {
                  const def = WIDGET_LIBRARY.find((x) => x.type === w.type)!;
                  return (
                    <div key={w.key} style={{ borderRadius: 8, overflow: 'hidden' }}>
                      <Card
                        size="small"
                        title={
                          <Space size={6} className="widget-drag-handle" style={{ cursor: 'move' }}>
                            <span style={{ color: 'var(--accent-primary, #2D3B5E)' }}>{def.icon}</span>
                            <span>{def.name}</span>
                          </Space>
                        }
                        styles={{ body: { height: 'calc(100% - 38px)', overflow: 'auto', padding: 12 } }}
                        extra={
                          <Space size={2}>
                            <Button type="text" size="small" icon={<SettingOutlined />} onClick={() => setEditingKey(w.key)} />
                            <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeWidget(w.key)} />
                          </Space>
                        }
                        style={{ height: '100%' }}
                      >
                        {renderWidget(w)}
                      </Card>
                    </div>
                  );
                })}
              </ResponsiveGridLayout>
            )}
          </div>
        </div>
        <div style={{ marginTop: 12, textAlign: 'right' }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            当前看板：{dashName} · {layout.length} 个组件 · 数据范围 {timeRange[0].format('YYYY-MM-DD')} ~ {timeRange[1].format('YYYY-MM-DD')}
          </Text>
        </div>
      </Card>

      {/* 我的看板 列表 */}
      <Card
        style={{ marginTop: 16 }}
        title={<Space><DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />我的看板<Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>{dashboards.filter((d) => !d.owner_id || !dashboards.some((x) => x.id === d.id && x.owner_id === d.owner_id) || true).length} 套（{mode === 'server' ? '服务端' : '本地'}）</Text></Space>}
        extra={<Button size="small" icon={<SaveOutlined />} onClick={saveAs}>保存当前看板</Button>}
      >
        {dashboards.length === 0 ? (
          <Empty description="暂无保存的看板，配置后点击「保存看板」" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Row gutter={[12, 12]}>
            {dashboards.map((d) => {
              const active = d.id === activeId;
              return (
                <Col xs={24} sm={12} md={8} key={d.id}>
                  <div style={{ border: active ? '1px solid var(--accent-primary, #2D3B5E)' : '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: 12, background: 'var(--bg-surface, #FFFFFF)', transition: 'all .18s' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />
                      <Text strong style={{ flex: 1, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{d.name}</Text>
                      {d.is_shared && <Tag color="purple" style={{ marginInlineEnd: 0 }}>共享</Tag>}
                      {active && <Tag color="blue" style={{ marginInlineEnd: 0 }}>当前</Tag>}
                    </div>
                    <div style={{ display: 'flex', gap: 4, marginTop: 10 }}>
                      {d.layout.slice(0, 6).map((it, i) => (
                        <span key={i} title={widgetName(it.type)} style={{ width: 26, height: 26, borderRadius: 6, background: 'var(--accent-primary-soft, #E8EAF0)', color: 'var(--accent-primary, #2D3B5E)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 12 }}>
                          {WIDGET_LIBRARY.find((w) => w.type === it.type)?.icon}
                        </span>
                      ))}
                      {d.layout.length > 6 && <Text style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>+{d.layout.length - 6}</Text>}
                    </div>
                    <div style={{ marginTop: 4, fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{d.layout.length} 个组件</div>
                    <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
                      <Button size="small" type="primary" ghost onClick={() => loadDash(d)}>查看</Button>
                      <Button size="small" icon={<SaveOutlined />} onClick={() => { setDashName(d.name); persist(layout, d.name, d.is_shared); message.success(`已覆盖保存「${d.name}」`); }}>编辑</Button>
                      <Button size="small" icon={<CopyOutlined />} onClick={() => copyDash(d)}>复制</Button>
                      <Button size="small" danger icon={<DeleteOutlined />} onClick={() => deleteDash(d)}>删除</Button>
                    </div>
                  </div>
                </Col>
              );
            })}
          </Row>
        )}
      </Card>

      {/* 组件级参数配置弹窗 */}
      <Modal
        title={editingWidget ? `配置「${widgetName(editingWidget.type)}」` : '配置组件'}
        open={!!editingWidget}
        onCancel={() => setEditingKey(null)}
        onOk={() => { if (editingWidget) { setEditingKey(null); } }}
        okText="完成"
        destroyOnClose
        width={460}
      >
        {editingWidget && (
          <Space direction="vertical" style={{ width: '100%' }}>
            <div>
              <Text style={{ fontSize: 13, fontWeight: 500 }}>独立时间范围（留空则跟随看板总体范围）</Text>
              <div style={{ marginTop: 6 }}>
                <RangePicker
                  size="small"
                  value={editingWidget.params?.timeRange ? [dayjs(editingWidget.params.timeRange[0]), dayjs(editingWidget.params.timeRange[1])] : null}
                  onChange={(v) =>
                    updateWidgetParams(editingWidget.key, {
                      timeRange: v && v[0] && v[1] ? [v[0].format('YYYY-MM-DD'), v[1].format('YYYY-MM-DD')] : null,
                    })
                  }
                />
              </div>
            </div>
            {(editingWidget.type === 'hot' || editingWidget.type === 'missed') && (
              <>
                <div>
                  <Text style={{ fontSize: 13, fontWeight: 500 }}>TOP N</Text>
                  <div style={{ marginTop: 6 }}>
                    <InputNumber size="small" min={1} max={50} value={editingWidget.params?.topN ?? 10}
                      onChange={(v) => updateWidgetParams(editingWidget.key, { topN: v ?? 10 })} />
                  </div>
                </div>
                <div>
                  <Text style={{ fontSize: 13, fontWeight: 500 }}>分页（第几页）</Text>
                  <div style={{ marginTop: 6 }}>
                    <InputNumber size="small" min={1} max={100} value={editingWidget.params?.page ?? 1}
                      onChange={(v) => updateWidgetParams(editingWidget.key, { page: v ?? 1 })} />
                  </div>
                </div>
              </>
            )}
          </Space>
        )}
      </Modal>
    </div>
  );
}