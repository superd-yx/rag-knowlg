'use client';
import React, { useState, useEffect } from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { Card, Row, Col, Spin, Tabs, DatePicker, Table, Empty, Tooltip, Button, Tag, Space, Typography, message, Skeleton, Modal, Switch, Drawer, Checkbox, Progress, Pagination, Alert } from 'antd';
const { Text } = Typography;
import {
  InfoCircleOutlined, ReloadOutlined, AlertOutlined,
  DownloadOutlined, FullscreenOutlined, FullscreenExitOutlined, SettingOutlined, FileTextOutlined,
} from '@ant-design/icons';
import { Line, Column, Pie, Radar, Bar, Area } from '@ant-design/charts';
import api, { analyticsApi, chatApi, opsApi } from '@/services/api';
import { AnalyticsOverview, HotQuestion } from '@/types';
import { useMetrics } from '@/hooks/useMetrics';
import dayjs, { Dayjs } from 'dayjs';
import { fmtTime, nowBeijing } from '@/lib/time';
import CustomDashboardTab from '@/components/analytics/CustomDashboardTab';
import DemoCenterTab from '@/components/analytics/DemoCenterTab';
import { useAuthStore } from '@/stores';
import { getMetric, isMetricVisible, canAccess } from '@/constants/metricsRegistry';

const { RangePicker } = DatePicker;

type TimeRange = [Dayjs, Dayjs];

/** 将时间范围转换为天数 */
const rangeToDays = (range: TimeRange): number => Math.max(1, range[1].diff(range[0], 'day') + 1);

/** 模块 B：将时间范围转换为后端 start_date/end_date 字符串（YYYY-MM-DD） */
const rangeToParams = (range: TimeRange) => ({
  start_date: range[0].format('YYYY-MM-DD'),
  end_date: range[1].format('YYYY-MM-DD'),
});

const EmptyChart: React.FC<{ text?: string }> = ({ text = '本周期暂无数据' }) => (
  <div style={{ height: 300, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#999', flexDirection: 'column', gap: 6 }}>
    <span>{text}</span>
    <span style={{ fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>当前所选时间范围内无统计数据</span>
  </div>
);

/** 计算趋势变化率（末值相对期初的百分比），不足 2 个点返回 null */
const trendDeltaPct = (arr?: number[]): number | null => {
  if (!arr || arr.length < 2) return null;
  const first = arr[0];
  const last = arr[arr.length - 1];
  if (first === 0) return null;
  return Math.round(((last - first) / first) * 1000) / 10;
};

/**
 * 手动刷新缓存旁路钩子：父组件 manualSeq 递增表示一次「手动刷新」。
 * 本次渲染与前值不一致时返回 true（该次请求应带 refresh=1 强制绕过后端 Redis 缓存），
 * 后续 30s 自动轮询（manualSeq 不变）返回 false，继续走缓存以控制数据库负载。
 */
function useManualCacheRefresh(seq: number): boolean {
  const last = React.useRef(seq);
  const isManual = seq !== last.current;
  last.current = seq;
  return isManual;
}

/** 上一等长时段（环比基准窗口） */
const prevRange = (timeRange: TimeRange): { start: string; end: string } => ({
  start: timeRange[0].subtract(timeRange[1].diff(timeRange[0], 'day'), 'day').format('YYYY-MM-DD'),
  end: timeRange[1].subtract(timeRange[1].diff(timeRange[0], 'day'), 'day').format('YYYY-MM-DD'),
});

/** 目标达成率百分比 = value/target*100；无目标/数据缺失/非正样本时不展示（避免误导 0%） */
const reachPct = (value?: number | null, target?: number | null): number | null => {
  if (value == null || !target || Number.isNaN(value) || value <= 0) return null;
  return Math.round((value / target) * 100);
};

/**
 * 环比（较上期）delta 钩子：拉一次 /compare（当前窗口 vs 上一等长窗口），
 * 供 KPI 卡展示「环比」。失败/无对比数据时静默返回空，不阻断看板现有加载。
 */
function useMomDeltas(timeRange: TimeRange, refreshKey: number): Record<string, number | null> {
  const [deltas, setDeltas] = useState<Record<string, number | null>>({});
  const params = rangeToParams(timeRange);
  const prev = prevRange(timeRange);
  const key = `${params.start_date}-${params.end_date}-${prev.start}-${prev.end}-${refreshKey}`;
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await analyticsApi.getCompare({
          start_a: params.start_date,
          end_a: params.end_date,
          start_b: prev.start,
          end_b: prev.end,
        });
        if (!cancelled) {
          const data = res.data?.data || res.data;
          setDeltas(data?.delta ?? {});
        }
      } catch { /* 对比不可用时保持无环比 */ }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  return deltas;
}

// ==================== S6 · 看板业务阈值告警 ====================
// 阈值规则配置存储于后端 ops_config（category=dashboard_alerts，租户隔离），
// 与指标字典 metric_code 联动；空值/数据不足（--）时不触发越阈，避免误报。
interface AlertRule {
  metric_code: string;
  operator: 'lt' | 'lte' | 'gt' | 'gte';
  threshold: number;
  alert_level: 'warning' | 'critical';
  enabled?: boolean;
}
interface AlertViolation {
  rule: AlertRule;
  value: number;
}

const ALERT_OP_TEXT: Record<AlertRule['operator'], string> = {
  lt: '低于', lte: '不高于', gt: '高于', gte: '不低于',
};

/** 判断单条规则是否越阈；value 为空（--）或规则禁用时恒不越阈 */
function evalAlertRule(rule: AlertRule, value: number | null | undefined): boolean {
  if (!rule.enabled && rule.enabled !== undefined) return false;
  if (value == null || Number.isNaN(value)) return false;
  switch (rule.operator) {
    case 'lt': return value < rule.threshold;
    case 'lte': return value <= rule.threshold;
    case 'gt': return value > rule.threshold;
    case 'gte': return value >= rule.threshold;
    default: return false;
  }
}

/** 在 rules 中查找 metric_code 对应越阈规则；无命中或数据缺失返回 undefined */
function alertViolationFor(rules: AlertRule[], metricCode: string, value: number | null | undefined): AlertViolation | undefined {
  if (value == null || Number.isNaN(value)) return undefined;
  for (const rule of rules) {
    if (rule.metric_code !== metricCode) continue;
    if (evalAlertRule(rule, value)) return { rule, value };
  }
  return undefined;
}

/** 拉取看板业务阈值规则（租户隔离），失败静默返回 []（不误报） */
function useAlertConfig(timeRange: TimeRange): AlertRule[] {
  const [rules, setRules] = useState<AlertRule[]>([]);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await analyticsApi.getDashboardAlertConfig();
        if (!cancelled) setRules(res.data?.data?.rules || []);
      } catch { /* 配置不可用时不越阈 */ }
    })();
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeRange]);
  return rules;
}

/** 阈值展示数值：比率类（threshold<1）以百分比展示，计数类直接展示条数 */
const alertFmt = (rule: AlertRule, n: number): string =>
  rule.threshold < 1 ? `${(n * 100).toFixed(1)}%` : String(n);

/** 越阈标红提示条：置于对应 KPI 卡/卡片顶部，注明触发指标与阈值，并关联运维告警中心 */
const MetricAlertBanner: React.FC<{ violation?: AlertViolation }> = ({ violation }) => {
  if (!violation) return null;
  const { rule, value } = violation;
  const critical = rule.alert_level === 'critical';
  const color = critical ? '#dc2626' : '#d97706';
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8, padding: '4px 8px', borderRadius: 6,
      background: critical ? 'rgba(220,38,38,0.08)' : 'rgba(245,158,11,0.12)',
      border: `1px solid ${color}`, flexWrap: 'wrap',
    }}>
      <span style={{ color, fontSize: 12, fontWeight: 700 }}>{critical ? '严重越阈' : '越阈预警'}</span>
      <span style={{ fontSize: 12, color: 'var(--text-secondary,#5A5A6E)' }}>
        当前 {alertFmt(rule, value)} {ALERT_OP_TEXT[rule.operator]} 阈值 {alertFmt(rule, rule.threshold)}
      </span>
      <Link href="/ops/alerts" style={{ fontSize: 12, color: '#1890ff' }}>查看告警中心</Link>
    </div>
  );
};

/**
 * 运维告警中心状态入口：展示当前活跃告警数量并跳转 /ops/alerts，说明看板预警与 ops 告警中心的关系。
 * 依赖 opsApi.getAlertCenter（复用既有 ops 取数），失败静默显示 -。
 */
const OpsAlertsEntry: React.FC = () => {
  const total = useAlertsCount();
  return (
    <Tooltip title="看板 KPI 越阈属业务预警提示；基础设施/服务告警由运维告警中心负责，前后端 ops_config 阈值与告警中心相互关联。">
      <Link href="/ops/alerts">
        <Tag color={total && total > 0 ? 'red' : 'default'} style={{ cursor: 'pointer', marginRight: 0 }}>
          <AlertOutlined /> 告警中心{total != null ? ` ${total}` : ''}
        </Tag>
      </Link>
    </Tooltip>
  );
};

function useAlertsCount(): number | null {
  const [count, setCount] = useState<number | null>(null);
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const res = await opsApi.getAlertCenter();
        if (!cancelled) setCount(res.data?.data?.total ?? res.data?.data?.prometheus_alerts?.length ?? 0);
      } catch { if (!cancelled) setCount(-1); }
    })();
    return () => { cancelled = true; };
  }, []);
  return count === -1 ? null : count;
}

/**
 * 高保真 KPI 指标卡：对齐 analytics.html 的 .kpi-stat 设计
 * 结构 = 指标名/说明 + 数值(+单位) + 趋势变化(delta) + Sparkline
 */
const KpiStatCard: React.FC<{
  title: string;
  tip?: string;
  /** 指标字典 metric_code：传入后 tip（以及可选 unit/target）从 METRICS_REGISTRY 解析，缺失时回退到 tip */
  metricCode?: string;
  value: React.ReactNode;
  unit?: string;
  deltaPct?: number | null;
  deltaLabel?: string;
  /** 环比（较上期）delta 百分比：与现有 deltaPct（趋势首尾差）语义区分，独立展示 */
  mom?: number | null;
  momLabel?: string;
  /** 目标达成率百分比（value/target*100）；指标字典含 target 时由调用方计算传入 */
  targetPct?: number | null;
  targetName?: string;
  spark?: number[];
  color: string;
  onClick?: () => void;
  /** S6 越阈告警标红条（置于卡片顶部，关联运维告警中心） */
  alert?: React.ReactNode;
}> = ({ title, tip, metricCode, value, unit, deltaPct, deltaLabel, mom, momLabel, targetPct, targetName, spark, color, onClick, alert }) => {
  const uid = React.useId().replace(/[^a-zA-Z0-9]/g, '');
  // S9 权限可见性：带 metric_code 的 KPI 按角色过滤；被过滤项不渲染（返回 null），而非显示空值/0
  const cardRole = useAuthStore((s) => s.user?.role);
  if (metricCode && !isMetricVisible(metricCode, cardRole)) return null;
  // 口径统一：优先从指标字典渲染 tip/unit/target，缺失时回退到显式传入的 prop
  const dict = getMetric(metricCode);
  const displayTip = dict?.tip ?? tip;
  const displayUnit = unit != null ? unit : dict?.unit;
  const up = (deltaPct ?? 0) >= 0;
  // 派生数据口径说明：随 Tooltip 一起拼接展示，缺数据时不出现对应条目
  const tooltipNotes: string[] = [];
  if (deltaPct != null) tooltipNotes.push(`• 本周期 ${deltaPct}%：当前所选时段内「首末两点」的变化率，代表趋势方向`);
  if (mom != null) tooltipNotes.push(`• ${momLabel ?? '较上期'} ${mom}%：当前时段 与 上一同等长度时段 的整段环比`);
  if (targetPct != null) tooltipNotes.push(`• ${targetPct}% of ${targetName ?? '目标'}：当前值 ÷ 指标目标值(target) ×100%，≥100% 达标`);
  // 统一 KPI 卡最小高度：以有「较上期/of目标 + 趋势」数据的满高卡片为准固定，避免缺数据(渲染 '--')的瘦卡高度不一
  const KPI_CARD_MIN_HEIGHT = 172;
  const canSpark = spark && spark.length > 1;
  const sparkline = canSpark ? (() => {
    const w = 200, h = 36, pad = 3;
    const min = Math.min(...(spark as number[]));
    const max = Math.max(...(spark as number[]));
    const range = (max - min) || 1;
    const pts = (spark as number[]).map((v, i) => {
      const x = i === ((spark as number[]).length - 1) ? w : (i / ((spark as number[]).length - 1)) * w;
      const y = h - pad - ((v - min) / range) * (h - pad * 2);
      return [x, y] as const;
    });
    const line = pts.map((p, i) => `${i === 0 ? 'M' : 'L'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ');
    const area = `${line} L${w},${h} L0,${h} Z`;
    const lastPt = pts[pts.length - 1];
    return (
      <svg viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" style={{ width: '100%', height: 36, display: 'block', marginTop: 10 }}>
        <defs>
          <linearGradient id={`kpi-${uid}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={color} stopOpacity="0.22" />
            <stop offset="100%" stopColor={color} stopOpacity="0" />
          </linearGradient>
        </defs>
        <path d={area} fill={`url(#kpi-${uid})`} />
        <path d={line} fill="none" stroke={color} strokeWidth={1.6} strokeLinecap="round" strokeLinejoin="round" />
        <circle cx={lastPt[0]} cy={lastPt[1]} r={2.4} fill={color} />
      </svg>
    );
  })() : null;

  return (
    <Card
      style={{ boxShadow: 'var(--shadow-sm)', borderRadius: 'var(--radius-lg, 12)', cursor: onClick ? 'pointer' : 'default', minHeight: KPI_CARD_MIN_HEIGHT }}
      styles={{ body: { padding: '16px 18px 2px' } }}
      onClick={onClick}
      hoverable={!!onClick}
    >
      {alert}
      <div style={{ display: 'flex', alignItems: 'center', gap: 4, marginBottom: 2 }}>
        <span style={{ fontSize: 13, color: 'var(--text-secondary)' }}>{title}</span>
        {displayTip && (
          <Tooltip title={tooltipNotes.length ? <div>{displayTip}{tooltipNotes.map((n, i) => <div key={i} style={{ marginTop: 4 }}>{n}</div>)}</div> : displayTip}>
            <InfoCircleOutlined style={{ color: 'var(--text-tertiary)', fontSize: 12 }} />
          </Tooltip>
        )}
      </div>
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 2 }}>
        <span style={{ fontSize: 28, fontWeight: 700, lineHeight: 1.2, letterSpacing: '-0.02em', color: 'var(--text-primary)', fontVariantNumeric: 'tabular-nums' }}>
          {value}
        </span>
        {displayUnit && <span style={{ fontSize: 13, color: 'var(--text-tertiary)', marginLeft: 2 }}>{displayUnit}</span>}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 2, minHeight: 22 }}>
        {deltaPct != null ? (
          <span
            style={{
              display: 'inline-flex', alignItems: 'center', gap: 3,
              fontSize: 12, fontWeight: 600,
              color: up ? 'var(--status-success)' : 'var(--status-error)',
            }}
          >
            <span style={{ fontSize: 12 }}>{up ? '▲' : '▼'}</span>
            <span>{up ? '' : ''}{(deltaPct >= 0 ? '+' : '')}{deltaPct}%</span>
            <span style={{ color: 'var(--text-tertiary)', fontWeight: 400 }}>{deltaLabel ?? '较上月'}</span>
          </span>
        ) : (
          <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>{canSpark ? '趋势数据不足' : '暂无趋势数据'}</span>
        )}
      </div>
      {(mom != null || targetPct != null) && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginTop: 2, minHeight: 20, flexWrap: 'wrap' }}>
          {mom != null && (
            <Tag color={mom >= 0 ? 'green' : 'red'} style={{ marginRight: 0, fontWeight: 600 }}>
              {momLabel ?? '较上期'} {mom >= 0 ? '+' : ''}{mom}%
            </Tag>
          )}
          {targetPct != null && (
            <Tag color={targetPct >= 100 ? 'green' : 'gold'} style={{ marginRight: 0, fontWeight: 600 }}>
              {targetPct}% of {targetName ?? '目标'}
            </Tag>
          )}
        </div>
      )}
      {sparkline}
    </Card>
  );
};

/**
 * 排行列表（排名 + 名称 + 进度条 + 数量 + 分页）
 * 对齐设计稿「热门话题/关键词/排行」列表化展示
 */
const RankList: React.FC<{
  items: { name: string; value: number }[];
  color?: string;
  pageSize?: number;
  suffix?: string;
}> = ({ items, color = 'var(--accent-primary)', pageSize = 10, suffix = '' }) => {
  const [page, setPage] = useState(1);
  if (!items || items.length === 0) return <EmptyChart />;
  const max = Math.max(...items.map((i) => i.value), 1);
  const paged = items.slice((page - 1) * pageSize, page * pageSize);
  return (
    <div>
      {paged.map((it, idx) => {
        const rank = (page - 1) * pageSize + idx + 1;
        const pct = Math.round((it.value / max) * 100);
        return (
          <div key={it.name} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '8px 0', borderBottom: '1px solid var(--border-subtle, #F0EEE9)' }}>
            <span style={{ width: 24, fontSize: 13, fontWeight: 600, color: rank <= 3 ? 'var(--accent-primary, #2D3B5E)' : 'var(--text-tertiary, #8E8E9E)' }}>{rank}</span>
            <span title={it.name} style={{ flex: 1, minWidth: 0, fontSize: 13, color: 'var(--text-primary, #1A1A2E)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.name}</span>
            <div style={{ width: 120, height: 6, background: 'var(--bg-hover, #F0EFEB)', borderRadius: 999, overflow: 'hidden' }}>
              <div style={{ width: `${pct}%`, height: '100%', background: color, borderRadius: 999 }} />
            </div>
            <span style={{ width: 70, textAlign: 'right', fontSize: 12, color: 'var(--text-secondary, #5A5A6E)', fontVariantNumeric: 'tabular-nums' }}>{it.value}{suffix}</span>
          </div>
        );
      })}
      {items.length > pageSize && (
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginTop: 12 }}>
          <Pagination size="small" current={page} total={items.length} pageSize={pageSize} onChange={setPage} />
        </div>
      )}
    </div>
  );
};

/** 低质量案例列表（星级 + 问题 + 说明 + 标签 + 时间），对齐设计稿低质量案例 */
const LowQualityCases: React.FC<{ items: any[] }> = ({ items }) => {
  if (!items || items.length === 0) return <EmptyChart />;
  return (
    <div>
      {items.slice(0, 8).map((it: any, i: number) => {
        const star = Math.max(1, Math.min(5, it.rating || 1));
        return (
          <div key={it.feedback_id || it.key || i} style={{ padding: '10px 0', borderBottom: '1px solid var(--border-subtle, #F0EEE9)', display: 'flex', gap: 12 }}>
            <div style={{ flexShrink: 0, color: 'var(--status-warning)', fontSize: 12, lineHeight: '20px', letterSpacing: 1 }}>{'★'.repeat(star)}{'☆'.repeat(5 - star)}</div>
            <div style={{ flex: 1, minWidth: 0 }}>
              <div title={it.question} style={{ fontSize: 13, fontWeight: 500, color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.question || '(无问题)'}</div>
              <div style={{ marginTop: 2, fontSize: 12, color: 'var(--text-secondary)', display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{it.comment || it.correction || it.answer || '无反馈说明'}</div>
              <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', gap: 6 }}>
                <Tag color="red" style={{ marginRight: 0 }}>低质量</Tag>
                <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>{it.user_name || '-'} · {it.created_at ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(it.created_at)) : '-'}</span>
              </div>
            </div>
          </div>
        );
      })}
    </div>
  );
};

/** 活跃用户排行列表（头像 + 部门 + 活跃度进度条），对齐设计稿活跃排行 */
const ActiveUserRankList: React.FC<{ items: any[] }> = ({ items }) => {
  if (!items || items.length === 0) return <EmptyChart />;
  const max = Math.max(...items.map((i) => i.messages || 0), 1);
  const colors = ['#2D3B5E', '#2D6A6A', '#B7791F', '#2D4A7E', '#B91C1C'];
  return (
    <div>
      {items.slice(0, 10).map((it: any, i: number) => {
        const pct = Math.round(((it.messages || 0) / max) * 100);
        const char = (it.name || '?').charAt(0).toUpperCase();
        return (
          <div key={it.id || i} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '7px 0', borderBottom: '1px solid var(--border-subtle, #F0EEE9)' }}>
            <span style={{ width: 18, fontSize: 12, fontWeight: 600, color: i < 3 ? 'var(--accent-primary, #2D3B5E)' : 'var(--text-tertiary, #8E8E9E)' }}>{i + 1}</span>
            <span style={{ width: 26, height: 26, borderRadius: '50%', background: colors[i % colors.length], color: '#fff', fontSize: 12, fontWeight: 600, display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>{char}</span>
            <span title={it.name} style={{ flex: 1, minWidth: 0, fontSize: 13, color: 'var(--text-primary, #1A1A2E)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{it.name || '-'}</span>
            <span style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{it.department && it.department !== '-' ? it.department : ''}</span>
            <div style={{ width: 110, height: 6, background: 'var(--bg-hover, #F0EFEB)', borderRadius: 999, overflow: 'hidden' }}>
              <div style={{ width: `${pct}%`, height: '100%', background: 'var(--accent-primary, #2D3B5E)', borderRadius: 999 }} />
            </div>
            <span style={{ width: 60, textAlign: 'right', fontSize: 12, color: 'var(--text-secondary, #5A5A6E)', fontVariantNumeric: 'tabular-nums' }}>{it.messages || 0} 条</span>
          </div>
        );
      })}
    </div>
  );
};

/** 指标下钻 Modal */
const DrilldownModal: React.FC<{
  open: boolean;
  title: string;
  loading: boolean;
  columns: any[];
  data: any[];
  onClose: () => void;
}> = ({ open, title, loading, columns, data, onClose }) => {
  const tableColumns = columns.map((col: any) => {
    const base: any = {
      title: col.title,
      dataIndex: col.dataIndex,
      key: col.key,
      width: col.width,
      ellipsis: col.ellipsis,
    };
    if (col.render) {
      // 简单的 render 表达式支持（仅用于 is_helpful / rate 等简单场景）
      base.render = (_: any, record: any) => {
        try {
          const fn = new Function('record', `with(record) { return ${col.render}; }`);
          return fn(record);
        } catch {
          return record[col.dataIndex];
        }
      };
    }
    return base;
  });

  return (
    <Modal
      title={title}
      open={open}
      onCancel={onClose}
      footer={null}
      width={800}
      styles={{ body: { maxHeight: '60vh', overflow: 'auto' } }}
    >
      <Table
        columns={tableColumns}
        dataSource={data}
        rowKey={(r: any) => r.id || r.date || r.category || r.username || Math.random().toString()}
        size="small"
        loading={loading}
        pagination={data.length > 20 ? { pageSize: 20, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/20)}/${Math.ceil(total/20)} 页`, pageSizeOptions: ['10', '20', '50'], size: 'small' } : false}
        scroll={{ y: 400 }}
        locale={{ emptyText: <Empty description="暂无数据" /> }}
      />
    </Modal>
  );
};

/** 指标标题 + 说明 Tooltip 图标 */
const StatisticTitle: React.FC<{ title: string; tip: string }> = ({ title, tip }) => (
  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
    {title}
    <Tooltip title={tip}>
      <InfoCircleOutlined style={{ color: '#999', fontSize: 12 }} />
    </Tooltip>
  </div>
);

const WEEK_LABELS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

/** 使用时段热力图（7 × 24 网格）。设计稿「使用时段热力图」——CSS 网格着色，不依赖 Heatmap 图库 */
const UsageHeatmap: React.FC<{ data: Array<{ weekday: number; hour: number; count: number }> }> = ({ data }) => {
  if (!data || data.length === 0) return <EmptyChart />;
  const byKey = new Map(data.map((d) => [`${d.weekday}-${d.hour}`, d.count]));
  const max = Math.max(...data.map((d) => d.count), 1);
  const pct = (c: number) => Math.max(18, Math.min(100, Math.round((c / max) * 100)));
  const hours = Array.from({ length: 24 }, (_, h) => h);
  return (
    <div style={{ overflowX: 'auto' }}>
      <div style={{ minWidth: 720 }}>
        <div style={{ display: 'flex', marginBottom: 4, fontSize: 11, color: 'var(--text-tertiary)' }}>
          <div style={{ width: 40 }} />
          {hours.map((h) => (
            <div key={h} style={{ flex: 1, textAlign: 'center' }}>{h}:00</div>
          ))}
        </div>
        {WEEK_LABELS.map((label, wd) => (
          <div key={wd} style={{ display: 'flex', alignItems: 'center', marginBottom: 3 }}>
            <div style={{ width: 40, fontSize: 12, color: 'var(--text-secondary)', flexShrink: 0 }}>{label}</div>
            {hours.map((h) => {
              const c = byKey.get(`${wd}-${h}`) || 0;
              return (
                <Tooltip key={h} title={c > 0 ? `${label} ${h}:00 · ${c} 条` : `${label} ${h}:00 · 无消息`}>
                  <div
                    style={{
                      flex: 1,
                      height: 24,
                      marginRight: 2,
                      borderRadius: 3,
                      background: c > 0 ? `rgba(45, 59, 94, ${(pct(c) / 100).toFixed(2)})` : '#F1F1EF',
                      cursor: 'pointer',
                    }}
                  />
                </Tooltip>
              );
            })}
          </div>
        ))}
      </div>
    </div>
  );
};

// ==================== Tab 1: 知识库概览 ====================
const KnowledgeOverviewTab: React.FC<{ timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number; momDelta?: Record<string, number | null> }> = ({ timeRange, refreshKey, manualRefreshSeq, momDelta }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const alertRules = useAlertConfig(timeRange);
  const manualRefresh = useManualCacheRefresh(manualRefreshSeq);
  const forceParams = manualRefresh ? { refresh: 1 } : {};
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [knowledgeData, setKnowledgeData] = useState<any>(null);
  const [hotKnowledge, setHotKnowledge] = useState<{ name: string; value: number }[]>([]);
  const [extraData, setExtraData] = useState<any>(null);
  const [hitTrend, setHitTrend] = useState<number[]>([]);
  const [loading, setLoading] = useState(true);
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch { message.error('下钻数据加载失败'); } finally {
      setDrillLoading(false);
    }
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, kn, hot, extra, qt] = await Promise.all([
          analyticsApi.getOverview({ ...timeParams, ...forceParams }),
          analyticsApi.getKnowledge({ ...timeParams, ...forceParams }),
          analyticsApi.getHotKnowledge({ limit: 10, ...forceParams }),
          analyticsApi.getExtra({ ...timeParams, ...forceParams }),
          analyticsApi.getQualityTrend({ ...timeParams, ...forceParams }),
        ]);
        setOverview(ov.data.data);
        setKnowledgeData(kn.data.data);
        setHotKnowledge((hot.data.data?.items || []).map((it: any) => ({ name: it.title || '未知文档', value: it.ref_count || 0 })));
        setExtraData(extra.data?.data || null);
        setHitTrend((qt.data.data?.items || []).map((it: any) => Math.round((it.hit_rate || 0) * 100)));
      } catch { message.error('看板数据加载失败，请刷新重试'); } finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
    </div>
  );

  const typeDistribution = (knowledgeData?.type_distribution || []).map((t: any) => ({ type: t.type || '未知', count: t.count }));
  const statusDistribution = (knowledgeData?.status_distribution || []).map((s: any) => ({ name: s.status || '未知', value: s.count }));
  const dailyNew = knowledgeData?.daily_new || [];
  const dailyNewCounts = dailyNew.map((d: any) => d.count);
  // 修复：仅当 dailyNew 最后一条为今日时取其 count，否则今日新增为 0（避免误读昨日数据为今日）
  const todayStr = nowBeijing().format('YYYY-MM-DD');
  const todayNew = dailyNew.length > 0 && dailyNew[dailyNew.length - 1]?.date === todayStr
    ? dailyNew[dailyNew.length - 1]?.count || 0
    : 0;
  // 近6月知识增长：按 YYYY-MM 聚合 daily_new，并计算累计（对齐设计稿柱状+累计 tag）
  const monthlyNew = (() => {
    const m = new Map<string, number>();
    for (const d of dailyNew) {
      const k = String(d.date || '').slice(0, 7);
      if (k) m.set(k, (m.get(k) || 0) + (d.count || 0));
    }
    let cum = 0;
    return [...m.entries()].map(([month, count]) => { cum += count; return { month, count, cumulative: cum }; });
  })();
  const monthlyCum = monthlyNew.length > 0 ? monthlyNew[monthlyNew.length - 1].cumulative : 0;

  // 本月新增 / 较上月增长：取 monthlyNew 最近两月的 count（真实月环比）
  const thisMonthNew = monthlyNew.length > 0 ? monthlyNew[monthlyNew.length - 1].count : 0;
  const prevMonthNew = monthlyNew.length >= 2 ? monthlyNew[monthlyNew.length - 2].count : 0;
  const monthDeltaPct = prevMonthNew > 0 ? Math.round(((thisMonthNew - prevMonthNew) / prevMonthNew) * 1000) / 10 : null;
  // S6 · 检索命中率越阈判定（空值 -- 不触发）
  const hitViolation = alertViolationFor(alertRules, 'hit_rate', overview?.quality?.hit_rate != null ? overview.quality.hit_rate : null);

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <KpiStatCard
            title="知识总量"
            tip="知识库中所有知识条目总数，点击查看详情"
            value={(overview?.knowledge.total_items || 0).toLocaleString()}
            unit="条"
            spark={dailyNewCounts}
            deltaPct={trendDeltaPct(dailyNewCounts)}
            deltaLabel="本周期"
            color="var(--accent-primary)"
            onClick={() => handleDrilldown('knowledge_total', '知识总量明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="本月新增"
            tip="本自然月新增的知识条目数，较上月环比，点击查看详情"
            value={thisMonthNew.toLocaleString()}
            unit="条"
            spark={monthlyNew.map((m) => m.count)}
            deltaPct={monthDeltaPct}
            deltaLabel="较上月"
            color="var(--status-success)"
            onClick={() => handleDrilldown('knowledge_month_new', '本月新增明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="检索命中率"
            metricCode="hit_rate"
            value={overview?.quality?.hit_rate != null ? `${(overview.quality.hit_rate * 100).toFixed(1)}` : '--'}
            unit={overview?.quality?.hit_rate != null ? '%' : ''}
            spark={hitTrend}
            deltaPct={trendDeltaPct(hitTrend)}
            deltaLabel="本周期"
            mom={momDelta?.hit_rate != null ? Math.round(momDelta.hit_rate) : null}
            targetPct={reachPct(overview?.quality?.hit_rate, getMetric('hit_rate')?.target)}
            color="var(--accent-teal)"
            alert={hitViolation ? <MetricAlertBanner violation={hitViolation} /> : null}
            onClick={() => handleDrilldown('knowledge_hit_rate', '检索命中率明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="知识库数量"
            tip="系统中知识库总数，点击查看详情"
            value={(overview?.knowledge.total_bases || 0).toLocaleString()}
            unit="个"
            color="var(--status-info)"
            onClick={() => handleDrilldown('knowledge_total_bases', '知识库明细')}
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<StatisticTitle title="知识库条目分布" tip="各文档类型条目占比（饼图中心为条目总数）" />}>
            {typeDistribution.length > 0
              ? <Pie
                  data={typeDistribution}
                  angleField="count"
                  colorField="type"
                  height={300}
                  innerRadius={0.6}
                  statistic={{ title: false, content: { formatter: () => `${typeDistribution.reduce((s, t) => s + t.count, 0)} 条`, style: { fontSize: 18, fontWeight: 600, color: 'var(--text-primary)' } } }}
                  label={{ text: (d: any) => `${d.type} ${((d.count / typeDistribution.reduce((s, t) => s + t.count, 0)) * 100).toFixed(1)}%` }}
                />
              : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="知识类型构成" tip="按文档类型统计的条目构成（横向条形）" />}>
            {typeDistribution.length > 0
              ? <Bar data={typeDistribution} xField="count" yField="type" height={300} label={{ position: 'right' }} />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card
            title={<Space size={8}>
              <span>近6月知识增长</span>
              <Tag color="blue">累计 {monthlyCum.toLocaleString()} 条</Tag>
            </Space>}
          >
            {monthlyNew.length > 0
              ? <Column
                  data={monthlyNew.slice(-6).map((m) => ({ month: m.month, count: m.count }))}
                  xField="month"
                  yField="count"
                  height={300}
                  label={{ position: 'top' }}
                />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<StatisticTitle title="热门知识排行 TOP10" tip="被引用最多的高频知识文档 TOP10（按引用计数排序）" />}>
            <RankList items={hotKnowledge} pageSize={10} suffix=" 次" />
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="热门检索关键词 TOP10" tip="用户提问按意图分类聚合的高频关键词 TOP10" />}>
            <RankList items={(extraData?.search_keywords || []).map((k: any) => ({ name: k.keyword, value: k.count }))} pageSize={10} color="var(--accent-teal)" suffix=" 次" />
          </Card>
        </Col>
      </Row>

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
    </div>
  );
};

// ==================== Tab 2: 对话分析 ====================
const ChatAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number; momDelta?: Record<string, number | null> }> = ({ timeRange, refreshKey, manualRefreshSeq, momDelta }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const alertRules = useAlertConfig(timeRange);
  const manualRefresh = useManualCacheRefresh(manualRefreshSeq);
  const forceParams = manualRefresh ? { refresh: 1 } : {};
  const tabRole = useAuthStore((s) => s.user?.role);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [chatData, setChatData] = useState<any>(null);
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  const [missedQuestions, setMissedQuestions] = useState<any[]>([]);
  const [extraData, setExtraData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  // S7 · 满意度/质量趋势：per-metric 缓存 + 请求取消；已加载且未过期直接复用，手动刷新（refresh=1）绕过
  const qualityTrendMetric = useMetrics<{ items?: any[] }>({
    key: `quality_trend:${timeParams.start_date}:${timeParams.end_date}`,
    force: manualRefresh,
    fetcher: (signal) =>
      api.get('/analytics/quality/trend', { params: { ...timeParams, ...forceParams }, signal })
        .then((r) => r.data?.data),
  }, [timeParams.start_date, timeParams.end_date, manualRefresh, refreshKey]);
  const satisfactionTrend = (qualityTrendMetric.data?.items || []).map((it: any) => ({
    date: it.date,
    value: Math.round((it.satisfaction_rate || 0) * 100),
  }));
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch { message.error('下钻数据加载失败'); } finally {
      setDrillLoading(false);
    }
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ch, hq, mq, extra] = await Promise.all([
          analyticsApi.getOverview({ ...timeParams, ...forceParams }),
          analyticsApi.getChat({ ...timeParams, ...forceParams }),
          chatApi.getHotQuestions({ start_date: timeParams.start_date, end_date: timeParams.end_date, limit: 10 }),
          analyticsApi.getMissedQuestions({ ...timeParams, limit: 20, ...forceParams }),
          analyticsApi.getExtra({ ...timeParams, ...forceParams }),
        ]);
        setOverview(ov.data.data);
        setChatData(ch.data.data);
        setHotQuestions(hq.data.data?.items || []);
        setMissedQuestions((mq.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
        setExtraData(extra.data?.data || null);
      } catch { message.error('看板数据加载失败，请刷新重试'); } finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
          </Col>
        ))}
      </Row>
    </div>
  );

  const totalMessages = chatData?.total_messages || 0;
  const dailyAvg = days > 0 ? Math.round(totalMessages / days) : 0;
  const dailyMsgCounts: number[] = (chatData?.daily_messages || []).map((d: any) => d.count);
  // 对话趋势双线（总对话 vs 智能对话，对齐设计稿 C 区）
  const chatTrendSeries = [
    ...(chatData?.daily_messages || []).map((d: any) => ({ date: d.date, 类型: '总对话', value: d.count })),
    ...(chatData?.daily_ai_messages || []).map((d: any) => ({ date: d.date, 类型: '智能对话', value: d.count })),
  ];
  const chatTrendTotal = chatTrendSeries.filter((r) => r['类型'] === '总对话').reduce((s, r) => s + r.value, 0);
  const chatTrendAi = chatTrendSeries.filter((r) => r['类型'] === '智能对话').reduce((s, r) => s + r.value, 0);
  const chatTrendDelta = trendDeltaPct(dailyMsgCounts);
  // 对话趋势期间均值基准线（总对话日均值）
  const chatTotalPts = chatTrendSeries.filter((r) => r['类型'] === '总对话').length;
  const chatTrendMean = chatTotalPts > 0 ? Math.round(chatTrendTotal / chatTotalPts) : 0;
  const chatTrendAnnotations = chatTrendMean > 0 ? [{
    type: 'lineY' as const,
    data: [chatTrendMean],
    style: { stroke: '#F4B740', lineDash: [4, 4], lineWidth: 1.5 },
    label: { text: () => `期间均值 ${chatTrendMean}`, dx: 4, dy: -6 },
  }] : [];

  // 热门话题排行列表数据（优先 ask_count，无则按出现次数索引）
  const hotRankItems = hotQuestions.map((h: any, i: number) => ({
    name: h.question || '未知问题',
    value: h.ask_count || 0,
  }));

  // S6 · 未命中数越阈判定（以未命中 TOP 列表条数为准，空列表不触发）
  const missedViolation = alertViolationFor(alertRules, 'missed_count', missedQuestions.length);

  const missedColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '未命中问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '命中率', dataIndex: 'hit_rate', key: 'hit_rate', width: 90,
      render: (v: number) => v != null ? <span style={{ color: v >= 0.6 ? '#52c41a' : v >= 0.3 ? '#faad14' : '#ff4d4f' }}>{(v * 100).toFixed(0)}%</span> : '-' },
    { title: '出现次数', dataIndex: 'count', key: 'count', width: 90,
      render: (v: number) => <span style={{ color: v >= 5 ? '#ff4d4f' : v >= 2 ? '#faad14' : '#52c41a' }}>{v || 1}</span> },
    { title: '来源', dataIndex: 'source', key: 'source', width: 100,
      render: (s: string) => s ? <Tag color="blue">{s}</Tag> : '-' },
    { title: '最近出现', dataIndex: 'last_seen_at', key: 'last_seen_at', width: 150,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <KpiStatCard
            title="对话总量"
            tip="累计对话会话总数，点击查看详情"
            value={(overview?.chat.total_sessions || 0).toLocaleString()}
            unit="个"
            spark={dailyMsgCounts}
            deltaPct={trendDeltaPct(dailyMsgCounts)}
            deltaLabel="本周期"
            mom={momDelta?.chat_sessions != null ? Math.round(momDelta.chat_sessions) : null}
            color="var(--accent-primary)"
            onClick={() => handleDrilldown('chat_total_sessions', '对话会话明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="日均消息数"
            tip="时间范围内每日平均消息数，点击查看详情"
            value={dailyAvg.toLocaleString()}
            unit="条/日"
            spark={dailyMsgCounts}
            deltaPct={trendDeltaPct(dailyMsgCounts)}
            deltaLabel="本周期"
            mom={momDelta?.chat_messages != null ? Math.round(momDelta.chat_messages) : null}
            color="var(--status-success)"
            onClick={() => handleDrilldown('chat_daily_avg', '每日消息明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="平均轮次"
            tip="平均每会话消息数（总消息 / 会话数），点击查看详情"
            value={overview?.chat.avg_rounds != null ? overview.chat.avg_rounds : '--'}
            unit={overview?.chat.avg_rounds != null ? '轮' : ''}
            spark={dailyMsgCounts}
            deltaPct={trendDeltaPct(dailyMsgCounts)}
            deltaLabel="本周期"
            color="var(--accent-teal)"
            onClick={() => handleDrilldown('chat_avg_rounds', '会话轮次明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="满意度"
            metricCode="satisfaction_score"
            value={overview?.chat.avg_rating != null ? overview.chat.avg_rating.toFixed(1) : '--'}
            unit={overview?.chat.avg_rating != null ? '/5.0' : ''}
            spark={satisfactionTrend.map((x: any) => x.value)}
            deltaPct={trendDeltaPct(satisfactionTrend.map((x: any) => x.value))}
            deltaLabel="本周期"
            color="var(--status-success)"
            onClick={() => handleDrilldown('chat_satisfaction', '满意度明细')}
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card
            title={
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span>对话趋势</span>
                <span style={{ fontSize: 12, color: 'var(--text-tertiary)', fontWeight: 400 }}>近 {days} 天 · 总对话 vs 智能对话</span>
                <Tag color="success" style={{ marginLeft: 'auto', fontWeight: 600 }}>
                  日均 {chatTrendDelta >= 0 ? '+' : ''}{chatTrendDelta}%
                </Tag>
              </div>
            }
            extra={
              <Space size={16} style={{ fontSize: 13 }}>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D3B5E', marginRight: 6 }} />总对话 <b>{chatTrendTotal.toLocaleString()}</b></span>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D6A6A', marginRight: 6 }} />智能对话 <b>{chatTrendAi.toLocaleString()}</b></span>
              </Space>
            }
          >
            {chatTrendSeries.some((r) => r.value > 0)
              ? <Area data={chatTrendSeries} xField="date" yField="value" seriesField="类型" height={300} scale={{ color: { range: ['#2D3B5E', '#2D6A6A'] } }} shapeField="smooth" annotations={chatTrendAnnotations} />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          {isMetricVisible('satisfaction_score', tabRole) ? (
            <Card title={<StatisticTitle title="满意度趋势" tip="近 7 天有评分反馈的平均分（0-5 分制），数据点为每日均值" />}>
              {satisfactionTrend.length > 0 ? (
                <Line
                  data={satisfactionTrend}
                  xField="date"
                  yField="value"
                  height={300}
                  smooth
                  point={{ shapeField: 'circle', sizeField: 4 }}
                  label={{ text: 'value', style: { fontSize: 10, fill: 'var(--text-secondary)' }, transform: [{ type: 'overlapDodgeY' }] }}
                  scale={{ y: { domainMin: 0, domainMax: 100 } }}
                />
              ) : <EmptyChart />}
            </Card>
          ) : <Empty description="当前角色无权查看满意度趋势" />}
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<StatisticTitle title="对话来源分布" tip="按渠道维度统计：智能助手 / 技能调用 / Agent 执行 / 文件问答 / 其他" />}>
            {(extraData?.conversation_source || []).filter((s: any) => s.value > 0).length > 0
              ? <Pie
                  data={(extraData?.conversation_source || []).filter((s: any) => s.value > 0)}
                  angleField="value"
                  colorField="name"
                  height={300}
                  innerRadius={0.6}
                  statistic={{ title: false, content: { formatter: () => `${(extraData.conversation_source || []).reduce((s: number, x: any) => s + (x.value || 0), 0)} 条`, style: { fontSize: 18, fontWeight: 600, color: 'var(--text-primary)' } } }}
                  label={{ text: (d: any) => `${d.name} ${((d.value / (extraData.conversation_source || []).reduce((s: number, x: any) => s + (x.value || 0), 0)) * 100).toFixed(1)}%` }}
                />
              : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="对话时长分布" tip="按会话起止时间（created_at→updated_at）统计时长分桶" />}>
            {(extraData?.conversation_duration || []).length > 0
              ? <Column data={extraData.conversation_duration} xField="name" yField="count" height={300} label={{ position: 'top' }} />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<StatisticTitle title="热门话题 TOP10" tip="按提问频次聚合的热门话题排行，点击查看分类" />}>
            <RankList items={hotRankItems} pageSize={10} suffix=" 次" />
          </Card>
        </Col>
        <Col span={12}>
          {isMetricVisible('missed_count', tabRole) ? (
            <Card title={<span>未命中问题 TOP20 <Tag color="blue" style={{ fontWeight: 600 }}>共 {missedQuestions.length} 条</Tag></span>}>
              {missedViolation && <MetricAlertBanner violation={missedViolation} />}
              <Table
                dataSource={missedQuestions}
                columns={missedColumns}
                rowKey="key"
                size="small"
                pagination={false}
                scroll={{ y: 400 }}
                locale={{ emptyText: <Empty description="暂无数据" /> }}
              />
            </Card>
          ) : <Empty description="当前角色无权查看未命中明细" />}
        </Col>
      </Row>

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
    </div>
  );
};

// ==================== Tab 3: 质量分析 ====================
const QualityAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number; momDelta?: Record<string, number | null> }> = ({ timeRange, refreshKey, manualRefreshSeq, momDelta }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const alertRules = useAlertConfig(timeRange);
  const manualRefresh = useManualCacheRefresh(manualRefreshSeq);
  const forceParams = manualRefresh ? { refresh: 1 } : {};
  const tabRole = useAuthStore((s) => s.user?.role);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [qualityData, setQualityData] = useState<any>(null);
  // S7 · 质量趋势：per-metric 缓存 + 请求取消；已加载且未过期直接复用，手动刷新（refresh=1）绕过
  const qualityTrendMetric = useMetrics<{ items?: any[] }>({
    key: `quality_trend:${timeParams.start_date}:${timeParams.end_date}`,
    force: manualRefresh,
    fetcher: (signal) =>
      api.get('/analytics/quality/trend', { params: { ...timeParams, ...forceParams }, signal })
        .then((r) => r.data?.data),
  }, [timeParams.start_date, timeParams.end_date, manualRefresh, refreshKey]);
  const qualityTrend = qualityTrendMetric.data?.items || [];
  const [lowQualityDist, setLowQualityDist] = useState<{ type: string; count: number }[]>([]);
  const [ttftTop, setTtftTop] = useState<any[]>([]);
  const [negativeFeedback, setNegativeFeedback] = useState<any[]>([]);
  const [extraData, setExtraData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch { message.error('下钻数据加载失败'); } finally {
      setDrillLoading(false);
    }
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ql, lq, tt, nf, extra] = await Promise.all([
          analyticsApi.getOverview({ ...timeParams, ...forceParams }),
          analyticsApi.getQuality({ ...timeParams, ...forceParams }),
          analyticsApi.getLowQualityDist({ ...timeParams, ...forceParams }),
          analyticsApi.getTtftTop({ ...timeParams, limit: 20, ...forceParams }),
          analyticsApi.getNegativeFeedback({ ...timeParams, limit: 100, ...forceParams }),
          analyticsApi.getExtra({ ...timeParams, ...forceParams }),
        ]);
        setOverview(ov.data.data);
        setQualityData(ql.data.data);
        setLowQualityDist((lq.data.data?.items || []).map((it: any) => ({ type: `${it.rating}星`, count: it.count })));
        setTtftTop((tt.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
        setNegativeFeedback((nf.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
        setExtraData(extra.data?.data || null);
      } catch { message.error('看板数据加载失败，请刷新重试'); } finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  // 双趋势图共用一次 qualityTrend fetch
  const hitTrend = qualityTrend.map((it: any) => ({ date: it.date, value: Math.round((it.hit_rate || 0) * 100) }));
  const satisfactionTrend = qualityTrend.map((it: any) => ({ date: it.date, value: Math.round((it.satisfaction_rate || 0) * 100) }));
  // 质量三线趋势（准确率/采纳率/幻觉率，设计稿 C 区）
  const qualityTrendSeries = [
    ...qualityTrend.map((it: any) => ({ date: it.date, 指标: '检索准确率', value: Math.round((it.hit_rate || 0) * 100) })),
    ...qualityTrend.map((it: any) => ({ date: it.date, 指标: '回答采纳率', value: Math.round(((it.adoption_rate ?? it.hit_rate) || 0) * 100) })),
    ...qualityTrend.map((it: any) => ({ date: it.date, 指标: '幻觉率', value: Math.round((it.hallucination_rate || 0) * 100) })),
  ];
  const qualityTrendAvg = (key: string) => {
    const vals = qualityTrend.map((it: any) => it[key] != null ? it[key] * 100 : null).filter((v: any) => v != null) as number[];
    return vals.length ? Math.round(vals.reduce((s, v) => s + v, 0) / vals.length) : 0;
  };
  const qTavgAccuracy = qualityTrendAvg('hit_rate');
  const qTavgAdoption = qualityTrendAvg('adoption_rate');
  const qTavgHallucination = qualityTrendAvg('hallucination_rate');

  // 质量能力雷达图（5 维统一为 0-100）：优先使用后端 quality_radar（准确性/完整性/相关性/时效性/可读性），
  // 维度数据来源（后端 overview.quality）：准确性=accuracy_rate（采纳率，有帮助反馈占比）；
  // 完整性=feedback_coverage（有反馈的 assistant 占比）；相关性=hit_rate（有引用来源命中率）；
  // 时效性=时长映射（avg_latency）；可读性=satisfaction_rate（满意度代理）。每维独立，避免口径误读。
  // 后端未返回时回退到既有可解释映射
  const q = overview?.quality;
  const radarData = (q?.quality_radar && q.quality_radar.length === 5)
    ? q.quality_radar.map((r: any) => ({ dim: r.dim, value: Math.round(r.value || 0) }))
    : [
        // 回退映射（后端未返回 quality_radar 时兜底）：检索命中=hit_rate；回答采纳=adoption_rate(=accuracy_rate)；
        // 溯源覆盖=coverage_rate(=hit_rate 别名)；回答准确=accuracy_rate；满意度=satisfaction_score(0-5 折算)
        { dim: '检索命中', value: q?.hit_rate != null ? Math.round(q.hit_rate * 100) : 0 },
        { dim: '回答采纳', value: q?.adoption_rate != null ? Math.round(q.adoption_rate * 100) : 0 },
        { dim: '溯源覆盖', value: q?.coverage_rate != null ? Math.round(q.coverage_rate * 100) : 0 },
        { dim: '回答准确', value: q?.accuracy_rate != null ? Math.round(q.accuracy_rate * 100) : 0 },
        { dim: '满意度', value: q?.satisfaction_score != null ? Math.min(100, Math.round(q.satisfaction_score / 5 * 100)) : 0 },
      ];

  // S6 · 质量指标越阈判定（空值 -- 不触发）
  const hitsViolation = alertViolationFor(alertRules, 'hit_rate', q?.hit_rate != null ? q.hit_rate : null);
  const adoptionViolation = alertViolationFor(alertRules, 'adoption_rate', q?.adoption_rate != null ? q.adoption_rate : null);
  const feedbackViolation = alertViolationFor(alertRules, 'feedback_coverage', q?.feedback_coverage != null ? q.feedback_coverage : null);

  const ratingDistribution = (qualityData?.rating_distribution || []).map((r: any) => ({
    type: `${r.rating}星`,
    count: r.count,
  }));

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3, 4, 5].map(i => (
          <Col xs={24} sm={12} md={8} lg={6} xl={6} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
        </Col>
      </Row>
    </div>
  );

  const ttftColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '首token耗时', dataIndex: 'ttft_ms', key: 'ttft_ms', width: 120,
      render: (v: number) => <span style={{ color: v > 2000 ? '#ff4d4f' : v > 1000 ? '#faad14' : '#52c41a' }}>{v}ms</span>,
      sorter: (a: any, b: any) => b.ttft_ms - a.ttft_ms },
    { title: '检索耗时', dataIndex: 'rag_ms', key: 'rag_ms', width: 120,
      render: (v: number) => v != null
        ? <span style={{ color: v > 3000 ? '#ff4d4f' : v > 1500 ? '#faad14' : '#52c41a' }}>{v}ms</span>
        : '-',
      sorter: (a: any, b: any) => (b.rag_ms || 0) - (a.rag_ms || 0) },
    { title: '总耗时', dataIndex: 'latency_ms', key: 'latency_ms', width: 100, render: (v: number) => `${v}ms` },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  const negativeFeedbackColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '用户', dataIndex: 'user_name', key: 'user_name', width: 120, ellipsis: true },
    { title: '原问题', dataIndex: 'question', key: 'question', width: 200, ellipsis: true },
    { title: '回答摘要', dataIndex: 'answer', key: 'answer', width: 220, ellipsis: true,
      render: (v: string) => v ? (v.length > 60 ? v.slice(0, 60) + '…' : v) : '-' },
    { title: '反馈类型', key: 'feedback_type', width: 120,
      render: (_: any, r: any) => {
        const tags: any[] = [];
        if (r.is_helpful === false) tags.push(<Tag key="d" color="#B91C1C">点踩</Tag>);
        if (r.comment) tags.push(<Tag key="c" color="#B7791F">意见</Tag>);
        if (r.correction) tags.push(<Tag key="cr" color="purple">纠正</Tag>);
        return tags.length > 0 ? <Space size={4} wrap>{tags}</Space> : '-';
      } },
    { title: '反馈意见', dataIndex: 'comment', key: 'comment', ellipsis: true,
      render: (v: string, r: any) => v || r.correction || '-' },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <KpiStatCard
            title="检索命中率"
            metricCode="hit_rate"
            value={overview?.quality?.hit_rate != null ? `${(overview.quality.hit_rate * 100).toFixed(1)}` : '--'}
            unit={overview?.quality?.hit_rate != null ? '%' : ''}
            spark={qualityTrend.map((it: any) => Math.round((it.hit_rate || 0) * 100))}
            deltaPct={trendDeltaPct(qualityTrend.map((it: any) => Math.round((it.hit_rate || 0) * 100)))}
            deltaLabel="较上月"
            mom={momDelta?.hit_rate != null ? Math.round(momDelta.hit_rate) : null}
            targetPct={reachPct(overview?.quality?.hit_rate, getMetric('hit_rate')?.target)}
            color="var(--accent-teal)"
            alert={hitsViolation ? <MetricAlertBanner violation={hitsViolation} /> : null}
            onClick={() => handleDrilldown('quality_hit_rate', '检索命中率明细')}
          />
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <KpiStatCard
            title="回答采纳率"
            metricCode="adoption_rate"
            value={overview?.quality?.adoption_rate != null ? `${(overview.quality.adoption_rate * 100).toFixed(1)}` : '--'}
            unit={overview?.quality?.adoption_rate != null ? '%' : ''}
            spark={qualityTrend.map((it: any) => Math.round(((it.adoption_rate ?? it.hit_rate) || 0) * 100))}
            deltaPct={trendDeltaPct(qualityTrend.map((it: any) => Math.round(((it.adoption_rate ?? it.hit_rate) || 0) * 100)))}
            deltaLabel="较上月"
            mom={momDelta?.accuracy_rate != null ? Math.round(momDelta.accuracy_rate) : null}
            targetPct={reachPct(overview?.quality?.adoption_rate, getMetric('adoption_rate')?.target)}
            color="var(--status-success)"
            alert={adoptionViolation ? <MetricAlertBanner violation={adoptionViolation} /> : null}
            onClick={() => handleDrilldown('quality_adoption', '采纳率明细')}
          />
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <KpiStatCard
            title="反馈覆盖率"
            metricCode="feedback_coverage"
            value={overview?.quality?.feedback_coverage != null ? `${(overview.quality.feedback_coverage * 100).toFixed(1)}` : '--'}
            unit={overview?.quality?.feedback_coverage != null ? '%' : ''}
            alert={feedbackViolation ? <MetricAlertBanner violation={feedbackViolation} /> : null}
            color="var(--status-info)"
          />
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <KpiStatCard
            title="幻觉率"
            tip="LLM 输出缺乏来源命中的占比（1 - 检索命中率近似）"
            value={overview?.quality?.hallucination_rate != null ? `${(overview.quality.hallucination_rate * 100).toFixed(1)}` : '--'}
            unit={overview?.quality?.hallucination_rate != null ? '%' : ''}
            spark={qualityTrend.map((it: any) => Math.round((it.hallucination_rate || 0) * 100))}
            deltaPct={trendDeltaPct(qualityTrend.map((it: any) => Math.round((it.hallucination_rate || 0) * 100)))}
            deltaLabel="较上月"
            color="var(--status-error)"
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="质量能力雷达图（5 维）">
            <Radar data={radarData} xField="dim" yField="value" height={300} area={{ style: { fillOpacity: 0.1 } }} />
          </Card>
        </Col>
        <Col span={12}>
          <Card
            title={
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <span>质量趋势</span>
                <Tag color="success" style={{ marginLeft: 'auto', fontWeight: 600 }}>整体向好</Tag>
              </div>
            }
            extra={
              <Space size={14} style={{ fontSize: 13 }}>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D3B5E', marginRight: 5 }} />准确率 <b>{qTavgAccuracy}%</b></span>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D6A6A', marginRight: 5 }} />采纳率 <b>{qTavgAdoption}%</b></span>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#B91C1C', marginRight: 5 }} />幻觉率 <b>{qTavgHallucination}%</b></span>
              </Space>
            }
          >
            {qualityTrendSeries.some((r: any) => r.value > 0)
              ? <Area data={qualityTrendSeries} xField="date" yField="value" seriesField="指标" height={300} scale={{ color: { range: ['#2D3B5E', '#2D6A6A', '#B91C1C'] } }} shapeField="smooth" />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="低质量案例">
            <LowQualityCases items={negativeFeedback} />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="反馈评分分布">
            {ratingDistribution.length > 0 ? <Pie data={ratingDistribution} angleField="count" colorField="type" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title={<StatisticTitle title="知识库质量排名 TOP10" tip="依据来源命中的知识库，按质量分/检索率/采纳率排序" />}>
            {(extraData?.kb_quality_rank || []).length > 0 ? (
              <Table
                dataSource={(extraData.kb_quality_rank || []).map((r: any, i: number) => ({ ...r, key: String(i + 1) }))}
                rowKey="key"
                size="small"
                pagination={{ pageSize: 10, showSizeChanger: true, showQuickJumper: true, showTotal: (total: number) => `共 ${total} 条` }}
                scroll={{ y: 340 }}
                locale={{ emptyText: <Empty description="暂无数据" /> }}
                columns={[
                  { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
                  { title: '知识库', dataIndex: 'kb_name', key: 'kb_name', ellipsis: true },
                  { title: '质量分', dataIndex: 'quality_score', key: 'quality_score', width: 90,
                    render: (v: number) => v != null ? <b style={{ color: v >= 80 ? '#52c41a' : v >= 60 ? '#faad14' : '#ff4d4f' }}>{v}</b> : '-' },
                  { title: '检索率', dataIndex: 'retrieval_rate', key: 'retrieval_rate', width: 90,
                    render: (v: number) => v != null ? `${v}%` : '-' },
                  { title: '采纳率', dataIndex: 'adoption_rate', key: 'adoption_rate', width: 90,
                    render: (v: number) => v != null ? `${v}%` : '-' },
                  { title: '命中条目数', dataIndex: 'items', key: 'items', width: 100 },
                ]}
              />
            ) : (
              <EmptyChart />
            )}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="首token耗时 TOP20 问题排行">
            <Table
              dataSource={ttftTop}
              columns={ttftColumns}
              rowKey="key"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
              locale={{ emptyText: <Empty description="暂无首 token 耗时数据" /> }}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          {canAccess('confidential', tabRole) ? (
            <Card title={<StatisticTitle title="点踩反馈意见列表" tip="用户点踩按钮后提交的反馈意见，按时间倒序排列；含点踩、意见、纠正三类标签" />}>
              <Table
                dataSource={negativeFeedback}
                columns={negativeFeedbackColumns}
                rowKey="key"
                size="small"
                pagination={{ pageSize: 10, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`, pageSizeOptions: ['10', '20', '50'], size: 'small' }}
                scroll={{ x: 'max-content', y: 400 }}
                locale={{ emptyText: <Empty description="暂无点踩反馈意见" /> }}
              />
            </Card>
          ) : <Empty description="当前角色无权查看用户反馈明细" />}
        </Col>
      </Row>

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
    </div>
  );
};

// ==================== Tab 4: 用户分析 ====================
const UserAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number; manualRefreshSeq: number; momDelta?: Record<string, number | null> }> = ({ timeRange, refreshKey, manualRefreshSeq, momDelta }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const manualRefresh = useManualCacheRefresh(manualRefreshSeq);
  const forceParams = manualRefresh ? { refresh: 1 } : {};
  const tabRole = useAuthStore((s) => s.user?.role);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [usersData, setUsersData] = useState<any>(null);
  const [extraData, setExtraData] = useState<any>(null);
  // S7 · 新增用户趋势：per-metric 缓存 + 请求取消；已加载且未过期直接复用，手动刷新（refresh=1）绕过
  const newUserTrendMetric = useMetrics<{ items?: Array<{ date?: string; count?: number }> }>({
    key: `new_user_trend:${timeParams.start_date}:${timeParams.end_date}`,
    force: manualRefresh,
    fetcher: (signal) =>
      api.get('/analytics/users/new_trend', { params: { ...timeParams, ...forceParams }, signal })
        .then((r) => r.data?.data),
  }, [timeParams.start_date, timeParams.end_date, manualRefresh, refreshKey]);
  const newUserTrendArr = (newUserTrendMetric.data?.items || []).map((it: any) => it.count || 0);
  const newUsersCount = newUserTrendArr.reduce((sum: number, c: number) => sum + c, 0);
  // S4/M2：留存曲线（COHORT）+ 会话深度分布 + 活跃→提问→反馈漏斗
  const [retentionData, setRetentionData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch { message.error('下钻数据加载失败'); } finally {
      setDrillLoading(false);
    }
  };

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, us, extra, rt] = await Promise.all([
          analyticsApi.getOverview({ ...timeParams, ...forceParams }),
          analyticsApi.getUsers({ ...timeParams, ...forceParams }),
          analyticsApi.getExtra({ ...timeParams, ...forceParams }),
          analyticsApi.getUserRetention({ ...timeParams, ...forceParams }),
        ]);
        setOverview(ov.data.data);
        setUsersData(us.data.data);
        setExtraData(extra.data?.data || null);
        setRetentionData(rt.data?.data || null);
      } catch { message.error('看板数据加载失败，请刷新重试'); } finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
    </div>
  );

  const roleDistribution = (usersData?.role_distribution || []).map((r: any) => ({
    name: r.role || '未知',
    value: r.count,
  }));

  // DAU/MAU 活跃趋势（双折线，设计稿 C 区）
  const activeTrend = (usersData?.active_trend || []).map((d: any) => ({ date: d.date, dau: d.dau || 0, mau: d.mau || 0 }));
  const dauSeries = activeTrend.map((d) => d.dau);
  const activeTrendSeries = [
    ...activeTrend.map((d: any) => ({ date: d.date, 类型: 'DAU', value: d.dau })),
    ...activeTrend.map((d: any) => ({ date: d.date, 类型: 'MAU', value: d.mau })),
  ];
  // 活跃趋势期间均值基准线（DAU 日均值）
  const activeDauMean = dauSeries.length > 0 ? Math.round(dauSeries.reduce((s, v) => s + v, 0) / dauSeries.length) : 0;
  const activeTrendAnnotations = activeDauMean > 0 ? [{
    type: 'lineY' as const,
    data: [activeDauMean],
    style: { stroke: '#F4B740', lineDash: [4, 4], lineWidth: 1.5 },
    label: { text: () => `期间均值 ${activeDauMean}`, dx: 4, dy: -6 },
  }] : [];

  // S4/M2 派生数据：留存（COHORT）、会话深度、活跃→提问→反馈漏斗
  const retofls = retentionData?.retention || {};
  // 留存曲线（整体 D0/D1/D7/D30），仅取有值的点；无数据/不可测渲染 --
  const retentionCurve = (retofls.days || []).filter((d: any) => d.rate != null && d.quality !== 'na').map((d: any) => ({
    period: d.period, rate: +(d.rate * 100).toFixed(1),
  }));
  const retentionMean = retentionCurve.length > 0 ? Math.round(retentionCurve.reduce((s: number, d: any) => s + d.rate, 0) / retentionCurve.length) : 0;
  const retentionAnnotations = retentionMean > 0 ? [{
    type: 'lineY' as const,
    data: [retentionMean],
    style: { stroke: '#8A8FA3', lineDash: [4, 4], lineWidth: 1},
    label: { text: () => `平均 ${retentionMean}%`, dx: 4, dy: -6 },
  }] : [];
  const retentionCohorts = (retofls.cohorts || []).map((c: any, i: number) => ({ ...c, key: String(i) }));
  // 会话深度 mini 图（占比）
  const depthItems = (retentionData?.session_depth || []).map((d: any) => ({
    label: d.label, count: d.count, pct: d.pct,
  }));
  const depthTotal = depthItems.reduce((s: number, d: any) => s + d.count, 0);
  // 漏斗：活跃→提问→反馈（保留转换率与样式）
  const funnelItems = (retentionData?.funnel || []).map((f: any) => ({ stage: f.stage, count: f.count }));
  const funnelBase = funnelItems[0]?.count || 0;

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <KpiStatCard
            title="用户总数"
            tip="系统注册用户总数，点击查看详情"
            value={(overview?.users.total_users || 0).toLocaleString()}
            unit="人"
            color="var(--accent-primary)"
            onClick={() => handleDrilldown('users_total', '用户总数明细')}
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="日活 DAU"
            tip="每日活跃用户数（截至当前 1 天窗口去重）"
            value={overview?.users.dau != null ? overview.users.dau.toLocaleString() : '--'}
            unit={overview?.users.dau != null ? '人' : ''}
            spark={dauSeries}
            deltaPct={trendDeltaPct(dauSeries)}
            deltaLabel="较昨日"
            mom={momDelta?.active_users != null ? Math.round(momDelta.active_users) : null}
            color="var(--accent-primary)"
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="周活 WAU"
            tip="每周活跃用户数（截至当前 7 天窗口去重）"
            value={overview?.users.wau != null ? overview.users.wau.toLocaleString() : '--'}
            unit={overview?.users.wau != null ? '人' : ''}
            color="var(--status-success)"
          />
        </Col>
        <Col span={6}>
          <KpiStatCard
            title="月活 MAU"
            tip="每月活跃用户数（截至当前 30 天窗口去重）"
            value={overview?.users.mau != null ? overview.users.mau.toLocaleString() : '--'}
            unit={overview?.users.mau != null ? '人' : ''}
            color="var(--accent-teal)"
          />
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="用户角色分布">
            {roleDistribution.length > 0 ? (
              <Pie
                data={roleDistribution}
                angleField="value"
                colorField="name"
                height={300}
                innerRadius={0.6}
                statistic={{ title: false, content: { formatter: () => `${roleDistribution.reduce((s, r) => s + r.value, 0)} 人`, style: { fontSize: 18, fontWeight: 600, color: 'var(--text-primary)' } } }}
                label={{ text: (d: any) => `${d.name} ${((d.value / roleDistribution.reduce((s, r) => s + r.value, 0)) * 100).toFixed(1)}%` }}
              />
            ) : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card
            title={<div style={{ display: 'flex', alignItems: 'center', gap: 8 }}><span>活跃趋势</span><span style={{ fontSize: 12, color: 'var(--text-tertiary)', fontWeight: 400 }}>近 {days} 天 DAU vs MAU</span></div>}
            extra={
              <Space size={14} style={{ fontSize: 13 }}>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D3B5E', marginRight: 5 }} />DAU <b>{activeTrend.reduce((s, d) => s + d.dau, 0).toLocaleString()}</b></span>
                <span><span style={{ display: 'inline-block', width: 8, height: 8, borderRadius: '50%', background: '#2D6A6A', marginRight: 5 }} />MAU <b>{activeTrend.reduce((s, d) => s + d.mau, 0).toLocaleString()}</b></span>
              </Space>
            }
          >
            {activeTrendSeries.some((r: any) => r.value > 0)
              ? <Area data={activeTrendSeries} xField="date" yField="value" seriesField="类型" height={300} scale={{ color: { range: ['#2D3B5E', '#2D6A6A'] } }} shapeField="smooth" annotations={activeTrendAnnotations} />
              : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      {/* S4/M2：留存曲线（COHORT）+ 会话深度分布 mini 图 + 活跃→提问→反馈漏斗 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card
            title={<StatisticTitle title="留存曲线（COHORT）" tip="按首次出现日期（cohort）归一，回访 D0/D1/D7/D30 留存率。D0=100%；D1/D7/D30 仅对窗口内已回访满该天数的 cohort 计算，未满显示 --。数据由看板聊天会话派生，非审计日志保留配置。" />}
            extra={retentionCurve.length > 0 ? <Space size={12} style={{ fontSize: 13 }}>{retentionCurve.filter((r: any) => r.period !== 'D0').map((r: any) => <span key={r.period}>{r.period} <b>{r.rate}%</b></span>)}</Space> : null}
          >
            {retentionCurve.length > 0
              ? <Line data={retentionCurve} xField="period" yField="rate" height={260} smooth shapeField="smooth" annotations={retentionAnnotations} axis={{ y: { labelFormatter: (v: any) => `${v}%` } }} />
              : <EmptyChart text="留存数据不足" />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="Cohort 留存矩阵" tip="每行一个 cohort（首次出现所在周）；D1/D7/D30 未到期的 cohort 对应单元格显示 --，不渲染误导性 0。" />}>
            {retentionCohorts.length > 0 ? (
              <Table
                dataSource={retentionCohorts}
                rowKey="key"
                size="small"
                pagination={false}
                scroll={{ y: 260 }}
                locale={{ emptyText: <Empty description="暂无数据" /> }}
                columns={[
                  { title: 'Cohort 周', dataIndex: 'cohort', key: 'cohort', width: 110 },
                  { title: '用户数', dataIndex: 'users', key: 'users', width: 84 },
                  { title: 'D0', dataIndex: 'd0', key: 'd0', render: () => '100%' },
                  { title: 'D1', dataIndex: 'd1', key: 'd1', align: 'center', render: (v: number | null) => v == null ? '--' : `${(v * 100).toFixed(0)}%` },
                  { title: 'D7', dataIndex: 'd7', key: 'd7', align: 'center', render: (v: number | null) => v == null ? '--' : `${(v * 100).toFixed(0)}%` },
                  { title: 'D30', dataIndex: 'd30', key: 'd30', align: 'center', render: (v: number | null) => v == null ? '--' : `${(v * 100).toFixed(0)}%` },
                ]}
              />
            ) : <EmptyChart text="暂无 cohort 数据" />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title={<StatisticTitle title="会话深度分布" tip="按单会话内消息数分桶的会话量占比（1轮 / 2-5轮 / 6-10轮 / 10+轮），反映对话交互深度。" />}>
            {depthItems.length > 0 ? (
              <Bar data={depthItems} xField="label" yField="pct" height={260} label={{ text: (d: any) => `${d.pct}%` }} axis={{ y: { labelFormatter: (v: any) => `${v}%` } }} />
            ) : <EmptyChart text="本周期暂无会话深度数据" />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="用户行为漏斗" tip="活跃用户（所选窗口内有消息）→ 提问用户（发送过 user 消息）→ 反馈用户（提交过反馈）的逐级转化率。" />}>
            {funnelBase > 0 ? (
              <div style={{ padding: '8px 12px', display: 'flex', flexDirection: 'column', gap: 20 }}>
                {funnelItems.map((f: any, i: number) => {
                  const pct = funnelBase > 0 ? Math.round((f.count / funnelBase) * 100) : 0;
                  const conv = i > 0 && funnelItems[i - 1].count > 0 ? `${((f.count / funnelItems[i - 1].count) * 100).toFixed(1)}%` : null;
                  return (
                    <div key={f.stage}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6, fontSize: 13 }}>
                        <Text type="secondary">{f.stage}</Text>
                        <Space size={10}>
                          <b>{f.count.toLocaleString()}</b>{i > 0 && conv ? <Text type="secondary" style={{ fontSize: 12 }}>较上段 {conv}</Text> : null}
                        </Space>
                      </div>
                      <Progress percent={pct} showInfo={false} strokeColor={i === 0 ? 'var(--accent-primary)' : i === 1 ? 'var(--status-success)' : 'var(--accent-teal)'} />
                    </div>
                  );
                })}
              </div>
            ) : <EmptyChart text="活跃用户暂无数据" />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          {canAccess('confidential', tabRole) ? (
            <Card title={<StatisticTitle title="活跃用户排行 TOP10" tip="按消息量统计的最活跃用户（头像+活跃度进度条）" />}>
              <ActiveUserRankList items={extraData?.active_users || []} />
            </Card>
          ) : <Empty description="当前角色无权查看用户级明细" />}
        </Col>
        <Col span={12}>
          <Card title={<StatisticTitle title="使用时段热力图" tip="周一~周日 × 0~23 点 的对话消息量分布" />}>
            <UsageHeatmap data={extraData?.activity_heatmap || []} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          {canAccess('confidential', tabRole) ? (
            <Card title={<StatisticTitle title="活跃用户排名 TOP10" tip="按消息量统计最活跃的用户排行（含部门与活跃度）" />}>
              {(extraData?.active_users || []).length > 0 ? (
                <Table
                  dataSource={(extraData.active_users || []).map((r: any, i: number) => ({ ...r, key: String(i + 1) }))}
                  rowKey="key"
                  size="small"
                  pagination={{ pageSize: 10, showSizeChanger: true, showQuickJumper: true, showTotal: (total: number) => `共 ${total} 条` }}
                  scroll={{ y: 340 }}
                  locale={{ emptyText: <Empty description="暂无数据" /> }}
                  columns={[
                    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
                    { title: '用户', dataIndex: 'name', key: 'name', ellipsis: true },
                    { title: '部门', dataIndex: 'department', key: 'department', width: 120, render: (v: string) => v || '-' },
                    { title: '会话数', dataIndex: 'sessions', key: 'sessions', width: 100 },
                    { title: '消息数', dataIndex: 'messages', key: 'messages', width: 100, sorter: (a: any, b: any) => b.messages - a.messages },
                    { title: '活跃度', dataIndex: 'activity', key: 'activity', width: 140,
                      render: (v: number) => v != null ? <Progress percent={v} size="small" /> : '-' },
                  ]}
                />
              ) : (
                <EmptyChart />
              )}
            </Card>
          ) : <Empty description="当前角色无权查看用户级明细" />}
        </Col>
      </Row>

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
    </div>
  );
};

// ==================== 主页面 ====================
// 数据看板（运营中心 hub 内嵌 Tab）：既有的多维度分析看板整体迁为「数据看板」槽，
// 保留全部深链 `?tab=knowledge|chat|quality|user|custom` 兼容（见 AnalyticsHub 外层 ?tab=demo）。
function AnalyticsDashboard() {
  const authUser = useAuthStore((s) => s.user);
  // 非超管且无租户：后端 analytics 查询返回空集，给出明确提示而非"静默无数据"
  const noTenantScope = !!authUser && authUser.role !== 'super_admin' && !authUser.tenant_id;
  const [timeRange, setTimeRange] = useState<TimeRange>([dayjs().subtract(6, 'day'), dayjs()]);
  const [refreshKey, setRefreshKey] = useState(0);
  const [lastUpdate, setLastUpdate] = useState<Dayjs>(dayjs());
  // 环比（较上期）delta：页级拉一次 /compare，供各业务 Tab 的 KPI 卡复用
  const momDelta = useMomDeltas(timeRange, refreshKey);
  // 手动刷新序号：仅由「刷新」按钮递增，用于旁路后端缓存；30s 自动轮询不递增
  const [manualRefreshSeq, setManualRefreshSeq] = useState(0);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [activeTabKey, setActiveTabKey] = useState(() => {
    // 支持 ?tab=xxx 直达指定页签（如运维面板跳转 ?tab=custom）
    if (typeof window !== 'undefined') {
      const t = new URLSearchParams(window.location.search).get('tab');
      if (t && ['knowledge', 'chat', 'quality', 'user', 'custom'].includes(t)) return t;
    }
    return 'knowledge';
  });
  const fullscreenRef = React.useRef<HTMLDivElement>(null);
  // tabKeys 必须在使用它的 useState 初始化器之前声明，避免 TDZ 错误
  const tabKeys = ['knowledge', 'chat', 'quality', 'user', 'custom'];
  // 可定制看板
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [visibleTabs, setVisibleTabs] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem('analytics_visible_tabs');
      return saved ? JSON.parse(saved) : tabKeys;
    } catch { return tabKeys; }
  });
  const [tabOrder, setTabOrder] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem('analytics_tab_order');
      return saved ? JSON.parse(saved) : tabKeys;
    } catch { return tabKeys; }
  });

  const saveCustomization = (tabs: string[], order: string[]) => {
    setVisibleTabs(tabs);
    setTabOrder(order);
    localStorage.setItem('analytics_visible_tabs', JSON.stringify(tabs));
    localStorage.setItem('analytics_tab_order', JSON.stringify(order));
    message.success('看板布局已保存');
    setCustomizeOpen(false);
  };

  // 当隐藏当前激活的 tab 时，自动切换到第一个可见 tab
  useEffect(() => {
    if (!visibleTabs.includes(activeTabKey)) {
      setActiveTabKey(visibleTabs[0] || 'knowledge');
    }
  }, [visibleTabs, activeTabKey]);

  // 大屏模式自动轮播
  useEffect(() => {
    if (!isFullscreen) return;
    const timer = setInterval(() => {
      setActiveTabKey((prev) => {
        const idx = tabKeys.indexOf(prev);
        return tabKeys[(idx + 1) % tabKeys.length];
      });
    }, 15000);
    return () => clearInterval(timer);
  }, [isFullscreen]);

  // 进入/退出全屏
  const toggleFullscreen = async () => {
    if (!isFullscreen) {
      try {
        if (fullscreenRef.current?.requestFullscreen) {
          await fullscreenRef.current.requestFullscreen();
        }
      } catch {}
      setIsFullscreen(true);
    } else {
      try {
        if (document.fullscreenElement && document.exitFullscreen) {
          await document.exitFullscreen();
        }
      } catch {}
      setIsFullscreen(false);
    }
  };

  // 监听全屏退出事件
  useEffect(() => {
    const handleChange = () => {
      if (!document.fullscreenElement) {
        setIsFullscreen(false);
      }
    };
    document.addEventListener('fullscreenchange', handleChange);
    return () => document.removeEventListener('fullscreenchange', handleChange);
  }, []);

  // 手动刷新
  const handleRefresh = () => {
    setRefreshKey(k => k + 1);
    setManualRefreshSeq(s => s + 1); // 触发旁路缓存，强制拉取最新数据
    setLastUpdate(dayjs());
  };

  // v2 运营周报导出抽屉
  const [reportOpen, setReportOpen] = useState(false);
  const [reportType, setReportType] = useState('weekly');
  const [reportFormat, setReportFormat] = useState('docx');
  const [reportGenerating, setReportGenerating] = useState(false);
  const [reports, setReports] = useState<any[]>([]);
  // v2 增强：数据范围多选 / 模板选择 / 包含内容勾选
  const [reportScope, setReportScope] = useState<string[]>(['knowledge', 'chat', 'quality', 'user']);
  const [reportTemplate, setReportTemplate] = useState('standard');
  const [reportInclude, setReportInclude] = useState<string[]>(['kpi', 'charts', 'top', 'detail']);

  const loadReports = async () => {
    try {
      const res = await analyticsApi.listReports({ page: 1, page_size: 10 });
      setReports(res.data?.data?.items || []);
    } catch { /* 静默 */ }
  };

  const openReportDrawer = () => {
    setReportOpen(true);
    loadReports();
  };

  const handleGenerateReport = async () => {
    setReportGenerating(true);
    try {
      const res = await analyticsApi.generateReport({
        report_type: reportType,
        start_date: timeRange[0].format('YYYY-MM-DD'),
        end_date: timeRange[1].format('YYYY-MM-DD'),
        format: reportFormat,
        template_name: reportTemplate,
        scope: reportScope.join(','),
        include: reportInclude.join(','),
      });
      message.success('周报生成任务已提交，正在生成...');
      // 轮询状态
      const rid = res.data?.data?.report_id;
      if (rid) {
        setTimeout(async () => {
          await loadReports();
          message.success('周报已生成，可下载');
        }, 3000);
      }
    } catch {
      message.error('周报生成失败');
    } finally {
      setReportGenerating(false);
    }
  };

  const handleDownloadReport = async (reportId: string, format: string) => {
    try {
      const res = await analyticsApi.downloadReport(reportId);
      const blob = new Blob([res.data]);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `weekly_report_${reportId.slice(0, 8)}.${format}`;
      a.click();
      window.URL.revokeObjectURL(url);
    } catch {
      message.error('下载失败');
    }
  };

  // 30 秒自动轮询刷新
  useEffect(() => {
    const timer = setInterval(() => {
      setRefreshKey(k => k + 1);
      setLastUpdate(dayjs());
    }, 30000);
    return () => clearInterval(timer);
  }, []);

  const items = [
    { key: 'knowledge', label: '知识分析', children: <KnowledgeOverviewTab timeRange={timeRange} refreshKey={refreshKey} manualRefreshSeq={manualRefreshSeq} momDelta={momDelta} /> },
    { key: 'chat', label: '对话分析', children: <ChatAnalysisTab timeRange={timeRange} refreshKey={refreshKey} manualRefreshSeq={manualRefreshSeq} momDelta={momDelta} /> },
    { key: 'quality', label: '质量评估', children: <QualityAnalysisTab timeRange={timeRange} refreshKey={refreshKey} manualRefreshSeq={manualRefreshSeq} momDelta={momDelta} /> },
    { key: 'user', label: '用户活跃', children: <UserAnalysisTab timeRange={timeRange} refreshKey={refreshKey} manualRefreshSeq={manualRefreshSeq} momDelta={momDelta} /> },
    { key: 'custom', label: '自定义看板', children: <CustomDashboardTab timeRange={timeRange} refreshKey={refreshKey} manualRefreshSeq={manualRefreshSeq} /> },
  ];

  // 时段对比
  const [compareMode, setCompareMode] = useState(false);
  const [compareRange, setCompareRange] = useState<TimeRange>([dayjs().subtract(13, 'day'), dayjs().subtract(7, 'day')]);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareResult, setCompareResult] = useState<any>(null);
  const [compareModalOpen, setCompareModalOpen] = useState(false);

  const handleCompare = async () => {
    setCompareLoading(true);
    try {
      const res = await analyticsApi.getCompare({
        start_a: timeRange[0].format('YYYY-MM-DD'),
        end_a: timeRange[1].format('YYYY-MM-DD'),
        start_b: compareRange[0].format('YYYY-MM-DD'),
        end_b: compareRange[1].format('YYYY-MM-DD'),
      });
      setCompareResult(res.data?.data || res.data);
      setCompareModalOpen(true);
    } catch {
      message.error('对比分析失败');
    } finally {
      setCompareLoading(false);
    }
  };

  const renderDelta = (delta: number, isInverse = false) => {
    if (delta === 0) return <Tag style={{ borderRadius: 10 }}>0%</Tag>;
    const positive = delta > 0;
    const isGood = isInverse ? !positive : positive;
    const color = isGood ? 'green' : 'red';
    const arrow = positive ? '↑' : '↓';
    return <Tag color={color} style={{ borderRadius: 10 }}>{arrow} {Math.abs(delta)}%</Tag>;
  };

  const compareColumns = [
    { title: '指标', dataIndex: 'metric', key: 'metric', width: 160 },
    {
      title: '时段 A',
      dataIndex: 'value_a',
      key: 'value_a',
      width: 140,
      render: (v: any) => <Text strong>{v}</Text>,
    },
    {
      title: '时段 B',
      dataIndex: 'value_b',
      key: 'value_b',
      width: 140,
      render: (v: any) => <Text>{v}</Text>,
    },
    {
      title: '变化',
      dataIndex: 'delta',
      key: 'delta',
      width: 100,
      render: (v: number, r: any) => renderDelta(v, r.inverse),
    },
  ];

  const buildCompareData = (result: any) => {
    if (!result) return [];
    const a = result.period_a?.stats || {};
    const b = result.period_b?.stats || {};
    const d = result.delta || {};
    return [
      { metric: '知识新增', value_a: a.kb_new, value_b: b.kb_new, delta: d.kb_new },
      { metric: '知识总量', value_a: a.kb_total, value_b: b.kb_total, delta: d.kb_new },
      { metric: '会话数', value_a: a.chat_sessions, value_b: b.chat_sessions, delta: d.chat_sessions },
      { metric: '消息数', value_a: a.chat_messages, value_b: b.chat_messages, delta: d.chat_messages },
      { metric: '平均响应时间(ms)', value_a: a.chat_avg_resp_ms, value_b: b.chat_avg_resp_ms, delta: d.chat_avg_resp_ms, inverse: true },
      { metric: '检索命中率(%)', value_a: a.hit_rate, value_b: b.hit_rate, delta: d.hit_rate },
      { metric: '满意度(%)', value_a: a.satisfaction_rate, value_b: b.satisfaction_rate, delta: d.satisfaction_rate },
      { metric: '准确率(%)', value_a: a.accuracy_rate, value_b: b.accuracy_rate, delta: d.accuracy_rate },
      { metric: '活跃用户', value_a: a.active_users, value_b: b.active_users, delta: d.active_users },
      { metric: '新增用户', value_a: a.new_users, value_b: b.new_users, delta: d.new_users },
    ];
  };

  const refreshTip = `最后更新: ${lastUpdate.format('YYYY-MM-DD HH:mm:ss')}\n点击立即刷新\n（每 30 秒自动刷新）`;

  const datePresets: { label: string; value: [Dayjs, Dayjs] }[] = [
              { label: '今天', value: [dayjs(), dayjs()] },
              { label: '近7天', value: [dayjs().subtract(6, 'day'), dayjs()] },
              { label: '近30天', value: [dayjs().subtract(29, 'day'), dayjs()] },
              { label: '近90天', value: [dayjs().subtract(89, 'day'), dayjs()] },
            ];

  return (
    <div ref={fullscreenRef} style={isFullscreen ? { background: '#0a0e27', minHeight: '100vh', padding: 24 } : {}}>
      {!isFullscreen && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 16, flexWrap: 'nowrap' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0, whiteSpace: 'nowrap' }}>
            <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>数据看板</h1>
            <Tooltip title={refreshTip}>
              <Button icon={<ReloadOutlined />} onClick={handleRefresh} size="small">刷新</Button>
            </Tooltip>
            <OpsAlertsEntry />
            <Button
              icon={<FileTextOutlined />}
              onClick={openReportDrawer}
              size="small"
              type="primary"
              ghost
            >
              生成周报
            </Button>
            <Switch
              checked={compareMode}
              onChange={setCompareMode}
              checkedChildren="对比"
              unCheckedChildren="对比"
              size="small"
            />
            {compareMode && (
              <Button
                type="primary"
                size="small"
                onClick={handleCompare}
                loading={compareLoading}
              >
                开始对比
              </Button>
            )}
            <Button
              icon={<FullscreenOutlined />}
              size="small"
              onClick={toggleFullscreen}
              type="dashed"
            >
              大屏模式
            </Button>
            <Button
              icon={<SettingOutlined />}
              size="small"
              onClick={() => setCustomizeOpen(true)}
              type="dashed"
            >
              自定义
            </Button>
          </div>
          <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexShrink: 1, minWidth: 0, whiteSpace: 'nowrap' }}>
            {compareMode && (
              <>
                <Text type="secondary" style={{ fontSize: 12 }}>时段B:</Text>
                <RangePicker
                  value={compareRange}
                  onChange={(dates) => {
                    if (dates && dates[0] && dates[1]) {
                      setCompareRange([dates[0], dates[1]]);
                    }
                  }}
                  size="small"
                  allowClear={false}
                  style={{ width: 218 }}
                />
              </>
            )}
            <Text type="secondary" style={{ fontSize: 12 }}>{compareMode ? '时段A:' : ''}</Text>
            <RangePicker
              value={timeRange}
              onChange={(dates) => {
                if (dates && dates[0] && dates[1]) {
                  setTimeRange([dates[0], dates[1]]);
                }
              }}
              presets={datePresets}
              allowClear={false}
              size="small"
              style={{ width: 230 }}
            />
          </div>
        </div>
      )}
      {isFullscreen && (
        <div style={{
          display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          marginBottom: 16, padding: '0 4px',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
            <Text strong style={{ color: '#fff', fontSize: 24 }}>数据大屏</Text>
            <Tag color="blue" style={{ borderRadius: 10 }}>自动轮播中 · 15秒/页</Tag>
            <Text style={{ color: 'rgba(255,255,255,0.6)', fontSize: 13 }}>
              {lastUpdate.format('YYYY-MM-DD HH:mm:ss')} 更新
            </Text>
          </div>
          <Button
            icon={<FullscreenExitOutlined />}
            onClick={toggleFullscreen}
            ghost
            danger
          >
            退出大屏
          </Button>
        </div>
      )}
      {noTenantScope && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 12 }}
          message="当前账号未关联租户"
          description="数据看板按租户隔离，未关联租户的账号看不到统计数据。请联系管理员为账号配置租户，或以超管账号查看全局数据。"
        />
      )}
      <Tabs
        activeKey={isFullscreen ? activeTabKey : undefined}
        onChange={isFullscreen ? setActiveTabKey : undefined}
        items={items.filter(item => visibleTabs.includes(item.key))}
        tabBarStyle={isFullscreen ? { color: 'rgba(255,255,255,0.85)', borderBottom: '1px solid rgba(255,255,255,0.1)' } : undefined}
        tabBarExtraContent={isFullscreen ? (
          <div style={{ display: 'flex', gap: 4, padding: '4px 0' }}>
            {tabKeys.map((k) => (
              <div
                key={k}
                onClick={() => setActiveTabKey(k)}
                style={{
                  width: 40, height: 4, borderRadius: 2, cursor: 'pointer',
                  background: activeTabKey === k ? '#1890ff' : 'rgba(255,255,255,0.2)',
                  transition: 'background 0.3s',
                }}
              />
            ))}
          </div>
        ) : undefined}
      />
      {isFullscreen && (
        <div style={{ textAlign: 'center', padding: '12px 0', color: 'rgba(255,255,255,0.4)', fontSize: 12 }}>
          按 ESC 退出大屏模式 · 数据每 30 秒自动刷新
        </div>
      )}

      {/* 时段对比结果 Modal */}
      <Modal
        title="时段对比分析"
        open={compareModalOpen}
        onCancel={() => setCompareModalOpen(false)}
        footer={null}
        width={700}
      >
        <Table
          columns={compareColumns}
          dataSource={buildCompareData(compareResult)}
          rowKey="metric"
          size="small"
          pagination={false}
        />
      </Modal>

      {/* 看板自定义 Modal */}
      <Modal
        title="自定义看板"
        open={customizeOpen}
        onCancel={() => setCustomizeOpen(false)}
        onOk={() => saveCustomization(visibleTabs, tabOrder)}
        okText="保存"
        width={500}
      >
        <div style={{ marginBottom: 16 }}>
          <Text strong>选择要显示的看板标签页：</Text>
        </div>
        <Checkbox.Group
          value={visibleTabs}
          onChange={(vals) => setVisibleTabs(vals as string[])}
          style={{ width: '100%' }}
        >
          <Space direction="vertical" style={{ width: '100%' }}>
            {tabKeys.map((k) => {
              const labels: Record<string, string> = {
                knowledge: '知识库概览',
                chat: '对话分析',
                quality: '质量分析',
                user: '用户分析',
                custom: '自定义看板',
              };
              return (
                <Checkbox key={k} value={k}>{labels[k] || k}</Checkbox>
              );
            })}
          </Space>
        </Checkbox.Group>
      </Modal>

      {/* v2 运营周报导出抽屉 */}
      <Drawer
        title="运营周报生成"
        open={reportOpen}
        onClose={() => setReportOpen(false)}
        width={480}
      >
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <div>
            <Text strong>报表周期</Text>
            <div style={{ marginTop: 8 }}>
              <Space>
                {['daily', 'weekly', 'monthly'].map((t) => (
                  <Tag
                    key={t}
                    color={reportType === t ? 'blue' : 'default'}
                    style={{ cursor: 'pointer', padding: '4px 12px' }}
                    onClick={() => setReportType(t)}
                  >
                    {t === 'daily' ? '日报' : t === 'weekly' ? '周报' : '月报'}
                  </Tag>
                ))}
              </Space>
            </div>
          </div>
          <div>
            <Text strong>时间范围</Text>
            <div style={{ marginTop: 8 }}>
              <Text type="secondary">
                {timeRange[0].format('YYYY-MM-DD')} ~ {timeRange[1].format('YYYY-MM-DD')}
              </Text>
            </div>
          </div>
          <div>
            <Text strong>导出格式</Text>
            <div style={{ marginTop: 8 }}>
              <Space wrap>
                {[
                  { v: 'docx', label: 'Word (.docx)' },
                  { v: 'pptx', label: 'PowerPoint (.pptx)' },
                  { v: 'pdf', label: 'PDF (.pdf)' },
                  { v: 'xlsx', label: 'Excel (.xlsx)' },
                  { v: 'png', label: '图片 (.png)' },
                ].map((f) => (
                  <Tag
                    key={f.v}
                    color={reportFormat === f.v ? 'blue' : 'default'}
                    style={{ cursor: 'pointer', padding: '4px 12px' }}
                    onClick={() => setReportFormat(f.v)}
                  >
                    {f.label}
                  </Tag>
                ))}
              </Space>
            </div>
          </div>
          <div>
            <Text strong>数据范围（多选）</Text>
            <div style={{ marginTop: 8 }}>
              <Checkbox.Group
                value={reportScope}
                onChange={(vals) => setReportScope(vals as string[])}
                options={[
                  { label: '知识库', value: 'knowledge' },
                  { label: '对话', value: 'chat' },
                  { label: '质量', value: 'quality' },
                  { label: '用户', value: 'user' },
                  { label: '系统', value: 'system' },
                ]}
              />
            </div>
          </div>
          <div>
            <Text strong>报表模板</Text>
            <div style={{ marginTop: 8 }}>
              <Space>
                {[
                  { v: 'simple', label: '简洁版' },
                  { v: 'standard', label: '标准版' },
                ].map((t) => (
                  <Tag
                    key={t.v}
                    color={reportTemplate === t.v ? 'blue' : 'default'}
                    style={{ cursor: 'pointer', padding: '4px 12px' }}
                    onClick={() => setReportTemplate(t.v)}
                  >
                    {t.label}
                  </Tag>
                ))}
              </Space>
              <div style={{ marginTop: 6 }}>
                <Text type="secondary" style={{ fontSize: 12 }}>
                  {reportTemplate === 'simple'
                    ? '仅包含 知识分析 / 对话分析 / 质量评估 / 用户活跃 的主要指标'
                    : '包含 知识分析 / 对话分析 / 质量评估 / 用户活跃 / 系统指标 的主要指标与列表数据'}
                </Text>
              </div>
            </div>
          </div>
          <div>
            <Text strong>包含内容</Text>
            <div style={{ marginTop: 8 }}>
              <Checkbox.Group
                value={reportInclude}
                onChange={(vals) => setReportInclude(vals as string[])}
                options={[
                  { label: 'KPI 摘要', value: 'kpi' },
                  { label: '趋势图表', value: 'charts' },
                  { label: 'TOP 排行', value: 'top' },
                  { label: '明细数据', value: 'detail' },
                ]}
              />
            </div>
          </div>
          <Button
            type="primary"
            icon={<FileTextOutlined />}
            onClick={handleGenerateReport}
            loading={reportGenerating}
            block
          >
            生成周报
          </Button>

          <div>
            <Text strong>历史周报</Text>
            <div style={{ marginTop: 8, maxHeight: 320, overflowY: 'auto' }}>
              {reports.length === 0 ? (
                <Empty description="暂无周报记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
              ) : (
                reports.map((r: any) => (
                  <Card key={r.id} size="small" style={{ marginBottom: 8 }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <div>
                        <Text style={{ fontSize: 13 }}>
                          {r.report_type === 'weekly' ? '周报' : r.report_type} · {r.format?.toUpperCase()}
                        </Text>
                        <br />
                        <Text type="secondary" style={{ fontSize: 12 }}>
                          {r.period_start?.slice(0, 10)} ~ {r.period_end?.slice(0, 10)}
                        </Text>
                      </div>
                      <Space>
                        <Tag color={r.status === 'success' ? 'green' : r.status === 'failed' ? 'red' : 'blue'}>
                          {r.status === 'success' ? '已完成' : r.status === 'failed' ? '失败' : '生成中'}
                        </Tag>
                        {r.status === 'success' && (
                          <Button
                            size="small"
                            icon={<DownloadOutlined />}
                            onClick={() => handleDownloadReport(r.id, r.format)}
                          >
                            下载
                          </Button>
                        )}
                      </Space>
                    </div>
                  </Card>
                ))
              )}
            </div>
          </div>
        </Space>
      </Drawer>
    </div>
  );
}

// ==================== 运营中心 hub ====================
// 信息架构重构（C4.5）：/analytics 作为「运营中心」外层 hub，承载 数据看板 + 演示中心 两槽。
// - 数据看板：既有 AnalyticsDashboard（多维度分析看板），其内部 `?tab=knowledge|chat|quality|user|custom` 深链保留；
// - 演示中心：DemoCenterTab（自 /governance/demo-center 迁入），支持 `?tab=demo` 兼容旧深链，`&dtab=` 直达具体演示槽。
const HUB_TAB_KEYS = ['dashboard', 'demo'] as const;
type HubTabKey = typeof HUB_TAB_KEYS[number];

export default function AnalyticsHubPage() {
  const router = useRouter();

  const [hubTab, setHubTab] = useState<HubTabKey>(() => {
    if (typeof window !== 'undefined') {
      const t = new URLSearchParams(window.location.search).get('tab');
      if (t === 'demo') return 'demo';
    }
    return 'dashboard';
  });

  const handleHubChange = (key: string) => {
    setHubTab(key as HubTabKey);
    const params = new URLSearchParams(window.location.search);
    if (key === 'demo') params.set('tab', 'demo');
    else params.delete('tab');
    router.replace(`/analytics${params.toString() ? '?' + params.toString() : ''}`);
  };

  return (
    <Tabs
      activeKey={hubTab}
      onChange={handleHubChange}
      tabBarStyle={{ marginBottom: 16 }}
      items={[
        { key: 'dashboard', label: '数据看板', children: <AnalyticsDashboard /> },
        { key: 'demo', label: '演示中心', children: <DemoCenterTab /> },
      ]}
    />
  );
}
