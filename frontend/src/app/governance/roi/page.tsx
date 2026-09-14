'use client';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, DatePicker, InputNumber, Space, Typography } from 'antd';
import { AimOutlined, CalculatorOutlined, ReloadOutlined, RiseOutlined } from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import { governanceApi } from '@/services/api';
import type { GovernanceMetricsResponse, GovernanceMetric } from '@/types';
import {
  GovernanceMetricGrid, GovernanceMetricMethodology, formatMetricValue, isHigherBetter,
} from '@/components/governance/GovernanceMetrics';

const { Text } = Typography;
const { RangePicker } = DatePicker;

/**
 * ROI / 治理效益页（改造版）：
 * - 数据全部走后端 GET /governance/metrics（与「成效度量」页同源接口、同参数、同时间窗口，两页数值必然一致）
 * - 已移除 localStorage 基线自算 / 本地持久化：目标值通过 metrics?targets= 提交并回显后端 target
 */

const DEFAULT_RANGE_DAYS = 30;

export default function RoiPage() {
  const [metrics, setMetrics] = useState<GovernanceMetricsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);
  const [range, setRange] = useState<[Dayjs, Dayjs] | null>([dayjs().subtract(DEFAULT_RANGE_DAYS, 'day'), dayjs()]);
  const [targetInputs, setTargetInputs] = useState<Record<string, number | null>>({});

  const paramsRef = useRef<{ start?: string; end?: string; targets?: string }>({});
  const targetList = useMemo(() => metrics?.metrics || [], [metrics]);

  const buildParams = (): { start?: string; end?: string; targets?: string } => {
    const params: { start?: string; end?: string; targets?: string } = {};
    if (range && range[0] && range[1]) {
      params.start = range[0].toISOString();
      params.end = range[1].toISOString();
    }
    const targets: Record<string, number> = {};
    targetList.forEach((m: GovernanceMetric) => {
      const input = targetInputs[m.key];
      if (input != null && !Number.isNaN(input)) {
        targets[m.key] = m.unit === 'ratio' ? input / 100 : input;
      }
    });
    if (Object.keys(targets).length) params.targets = JSON.stringify(targets);
    return params;
  };
  paramsRef.current = buildParams();

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await governanceApi.getMetrics(paramsRef.current);
      setMetrics(res.data?.data || null);
      setLastUpdate(new Date());
    } catch {
      setMetrics(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(); }, [range, load]);

  const findMetric = (key: string): GovernanceMetric | undefined => targetList.find((m) => m.key === key);

  const savedHours = findMetric('manual_hours_saved');
  const automation = findMetric('automation_rate');
  const closedLoop = findMetric('feedback_closed_loop_rate');
  const actionDuration = findMetric('avg_review_action_duration');
  const baselineMinutes = metrics?.baseline?.manual_review_minutes_per_item ?? savedHours?.baseline_minutes_per_item ?? null;

  const targetUnit = (m: GovernanceMetric) =>
    m.unit === 'ratio' ? '%' : m.unit === 'hour' ? '小时' : m.unit === 'ms' ? 'ms' : m.unit;

  /** 目标达成对比：当前值 / 目标值（目标不落本地存储，全部来自后端回显） */
  const compareRows = targetList.filter((m) => m.target != null || targetInputs[m.key] != null);

  const renderCompare = (m: GovernanceMetric) => {
    const higherBetter = isHigherBetter(m.key);
    const current = m.value ?? null;
    const target = m.target ?? null;
    const { text, suffix } = formatMetricValue(m);
    const met = current != null && target != null
      ? (higherBetter ? current >= target : current <= target)
      : null;
    const denom = Math.max(Math.abs(current ?? 0), Math.abs(target ?? 0)) || 1;
    const pct = current != null ? Math.min(100, Math.round((Math.abs(current) / denom) * 100)) : 0;
    const targetText = target != null
      ? m.unit === 'ratio' ? `${(target * 100).toFixed(1)}%` : m.unit === 'hour' ? `${target.toFixed(1)} 小时` : m.unit === 'ms' ? `${Math.round(target)} ms` : `${target} ${m.unit}`
      : '未设目标';
    return (
      <div className="bar-chart-row" key={m.key}>
        <span className="bar-chart-label">{m.name}</span>
        <div className="bar-chart-track">
          <div
            className="bar-chart-fill"
            style={{ width: `${pct}%`, background: met === false ? 'var(--status-warning)' : 'var(--status-success)' }}
          />
        </div>
        <span className="bar-chart-value">
          <span className="count">{text}{suffix}</span>
          <span className="pct">目标 {targetText}{met === null ? '' : met ? ' · 达标' : ' · 未达标'}</span>
        </span>
      </div>
    );
  };

  return (
    <div>
      <div className="settings-page-header">
        <div>
          <h1 className="page-title">ROI / 治理效益</h1>
          <div className="page-subtitle">
            指标全部走后端 GET /governance/metrics：与「成效度量」同源接口、同参数、同时间窗口，两页同一指标数值一致；
            本页不再使用 localStorage 保存基线
          </div>
        </div>
        <div className="page-actions">
          {lastUpdate && (
            <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>
              最后更新 {lastUpdate.toLocaleTimeString('zh-CN', { hour12: false })}
            </Text>
          )}
          <Button icon={<ReloadOutlined />} onClick={load} loading={loading}>刷新</Button>
        </div>
      </div>

      {/* 周期与目标（管理输入，提交到接口，不本地持久化） */}
      <div className="config-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="config-card-title">
          <CalculatorOutlined /> 基线目标（提交至后端口径，不做本地存储）
          <span className="page-subtitle" style={{ fontWeight: 'var(--font-normal)' }}>
            目标值经 metrics?targets= 提交并由后端回显；基线取值（人工确认分钟/条）来自治理阈值配置
          </span>
        </div>
        <div className="config-grid">
          <div className="config-field">
            <div className="config-label">统计周期（与成效度量页保持一致）</div>
            <Space wrap>
              <RangePicker
                showTime={{ format: 'HH:mm' }}
                value={range as any}
                onChange={(v) => setRange(v ? ([v[0] as Dayjs, v[1] as Dayjs]) : null)}
                allowClear
                placeholder={['开始', '结束']}
              />
              <Button size="small" onClick={() => setRange([dayjs().subtract(DEFAULT_RANGE_DAYS, 'day'), dayjs()])}>近 30 天</Button>
            </Space>
          </div>
          <div className="config-field">
            <div className="config-label">
              节省工时基线（分钟/条）
              <span className="config-label-hint">只读：来自治理阈值配置（thresholds）</span>
            </div>
            <InputNumber value={baselineMinutes} disabled style={{ width: '100%' }} />
          </div>
          <div className="config-field config-field-full">
            <div className="config-label">
              目标值
              <span className="config-label-hint">按各指标单位填写；提交后由后端回显 target，不做本地持久化</span>
            </div>
            <div className="config-grid">
              {targetList.map((m) => (
                <div className="config-field" key={m.key}>
                  <div className="config-label">{m.name}</div>
                  <InputNumber
                    min={0}
                    max={m.unit === 'ratio' ? 100 : undefined}
                    step={m.unit === 'ms' ? 50 : 1}
                    suffix={targetUnit(m)}
                    style={{ width: '100%' }}
                    value={targetInputs[m.key] ?? null}
                    onChange={(v) => setTargetInputs((cur) => ({ ...cur, [m.key]: v }))}
                  />
                </div>
              ))}
            </div>
            <div style={{ marginTop: 'var(--space-3)' }}>
              <Space>
                <Button type="primary" icon={<AimOutlined />} onClick={load} loading={loading}>提交目标并重新查询</Button>
                <Button onClick={() => { setTargetInputs({}); setTimeout(() => load(), 0); }}>清空目标</Button>
              </Space>
            </div>
          </div>
        </div>
      </div>

      {/* 效益概览（关键结果卡） */}
      <div className="metric-grid" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="stat-card">
          <div className="stat-card-label"><RiseOutlined /> 人工确认节省工时</div>
          <div className="stat-card-value">
            {savedHours?.value != null ? savedHours.value.toFixed(1) : '—'}
            {savedHours?.value != null && <span className="stat-card-unit">小时</span>}
          </div>
          <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>
            基线 {baselineMinutes != null ? `${baselineMinutes} 分钟/条` : '—'} · 自动通过 {savedHours?.auto_passed_items ?? 0} 项
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">加工自动化率</div>
          <div className="stat-card-value">
            {automation?.value != null ? (automation.value * 100).toFixed(1) : '—'}
            {automation?.value != null && <span className="stat-card-unit">%</span>}
          </div>
          <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>
            分子 {automation?.numerator ?? '-'} / 分母 {automation?.denominator ?? '-'}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">反馈回流闭环率</div>
          <div className="stat-card-value">
            {closedLoop?.value != null ? (closedLoop.value * 100).toFixed(1) : '—'}
            {closedLoop?.value != null && <span className="stat-card-unit">%</span>}
          </div>
          <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>
            有反馈 {closedLoop?.feedback ?? '-'} / 问答记录 {closedLoop?.total ?? '-'}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-card-label">治理处置平均时效</div>
          <div className="stat-card-value">
            {actionDuration?.value != null ? Math.round(actionDuration.value) : '—'}
            {actionDuration?.value != null && <span className="stat-card-unit">ms</span>}
          </div>
          <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>
            处置记录 {actionDuration?.action_count ?? '-'} 条
          </div>
        </div>
      </div>

      {/* 8 项指标（与成效度量页共用组件，保证口径与呈现一致） */}
      <div className="section-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="section-card-header">
          <div className="section-card-title">治理成效指标（8 项）</div>
          {metrics?.period?.start && (
            <span className="page-subtitle">
              周期 {dayjs(metrics.period.start).format('YYYY-MM-DD HH:mm')} ~ {dayjs(metrics.period.end).format('YYYY-MM-DD HH:mm')}
            </span>
          )}
        </div>
        <div className="section-card-body">
          {loading && !metrics ? (
            <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载治理成效指标…</div></div>
          ) : (
            <GovernanceMetricGrid metrics={targetList} />
          )}
        </div>
      </div>

      {/* 目标达成对比 */}
      <div className="section-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="section-card-header">
          <div className="section-card-title">目标达成对比</div>
          <span className="page-subtitle">目标来自后端回显（未设目标则仅显示当前值）</span>
        </div>
        <div className="section-card-body">
          {compareRows.length === 0 ? (
            <div className="empty-state-v2">
              <div className="empty-title">尚未设置目标值</div>
              <div className="empty-desc">在上方填写目标值并提交后，此处按指标展示当前值与目标值的达成对比。</div>
            </div>
          ) : (
            <div className="bar-chart">{compareRows.map((m) => renderCompare(m))}</div>
          )}
        </div>
      </div>

      {/* 节省工时的投入产出说明 */}
      <div className="info-panel" style={{ marginBottom: 'var(--space-4)' }}>
        <RiseOutlined style={{ marginRight: 'var(--space-2)' }} />
        投入产出：周期内自动通过 {savedHours?.auto_passed_items ?? 0} 项，按基线 {baselineMinutes ?? '-'} 分钟/条折算，
        累计节省约 <b>{savedHours?.value != null ? savedHours.value.toFixed(2) : '—'} 小时</b>
        {savedHours?.saved_minutes != null ? `（${savedHours.saved_minutes.toFixed(0)} 分钟）` : ''}；
        指标口径与「成效度量」页完全一致（同一后端接口、同一时间窗口与参数）。
      </div>

      {/* 口径说明 */}
      <GovernanceMetricMethodology metrics={targetList} baselineMinutesPerItem={baselineMinutes} />
    </div>
  );
}
