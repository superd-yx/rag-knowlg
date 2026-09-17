'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { Alert, Typography } from 'antd';
import { useRouter } from 'next/navigation';
import {
  AimOutlined, FileDoneOutlined, FileTextOutlined, ControlOutlined, ApiOutlined,
  NodeIndexOutlined, FileProtectOutlined, RiseOutlined,
  PlayCircleOutlined, RightOutlined, ReloadOutlined, ClockCircleOutlined, AlertOutlined,
  QuestionCircleOutlined, ApartmentOutlined,
} from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type {
  ReviewQueueResponse, DocumentLifecycleStats, GovernanceMetricsResponse, GovernancePipelineRun,
} from '@/types';
import { fmtTime } from '@/lib/time';
import LifecycleArchitectureDiagram from '@/components/governance/LifecycleArchitectureDiagram';

const { Text } = Typography;

/** 治理域快捷入口（与侧边栏「数据治理」组对齐；治理总览为当前页故不重复，演示中心已迁运营中心） */
const QUICK_ENTRIES: Array<{ path: string; name: string; desc: string; icon: React.ReactNode }> = [
  { path: '/governance/documents', name: '文档治理', desc: '质量分档 · 生命周期 · 复核处置', icon: <FileTextOutlined /> },
  { path: '/governance/qa', name: 'QA治理', desc: '问答对统计 · 筛选 · 详情与批量处置', icon: <FileDoneOutlined /> },
  { path: '/governance/pipeline', name: '加工流水线', desc: '加工批次 · 加工确认 · 治理链路追踪', icon: <PlayCircleOutlined /> },
  { path: '/governance/rules', name: '质量与规则', desc: '清洗/去重/校验/质量阈值', icon: <ControlOutlined /> },
  { path: '/governance/connectors', name: '数据源接入', desc: '连接器与统一注册表', icon: <ApiOutlined /> },
  { path: '/governance/lineage-trace', name: '图谱与血缘', desc: '资产血缘与图谱探查双视图', icon: <NodeIndexOutlined /> },
  { path: '/governance/audit', name: '审计追溯', desc: '治理处置留痕与操作审计', icon: <FileProtectOutlined /> },
  { path: '/governance/effectiveness', name: '成效度量', desc: '8 项治理成效指标与目标对比', icon: <RiseOutlined /> },
];

/** 加工步骤中文标签（与 PipelineFlowDiagram STAGES 对齐） */
const STEP_LABELS: Record<string, string> = {
  parse: '解析', clean: '清洗', extract: '抽取', generate_qa: 'QA 生成',
  validate: '校验', build_graph: '图谱构建', publish: '发布', done: '完成',
};

const STATUS_META: Record<string, { label: string; cls: string }> = {
  success: { label: '成功', cls: 'success' },
  failed: { label: '失败', cls: 'failed' },
  running: { label: '运行中', cls: 'running' },
  pending: { label: '排队中', cls: 'muted' },
};

const fmtPct = (v?: number | null) => (v == null ? '—' : `${Math.round(v * 100)}`);

function StatCard({ icon, label, value, unit, hint, onClick }: {
  icon: React.ReactNode;
  label: string;
  value: React.ReactNode;
  unit?: string;
  hint?: React.ReactNode;
  onClick: () => void;
}) {
  return (
    <div
      className="stat-card"
      role="button"
      tabIndex={0}
      onClick={onClick}
      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onClick(); } }}
      style={{ cursor: 'pointer', textAlign: 'left' }}
    >
      <div className="stat-card-label">{icon}<span>{label}</span></div>
      <div className="stat-card-value">
        {value}
        {unit && <span className="stat-card-unit">{unit}</span>}
      </div>
      <div className="muted" style={{ fontSize: 'var(--text-xs)' }}>{hint}</div>
    </div>
  );
}

/**
 * 数据治理工作台（治理总览首页 /governance）。
 *
 * 四张指标卡（待确认 / 文档质量合格率 / 生命周期风险 / 自动化率）均可下钻到对应子页；
 * 右侧为治理域快捷入口，下方为最近加工批次。任一接口失败仅降级该模块，不整页报错。
 */
export default function GovernanceOverviewPage() {
  const router = useRouter();
  const [loading, setLoading] = useState(true);
  const [review, setReview] = useState<ReviewQueueResponse | null>(null);
  const [docStats, setDocStats] = useState<DocumentLifecycleStats | null>(null);
  const [metrics, setMetrics] = useState<GovernanceMetricsResponse | null>(null);
  const [runs, setRuns] = useState<GovernancePipelineRun[]>([]);
  const [failed, setFailed] = useState<string[]>([]);
  const [lastUpdate, setLastUpdate] = useState<Date | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const failedSections: string[] = [];
    const [reviewRes, docRes, metricRes, runRes] = await Promise.all([
      governanceApi.getReviewQueue({ page: 1, page_size: 1 })
        .catch(() => { failedSections.push('待确认项'); return null; }),
      governanceApi.getDocumentStats()
        .catch(() => { failedSections.push('文档治理统计'); return null; }),
      governanceApi.getMetrics()
        .catch(() => { failedSections.push('治理成效'); return null; }),
      governanceApi.listPipelineRuns({ page: 1, page_size: 5 })
        .catch(() => { failedSections.push('加工批次'); return null; }),
    ]);

    setReview(reviewRes?.data?.data ?? null);
    setDocStats(docRes?.data?.data ?? null);
    setMetrics(metricRes?.data?.data ?? null);
    setRuns(runRes?.data?.data?.items ?? []);
    setFailed(failedSections);
    setLastUpdate(new Date());
    setLoading(false);
  }, []);

  useEffect(() => { load(); }, [load]);

  const reviewCounts = {
    qa: review?.counts?.qa ?? 0,
    graph: review?.counts?.graph ?? 0,
    docissue: review?.counts?.docissue ?? 0,
  };
  const reviewTotal = review
    ? (review.total ?? (reviewCounts.qa + reviewCounts.graph + reviewCounts.docissue))
    : null;
  const passRate = docStats?.pass_rate ?? null;
  const riskTotal = docStats ? (docStats.review_overdue || 0) + (docStats.expired || 0) : null;
  const automationRate = metrics?.values?.automation_rate ?? null;

  // 卡片副文案：加载中 / 已加载 / 降级（接口失败）三态
  const cardHint = (loaded: boolean, ok: string, fail: string) => (loading && !loaded ? '加载中…' : loaded ? ok : fail);

  return (
    <div style={{ maxWidth: 1280 }}>
      {/* 页头 */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-4)', marginBottom: 'var(--space-5)', flexWrap: 'wrap' }}>
        <div>
          <h2 className="page-title">数据治理工作台</h2>
          <Text className="page-subtitle" style={{ display: 'block', marginTop: 'var(--space-1)' }}>
            治理域总览：待确认、文档质量、生命周期风险与成效指标一屏掌握；点击指标卡可下钻到对应子页。
          </Text>
        </div>
        <button className="btn-ghost" onClick={() => load()} type="button">
          <ReloadOutlined /> 刷新
        </button>
      </div>

      {failed.length > 0 && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 'var(--space-4)' }}
          message="部分治理数据加载失败（已降级展示）"
          description={`以下模块接口暂不可用：${failed.join('、')}。页面其余内容不受影响，可点击「刷新」重试。`}
        />
      )}

      <div style={{ display: 'flex', gap: 'var(--space-5)', alignItems: 'flex-start', flexWrap: 'wrap' }}>
        {/* 左：指标卡 + 最近加工批次 */}
        <div style={{ flex: '1 1 640px', minWidth: 0 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 'var(--space-4)' }}>
            <StatCard
              icon={<ClockCircleOutlined />}
              label="待确认项"
              value={reviewTotal ?? '—'}
              unit="项"
              hint={cardHint(
                !!review,
                `图谱确认 ${reviewCounts.graph} · 文档问题 ${reviewCounts.docissue}（点击进入加工确认队列）`,
                '确认队列数据暂不可用',
              )}
              onClick={() => router.push('/governance/pipeline?tab=review')}
            />
            <StatCard
              icon={<QuestionCircleOutlined />}
              label="QA待确认"
              value={reviewCounts.qa}
              unit="项"
              hint={cardHint(
                !!review,
                '待审核问答对（点击进入 QA 治理）',
                '确认队列数据暂不可用',
              )}
              onClick={() => router.push('/governance/qa')}
            />
            <StatCard
              icon={<AimOutlined />}
              label="文档质量合格率"
              value={fmtPct(passRate)}
              unit={passRate == null ? undefined : '%'}
              hint={cardHint(
                !!docStats,
                `已评估 ${docStats?.pass_evaluated ?? 0} · 合格 ${docStats?.pass_passed ?? 0}（分母排除待加工）`,
                '文档治理统计暂不可用',
              )}
              onClick={() => router.push('/governance/documents')}
            />
            <StatCard
              icon={<AlertOutlined />}
              label="生命周期风险"
              value={riskTotal ?? '—'}
              unit="项"
              hint={cardHint(
                !!docStats,
                `复核逾期 ${docStats?.review_overdue ?? 0} · 已过期 ${docStats?.expired ?? 0}`,
                '生命周期数据暂不可用',
              )}
              onClick={() => router.push('/governance/documents?review_status=overdue')}
            />
            <StatCard
              icon={<RiseOutlined />}
              label="加工自动化率"
              value={fmtPct(automationRate)}
              unit={automationRate == null ? undefined : '%'}
              hint={cardHint(
                !!metrics,
                '置信度达标项 ÷ 加工产出总项（治理成效指标）',
                '治理成效数据暂不可用',
              )}
              onClick={() => router.push('/governance/effectiveness')}
            />
          </div>

          <div className="section-card" style={{ marginTop: 'var(--space-4)' }}>
            <div className="section-card-header">
              <div className="section-card-title">最近加工批次</div>
              <button className="btn-text" type="button" onClick={() => router.push('/governance/pipeline?tab=runs')}>
                查看全部 <RightOutlined style={{ fontSize: 10 }} />
              </button>
            </div>
            <div className="section-card-body">
              {loading ? (
                <div className="loading-state" style={{ padding: 'var(--space-6)' }}>
                  <span className="loading-spinner" />
                  <span className="loading-text">加载治理总览…</span>
                </div>
              ) : (
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>批次</th>
                      <th>状态</th>
                      <th>当前步骤</th>
                      <th>时间</th>
                    </tr>
                  </thead>
                  <tbody>
                    {runs.length === 0 ? (
                      <tr>
                        <td colSpan={4} className="text-tertiary">暂无加工批次记录</td>
                      </tr>
                    ) : runs.map((r) => {
                      const meta = STATUS_META[r.status] || { label: r.status, cls: 'muted' };
                      return (
                        <tr key={r.run_id}>
                          <td className="font-mono text-sm">{r.run_id}</td>
                          <td><span className={`status-tag ${meta.cls}`}>{meta.label}</span></td>
                          <td>{STEP_LABELS[r.current_step || ''] || r.current_step || '-'}</td>
                          <td className="text-sm text-tertiary">{fmtTime(r.finished_at || r.created_at)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
              {lastUpdate && (
                <div className="muted" style={{ fontSize: 'var(--text-xs)', marginTop: 'var(--space-3)' }}>
                  最后更新 {lastUpdate.toLocaleTimeString('zh-CN', { hour12: false })}
                </div>
              )}
            </div>
          </div>
        </div>

        {/* 右：治理域快捷入口 */}
        <aside className="settings-nav" style={{ flex: '0 0 300px', minWidth: 260 }}>
          <div className="settings-nav-group">
            <div className="settings-nav-group-title">治理域导航</div>
            {QUICK_ENTRIES.map((item) => (
              <div
                key={item.path}
                className="settings-nav-item"
                role="button"
                tabIndex={0}
                onClick={() => router.push(item.path)}
                onKeyDown={(e) => { if (e.key === 'Enter') router.push(item.path); }}
              >
                <span className="settings-nav-item-icon">{item.icon}</span>
                <span className="settings-nav-item-text">
                  <span className="settings-nav-item-name">{item.name}</span>
                  <span className="settings-nav-item-desc">{item.desc}</span>
                </span>
                <RightOutlined style={{ marginLeft: 'auto', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }} />
              </div>
            ))}
          </div>
        </aside>

        {/* 数据全生命周期架构图（双泳道：知识文档线 + QA 线 + 治理贯穿） */}
        <LifecycleArchitectureDiagram />
      </div>
    </div>
  );
}
