'use client';

import type { ReviewQueueItem, ReviewQueueSourceType } from '@/types';
import { REVIEW_QUEUE_SOURCE_LABELS } from '@/types';
import { fmtRelative } from '@/lib/time';
import { fmtScore } from './ConfidenceBreakdown';

/** 来源 → .tag-pill 语义色 */
export const SOURCE_TONES: Record<ReviewQueueSourceType, string> = {
  qa: 'info',
  graph: 'primary',
  docissue: 'warning',
};

interface ReviewQueueListProps {
  items: ReviewQueueItem[];
  total: number;
  page: number;
  pageSize: number;
  loading: boolean;
  /** 生效低置信阈值（null 表示未知，不做低置信着色） */
  threshold: number | null;
  activeId: string | null;
  selectedIds: string[];
  onActivate: (item: ReviewQueueItem) => void;
  onToggleSelect: (id: string) => void;
  onPageChange: (page: number) => void;
  onPageSizeChange: (size: number) => void;
  /** 本页无项时的提示文案 */
  emptyHint?: string;
}

/** 队列列表（主从布局左栏）：来源标签 / 问题 / 置信度 / 标记 / 批次 / 入队时间 */
export default function ReviewQueueList({
  items,
  total,
  page,
  pageSize,
  loading,
  threshold,
  activeId,
  selectedIds,
  onActivate,
  onToggleSelect,
  onPageChange,
  onPageSizeChange,
  emptyHint,
}: ReviewQueueListProps) {
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  return (
    <div style={{ width: '42%', flexShrink: 0, display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', maxHeight: 640, overflowY: 'auto' }}>
        {loading ? (
          <div className="loading-state" style={{ padding: 'var(--space-8) var(--space-4)' }}>
            <div className="loading-spinner" />
            <span className="loading-text">队列加载中…</span>
          </div>
        ) : items.length === 0 ? (
          <div style={{ padding: 'var(--space-6)', textAlign: 'center', fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            {emptyHint || '当前页暂无队列项'}
          </div>
        ) : (
          items.map((item) => {
            const active = activeId === item.id;
            const checked = selectedIds.includes(item.id);
            const low = threshold != null && item.confidence != null && item.confidence < threshold;
            return (
              <div
                key={item.id}
                onClick={() => onActivate(item)}
                style={{
                  padding: 'var(--space-3)',
                  cursor: 'pointer',
                  borderRadius: 'var(--radius-card)',
                  border: `1px solid ${active ? 'var(--accent-primary-border)' : 'var(--border-default)'}`,
                  borderLeft: `3px solid ${active ? 'var(--accent-primary)' : 'transparent'}`,
                  background: active ? 'var(--accent-primary-soft)' : 'var(--bg-surface)',
                  transition: 'background 120ms, border-color 120ms',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', marginBottom: 'var(--space-2)', flexWrap: 'wrap' }}>
                  <input
                    type="checkbox"
                    className="cb"
                    checked={checked}
                    title="加入批量处置"
                    onClick={(e) => e.stopPropagation()}
                    onChange={() => onToggleSelect(item.id)}
                  />
                  <span className={`tag-pill ${SOURCE_TONES[item.item_type] || 'default'}`}>
                    {REVIEW_QUEUE_SOURCE_LABELS[item.item_type] || item.item_type}
                  </span>
                  {item.to_approval ? (
                    <span className="status-tag running">已转审批</span>
                  ) : (
                    <span className="status-tag warning">需确认</span>
                  )}
                  <span
                    title="置信度（低于生效阈值为低置信）"
                    style={{
                      marginLeft: 'auto',
                      fontFamily: 'var(--font-mono)',
                      fontSize: 'var(--text-sm)',
                      fontWeight: 'var(--font-semibold)',
                      color: low ? 'var(--status-warning)' : 'var(--text-secondary)',
                    }}
                  >
                    {fmtScore(item.confidence)}
                  </span>
                </div>
                <div
                  style={{
                    fontSize: 'var(--text-base)',
                    fontWeight: 'var(--font-medium)',
                    color: 'var(--text-primary)',
                    lineHeight: 'var(--leading-normal)',
                    marginBottom: 'var(--space-2)',
                    display: '-webkit-box',
                    WebkitLineClamp: 2,
                    WebkitBoxOrient: 'vertical',
                    overflow: 'hidden',
                  }}
                >
                  {item.question}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                  <span
                    style={{ maxWidth: 180, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                    title={item.knowledge_title || item.knowledge_id}
                  >
                    {item.knowledge_title || '关联知识条目未知'}
                  </span>
                  {item.run_id && (
                    <span
                      className="mono"
                      style={{ maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      title={`来源批次 ${item.run_id}`}
                    >
                      批次 {item.run_id}
                    </span>
                  )}
                  <span style={{ marginLeft: 'auto' }}>{fmtRelative(item.enqueued_at)}</span>
                </div>
              </div>
            );
          })
        )}
      </div>

      {total > 0 && (
        <div className="pagination-bar">
          <span className="pagination-info">
            共 <strong>{total}</strong> 条记录，第 {page} / {totalPages} 页
          </span>
          <div className="pagination-ctrl">
            <button className="page-btn" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
              上一页
            </button>
            <button className="page-btn" disabled={page >= totalPages} onClick={() => onPageChange(page + 1)}>
              下一页
            </button>
            <select
              className="page-size-select"
              value={pageSize}
              onChange={(e) => onPageSizeChange(Number(e.target.value))}
            >
              <option value={10}>10 条/页</option>
              <option value={20}>20 条/页</option>
              <option value={50}>50 条/页</option>
            </select>
          </div>
        </div>
      )}
    </div>
  );
}
