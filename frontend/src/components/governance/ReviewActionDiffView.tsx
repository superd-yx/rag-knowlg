'use client';
import React from 'react';
import type { ReviewActionEditDiff } from '@/types';

/**
 * 处置留痕编辑差异展示（复用既有 .audit-diff / .audit-diff-pre 样式）
 *
 * 对齐项目既有 JSON diff 呈现口径：编辑前用 error 语义、编辑后用 success 语义，
 * 支持问题 / 答案前后对比与文档问题项处置结果。
 */
export default function ReviewActionDiffView({ diff }: { diff: ReviewActionEditDiff }) {
  const { question: q, answer: a, issue } = diff;
  if (!q && !a && !issue) return null;

  return (
    <div className="audit-diff" style={{ marginTop: 'var(--space-2)' }}>
      {q && (
        <>
          <div className="audit-diff-col">
            <span className="audit-diff-label">问题 · 编辑前</span>
            <pre className="audit-diff-pre before">{q.before || '（空）'}</pre>
          </div>
          <div className="audit-diff-col">
            <span className="audit-diff-label">问题 · 编辑后</span>
            <pre className="audit-diff-pre after">{q.after || '（空）'}</pre>
          </div>
        </>
      )}
      {a && (
        <>
          <div className="audit-diff-col">
            <span className="audit-diff-label">答案 · 编辑前</span>
            <pre className="audit-diff-pre before">{a.before || '（空）'}</pre>
          </div>
          <div className="audit-diff-col">
            <span className="audit-diff-label">答案 · 编辑后</span>
            <pre className="audit-diff-pre after">{a.after || '（空）'}</pre>
          </div>
        </>
      )}
      {issue && (
        <div className="audit-diff-col" style={{ gridColumn: '1 / -1' }}>
          <span className="audit-diff-label">文档问题项处置</span>
          <pre className="audit-diff-pre">{`维度 ${issue.dim} · 第 ${issue.idx + 1} 项 → ${issue.status}`}</pre>
        </div>
      )}
    </div>
  );
}
