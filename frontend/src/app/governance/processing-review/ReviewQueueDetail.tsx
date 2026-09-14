'use client';

import { useEffect, useState } from 'react';
import { Button, Input, Modal, Tooltip, message } from 'antd';
import { CheckOutlined, CloseOutlined, EditOutlined, LinkOutlined, ReloadOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import type { LowConfidenceItem, ReviewActionEditDiff, ReviewActionRecord, ReviewQueueAction, ReviewQueueItem } from '@/types';
import { REVIEW_ACTION_LABELS, REVIEW_QUEUE_SOURCE_LABELS } from '@/types';
import { fmtRelative, fmtTime } from '@/lib/time';
import ConfidenceBreakdown, { fmtScore } from './ConfidenceBreakdown';
import { SOURCE_TONES } from './ReviewQueueList';

/** 处置动作文案：优先复用 REVIEW_ACTION_LABELS，兼容后端的 to_approval 等未收录动作 */
const actionLabel = (action: string): string =>
  REVIEW_ACTION_LABELS[action as ReviewQueueAction] || action;

/** 留痕中的编辑差异（问题/答案前后对比 + 文档问题项处置） */
function EditDiffView({ diff }: { diff: ReviewActionEditDiff }) {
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

interface ReviewQueueDetailProps {
  item: ReviewQueueItem;
  /** 生效低置信阈值（null 表示未知） */
  threshold: number | null;
  /** 非治理角色 → 只读 */
  readonly: boolean;
  actionLoading: boolean;
  history: ReviewActionRecord[];
  historyLoading: boolean;
  historyError: string | null;
  onReloadHistory: () => void;
  onApprove: () => void;
  onReject: () => void;
  onEditApprove: (question: string, answer: string) => void;
  lowConfidenceItems: LowConfidenceItem[] | null;
  lowConfidenceLoading: boolean;
  lowConfidenceError: string | null;
  onLoadLowConfidence: () => void;
}

/** 队列项详情面板：问题/答案 · 置信度拆解 · 证据片段 · 来源 · 处置留痕 + 底部操作区 */
export default function ReviewQueueDetail({
  item,
  threshold,
  readonly,
  actionLoading,
  history,
  historyLoading,
  historyError,
  onReloadHistory,
  onApprove,
  onReject,
  onEditApprove,
  lowConfidenceItems,
  lowConfidenceLoading,
  lowConfidenceError,
  onLoadLowConfidence,
}: ReviewQueueDetailProps) {
  const router = useRouter();
  const [editOpen, setEditOpen] = useState(false);
  const [editQuestion, setEditQuestion] = useState('');
  const [editAnswer, setEditAnswer] = useState('');
  const [lowConfOpen, setLowConfOpen] = useState(false);

  // 切换队列项：重置就地编辑内容
  useEffect(() => {
    setEditQuestion(item.question || '');
    setEditAnswer(item.answer || '');
    setEditOpen(false);
  }, [item.id, item.question, item.answer]);

  const evidence = item.evidence;
  const hasAnswer = !!item.answer?.trim();
  const hasEvidence = !!(evidence && (evidence.snippet?.trim() || evidence.document || evidence.rule));
  const edited = editQuestion !== (item.question || '') || editAnswer !== (item.answer || '');
  const isDocIssue = item.item_type === 'docissue';

  const goKnowledge = () => {
    message.info(`跳转知识库查看「${item.knowledge_title || item.knowledge_id}」（知识条目 ID：${item.knowledge_id}）`);
    router.push('/knowledge');
  };

  const handleLoadLowConfidence = () => {
    setLowConfOpen(true);
    onLoadLowConfidence();
  };

  const handleEditSubmit = () => {
    if (readonly) {
      message.warning('需治理角色，当前为只读');
      return;
    }
    onEditApprove(editQuestion, editAnswer);
  };

  return (
    <>
      <div className="section-card" style={{ flex: 1, minWidth: 0 }}>
        <div className="section-card-header">
          <div className="section-card-title">
            <span className={`tag-pill ${SOURCE_TONES[item.item_type] || 'default'}`}>
              {REVIEW_QUEUE_SOURCE_LABELS[item.item_type] || item.item_type}
            </span>
            {item.to_approval ? <span className="status-tag running">已转审批</span> : <span className="status-tag warning">需确认</span>}
            <span style={{ fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>{item.id}</span>
          </div>
          <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>入队 {fmtRelative(item.enqueued_at)}</span>
        </div>

        <div className="section-card-body" style={{ paddingTop: 'var(--space-4)' }}>
          {/* 1. 问题 / 答案 */}
          <div className="history-section">
            <div className="history-section-title">问题 / 答案</div>
            <div style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--font-medium)', color: 'var(--text-primary)', lineHeight: 'var(--leading-relaxed)' }}>
              {item.question || '—'}
            </div>
            {hasAnswer && (
              <div className="history-output-box" style={{ marginTop: 'var(--space-2)' }}>
                {item.answer}
              </div>
            )}
          </div>

          {/* 2. 置信度拆解 */}
          <div className="history-section">
            <div className="history-section-title">置信度拆解</div>
            <ConfidenceBreakdown item={item} threshold={threshold} />
          </div>

          {/* 3. 证据片段 */}
          <div className="history-section">
            <div className="history-section-title">证据片段</div>
            {hasEvidence ? (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                <div className="history-output-box">{evidence?.snippet?.trim() || '（无命中原文）'}</div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                  {evidence?.document && <span>出处文档：{evidence.document}</span>}
                  {evidence?.chunk_index != null && <span>章节 / 分段：第 {evidence.chunk_index + 1} 段</span>}
                  {evidence?.rule && <span>命中规则：{evidence.rule}</span>}
                  {evidence?.chunk_id && <span className="mono">切片 {evidence.chunk_id}</span>}
                </div>
                <div>
                  <button className="btn-text" onClick={goKnowledge}>
                    <LinkOutlined /> 跳转关联知识条目
                  </button>
                </div>
              </div>
            ) : (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>该队列项暂无证据片段引用。</div>
            )}
          </div>

          {/* 4. 来源 */}
          <div className="history-section">
            <div className="history-section-title">来源</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
              <div>
                来源批次（run_id）：<span className="mono">{item.run_id || '—'}</span>
              </div>
              <div>
                关联知识条目：{item.knowledge_title || '—'}
                <span className="mono" style={{ marginLeft: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                  {item.knowledge_id}
                </span>
              </div>
              <div>
                所属知识库（kb_id）：<span className="mono">{item.kb_id || '—'}</span>
              </div>
              <div>QA 类型：{item.qa_type || '—'}</div>
              <div>
                入队时间：{fmtTime(item.enqueued_at)}（{fmtRelative(item.enqueued_at)}）
              </div>
              {item.to_approval && (
                <div>
                  审批单号：<span className="mono">{item.approval_request_id || '—'}</span>
                </div>
              )}
              {item.run_id && (
                <div>
                  <button className="btn-text" onClick={handleLoadLowConfidence} disabled={lowConfidenceLoading}>
                    <ReloadOutlined spin={lowConfidenceLoading} /> 查看本批次低置信项
                  </button>
                </div>
              )}
            </div>
          </div>

          {/* 5. 处置留痕 */}
          <div className="history-section">
            <div className="history-section-title">处置留痕</div>
            {historyLoading ? (
              <div className="loading-state" style={{ padding: 'var(--space-4)' }}>
                <div className="loading-spinner" />
                <span className="loading-text">留痕加载中…</span>
              </div>
            ) : historyError ? (
              <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', fontSize: 'var(--text-sm)', color: 'var(--status-error)' }}>
                <span>留痕加载失败：{historyError}</span>
                <button className="btn-text" onClick={onReloadHistory}>
                  重试
                </button>
              </div>
            ) : history.length === 0 ? (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>暂无处置记录（该队列项尚未被处置）。</div>
            ) : (
              <div>
                {history.map((record) => (
                  <div key={record.id} style={{ padding: 'var(--space-3) 0', borderBottom: '1px solid var(--border-subtle)' }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                      <span className="tag-pill default">{actionLabel(record.action)}</span>
                      <span>处置人：{record.actor_id || '系统'}</span>
                      <span className="mono">{fmtTime(record.created_at)}</span>
                      <span>耗时 {record.duration_ms != null ? `${record.duration_ms} ms` : '—'}</span>
                    </div>
                    {record.note && (
                      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)', marginTop: 'var(--space-1)' }}>
                        备注：{record.note}
                      </div>
                    )}
                    {record.edit_diff && <EditDiffView diff={record.edit_diff} />}
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 底部操作区 */}
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'flex-end',
              gap: 'var(--space-2)',
              flexWrap: 'wrap',
              borderTop: '1px solid var(--border-subtle)',
              paddingTop: 'var(--space-4)',
              marginTop: 'var(--space-4)',
            }}
          >
            {readonly && <span className="pill-status warning">需治理角色，只读</span>}
            <Button danger icon={<CloseOutlined />} disabled={readonly || actionLoading} onClick={onReject}>
              驳回
            </Button>
            <Tooltip title={isDocIssue ? '文档问题项不支持编辑后确认（确认即标记为已处置）' : ''}>
              <span>
                <Button
                  icon={<EditOutlined />}
                  disabled={readonly || actionLoading || isDocIssue}
                  onClick={() => setEditOpen(true)}
                >
                  编辑后确认
                </Button>
              </span>
            </Tooltip>
            <Button
              type="primary"
              className="btn-confirm-approve"
              icon={<CheckOutlined />}
              disabled={readonly || actionLoading}
              loading={actionLoading}
              onClick={onApprove}
            >
              确认通过
            </Button>
          </div>
        </div>
      </div>

      {/* 编辑后确认：展示编辑前后差异 */}
      <Modal
        title="编辑后确认"
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={handleEditSubmit}
        confirmLoading={actionLoading}
        okText="保存并确认通过"
        okButtonProps={{ className: 'btn-confirm-approve', disabled: !edited }}
        width={760}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div>
            <div className="history-section-title">问题</div>
            <Input.TextArea rows={2} value={editQuestion} onChange={(e) => setEditQuestion(e.target.value)} />
          </div>
          <div>
            <div className="history-section-title">答案</div>
            <Input.TextArea rows={4} value={editAnswer} onChange={(e) => setEditAnswer(e.target.value)} />
          </div>
          <div>
            <div className="history-section-title">编辑前后差异</div>
            {!edited ? (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>尚未修改内容，编辑后将在此展示差异。</div>
            ) : (
              <div className="audit-diff">
                {editQuestion !== (item.question || '') && (
                  <>
                    <div className="audit-diff-col">
                      <span className="audit-diff-label">问题 · 编辑前</span>
                      <pre className="audit-diff-pre before">{item.question || '（空）'}</pre>
                    </div>
                    <div className="audit-diff-col">
                      <span className="audit-diff-label">问题 · 编辑后</span>
                      <pre className="audit-diff-pre after">{editQuestion || '（空）'}</pre>
                    </div>
                  </>
                )}
                {editAnswer !== (item.answer || '') && (
                  <>
                    <div className="audit-diff-col">
                      <span className="audit-diff-label">答案 · 编辑前</span>
                      <pre className="audit-diff-pre before">{item.answer || '（空）'}</pre>
                    </div>
                    <div className="audit-diff-col">
                      <span className="audit-diff-label">答案 · 编辑后</span>
                      <pre className="audit-diff-pre after">{editAnswer || '（空）'}</pre>
                    </div>
                  </>
                )}
              </div>
            )}
          </div>
        </div>
      </Modal>

      {/* 来源批次低置信项（getLowConfidence） */}
      <Modal
        title="本批次低置信项"
        open={lowConfOpen}
        onCancel={() => setLowConfOpen(false)}
        footer={null}
        width={720}
      >
        {lowConfidenceLoading ? (
          <div className="loading-state">
            <div className="loading-spinner" />
            <span className="loading-text">加载中…</span>
          </div>
        ) : lowConfidenceError ? (
          <div className="error-state" style={{ padding: 'var(--space-5)' }}>
            <div className="error-title">低置信项加载失败</div>
            <div className="error-desc">{lowConfidenceError}</div>
          </div>
        ) : !lowConfidenceItems || lowConfidenceItems.length === 0 ? (
          <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
            该批次暂无低于生效阈值的待确认项。
          </div>
        ) : (
          <div>
            {lowConfidenceItems.map((low) => (
              <div key={low.qa_id} style={{ padding: 'var(--space-3) 0', borderBottom: '1px solid var(--border-subtle)' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-1)' }}>
                  <span className="tag-pill default">{low.qa_type || '—'}</span>
                  <span className="mono" style={{ color: 'var(--status-warning)', fontWeight: 'var(--font-semibold)' }}>
                    {fmtScore(low.quality_score)}
                  </span>
                </div>
                <div style={{ fontSize: 'var(--text-base)', color: 'var(--text-primary)' }}>{low.question}</div>
              </div>
            ))}
          </div>
        )}
      </Modal>
    </>
  );
}
