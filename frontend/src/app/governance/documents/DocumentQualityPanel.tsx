'use client';

import React from 'react';
import { useRouter } from 'next/navigation';
import { LinkOutlined } from '@ant-design/icons';
import type {
  DocumentActionType,
  DocumentGovernanceDetail,
  DocumentQualityDimension,
} from '@/types';
import {
  DOCUMENT_ACTION_LABELS,
  DOCUMENT_PROCESS_METHOD_LABELS,
  LIFECYCLE_STAGE_LABELS,
  QUALITY_GRADE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_TAG_LABELS,
} from '@/types';
import { fmtTime } from '@/lib/time';
import DocumentLifecycleTrack, {
  DIMENSION_LABELS_FALLBACK,
  DIMENSION_ORDER,
  SEVERITY_LABELS,
  fmtScore,
  gradeTone,
  issueLocation,
  severityTone,
  stageTone,
} from './DocumentLifecycleTrack';

/** 血缘来源类型标签（与 /governance/audit 血缘视图保持一致） */
const SOURCE_TYPE_LABELS: Record<string, string> = {
  document: '文件',
  sync: '同步记录',
  api: '接口',
};

export interface DocumentQualityPanelProps {
  detail: DocumentGovernanceDetail;
  /** 合格线（来自 GET /governance/thresholds，未加载时为 null） */
  passThreshold: number | null;
  /** 底部操作区（由页面注入，含只读/批量逻辑） */
  footer?: React.ReactNode;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <div className="history-section">
      <div className="history-section-title">{title}</div>
      {children}
    </div>
  );
}

/** 单维度进度行（维度名 + 进度条 + 分数 + 权重） */
function DimensionRow({ dimKey, dim }: { dimKey: string; dim: DocumentQualityDimension }) {
  const label = dim.label || DIMENSION_LABELS_FALLBACK[dimKey] || dimKey;
  const score = dim.score == null ? null : Number(dim.score);
  const pct = score == null ? 0 : Math.max(0, Math.min(100, Math.round(score * 100)));
  const weightPct = dim.weight == null ? null : Math.round(Number(dim.weight) * 100);
  return (
    <div>
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: 'var(--space-3)',
          marginBottom: 'var(--space-1)',
        }}
      >
        <span
          style={{
            fontSize: 'var(--text-base)',
            fontWeight: 'var(--font-medium)',
            color: 'var(--text-primary)',
          }}
        >
          {label}
        </span>
        <span style={{ display: 'inline-flex', alignItems: 'center', gap: 'var(--space-2)' }}>
          <span
            className="mono"
            style={{
              fontSize: 'var(--text-base)',
              fontWeight: 'var(--font-semibold)',
              color: 'var(--text-primary)',
            }}
          >
            {fmtScore(score)}
          </span>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
            权重 {weightPct == null ? '—' : `${weightPct}%`}
          </span>
        </span>
      </div>
      <div className="resource-bar">
        <div
          className="resource-bar-fill"
          style={{ width: `${pct}%`, background: 'var(--accent-primary)' }}
        />
      </div>
      <div
        style={{
          marginTop: 'var(--space-1)',
          fontSize: 'var(--text-xs)',
          color: 'var(--text-tertiary)',
        }}
      >
        {dim.issues.length > 0 ? `${dim.issues.length} 项问题` : '无问题项'}
      </div>
    </div>
  );
}

/**
 * 文档质量详情面板：质量总分 / 五维度明细 / 问题项 / 生命周期轨道 / 血缘 / 处置历史。
 * 数据来自 GET /governance/documents/{knowledge_id}，所有标签复用 types 中的枚举常量。
 */
export default function DocumentQualityPanel({
  detail,
  passThreshold,
  footer,
}: DocumentQualityPanelProps) {
  const router = useRouter();
  const score = detail.total_score == null ? null : Number(detail.total_score);
  const scoreColor =
    score == null
      ? 'var(--text-tertiary)'
      : passThreshold != null && score < passThreshold
        ? 'var(--status-warning)'
        : 'var(--status-success)';
  const conclusion =
    score == null
      ? '尚未解析正文（待加工），不计入合格率分母'
      : passThreshold == null
        ? '合格线加载中，暂无法判定'
        : score >= passThreshold
          ? `达到合格线（≥ ${passThreshold.toFixed(2)}）`
          : `低于合格线（< ${passThreshold.toFixed(2)}），建议退回修订或重新加工`;

  const dimKeys = [
    ...DIMENSION_ORDER.filter((k) => detail.dimensions[k]),
    ...Object.keys(detail.dimensions).filter((k) => !DIMENSION_ORDER.includes(k)),
  ];

  return (
    <div style={{ display: 'flex', flexDirection: 'column', minHeight: '100%' }}>
      {/* 文档标识 */}
      <div style={{ marginBottom: 'var(--space-4)' }}>
        <div
          style={{
            fontSize: 'var(--text-lg)',
            fontWeight: 'var(--font-semibold)',
            color: 'var(--text-primary)',
            lineHeight: 'var(--leading-tight)',
          }}
        >
          {detail.title}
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
          <span
            style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}
          >
            {detail.kb_name || '未知知识库'} · v{detail.version ?? '-'}
          </span>
          <span className={`tag-pill ${stageTone(detail.lifecycle_stage)}`}>
            {detail.lifecycle_stage_label ||
              LIFECYCLE_STAGE_LABELS[detail.lifecycle_stage] ||
              detail.lifecycle_stage}
          </span>
          {detail.review_status && (
            <span
              className={`tag-pill ${
                detail.review_status === 'overdue'
                  ? 'warning'
                  : detail.review_status === 'due'
                    ? 'info'
                    : 'success'
              }`}
            >
              {detail.review_status_label ||
                REVIEW_STATUS_LABELS[detail.review_status] ||
                detail.review_status}
            </span>
          )}
          {detail.review_tag && (
            <span className="tag-pill warning">
              {REVIEW_TAG_LABELS[detail.review_tag] || detail.review_tag}
            </span>
          )}
          {detail.classification && (
            <span className="tag-pill default">密级 {detail.classification}</span>
          )}
        </div>
      </div>

      {/* 1. 质量总分 */}
      <Section title="质量总分">
        <div
          style={{
            display: 'flex',
            alignItems: 'baseline',
            gap: 'var(--space-3)',
            flexWrap: 'wrap',
          }}
        >
          <span
            style={{
              fontFamily: 'var(--font-display)',
              fontSize: 'var(--text-3xl)',
              fontWeight: 'var(--font-semibold)',
              color: scoreColor,
              fontVariantNumeric: 'tabular-nums',
              lineHeight: 'var(--leading-tight)',
            }}
          >
            {score == null ? '待加工' : score.toFixed(2)}
          </span>
          <span className={`tag-pill ${gradeTone(detail.grade)}`}>
            {QUALITY_GRADE_LABELS[detail.grade] || detail.grade}
          </span>
          {Array.isArray(detail.process_methods) && detail.process_methods.length > 0 && (
            <span
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 'var(--space-2)',
                flexWrap: 'wrap',
              }}
            >
              {detail.process_methods.map((m) => (
                <span key={m} className="tag-pill default">
                  {m === 'qa_generation'
                    ? `${DOCUMENT_PROCESS_METHOD_LABELS[m]} · ${detail.qa_pair_count ?? 0}对`
                    : `${DOCUMENT_PROCESS_METHOD_LABELS[m]} · ${detail.chunk_count ?? 0}切片`}
                </span>
              ))}
            </span>
          )}
          <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            问题项 {detail.issue_count} 项
          </span>
        </div>
        <div
          style={{
            marginTop: 'var(--space-2)',
            fontSize: 'var(--text-base)',
            color: score != null && passThreshold != null && score < passThreshold
              ? 'var(--status-warning)'
              : 'var(--text-secondary)',
          }}
        >
          {conclusion}
        </div>
      </Section>

      {/* 2. 五维度明细 */}
      <Section title="五维度明细">
        {dimKeys.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            暂无维度评分（文档尚未完成质量评估）
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            {dimKeys.map((k) => (
              <DimensionRow key={k} dimKey={k} dim={detail.dimensions[k]} />
            ))}
          </div>
        )}
      </Section>

      {/* 3. 问题项 */}
      <Section title="问题项">
        {detail.issues.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            未发现问题项
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
            {detail.issues.map((it, i) => (
              <div
                key={`${it.dimension || 'dim'}-${it.idx ?? i}`}
                style={{
                  padding: 'var(--space-2) var(--space-3)',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--bg-subtle)',
                  border: '1px solid var(--border-subtle)',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 'var(--space-2)',
                    flexWrap: 'wrap',
                  }}
                >
                  <span className={`tag-pill ${severityTone(it.severity)}`}>
                    {SEVERITY_LABELS[it.severity || ''] || '—'}风险
                  </span>
                  <span style={{ fontSize: 'var(--text-base)', color: 'var(--text-primary)' }}>
                    {it.description || '—'}
                  </span>
                </div>
                <div
                  style={{
                    marginTop: 'var(--space-1)',
                    display: 'flex',
                    gap: 'var(--space-3)',
                    flexWrap: 'wrap',
                    fontSize: 'var(--text-xs)',
                    color: 'var(--text-tertiary)',
                  }}
                >
                  <span>定位：{issueLocation(it)}</span>
                  {it.deduction != null && <span>扣分 {fmtScore(it.deduction)}</span>}
                  {it.status && <span>状态：{it.status}</span>}
                </div>
                {it.excerpt && (
                  <div
                    className="mono"
                    style={{
                      marginTop: 'var(--space-1)',
                      fontSize: 'var(--text-xs)',
                      color: 'var(--text-secondary)',
                    }}
                  >
                    “{it.excerpt}”
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </Section>

      {/* 4. 负反馈建议（反馈者姓名工号 + 建议；含 QA 转来的 doc_issue） */}
      {(detail.negative_count || (detail.negative_feedback_suggestions?.length ?? 0) > 0) && (
        <Section title={`负反馈建议${detail.negative_count ? `（${detail.negative_count}）` : ''}`}>
          {Array.isArray(detail.negative_feedback_suggestions) &&
          detail.negative_feedback_suggestions.length > 0 ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
              {detail.negative_feedback_suggestions.map((fb, idx) => (
                <div
                  key={fb.feedback_id || idx}
                  style={{
                    padding: 'var(--space-2) var(--space-3)',
                    borderRadius: 'var(--radius-md)',
                    background: 'var(--bg-subtle)',
                    border: '1px solid var(--border-subtle)',
                  }}
                >
                  <div
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 'var(--space-2)',
                      flexWrap: 'wrap',
                      fontSize: 'var(--text-xs)',
                    }}
                  >
                    <span className="tag-pill info">{fb.user_name || '匿名'}</span>
                    {fb.employee_no && <span className="mono">工号 {fb.employee_no}</span>}
                    {fb.created_at && (
                      <span style={{ color: 'var(--text-tertiary)' }}>
                        {fmtTime(fb.created_at, 'YYYY-MM-DD HH:mm:ss')}
                      </span>
                    )}
                  </div>
                  {fb.comment && (
                    <div
                      style={{
                        marginTop: 'var(--space-1)',
                        fontSize: 'var(--text-base)',
                        color: 'var(--text-secondary)',
                      }}
                    >
                      {fb.comment}
                    </div>
                  )}
                </div>
              ))}
            </div>
          ) : (
            <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
              暂无负反馈建议明细
            </div>
          )}
        </Section>
      )}

      {/* 5. 生命周期轨道 */}
      <Section title="生命周期轨道">
        <DocumentLifecycleTrack
          stage={detail.lifecycle_stage}
          reviewStatus={detail.review_status}
          issues={detail.issues}
        />
        {detail.violations.length > 0 && (
          <div
            style={{
              marginTop: 'var(--space-2)',
              display: 'flex',
              flexDirection: 'column',
              gap: 'var(--space-1)',
            }}
          >
            {detail.violations.map((v, i) => (
              <div
                key={`${v.rule}-${i}`}
                style={{ fontSize: 'var(--text-xs)', color: 'var(--status-warning)' }}
              >
                规则 {v.rule}：{v.reason}
              </div>
            ))}
          </div>
        )}
      </Section>

      {/* 5. 血缘 */}
      <Section title="血缘">
        {detail.lineage.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            暂无血缘记录（尚未经治理链路发布）
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
            {detail.lineage.map((c, i) => (
              <div
                key={`${c.run_id}-${i}`}
                style={{
                  padding: 'var(--space-2) var(--space-3)',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--bg-subtle)',
                  border: '1px solid var(--border-subtle)',
                }}
              >
                <div
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 'var(--space-2)',
                    flexWrap: 'wrap',
                  }}
                >
                  <span
                    className="mono"
                    style={{
                      fontSize: 'var(--text-xs)',
                      fontWeight: 'var(--font-semibold)',
                      color: 'var(--text-primary)',
                    }}
                  >
                    {c.run_id}
                  </span>
                  <span className="tag-pill default">
                    {SOURCE_TYPE_LABELS[c.source_type || ''] || c.source_type || '-'}
                  </span>
                  <span className="tag-pill default">v{c.version ?? '-'}</span>
                  {c.quality_score != null && (
                    <span
                      className={`tag-pill ${
                        c.quality_score >= 0.9
                          ? 'success'
                          : c.quality_score >= 0.6
                            ? 'info'
                            : 'warning'
                      }`}
                    >
                      质量 {Math.round(c.quality_score * 100)}%
                    </span>
                  )}
                  <span
                    style={{
                      marginLeft: 'auto',
                      fontSize: 'var(--text-xs)',
                      color: 'var(--text-tertiary)',
                    }}
                  >
                    {fmtTime(c.created_at, 'YYYY-MM-DD HH:mm:ss')}
                  </span>
                  <button
                    className="btn-text"
                    style={{ marginLeft: 'auto' }}
                    onClick={() =>
                      router.push(
                        `/governance/lineage-trace?asset_id=${detail.knowledge_id}&run_id=${c.run_id}`,
                      )
                    }
                  >
                    <LinkOutlined /> 在血缘视图查看
                  </button>
                </div>
                <div
                  className="mono"
                  style={{
                    marginTop: 'var(--space-1)',
                    fontSize: 'var(--text-xs)',
                    color: 'var(--text-tertiary)',
                  }}
                >
                  段落哈希 {c.paragraph_hash || '-'}
                </div>
              </div>
            ))}
          </div>
        )}
      </Section>

      {/* 6. 处置历史 */}
      <Section title="处置历史">
        {detail.actions.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            暂无处置记录
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column' }}>
            {detail.actions.map((a) => (
              <div
                key={a.id}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  gap: 'var(--space-3)',
                  padding: 'var(--space-2) 0',
                  borderBottom: '1px solid var(--border-subtle)',
                }}
              >
                <span className="tag-pill primary">
                  {DOCUMENT_ACTION_LABELS[a.action as DocumentActionType] || a.action}
                </span>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ fontSize: 'var(--text-base)', color: 'var(--text-primary)' }}>
                    {a.note || '（无备注）'}
                  </div>
                  <div
                    style={{
                      marginTop: 'var(--space-1)',
                      fontSize: 'var(--text-xs)',
                      color: 'var(--text-tertiary)',
                    }}
                  >
                    处置人 {a.actor_id ? a.actor_id.slice(0, 8) : '系统'} ·{' '}
                    {fmtTime(a.created_at, 'YYYY-MM-DD HH:mm:ss')}
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
      </Section>

      {footer && (
        <div
          style={{
            marginTop: 'auto',
            paddingTop: 'var(--space-4)',
            borderTop: '1px solid var(--border-default)',
            display: 'flex',
            gap: 'var(--space-2)',
            flexWrap: 'wrap',
          }}
        >
          {footer}
        </div>
      )}
    </div>
  );
}
