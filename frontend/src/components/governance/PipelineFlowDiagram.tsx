'use client';
import React, { useEffect, useState, useMemo, useCallback } from 'react';
import { Spin, Empty, Tag, Space, Typography, Button, message, Tooltip, Segmented } from 'antd';
import { ReloadOutlined, ApartmentOutlined, RobotOutlined, CheckCircleOutlined } from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type {
  GovernancePipelineRun,
  GovernancePipelineStep,
  LowConfidenceItem,
  PipelineTemplate,
  PipelineTemplateStep,
} from '@/types';
import { fmtTime } from '@/lib/time';

const { Text } = Typography;

/** 模板不可用时的内置回退常量（与后端 PIPELINE_NODE_META / PIPELINE_TEMPLATES 对齐） */
export const FALLBACK_TEMPLATES: PipelineTemplate[] = [
  { key: 'document', label: '文档全文切片向量化', steps: [
    { key: 'parse', label: '解析', group: '加工' },
    { key: 'clean', label: '清洗', group: '加工' },
    { key: 'chunk', label: '切片', group: '加工' },
    { key: 'embed', label: '向量化', group: '发布' },
    { key: 'publish', label: '发布', group: '发布' },
  ]},
  { key: 'qa_generate', label: '智能QA对生成', steps: [
    { key: 'parse', label: '解析', group: '加工' },
    { key: 'clean', label: '清洗', group: '加工' },
    { key: 'extract', label: '抽取', group: '加工' },
    { key: 'generate_qa', label: 'QA生成', group: '质检' },
    { key: 'validate', label: '校验', group: '质检' },
    { key: 'embed', label: '向量化', group: '发布' },
    { key: 'publish', label: '发布', group: '发布' },
  ]},
  { key: 'qa_import', label: '手动QA对导入', steps: [
    { key: 'import', label: '导入', group: '加工' },
    { key: 'validate', label: '校验', group: '质检' },
    { key: 'embed', label: '向量化', group: '发布' },
    { key: 'publish', label: '发布', group: '发布' },
  ]},
];

/** 按模板 key 取回退模板对应的步骤序列（旧 6 步不走模板时的兼容兜底） */
const LEGACY_STEPS: PipelineTemplateStep[] = [
  { key: 'parse', label: '解析', group: '加工' },
  { key: 'clean', label: '清洗', group: '加工' },
  { key: 'extract', label: '抽取', group: '加工' },
  { key: 'generate_qa', label: 'QA 生成', group: '质检' },
  { key: 'validate', label: '校验', group: '质检' },
  { key: 'build_graph', label: '图谱', group: '发布' },
  { key: 'publish', label: '发布', group: '发布' },
];

/** 低置信项 key → 对应模板节点 key（用于人工确认状态推导） */
const CONFIRM_TARGET: Record<string, string> = {
  graph_confirm: 'build_graph',
};

function fallbackBySource(sourceType?: string | null): PipelineTemplate {
  const s = (sourceType || '').trim().toLowerCase();
  if (s === 'qa_generate' || s === 'qa') return FALLBACK_TEMPLATES[1];
  if (s === 'qa_import' || s === 'import' || s === 'manual') return FALLBACK_TEMPLATES[2];
  return FALLBACK_TEMPLATES[0];
}

/**
 * 治理链路流程图（信息架构重构 3.1）
 *
 * 按链路模板动态渲染节点流（不再硬编码 7 节点 / 三阶段）：
 * - document   : parse → clean → chunk → embed → publish
 * - qa_generate: parse → clean → extract → generate_qa → validate → embed → publish
 * - qa_import  : import → validate → embed → publish
 * 模板作为唯一数据源；未显式注入 template 时优先取 run.pipeline_template 对应模板，
 * 其次按 source_type 推导，最后回退接口（不可用时回退内置常量）。
 *
 * 状态色编码：成功绿 / 跳过灰 / 失败红 / 人工确认橙 / 进行中蓝；模板中出现、
 * 实际未执行的节点显示「跳过/待执行」。
 */
export interface PipelineFlowDiagramProps {
  /** 传入则自动加载 run 详情；为空展示空态 */
  runId?: string | null;
  /** 已预载的 run 数据（父组件已有数据时复用，避免重复请求） */
  run?: GovernancePipelineRun | null;
  /** 已预载的低置信项（人工确认队列） */
  lowConfidence?: LowConfidenceItem[] | null;
  /** 显式指定链路模板（演示预览 / 按类型渲染）；为空时按 run.pipeline_template / source_type 推导 */
  template?: PipelineTemplate | null;
  /** 点击节点（下钻：原始→清洗后对比 / 质量分 / 错误诊断） */
  onNodeClick?: (step: GovernancePipelineStep, stageKey: string) => void;
  /** 节点过多按阶段分组折叠（默认 false 平铺展示） */
  compact?: boolean;
  /** 过滤模式：all 全部 / issues 仅失败与人工确认 / low-quality 仅低质量与人工确认 */
  filterMode?: 'all' | 'issues' | 'low-quality';
  /** 显示步骤明细表（耗时分解） */
  showTable?: boolean;
  reloadKey?: number;
}

export type PipelineNodeState = 'success' | 'failed' | 'skipped' | 'confirm' | 'running' | 'pending';

const STATE_TEXT: Record<PipelineNodeState, string> = {
  success: '成功',
  failed: '失败',
  skipped: '跳过',
  confirm: '人工确认',
  running: '进行中',
  pending: '待执行',
};

const STATE_COLOR: Record<PipelineNodeState, string> = {
  success: 'var(--status-success, #2d6a4f)',
  failed: 'var(--status-error, #b91c1c)',
  skipped: 'var(--text-tertiary, #8e8e9e)',
  confirm: 'var(--status-warning, #b7791f)',
  running: 'var(--accent-primary, #2d3b5e)',
  pending: 'var(--text-disabled, #b8b8c4)',
};

const STATE_BG: Record<PipelineNodeState, string> = {
  success: 'var(--status-success-bg, #e8f5ee)',
  failed: 'var(--status-error-bg, #fee2e2)',
  skipped: 'var(--bg-subtle, #f5f4f1)',
  confirm: 'var(--status-warning-bg, #fef6e4)',
  running: 'rgba(45,59,94,0.08)',
  pending: 'var(--bg-subtle, #f5f4f1)',
};

const Arrow = () => (
  <span className="trace-arrow">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="m9 18 6-6-6-6" />
    </svg>
  </span>
);

function fmtDur(ms?: number | null): string {
  if (ms == null) return '-';
  if (ms >= 1000) return `${(ms / 1000).toFixed(1)}s`;
  return `${ms}ms`;
}

/** 短哈希展示（前 10 位） */
function shortHash(h?: string | null): string {
  if (!h) return '-';
  return `${h.slice(0, 10)}…`;
}

export default function PipelineFlowDiagram({
  runId,
  run: runProp,
  lowConfidence: lowConfProp,
  template: templateProp,
  onNodeClick,
  compact = false,
  filterMode = 'all',
  showTable = true,
  reloadKey = 0,
}: PipelineFlowDiagramProps) {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [run, setRun] = useState<GovernancePipelineRun | null>(runProp || null);
  const [lowConfidence, setLowConfidence] = useState<LowConfidenceItem[]>(lowConfProp || []);
  const [displayMode, setDisplayMode] = useState<'all' | 'issues' | 'low-quality'>(filterMode);

  // 模板池：优先接口获取，失败回退内置常量（单一数据源的容错路径）
  const [templates, setTemplates] = useState<PipelineTemplate[]>(FALLBACK_TEMPLATES);

  const activeFilter = filterMode === 'all' ? displayMode : filterMode;

  useEffect(() => {
    if (runProp) setRun(runProp);
  }, [runProp]);
  useEffect(() => {
    if (lowConfProp) setLowConfidence(lowConfProp);
  }, [lowConfProp]);

  // 拉取链路模板（全链路图共用；接口不可用时保留内置回退常量）
  useEffect(() => {
    let alive = true;
    governanceApi
      .getPipelineTemplates()
      .then((res) => {
        const list = res.data?.data?.templates;
        if (alive && Array.isArray(list) && list.length > 0) setTemplates(list);
      })
      .catch(() => { /* 接口不可用 → 保留内置常量 */ });
    return () => { alive = false; };
  }, []);

  /** 当前节点序列：显式 template > run.pipeline_template 对应模板 > source_type 推导 > legacy */
  const stepsList: PipelineTemplateStep[] = useMemo(() => {
    if (templateProp) return templateProp.steps;
    if (run?.pipeline_template) {
      const t = templates.find((x) => x.key === run.pipeline_template);
      if (t) return t.steps;
    }
    const fallback = fallbackBySource(run?.source_type);
    if (!run || run.pipeline_template === 'legacy' || !run.source_type) return LEGACY_STEPS;
    return fallback.steps;
  }, [templateProp, run, templates]);

  const groupLabels = useMemo(() => Array.from(new Set(stepsList.map((s) => s.group))), [stepsList]);

  const load = useCallback(async () => {
    if (!runId) return;
    setLoading(true);
    setError('');
    try {
      const [runRes, lowRes] = await Promise.all([
        governanceApi.getPipelineRun(runId),
        governanceApi.getLowConfidence(runId).catch(() => null),
      ]);
      setRun(runRes.data?.data || null);
      setLowConfidence(lowRes?.data?.data?.items || []);
    } catch (err: any) {
      setError(err.response?.data?.detail || err.message || '加载治理链路失败');
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    if (!runProp) load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [runId, reloadKey]);

  /** 各节点状态推导：CleanTask 步骤 + 低置信项（人工确认）+ publish 派生 */
  const stageNodes = useMemo(() => {
    if (!run) return [];
    const steps = run.steps || [];
    const byType = new Map(steps.map((s) => [s.task_type, s]));
    const confirmByType = new Map<string, number>();
    for (const it of lowConfidence) {
      const key = CONFIRM_TARGET[it.qa_type] || 'generate_qa';
      confirmByType.set(key, (confirmByType.get(key) || 0) + 1);
    }
    const runDone = run.status === 'success' || run.status === 'failed';

    return stepsList.map((st) => {
      const step = byType.get(st.key) || null;
      let state: PipelineNodeState;
      if (st.key === 'publish') {
        if (run.published) state = 'success';
        else if (run.status === 'failed') state = 'skipped';
        else if (run.status === 'success') state = 'success';
        else state = 'running';
      } else if (!step) {
        // 模板中出现、实际未执行的节点：失败批次/已完成 → 跳过；运行中 → 待执行
        state = runDone ? 'skipped' : 'pending';
      } else if (step.status === 'success') {
        state = 'success';
      } else if (step.status === 'failed') {
        state = 'failed';
      } else if (step.status === 'skipped') {
        state = 'skipped';
      } else {
        state = 'running';
      }
      // 人工确认（橙）：步骤成功但有低置信项待人工确认
      if (state === 'success' && (confirmByType.get(st.key) || 0) > 0) {
        state = 'confirm';
      }
      return { ...st, step, state, confirmCount: confirmByType.get(st.key) || 0 };
    });
  }, [run, lowConfidence, stepsList]);

  const stats = useMemo(() => {
    const s = { success: 0, failed: 0, skipped: 0, confirm: 0, running: 0, pending: 0 };
    for (const n of stageNodes) s[n.state] += 1;
    const totalMs = (run?.steps || []).reduce((sum, x) => sum + (x.duration_ms || 0), 0);
    return { ...s, totalMs };
  }, [stageNodes, run]);

  const filteredNodes = useMemo(() => {
    return stageNodes.map((n) => ({
      ...n,
      dimmed: activeFilter !== 'all' && !(n.state === 'failed' || n.state === 'confirm'),
    }));
  }, [stageNodes, activeFilter]);

  const visibleNodes = filteredNodes.filter((n) => !n.dimmed);
  const hasIssue = stats.failed > 0 || stats.confirm > 0;

  if (!runId && !run) {
    return (
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <ApartmentOutlined />
            <span>治理链路图</span>
          </div>
          <span className="tag tag-default">暂无批次数据</span>
        </div>
        <div className="section-card-body">
          <Empty description={templateProp ? `模板「${templateProp.label}」链路预览（全部待执行）` : '从下方列表选择一个 PipelineRun 批次后自动展示链路状态'} />
        </div>
      </div>
    );
  }

  return (
    <Space direction="vertical" size={12} style={{ width: '100%' }}>
      {/* 链路流程 */}
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <ApartmentOutlined />
            <span>治理链路流程</span>
          </div>
          <Space size={8} wrap>
            {run && (
              <>
                <span className="tag tag-primary">{run.source_title || run.run_id.slice(0, 8)}…</span>
                <span className="tag tag-default">Run: {run.run_id}</span>
                <span className="tag tag-default">
                  {templates.find((t) => t.key === (templateProp?.key || run.pipeline_template))?.label ||
                    templates.find((t) => t.key === fallbackBySource(run.source_type)?.key)?.label ||
                    '链路'}
                </span>
                {run.published && <Tag color="green" style={{ margin: 0 }}>已发布</Tag>}
                {run.status === 'failed' && <Tag color="error" style={{ margin: 0 }}>批次失败</Tag>}
              </>
            )}
            <Segmented
              size="small"
              value={activeFilter}
              onChange={(v) => setDisplayMode(v as any)}
              options={[
                { label: '全部', value: 'all' },
                { label: `仅失败/确认${hasIssue ? ` (${stats.failed + stats.confirm})` : ''}`, value: 'issues' },
                { label: '仅低质量', value: 'low-quality' },
              ]}
            />
            <Button size="small" icon={<ReloadOutlined />} onClick={load} loading={loading}>
              刷新
            </Button>
          </Space>
        </div>

        {/* 状态图例 */}
        <div style={{ display: 'flex', gap: 14, flexWrap: 'wrap', padding: '10px 16px 0', alignItems: 'center' }}>
          {(Object.keys(STATE_TEXT) as PipelineNodeState[]).map((k) => (
            <span key={k} style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, color: 'var(--text-secondary, #5a5a6e)' }}>
              <span style={{ width: 10, height: 10, borderRadius: '50%', background: STATE_COLOR[k] }} />
              {STATE_TEXT[k]}
            </span>
          ))}
          <Text type="secondary" style={{ fontSize: 12 }}>
            成功 {stats.success} · 失败 {stats.failed} · 人工确认 {stats.confirm} · 跳过 {stats.skipped} · 总耗时 {fmtDur(stats.totalMs)}
          </Text>
        </div>

        {loading ? (
          <div style={{ textAlign: 'center', padding: 48 }}>
            <Spin tip="加载链路数据中…" />
          </div>
        ) : error ? (
          <div className="section-card-body">
            <Empty description={error} />
          </div>
        ) : stageNodes.length === 0 ? (
          <div className="section-card-body">
            <Empty description="暂无链路节点数据" />
          </div>
        ) : compact ? (
          /* 分组折叠：按模板阶段组聚合为「组徽章」，展开后平铺该组节点 */
          <div style={{ padding: 16, display: 'flex', gap: 12, flexWrap: 'wrap' }}>
            {groupLabels.map((g) => {
              const groupNodes = filteredNodes.filter((n) => n.group === g);
              const groupVisible = groupNodes.filter((n) => !n.dimmed);
              if (groupVisible.length === 0) return null;
              const groupFailed = groupNodes.some((n) => n.state === 'failed');
              const groupConfirm = groupNodes.some((n) => n.state === 'confirm');
              const groupMs = groupNodes.reduce((s, n) => s + (n.step?.duration_ms || 0), 0);
              return (
                <div
                  key={g}
                  style={{
                    border: `1px solid ${groupFailed ? 'var(--status-error, #b91c1c)' : groupConfirm ? 'var(--status-warning, #b7791f)' : 'var(--border-default, #e8e6e1)'}`,
                    borderRadius: 10,
                    padding: '10px 14px',
                    minWidth: 200,
                    background: 'var(--bg-surface, #fff)',
                  }}
                >
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 8 }}>
                    <Text strong style={{ fontSize: 13 }}>{g}阶段</Text>
                    <Space size={4}>
                      {groupFailed && <Tag color="error" style={{ margin: 0 }}>失败</Tag>}
                      {groupConfirm && <Tag color="warning" style={{ margin: 0 }}>人工确认</Tag>}
                      <Text type="secondary" style={{ fontSize: 11 }}>{fmtDur(groupMs)}</Text>
                    </Space>
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                    {groupNodes.map((n) => (
                      <Tooltip key={n.key} title={n.step?.error || (n.confirmCount > 0 ? `${n.confirmCount} 项待确认` : STATE_TEXT[n.state])}>
                        <button
                          type="button"
                          onClick={() => n.step && onNodeClick?.(n.step, n.key)}
                          style={{
                            padding: '4px 10px',
                            borderRadius: 999,
                            border: `1px solid ${STATE_COLOR[n.state]}`,
                            background: STATE_BG[n.state],
                            color: STATE_COLOR[n.state],
                            fontSize: 12,
                            cursor: n.step && onNodeClick ? 'pointer' : 'default',
                            opacity: n.dimmed ? 0.35 : 1,
                          }}
                        >
                          {n.label}
                          {n.confirmCount > 0 ? ` ·${n.confirmCount}` : ''}
                        </button>
                      </Tooltip>
                    ))}
                  </div>
                </div>
              );
            })}
          </div>
        ) : (
          /* 平铺节点流（对齐 .trace-flow） */
          <div className="trace-flow">
            {visibleNodes.map((n, i) => (
              <React.Fragment key={n.key}>
                {i > 0 && <Arrow />}
                <Tooltip
                  title={
                    n.step?.error
                      ? n.step.error
                      : n.confirmCount > 0
                        ? `${n.confirmCount} 项待人工确认`
                        : n.state === 'running'
                          ? `当前执行中（${run.current_step || ''}）`
                          : undefined
                  }
                >
                  <div
                    className={`trace-node ${n.state === 'running' ? 'ok' : n.state}`}
                    style={{ opacity: n.dimmed ? 0.35 : 1, cursor: n.step && onNodeClick ? 'pointer' : 'default' }}
                    onClick={() => n.step && onNodeClick?.(n.step, n.key)}
                  >
                    <div className="trace-node-icon">
                      {n.state === 'success' ? (
                        <CheckCircleOutlined style={{ fontSize: 15 }} />
                      ) : n.state === 'failed' ? (
                        <RobotOutlined style={{ fontSize: 14 }} />
                      ) : (
                        stepsList.findIndex((s) => s.key === n.key) + 1
                      )}
                    </div>
                    <span className="trace-node-name">
                      {n.label}
                      {n.confirmCount > 0 && (
                        <Tag color="warning" style={{ marginLeft: 4, fontSize: 10 }}>{n.confirmCount}</Tag>
                      )}
                    </span>
                    <span className="trace-node-duration">
                      {n.state === 'skipped' || n.state === 'pending' ? STATE_TEXT[n.state] : fmtDur(n.step?.duration_ms)}
                    </span>
                    {n.state === 'confirm' && (
                      <span style={{ fontSize: 11, color: 'var(--status-warning, #b7791f)', whiteSpace: 'nowrap' }}>
                        {STATE_TEXT.confirm}
                      </span>
                    )}
                  </div>
                </Tooltip>
              </React.Fragment>
            ))}
          </div>
        )}
      </div>

      {/* 步骤明细表 */}
      {showTable && run && (
        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title">
              <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ width: 15, height: 15 }}>
                <path d="M3 3v18h18" />
                <path d="M18 17V9" />
                <path d="M13 17V5" />
                <path d="M8 17v-3" />
              </svg>
              <span>步骤明细（CleanTask）</span>
            </div>
            <span className="tag tag-default">{stageNodes.length} 个步骤</span>
          </div>
          <div style={{ overflowX: 'auto' }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>阶段</th>
                  <th>状态</th>
                  <th>耗时</th>
                  <th>输入哈希</th>
                  <th>输出哈希</th>
                  <th>错误信息</th>
                  <th>完成时间</th>
                </tr>
              </thead>
              <tbody>
                {stageNodes.map((n) => (
                  <tr
                    key={n.key}
                    style={{ cursor: n.step && onNodeClick ? 'pointer' : 'default' }}
                    onClick={() => n.step && onNodeClick?.(n.step, n.key)}
                  >
                    <td className="font-medium">{n.label}</td>
                    <td>
                      <span
                        style={{
                          display: 'inline-block',
                          padding: '1px 8px',
                          borderRadius: 999,
                          fontSize: 11,
                          border: `1px solid ${STATE_COLOR[n.state]}`,
                          background: STATE_BG[n.state],
                          color: STATE_COLOR[n.state],
                        }}
                      >
                        {STATE_TEXT[n.state]}
                      </span>
                    </td>
                    <td className="font-mono">{fmtDur(n.step?.duration_ms)}</td>
                    <td className="font-mono text-sm">{shortHash(n.step?.input_hash)}</td>
                    <td className="font-mono text-sm">{shortHash(n.step?.output_hash)}</td>
                    <td style={{ maxWidth: 260 }}>
                      <Text type={n.step?.error ? 'danger' : 'secondary'} style={{ fontSize: 12 }} ellipsis={{ tooltip: n.step?.error }}>
                        {n.step?.error || '-'}
                      </Text>
                    </td>
                    <td className="font-mono text-sm">{fmtTime(n.step?.finished_at, 'MM-DD HH:mm:ss')}</td>
                  </tr>
                ))}
                <tr>
                  <td className="font-semibold">总计</td>
                  <td>
                    <span className="tag tag-primary">
                      {run.status === 'success' ? '完成' : run.status === 'failed' ? '失败' : '进行中'}
                    </span>
                  </td>
                  <td className="font-mono font-semibold">{fmtDur(stats.totalMs)}</td>
                  <td colSpan={4} />
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </Space>
  );
}