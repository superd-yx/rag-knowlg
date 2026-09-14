'use client';
import React from 'react';
import { Tooltip } from 'antd';
import { QuestionCircleOutlined } from '@ant-design/icons';
import type { GovernanceMetric } from '@/types';

/**
 * 治理成效指标共享渲染（成效度量看板 / ROI 页共用，保证两页同口径同呈现）。
 * 数值与口径说明全部来自后端 GET /governance/metrics，前端不硬编码口径。
 */

/** 指标方向：true=越高越好（决定达标判定与环比涨跌的语义色，降低即好的指标不会把下降渲染成负面） */
const HIGHER_IS_BETTER: Record<string, boolean> = {
  automation_rate: true,
  low_confidence_interception_rate: true,
  manual_hours_saved: true,
  doc_quality_pass_rate: true,
  review_timely_rate: true,
  expired_doc_ratio: false,
  feedback_closed_loop_rate: true,
  avg_review_action_duration: false,
};

/** 缺省视为「越高越好」；仅显式声明为 false 的指标按「越低越好」处理 */
export const isHigherBetter = (key: string): boolean => HIGHER_IS_BETTER[key] !== false;

/** 指标值格式化（按后端 unit 渲染，不臆造单位） */
export const formatMetricValue = (metric: GovernanceMetric): { text: string; suffix: string } => {
  const v = metric.value;
  if (v === null || v === undefined) return { text: '—', suffix: '' };
  switch (metric.unit) {
    case 'ratio':
      return { text: (v * 100).toFixed(1), suffix: '%' };
    case 'hour':
      return { text: v.toFixed(1), suffix: '小时' };
    case 'ms':
      return { text: String(Math.round(v)), suffix: 'ms' };
    default:
      return { text: String(v), suffix: metric.unit || '' };
  }
};

/** 目标值格式化（与指标值同口径；targets 由页面按同单位提交） */
const formatTarget = (metric: GovernanceMetric): string => {
  const t = metric.target;
  if (t === null || t === undefined) return '';
  switch (metric.unit) {
    case 'ratio':
      return `${(t * 100).toFixed(1)}%`;
    case 'hour':
      return `${t.toFixed(1)} 小时`;
    case 'ms':
      return `${Math.round(t)} ms`;
    default:
      return `${t}${metric.unit || ''}`;
  }
};

interface MetricCardProps {
  metric: GovernanceMetric;
}

/** 单项指标卡：当前值（含单位）+ 目标值 + 达标情况 + 环比趋势 */
export const GovernanceMetricCard: React.FC<MetricCardProps> = ({ metric }) => {
  const { text, suffix } = formatMetricValue(metric);
  const higherBetter = isHigherBetter(metric.key);
  const hasValue = metric.value !== null && metric.value !== undefined;
  const hasTarget = metric.target !== null && metric.target !== undefined;
  const met = hasValue && hasTarget
    ? (higherBetter ? (metric.value as number) >= (metric.target as number) : (metric.value as number) <= (metric.target as number))
    : null;
  const trend = metric.trend;
  const trending = !!(trend && typeof trend.delta === 'number' && Math.abs(trend.delta) > 0);
  // 环比「好/坏」按指标方向判定：差价为正 = 变好（越高越好）/ 变差（越低越好）
  const trendGood = trending ? ((trend!.delta > 0) === higherBetter) : false;

  return (
    <div className="stat-card mo-fade-up">
      <div className="stat-card-label">
        {metric.name}
        <Tooltip title={metric.description}>
          <QuestionCircleOutlined style={{ cursor: 'help', color: 'var(--text-tertiary)' }} />
        </Tooltip>
      </div>
      <div className="stat-card-value">
        {text}
        {suffix && <span className="stat-card-unit">{suffix}</span>}
      </div>
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
        {hasTarget && (
          <span className={`tag-pill ${met ? 'success' : 'warning'}`}>
            目标 {formatTarget(metric)} · {met ? '达标' : '未达标'}
          </span>
        )}
        {!hasTarget && <span className="tag-pill default">未设目标</span>}
        {trending && (
          <span
            className="stat-card-delta"
            style={{ color: trendGood ? 'var(--status-success)' : 'var(--status-warning)' }}
            title={`上一周期 ${formatMetricValue({ ...metric, value: trend!.previous }).text}${formatMetricValue({ ...metric, value: trend!.previous }).suffix}（${trendGood ? '向好' : '转差'}）`}
          >
            {trend!.delta > 0 ? '↑' : '↓'} {higherBetter ? '' : '下降 '}
            {formatMetricValue({ ...metric, value: Math.abs(trend!.delta) }).text}
            {formatMetricValue({ ...metric, value: Math.abs(trend!.delta) }).suffix}
          </span>
        )}
        {!hasValue && <span className="tag-pill default">暂无数据</span>}
      </div>
    </div>
  );
};

interface MetricGridProps {
  metrics: GovernanceMetric[];
}

/** 指标卡网格（无数据时展示空状态而非 0） */
export const GovernanceMetricGrid: React.FC<MetricGridProps> = ({ metrics }) => {
  const hasAnyValue = metrics.some((m) => m.value !== null && m.value !== undefined);
  if (!metrics.length || !hasAnyValue) {
    return (
      <div className="empty-state-v2">
        <div className="empty-title">暂无成效指标数据</div>
        <div className="empty-desc">
          当前时间窗口内没有可统计的加工产出 / 处置留痕 / 文档记录；调整时间范围或产生治理数据后自动呈现。
        </div>
      </div>
    );
  }
  return (
    <div className="metric-grid">
      {metrics.map((m) => (
        <GovernanceMetricCard key={m.key} metric={m} />
      ))}
    </div>
  );
};

interface MethodologyPanelProps {
  metrics: GovernanceMetric[];
  /** 后端返回的基线取值（人工确认节省工时口径） */
  baselineMinutesPerItem?: number | null;
}

/** 指标口径说明区块：逐项展示后端 description；节省工时额外展示基线与计算口径 */
export const GovernanceMetricMethodology: React.FC<MethodologyPanelProps> = ({ metrics, baselineMinutesPerItem }) => {
  if (!metrics.length) return null;
  return (
    <div className="section-card">
      <div className="section-card-header">
        <div className="section-card-title">指标口径说明</div>
        <span className="page-subtitle">口径由后端 GET /governance/metrics 下发，页面不硬编码</span>
      </div>
      <div className="section-card-body">
        {metrics.map((m) => (
          <div key={m.key} className="config-item">
            <div className="config-item-head">
              <span className="config-item-title">{m.name}</span>
              <span className="tag-pill default">{formatMetricValue(m).text}{formatMetricValue(m).suffix}</span>
            </div>
            <div className="config-item-desc">{m.description}</div>
            {m.key === 'manual_hours_saved' && (
              <div className="info-panel" style={{ marginTop: 'var(--space-2)' }}>
                计算口径：自动通过项数
                {m.auto_passed_items != null ? `（${m.auto_passed_items}）` : ''}
                {' × '}基线
                {m.baseline_minutes_per_item != null
                  ? `（${m.baseline_minutes_per_item} 分钟/条）`
                  : baselineMinutesPerItem != null
                    ? `（${baselineMinutesPerItem} 分钟/条）`
                    : ''}
                {' ÷ 60 = '}
                {m.value != null ? `${m.value.toFixed(2)} 小时` : '—'}
                ，基线当前取值来自治理阈值配置（阈值页可修改）。
              </div>
            )}
          </div>
        ))}
      </div>
    </div>
  );
};
