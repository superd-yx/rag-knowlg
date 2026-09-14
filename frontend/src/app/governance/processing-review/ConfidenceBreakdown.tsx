'use client';

import type { ReviewQueueItem } from '@/types';

/** 分数展示（0-1，保留两位；无分数显示占位符） */
export const fmtScore = (v?: number | null): string => (v == null ? '—' : Number(v).toFixed(2));

/** 文档问题项严重级文案（后端 severity：high/medium/low） */
const SEVERITY_LABELS: Record<string, string> = { high: '高', medium: '中', low: '低' };
/** 严重级 → .pill-status 语义色 */
const SEVERITY_TONES: Record<string, string> = { high: 'error', medium: 'warning', low: 'info' };

interface ConfidenceBreakdownProps {
  item: ReviewQueueItem;
  /** 生效低置信阈值（GET /governance/thresholds、回退队列响应 low_confidence_threshold） */
  threshold: number | null;
}

/**
 * 置信度拆解：五维「维度名 + 进度条 + 得分/满分」+ 合计分与阈值对比结论。
 * 文档问题项无 confidence_breakdown → 降级为严重级 + 问题项信息。
 */
export default function ConfidenceBreakdown({ item, threshold }: ConfidenceBreakdownProps) {
  const breakdown = item.confidence_breakdown;

  if (!breakdown || !breakdown.dimensions?.length) {
    const tone = SEVERITY_TONES[item.severity || ''] || 'muted';
    return (
      <>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', marginBottom: 'var(--space-3)' }}>
          <span className={`pill-status ${tone}`}>严重级 {item.severity ? SEVERITY_LABELS[item.severity] : '未知'}</span>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
            文档问题项无五维拆解，置信度按严重级映射为 {fmtScore(item.confidence)}
          </span>
        </div>
        <div style={{ fontSize: 'var(--text-base)', color: 'var(--text-primary)', lineHeight: 'var(--leading-relaxed)' }}>{item.question}</div>
        {item.answer?.trim() && (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginTop: 'var(--space-2)', lineHeight: 'var(--leading-relaxed)' }}>{item.answer}</div>
        )}
      </>
    );
  }

  const isLow = threshold != null && item.confidence != null && item.confidence < threshold;

  return (
    <>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
        {breakdown.dimensions.map((dim) => {
          const ratio = dim.max > 0 ? Math.max(0, Math.min(1, dim.score / dim.max)) : 0;
          return (
            <div key={dim.key} style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
              <div className="resource-bar-head">
                <span className="resource-bar-label">{dim.label}</span>
                <span className="resource-bar-value">
                  {fmtScore(dim.score)} / {fmtScore(dim.max)}
                </span>
              </div>
              <div className="resource-bar">
                <div
                  className="resource-bar-fill"
                  style={{ width: `${(ratio * 100).toFixed(1)}%`, background: 'var(--accent-primary)' }}
                />
              </div>
            </div>
          );
        })}
      </div>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 'var(--space-3)',
          flexWrap: 'wrap',
          marginTop: 'var(--space-4)',
          paddingTop: 'var(--space-3)',
          borderTop: '1px solid var(--border-subtle)',
        }}
      >
        <span className="pill-status info">合计 {fmtScore(breakdown.total)} / 1.00</span>
        <span className={`tag-pill ${isLow ? 'warning' : 'success'}`}>
          {threshold == null
            ? '阈值未知，请人工判断'
            : isLow
              ? `低于阈值 ${threshold.toFixed(2)}，建议人工确认`
              : `达到阈值 ${threshold.toFixed(2)}，可确认通过`}
        </span>
        <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>基础分 {fmtScore(breakdown.base)}</span>
      </div>
    </>
  );
}
