'use client';

import React from 'react';
import type {
  DocumentLifecycleStage,
  DocumentQualityGrade,
  DocumentQualityIssue,
  DocumentReviewStatus,
} from '@/types';
import { LIFECYCLE_STAGE_LABELS, REVIEW_STATUS_LABELS } from '@/types';

/** 生命周期阶段顺序（权威值：迁移 0072 / 后端 document_lifecycle.LIFECYCLE_STAGES） */
export const LIFECYCLE_STAGE_ORDER: DocumentLifecycleStage[] = [
  'admission',
  'processing',
  'published',
  'reviewing',
  'expired',
  'retired',
];

/** 五维度顺序（对齐后端 doc_quality.DIMENSIONS） */
export const DIMENSION_ORDER: string[] = [
  'completeness',
  'standardness',
  'timeliness',
  'consistency',
  'retrievability',
];

/** 维度中文名兜底（后端未下发 label 时使用；正常情况优先取 dimensions[key].label） */
export const DIMENSION_LABELS_FALLBACK: Record<string, string> = {
  completeness: '完整性',
  standardness: '规范性',
  timeliness: '时效性',
  consistency: '一致性',
  retrievability: '可检索性',
};

/** 语义色调（对应 globals.css 的 .tag-pill / .status-tag 变体） */
export type Tone = 'success' | 'warning' | 'error' | 'info' | 'default' | 'primary';

/** 问题项严重级中文（后端仅下发 high/medium/low） */
export const SEVERITY_LABELS: Record<string, string> = {
  high: '高',
  medium: '中',
  low: '低',
};

/** 阶段 → 语义色：发布/正常 → success；过期 → error；准入/加工 → info；淘汰 → 中性 */
export function stageTone(stage: DocumentLifecycleStage | string): Tone {
  if (stage === 'published') return 'success';
  if (stage === 'expired') return 'error';
  if (stage === 'admission' || stage === 'processing') return 'info';
  return 'default';
}

/** 质量分档 → 语义色：高 → success；低（不合格）→ warning；待加工 → info */
export function gradeTone(grade: DocumentQualityGrade | string): Tone {
  if (grade === 'high') return 'success';
  if (grade === 'low') return 'warning';
  if (grade === 'pending') return 'info';
  return 'default';
}

/** 问题严重级 → 语义色 */
export function severityTone(severity?: string | null): Tone {
  if (severity === 'high') return 'error';
  if (severity === 'medium') return 'warning';
  return 'default';
}

/** 分数展示（等宽两位小数；空值显示占位符） */
export function fmtScore(value?: number | null): string {
  return value == null ? '—' : Number(value).toFixed(2);
}

/** 问题项定位文案：优先后端 location，其次段落序号，最后规则名 */
export function issueLocation(issue: DocumentQualityIssue): string {
  const base =
    issue.location ||
    (issue.paragraph_index != null ? `第 ${issue.paragraph_index + 1} 段` : '整篇');
  return issue.rule ? `${base} · 规则 ${issue.rule}` : base;
}

/** 从问题项 location 读取后端写入的时间（形如 next_review_at=2025-01-01T00:00:00） */
function issueTimeByRule(issues: DocumentQualityIssue[] | undefined, rule: string): string | null {
  for (const it of issues || []) {
    if (!it || it.rule !== rule) continue;
    const m = /(\d{4}-\d{2}-\d{2})(?:[T ](\d{2}:\d{2}(?::\d{2})?))?/.exec(it.location || '');
    if (m) return m[2] ? `${m[1]}T${m[2]}` : m[1];
  }
  return null;
}

function daysSince(value: string | null): number | null {
  if (!value) return null;
  const t = Date.parse(value);
  if (Number.isNaN(t)) return null;
  const days = Math.floor((Date.now() - t) / 86400000);
  return days > 0 ? days : null;
}

export interface DocumentLifecycleTrackProps {
  /** 当前生命周期阶段 */
  stage: DocumentLifecycleStage;
  /** 复核状态（ok/due/overdue） */
  reviewStatus?: DocumentReviewStatus | null;
  /** 质量问题项（从时效性问题定位解析日期，得到「复核逾期 N 天」） */
  issues?: DocumentQualityIssue[];
}

/**
 * 文档生命周期轨道（准入 → 加工 → 发布 → 复核 → 过期 → 淘汰）
 *
 * 直接复用 globals.css 既有 .step-track / .step-track-node（.done/.current/.pending）
 * 与 .step-dot / .step-node-label / .step-connector，不新增样式。
 * 当前阶段处于逾期/过期时，.current 圆点内联叠加 warning / error 语义 token 呈现。
 */
export default function DocumentLifecycleTrack({
  stage,
  reviewStatus,
  issues,
}: DocumentLifecycleTrackProps) {
  const currentIndex = Math.max(0, LIFECYCLE_STAGE_ORDER.indexOf(stage));
  const expired = stage === 'expired';
  const overdue = !expired && reviewStatus === 'overdue';
  const tone: 'error' | 'warning' | null = expired ? 'error' : overdue ? 'warning' : null;

  const overdueDays = overdue ? daysSince(issueTimeByRule(issues, 'next_review_at')) : null;
  const annotation = expired
    ? '已过失效日期'
    : overdue
      ? overdueDays
        ? `复核逾期 ${overdueDays} 天`
        : '复核已逾期'
      : reviewStatus === 'due'
        ? '临近复核到期'
        : null;

  const dotStyle: React.CSSProperties | undefined = tone
    ? tone === 'error'
      ? {
          borderColor: 'var(--status-error)',
          background: 'var(--status-error-bg)',
          color: 'var(--status-error)',
        }
      : {
          borderColor: 'var(--status-warning)',
          background: 'var(--status-warning-bg)',
          color: 'var(--status-warning)',
        }
    : undefined;
  const labelStyle: React.CSSProperties | undefined = tone
    ? { color: tone === 'error' ? 'var(--status-error)' : 'var(--status-warning)' }
    : undefined;

  // 已达成集合：发布（及其前置阶段）在条目已进入发布及之后阶段时视为已达成（done），
  // 保证已发布文档的「发布」节点呈 绿底白勾 + 绿字，而非蓝色 current。
  const publishedReached = ['published', 'reviewing', 'expired', 'retired'].includes(stage);
  const isDoneFor = (s: string, i: number) =>
    i < currentIndex || (s === 'published' && publishedReached);

  return (
    <div>
      <div className="step-track">
        {LIFECYCLE_STAGE_ORDER.map((s, i) => {
          const done = isDoneFor(s, i);
          const isCurrent = i === currentIndex && !done;
          const cls = isCurrent ? 'current' : done ? 'done' : 'pending';
          return (
            <div key={s} className={`step-track-node ${cls}`}>
              <span className="step-dot" style={isCurrent && tone ? dotStyle : undefined}>
                {done || isCurrent ? '✓' : ''}
              </span>
              <span className="step-node-label" style={isCurrent && tone ? labelStyle : undefined}>
                {LIFECYCLE_STAGE_LABELS[s]}
              </span>
              {i < LIFECYCLE_STAGE_ORDER.length - 1 && <span className="step-connector" />}
            </div>
          );
        })}
      </div>
      <div
        style={{
          marginTop: 'var(--space-2)',
          display: 'flex',
          alignItems: 'center',
          gap: 'var(--space-2)',
          flexWrap: 'wrap',
        }}
      >
        {annotation && (
          <span className={`tag-pill ${tone || 'warning'}`} title={annotation}>
            {annotation}
          </span>
        )}
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
          复核状态：
          {reviewStatus ? REVIEW_STATUS_LABELS[reviewStatus] || reviewStatus : '未设置'}
        </span>
      </div>
    </div>
  );
}
