'use client';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button, DatePicker, InputNumber, Space, Typography } from 'antd';
import {
  BookOutlined, CheckCircleOutlined, ClockCircleOutlined, ExclamationCircleOutlined,
  FrownOutlined, LikeOutlined, QuestionCircleOutlined, ReloadOutlined, AimOutlined,
} from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import { analyticsApi, governanceApi } from '@/services/api';
import type { GovernanceMetricsResponse, GovernanceMetric } from '@/types';
import { GovernanceMetricGrid, GovernanceMetricMethodology } from '@/components/governance/GovernanceMetrics';

const { Text } = Typography;
const { RangePicker } = DatePicker;

/**
 * 成效度量看板（治理工作台 Task 1.6）：
 * - 8 项治理成效指标统一来自 GET /governance/metrics（含口径说明 / 目标 / 环比），与 ROI 页同源同参
 * - 保留原「反馈问题自动归类 / 运营建议」能力（数据来自 /analytics/kb-health）
 */

const CATEGORY_META: Array<{ key: string; label: string; tone: string; icon: React.ReactNode }> = [
  { key: 'missing', label: '知识缺失', tone: 'warning', icon: <QuestionCircleOutlined /> },
  { key: 'retrieval_failed', label: '检索失败', tone: 'error', icon: <FrownOutlined /> },
  { key: 'generation_error', label: '生成错误', tone: 'error', icon: <ExclamationCircleOutlined /> },
  { key: 'permission', label: '权限问题', tone: 'info', icon: <LikeOutlined /> },
  { key: 'unclassified', label: '未归类', tone: 'default', icon: <ClockCircleOutlined /> },
];

const DEFAULT_RANGE_DAYS = 30;

export default function EffectivenessPage() {
  const [metrics, setMetrics] = useState<GovernanceMetricsResponse | null>(null);
  const [health, setHealth] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);
  const [range, setRange] = useState<[Dayjs, Dayjs] | null>([dayjs().subtract(DEFAULT_RANGE_DAYS, 'day'), dayjs()]);
  const [targetInputs, setTargetInputs] = useState<Record<string, number | null>>({});

  // 供轮询使用的「最新请求参数」快照（避免因参数变化重建定时器）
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
        // 比率类指标界面按 % 输入，提交后端仍需 0~1 口径
        targets[m.key] = m.unit === 'ratio' ? input / 100 : input;
      }
    });
    if (Object.keys(targets).length) params.targets = JSON.stringify(targets);
    return params;
  };
  paramsRef.current = buildParams();

  const load = useCallback(async (manual = false) => {
    setLoading(true);
    try {
      const [mRes, hRes] = await Promise.all([
        governanceApi.getMetrics(paramsRef.current),
        // 手动刷新传 refresh=1 绕过后端缓存强制重算；30s 轮询走缓存以控制数据库负载
        analyticsApi.getKbHealth({ days: DEFAULT_RANGE_DAYS, refresh: manual ? 1 : undefined }).catch(() => null),
      ]);
      setMetrics(mRes.data?.data || null);
      setHealth(hRes ? (hRes.data?.data || null) : null);
      setLastUpdate(new Date());
    } catch {
      setMetrics(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { load(false); }, [range, load]);

  useEffect(() => {
    const timer = window.setInterval(() => load(false), 30000);
    return () => window.clearInterval(timer);
  }, [load]);

  const fb = health?.feedback || {};
  const kb = health?.knowledge || {};
  const qa = health?.quality || {};
  const categories: Record<string, number> = fb.categories || {};

  const categoryRows = CATEGORY_META.map((meta) => {
    const count = categories[meta.key] || 0;
    return { ...meta, count, pct: fb.total ? Math.round((count / fb.total) * 100) : 0 };
  });

  const targetUnit = (m: GovernanceMetric) =>
    m.unit === 'ratio' ? '%' : m.unit === 'hour' ? '小时' : m.unit === 'ms' ? 'ms' : m.unit;

  const currentTargetHint = (m: GovernanceMetric) =>
    m.value == null
      ? '—'
      : m.unit === 'ratio'
        ? `${(m.value * 100).toFixed(1)}%`
        : m.unit === 'hour'
          ? `${m.value.toFixed(1)} 小时`
          : m.unit === 'ms'
            ? `${Math.round(m.value)} ms`
            : `${m.value} ${m.unit}`;

  return (
    <div>
      <div className="settings-page-header">
        <div>
          <h1 className="page-title">治理成效度量</h1>
          <div className="page-subtitle">
            8 项治理成效指标取自 GET /governance/metrics（与 ROI 页同源同参、同时间窗口）；口径说明由后端下发，页面不硬编码
          </div>
        </div>
        <div className="page-actions">
          {lastUpdate && (
            <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>
              最后更新 {lastUpdate.toLocaleTimeString('zh-CN', { hour12: false })}
            </Text>
          )}
          <Button icon={<ReloadOutlined />} onClick={() => load(true)} loading={loading}>刷新</Button>
        </div>
      </div>

      {/* 时间范围 + 目标值（targets） */}
      <div className="config-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="config-card-title">
          <AimOutlined /> 统计周期与目标值
          <span className="page-subtitle" style={{ fontWeight: 'var(--font-normal)' }}>
            目标值通过 metrics?targets= 提交，不落本地存储；清空周期即按「全量」口径统计（不返回环比）
          </span>
        </div>
        <div className="config-grid">
          <div className="config-field">
            <div className="config-label">统计周期（start / end）</div>
            <Space wrap>
              <RangePicker
                showTime={{ format: 'HH:mm' }}
                value={range as any}
                onChange={(v) => setRange(v ? ([v[0] as Dayjs, v[1] as Dayjs]) : null)}
                allowClear
                placeholder={['开始', '结束']}
              />
              <Button size="small" onClick={() => setRange([dayjs().subtract(DEFAULT_RANGE_DAYS, 'day'), dayjs()])}>
                近 30 天
              </Button>
            </Space>
          </div>
          <div className="config-field config-field-full">
            <div className="config-label">
              目标值
              <span className="config-label-hint">按各指标单位填写；留空表示不设目标（后端 target 为空）</span>
            </div>
            <div className="config-grid">
              {targetList.map((m) => (
                <div className="config-field" key={m.key}>
                  <div className="config-label">
                    {m.name}
                    <span className="config-label-hint">当前 {currentTargetHint(m)}</span>
                  </div>
                  <InputNumber
                    min={0}
                    step={m.unit === 'ratio' ? 1 : m.unit === 'hour' ? 1 : 50}
                    max={m.unit === 'ratio' ? 100 : undefined}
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
                <Button type="primary" onClick={() => load(false)} loading={loading}>应用目标并重新查询</Button>
                <Button onClick={() => { setTargetInputs({}); setTimeout(() => load(false), 0); }}>清空目标</Button>
              </Space>
            </div>
          </div>
        </div>
      </div>

      {/* 8 项指标 */}
      <div style={{ marginBottom: 'var(--space-2)' }}>
        <div className="section-card-title" style={{ marginBottom: 'var(--space-3)' }}>
          治理成效指标
          {metrics?.period?.start && (
            <span className="page-subtitle" style={{ fontWeight: 'var(--font-normal)' }}>
              周期 {dayjs(metrics.period.start).format('YYYY-MM-DD HH:mm')} ~ {dayjs(metrics.period.end).format('YYYY-MM-DD HH:mm')}
            </span>
          )}
        </div>
        {loading && !metrics ? (
          <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载治理成效指标…</div></div>
        ) : (
          <GovernanceMetricGrid metrics={targetList} />
        )}
      </div>

      {/* 指标口径说明 */}
      <div style={{ marginTop: 'var(--space-4)' }}>
        <GovernanceMetricMethodology
          metrics={targetList}
          baselineMinutesPerItem={metrics?.baseline?.manual_review_minutes_per_item ?? null}
        />
      </div>

      {/* 知识健康度快照（保留原看板能力，数据来自 analytics kb-health） */}
      <div className="section-card" style={{ marginTop: 'var(--space-4)' }}>
        <div className="section-card-header">
          <div className="section-card-title"><BookOutlined /> 知识健康度快照</div>
          <span className="page-subtitle">近 {DEFAULT_RANGE_DAYS} 天 · 与反馈归类同源（analytics kb-health）</span>
        </div>
        <div className="section-card-body">
          <div className="metric-grid">
            <div className="stat-card">
              <div className="stat-card-label"><BookOutlined /> 知识条目</div>
              <div className="stat-card-value">{kb.total_items ?? '—'}</div>
              <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>过期 {kb.expired_items ?? 0}</div>
            </div>
            <div className="stat-card">
              <div className="stat-card-label"><CheckCircleOutlined /> 生效中条目</div>
              <div className="stat-card-value">{kb.active_items ?? '—'}</div>
              <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>已生效且未过期，可被检索召回</div>
            </div>
            <div className="stat-card">
              <div className="stat-card-label"><LikeOutlined /> 反馈满意度</div>
              <div className="stat-card-value">
                {fb.total ? Math.round((fb.satisfaction_rate || 0) * 100) : '—'}
                {fb.total ? <span className="stat-card-unit">%</span> : null}
              </div>
              <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>共 {fb.total ?? 0} 条反馈</div>
            </div>
            <div className="stat-card">
              <div className="stat-card-label"><AimOutlined /> 问答命中率</div>
              <div className="stat-card-value">
                {qa.total_qa ? Math.round((qa.hit_rate || 0) * 100) : '—'}
                {qa.total_qa ? <span className="stat-card-unit">%</span> : null}
              </div>
              <div className="stat-card-delta" style={{ color: 'var(--text-tertiary)' }}>
                平均生成 {qa.avg_latency_ms != null ? `${qa.avg_latency_ms} ms` : '—'} · 共 {qa.total_qa ?? 0} 次问答
              </div>
            </div>
          </div>
        </div>
      </div>

      {/* 反馈问题自动归类 / 运营建议（保留既有能力） */}
      <div className="ops-grid-2" style={{ marginTop: 'var(--space-4)' }}>
        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title"><BookOutlined /> 反馈问题自动归类</div>
            <span className="page-subtitle">近 {DEFAULT_RANGE_DAYS} 天 · 共 {fb.total ?? 0} 条反馈</span>
          </div>
          <div className="section-card-body">
            <table className="data-table">
              <thead>
                <tr>
                  <th>问题类型</th>
                  <th>数量</th>
                  <th>占比</th>
                </tr>
              </thead>
              <tbody>
                {categoryRows.map((row) => (
                  <tr key={row.key}>
                    <td className="font-medium">
                      <span className={`tag-pill ${row.tone}`} style={{ marginRight: 'var(--space-2)' }}>{row.icon}</span>
                      {row.label}
                    </td>
                    <td className="font-mono">{row.count}</td>
                    <td>
                      <div className="progress-bar">
                        <div
                          className={`progress-bar-fill ${row.pct > 30 ? 'error' : row.pct > 10 ? 'warn' : 'ok'}`}
                          style={{ width: `${row.pct}%` }}
                        />
                      </div>
                      <span className="pagination-info">{row.pct}%</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="resource-detail" style={{ marginTop: 'var(--space-3)' }}>
              <span>知识条目 {kb.total_items ?? '--'} · 过期 {kb.expired_items ?? 0}</span>
              <span>反馈满意度 {fb.total ? `${Math.round((fb.satisfaction_rate || 0) * 100)}%` : '--'}</span>
            </div>
          </div>
        </div>

        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title"><CheckCircleOutlined /> 运营建议</div>
            <span className="page-subtitle">问答命中率 {qa.total_qa ? `${Math.round((qa.hit_rate || 0) * 100)}%` : '--'} · 共 {qa.total_qa ?? 0} 次问答</span>
          </div>
          <div className="section-card-body">
            <Space direction="vertical" size="small" style={{ width: '100%' }}>
              {(categories.retrieval_failed || 0) > (categories.missing || 0) && (
                <div className="info-panel">
                  <span className="tag-pill warning" style={{ marginRight: 'var(--space-2)' }}>检索失败占比高</span>
                  <span>建议检查索引覆盖、分词质量与相似度阈值，并补充同义词 / 改写规则。</span>
                </div>
              )}
              {(categories.missing || 0) > 0 && (
                <div className="info-panel">
                  <span className="tag-pill info" style={{ marginRight: 'var(--space-2)' }}>知识缺失反馈</span>
                  <span>按反馈问题补充对应主题的知识条目，并关注缺失主题的热度。</span>
                </div>
              )}
              {(categories.permission || 0) > 0 && (
                <div className="info-panel">
                  <span className="tag-pill warning" style={{ marginRight: 'var(--space-2)' }}>权限类反馈</span>
                  <span>检查密级 / KB 成员授权配置，确认提问者是否应获得对应访问权限。</span>
                </div>
              )}
              {(categories.generation_error || 0) > 0 && (
                <div className="info-panel">
                  <span className="tag-pill error" style={{ marginRight: 'var(--space-2)' }}>生成错误</span>
                  <span>检查 LLM 服务稳定性与上下文长度限制，必要时降级重试。</span>
                </div>
              )}
              {!health && (
                <div className="info-panel">
                  <span className="tag-pill default" style={{ marginRight: 'var(--space-2)' }}>暂无统计数据</span>
                  <span>产生对话反馈后自动归类并展示。</span>
                </div>
              )}
            </Space>
          </div>
        </div>
      </div>
    </div>
  );
}
