'use client';
/**
 * 自定义看板（Analytics 第 6 Tab）
 *
 * v2 整改：承接 design `analytics.html`「自定义看板」= 拖拽式编辑器（组件库 → 画布）。
 * - 组件库：KPI 指标卡 / 对话趋势 / 知识增长 / 文档类型分布 / 热门知识 TOP / 未命中问题 TOP
 * - 画布：HTML5 拖拽添加 + 上移/下移/移除 + 清空
 * - 预设：一键套用「运营概览 / 对话洞察 / 质量体检」布局
 * - 我的看板：localStorage 多套保存/加载/删除
 * - 数据：按时间范围 + 刷新键拉取真实数据（overview/chat/knowledge/hot/missed）
 */
import React, { useState, useEffect, useCallback } from 'react';
import { useRouter } from 'next/navigation';
import { Card, Row, Col, Tag, Button, Space, message, Empty, Dropdown, Typography, Statistic, Skeleton } from 'antd';
import {
  DashboardOutlined, LineChartOutlined, BarChartOutlined, PieChartOutlined,
  FireOutlined, QuestionCircleOutlined, PlusOutlined, DeleteOutlined,
  ArrowUpOutlined, ArrowDownOutlined, ClearOutlined, SaveOutlined, FolderOpenOutlined,
  CloudServerOutlined, CopyOutlined,
} from '@ant-design/icons';
import { Line, Column, Pie } from '@ant-design/charts';
import { analyticsApi } from '@/services/api';
import dayjs, { Dayjs } from 'dayjs';

const { Text } = Typography;

type WidgetType = 'kpi' | 'line' | 'bar' | 'pie' | 'hot' | 'missed';
type TimeRange = [Dayjs, Dayjs];

interface WidgetDef {
  type: WidgetType;
  name: string;
  icon: React.ReactNode;
  desc: string;
  span: number;
}

const WIDGET_LIBRARY: WidgetDef[] = [
  { type: 'kpi', name: 'KPI 指标卡', icon: <DashboardOutlined />, desc: '总对话 / 消息 / 活跃用户', span: 8 },
  { type: 'line', name: '对话趋势', icon: <LineChartOutlined />, desc: '每日对话量折线图', span: 12 },
  { type: 'bar', name: '知识增长', icon: <BarChartOutlined />, desc: '每日新增知识柱状图', span: 12 },
  { type: 'pie', name: '文档类型分布', icon: <PieChartOutlined />, desc: '知识条目类型构成', span: 12 },
  { type: 'hot', name: '热门知识 TOP', icon: <FireOutlined />, desc: '引用最多知识条目排行', span: 12 },
  { type: 'missed', name: '未命中问题 TOP', icon: <QuestionCircleOutlined />, desc: '未命中检索问题排行', span: 12 },
];

const PRESETS: Record<string, { name: string; widgets: WidgetType[] }> = {
  '运营概览': { name: '运营概览', widgets: ['kpi', 'line', 'bar', 'hot'] },
  '对话洞察': { name: '对话洞察', widgets: ['kpi', 'line', 'hot', 'missed'] },
  '质量体检': { name: '质量体检', widgets: ['kpi', 'pie', 'hot', 'missed'] },
};

const LS_DASHBOARDS = 'analytics_custom_dashboards';
const LS_ACTIVE = 'analytics_custom_dashboards_active';

const loadSaved = (): Record<string, WidgetType[]> => {
  try {
    const raw = localStorage.getItem(LS_DASHBOARDS);
    return raw ? JSON.parse(raw) : {};
  } catch { return {}; }
};

const rangeToParams = (range: TimeRange) => ({
  start_date: range[0].format('YYYY-MM-DD'),
  end_date: range[1].format('YYYY-MM-DD'),
});

export default function CustomDashboardTab({ timeRange, refreshKey, manualRefreshSeq }: { timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number }) {
  const router = useRouter();
  // 手动刷新时旁路后端 Redis 缓存，强制拉取最新数据
  const lastSeqRef = React.useRef(manualRefreshSeq);
  const manualRefresh = manualRefreshSeq !== lastSeqRef.current;
  lastSeqRef.current = manualRefreshSeq;
  const forceParams = manualRefresh ? { refresh: 1 } : {};
  const [widgets, setWidgets] = useState<WidgetType[]>(() => {
    try {
      const active = localStorage.getItem(LS_ACTIVE);
      const saved = loadSaved();
      return active && saved[active] ? saved[active] : ['kpi', 'line', 'hot'];
    } catch { return ['kpi', 'line', 'hot']; }
  });
  const [dashName, setDashName] = useState<string>(() => {
    try { return localStorage.getItem(LS_ACTIVE) || '我的看板'; } catch { return '我的看板'; }
  });
  const [savedList, setSavedList] = useState<Record<string, WidgetType[]>>(loadSaved);
  const [data, setData] = useState<any>({ overview: null, chat: null, knowledge: null, hot: [], missed: [] });
  const [loading, setLoading] = useState(true);
  const [dragType, setDragType] = useState<WidgetType | null>(null);

  const persist = useCallback((list: WidgetType[], name: string) => {
    const next = { ...savedList, [name]: list };
    setSavedList(next);
    try {
      localStorage.setItem(LS_DASHBOARDS, JSON.stringify(next));
      localStorage.setItem(LS_ACTIVE, name);
    } catch {}
  }, [savedList]);

  // 拉取组件库所需真实数据
  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const params = rangeToParams(timeRange);
        const [ov, ch, kn, hot, mq] = await Promise.all([
          analyticsApi.getOverview({ ...params, ...forceParams }),
          analyticsApi.getChat({ ...params, ...forceParams }),
          analyticsApi.getKnowledge({ ...params, ...forceParams }),
          analyticsApi.getHotKnowledge(10, manualRefresh),
          analyticsApi.getMissedQuestions({ ...params, limit: 10, ...forceParams }),
        ]);
        setData({
          overview: ov.data?.data || null,
          chat: ch.data?.data || null,
          knowledge: kn.data?.data || null,
          hot: (hot.data?.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })),
          missed: (mq.data?.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })),
        });
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeRange[0].format('YYYY-MM-DD'), timeRange[1].format('YYYY-MM-DD'), refreshKey]);

  const addWidget = (type: WidgetType) => {
    const next = [...widgets, type];
    setWidgets(next);
    persist(next, dashName);
  };

  const removeWidget = (idx: number) => {
    const next = widgets.filter((_, i) => i !== idx);
    setWidgets(next);
    persist(next, dashName);
  };

  const moveWidget = (idx: number, dir: -1 | 1) => {
    const target = idx + dir;
    if (target < 0 || target >= widgets.length) return;
    const next = [...widgets];
    [next[idx], next[target]] = [next[target], next[idx]];
    setWidgets(next);
    persist(next, dashName);
  };

  const applyPreset = (name: string) => {
    const preset = PRESETS[name];
    if (!preset) return;
    setWidgets(preset.widgets);
    persist(preset.widgets, dashName);
    message.success(`已套用预设「${preset.name}」`);
  };

  const saveAs = () => {
    const name = window.prompt('请输入看板名称（覆盖同名）', dashName);
    if (!name) return;
    setDashName(name);
    persist(widgets, name);
    message.success(`看板「${name}」已保存`);
  };

  const loadDash = (name: string) => {
    const list = savedList[name];
    if (!list) return;
    setDashName(name);
    setWidgets(list);
    try { localStorage.setItem(LS_ACTIVE, name); } catch {}
  };

  const clearAll = () => {
    setWidgets([]);
    persist([], dashName);
    message.success('画布已清空');
  };

  const days = Math.max(1, timeRange[1].diff(timeRange[0], 'day') + 1);

  const renderWidget = (type: WidgetType) => {
    const ov = data.overview;
    const chat = data.chat;
    const knowledge = data.knowledge;
    switch (type) {
      case 'kpi': {
        const kpis = [
          { title: '总对话', value: ov?.chat?.total_sessions || 0 },
          { title: '总消息', value: chat?.total_messages || 0 },
          { title: '日均消息', value: days > 0 ? Math.round((chat?.total_messages || 0) / days) : 0 },
          { title: '活跃用户', value: ov?.users?.total_users || 0 },
          { title: '知识总量', value: ov?.knowledge?.total_items || 0 },
          { title: '满意度', value: ov?.quality?.satisfaction_rate != null ? `${(ov.quality.satisfaction_rate * 100).toFixed(1)}%` : '-' },
        ];
        return (
          <Row gutter={[12, 12]}>
            {kpis.map((k) => (
              <Col span={8} key={k.title}>
                <Card size="small">
                  <Statistic title={k.title} value={k.value} valueStyle={{ fontSize: 20 }} />
                </Card>
              </Col>
            ))}
          </Row>
        );
      }
      case 'line': {
        const daily = (chat?.daily_messages || []).map((d: any) => ({ date: d.date, count: d.count }));
        return (
          <div style={{ height: 260 }}>
            {daily.length > 0
              ? <Line data={daily} xField="date" yField="count" height={260} smooth />
              : <Empty description="暂无对话数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'bar': {
        const dailyNew = (knowledge?.daily_new || []).map((d: any) => ({ date: d.date, count: d.count }));
        return (
          <div style={{ height: 260 }}>
            {dailyNew.length > 0
              ? <Column data={dailyNew} xField="date" yField="count" height={260} />
              : <Empty description="暂无知识数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'pie': {
        const typeDist = (knowledge?.type_distribution || []).map((t: any) => ({ type: t.type || '未知', count: t.count }));
        return (
          <div style={{ height: 260 }}>
            {typeDist.length > 0
              ? <Pie data={typeDist} angleField="count" colorField="type" height={260} />
              : <Empty description="暂无类型数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'hot': {
        return (
          <div style={{ maxHeight: 260, overflow: 'auto' }}>
            {data.hot.length > 0 ? (
              data.hot.map((it: any) => (
                <div key={it.key} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '6px 0', borderBottom: '1px solid #f5f5f5' }}>
                  <Tag color={Number(it.key) <= 3 ? 'blue' : 'default'} style={{ width: 34, textAlign: 'center', marginInlineEnd: 0 }}>{it.key}</Tag>
                  <Text ellipsis style={{ flex: 1 }}>{it.title || it.question}</Text>
                  <Tag>{it.ref_count || it.count || 0} 次</Tag>
                </div>
              ))
            ) : <Empty description="暂无数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      case 'missed': {
        return (
          <div style={{ maxHeight: 260, overflow: 'auto' }}>
            {data.missed.length > 0 ? (
              data.missed.map((it: any) => (
                <div key={it.key} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '6px 0', borderBottom: '1px solid #f5f5f5' }}>
                  <Tag color={Number(it.key) <= 3 ? 'red' : 'default'} style={{ width: 34, textAlign: 'center', marginInlineEnd: 0 }}>{it.key}</Tag>
                  <Text ellipsis style={{ flex: 1 }}>{it.question}</Text>
                  <Tag color="orange">{it.count || 1} 次</Tag>
                </div>
              ))
            ) : <Empty description="暂无数据" image={Empty.PRESENTED_IMAGE_SIMPLE} />}
          </div>
        );
      }
      default:
        return null;
    }
  };

  const widgetName = (type: WidgetType) => WIDGET_LIBRARY.find((w) => w.type === type)?.name || type;

  return (
    <div>
      <Card
        title={
          <Space>
            <DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />
            自定义看板
            <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>拖拽左侧组件到画布 · 实时数据渲染</Text>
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
                items: Object.keys(savedList).map((n) => ({
                  key: n,
                  label: n,
                  onClick: () => loadDash(n),
                })),
              }}
            >
              <Button size="small" icon={<FolderOpenOutlined />}>{dashName}</Button>
            </Dropdown>
            <Button size="small" icon={<SaveOutlined />} onClick={saveAs}>保存看板</Button>
            <Button size="small" danger icon={<ClearOutlined />} onClick={clearAll}>清空</Button>
          </Space>
        }
      >
        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          {/* 组件库 */}
          <div
            style={{
              width: 180,
              flexShrink: 0,
              border: '1px dashed #d9d9d9',
              borderRadius: 8,
              padding: 12,
              background: '#fafafa',
            }}
          >
            <Text strong style={{ fontSize: 12, color: '#8E8E9E' }}>组件库（拖拽到画布）</Text>
            {WIDGET_LIBRARY.map((w) => (
              <div
                key={w.type}
                draggable
                onDragStart={() => setDragType(w.type)}
                onDragEnd={() => setDragType(null)}
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '8px 10px',
                  marginTop: 8,
                  background: 'var(--bg-surface, #FFFFFF)',
                  border: '1px solid var(--border-subtle, #F0F0F0)',
                  borderRadius: 6,
                  cursor: 'grab',
                  transition: 'all .18s',
                }}
              >
                <span style={{ fontSize: 15, color: 'var(--accent-primary, #2D3B5E)' }}>{w.icon}</span>
                <span>
                  <span style={{ display: 'block', fontSize: 12.5, fontWeight: 500 }}>{w.name}</span>
                  <span style={{ display: 'block', fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{w.desc}</span>
                </span>
              </div>
            ))}
          </div>

          {/* 画布 */}
          <div
            style={{
              flex: 1,
              minWidth: 0,
              minHeight: 360,
              border: dragType ? '2px dashed var(--accent-primary, #2D3B5E)' : '1px solid var(--border-subtle, #F0F0F0)',
              borderRadius: 8,
              padding: 12,
              background: 'var(--bg-surface, #FFFFFF)',
              transition: 'all .18s',
            }}
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              if (dragType) {
                addWidget(dragType);
                setDragType(null);
              }
            }}
          >
            {loading ? (
              <Skeleton active paragraph={{ rows: 4 }} />
            ) : widgets.length === 0 ? (
              <Empty description="从左侧组件库拖拽组件到这里，或点击「运营概览」等预设快速搭建" />
            ) : (
              <Row gutter={[12, 12]}>
                {widgets.map((type, idx) => {
                  const def = WIDGET_LIBRARY.find((w) => w.type === type)!;
                  return (
                    <Col span={def.span} key={`${type}-${idx}`}>
                      <Card
                        size="small"
                        title={
                          <Space size={6}>
                            <span style={{ color: 'var(--accent-primary, #2D3B5E)' }}>{def.icon}</span>
                            <span>{def.name}</span>
                          </Space>
                        }
                        extra={
                          <Space size={2}>
                            <Button type="text" size="small" icon={<ArrowUpOutlined />} disabled={idx === 0} onClick={() => moveWidget(idx, -1)} />
                            <Button type="text" size="small" icon={<ArrowDownOutlined />} disabled={idx === widgets.length - 1} onClick={() => moveWidget(idx, 1)} />
                            <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeWidget(idx)} />
                          </Space>
                        }
                      >
                        {renderWidget(type)}
                      </Card>
                    </Col>
                  );
                })}
              </Row>
            )}
          </div>
        </div>
        <div style={{ marginTop: 12, textAlign: 'right' }}>
          <Text type="secondary" style={{ fontSize: 12 }}>
            当前看板：{widgetName(widgets[0] || 'kpi')}{widgets.length > 1 ? ` 等 ${widgets.length} 个组件` : ''} · 数据范围 {timeRange[0].format('YYYY-MM-DD')} ~ {timeRange[1].format('YYYY-MM-DD')}
          </Text>
        </div>
      </Card>

      {/* 我的看板 卡片网格（设计稿 C 区） */}
      <Card
        style={{ marginTop: 16 }}
        title={<Space><DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />我的看板<Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>{Object.keys(savedList).length} 套已保存</Text></Space>}
        extra={<Button size="small" icon={<SaveOutlined />} onClick={saveAs}>保存当前看板</Button>}
      >
        {Object.keys(savedList).length === 0 ? (
          <Empty description="暂无保存的看板，配置后点击「保存看板」" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <Row gutter={[12, 12]}>
            {Object.keys(savedList).map((name) => {
              const list = savedList[name];
              const active = name === dashName;
              return (
                <Col xs={24} sm={12} md={8} key={name}>
                  <div style={{ border: active ? '1px solid var(--accent-primary, #2D3B5E)' : '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: 12, background: 'var(--bg-surface, #FFFFFF)', transition: 'all .18s' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <DashboardOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />
                      <Text strong style={{ flex: 1, fontSize: 13, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{name}</Text>
                      {active && <Tag color="blue" style={{ marginInlineEnd: 0 }}>当前</Tag>}
                    </div>
                    {/* mini 组件概览（图标条） */}
                    <div style={{ display: 'flex', gap: 4, marginTop: 10 }}>
                      {list.slice(0, 6).map((t: string, i: number) => (
                        <span key={i} title={widgetName(t as WidgetType)} style={{ width: 26, height: 26, borderRadius: 6, background: 'var(--accent-primary-soft, #E8EAF0)', color: 'var(--accent-primary, #2D3B5E)', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', fontSize: 12 }}>
                          {WIDGET_LIBRARY.find((w) => w.type === t as WidgetType)?.icon}
                        </span>
                      ))}
                      {list.length > 6 && <Text style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>+{list.length - 6}</Text>}
                    </div>
                    <div style={{ marginTop: 4, fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{list.length} 个组件</div>
                    <div style={{ display: 'flex', gap: 6, marginTop: 10 }}>
                      <Button size="small" type="primary" ghost onClick={() => loadDash(name)}>查看</Button>
                      <Button size="small" icon={<SaveOutlined />} onClick={() => { setDashName(name); persist(widgets, name); message.success(`已覆盖保存「${name}」`); }}>编辑</Button>
                      <Button size="small" icon={<CopyOutlined />} onClick={() => {
                        const newName = window.prompt('新看板名称', `${name} 副本`);
                        if (!newName) return;
                        persist([...list], newName);
                        message.success(`已复制为「${newName}」`);
                      }}>复制</Button>
                      <Button size="small" danger icon={<DeleteOutlined />} onClick={() => {
                        const next = { ...savedList };
                        delete next[name];
                        setSavedList(next);
                        try { localStorage.setItem(LS_DASHBOARDS, JSON.stringify(next)); } catch {}
                        if (name === dashName) { setDashName('我的看板'); try { localStorage.removeItem(LS_ACTIVE); } catch {} }
                        message.success(`看板「${name}」已删除`);
                      }}>删除</Button>
                    </div>
                  </div>
                </Col>
              );
            })}
          </Row>
        )}
      </Card>
    </div>
  );
}
