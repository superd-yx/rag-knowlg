'use client';

import React from 'react';
import { Typography } from 'antd';

const { Text } = Typography;

/* 阶段列：6 个生命周期状态（与后端 _STATUS_STAGE_MAP / _QA_STATUS_STAGE_MAP 对齐） */
const STAGES = [
  { key: 'admission', label: '接入 / 待审' },
  { key: 'processing', label: '加工' },
  { key: 'published', label: '发布' },
  { key: 'reviewing', label: '复核' },
  { key: 'expired', label: '过期' },
  { key: 'retired', label: '归档 / 下线' },
];

/* 闸门列：不属于生命周期状态，位于「加工」与「发布」之间 */
const GATE = { key: 'gate', label: '闸门' };

/* 列顺序：6 状态列 + 闸门列 */
const COLUMNS = [
  ...STAGES.slice(0, 2), // admission / processing
  GATE,
  ...STAGES.slice(2),    // published / reviewing / expired / retired
];

/* 知识文档线：各阶段标记 */
const DOC_LINE: Record<string, { label: string; tone?: 'info' | 'ok' }> = {
  admission: { label: '上传/创建即纳入治理（draft/pending/uploaded/new），未审批内容不进入检索；解析→清洗→切片→校验在审批前完成' },
  processing: { label: 'parsed/cleaning/chunked/embedding，doc_quality / doc_lifecycle 规则评估分档', tone: 'ok' },
  gate: { label: '准入/发布审批——高风险（高密级/低质量/冲突）审批通过后才向量化·发布；常规自动发布', tone: 'info' },
  published: { label: 'approved/indexed，可检索召回' },
  reviewing: { label: 'due/overdue 进入，mark_reviewed 通过回 published', tone: 'info' },
  expired: { label: '已过失效日期（可 renew 续期回 published）' },
  retired: { label: 'retired 终态，不再召回，全程审计留痕（历史「归档 archived」为其别名）', tone: 'ok' },
};

/* QA 线：各阶段标记 */
const QA_LINE: Record<string, { label: string; tone?: 'info' | 'ok' }> = {
  admission: { label: 'QA 生成（自动打分），pending_review 待确认，未确认不进入检索' },
  processing: { label: '质检评估（低置信/图谱分流进加工确认队列）', tone: 'ok' },
  gate: { label: '加工确认/审核——确认通过（approved）后才触发向量化·发布', tone: 'info' },
  published: { label: '确认通过（approved）→ 触发 QA 向量化 → 可检索' },
  reviewing: { label: 'renew / 过期旁路', tone: 'info' },
  expired: { label: '已过期' },
  retired: { label: '驳回/归档终态（不再召回/审核）', tone: 'ok' },
};

/* 治理贯穿行：各阶段标记 */
const GOVERNANCE_LINE: Record<string, string> = {
  admission: '上传/生成接入，审计留痕起点',
  processing: 'doc_quality / doc_lifecycle 规则评估分档',
  gate: '审批闸门——解析/加工在审批前，准入（发布）与向量化在审批通过后',
  published: '分档分级发布',
  reviewing: '周期性复核（due/overdue 扫描）+ 续期回路',
  expired: '过期旁路',
  retired: '全程审计留痕',
};

/**
 * 数据全生命周期架构图（三泳道：治理贯穿 / 知识文档线 / QA 线）
 * 生命周期阶段为 6 态，与后端状态映射一致；「加工」与「发布」之间为审批闸门。
 */
export default function LifecycleArchitectureDiagram() {
  return (
    <div className="section-card" style={{ marginTop: 'var(--space-4)' }}>
      <div className="section-card-header">
        <div className="section-card-title">数据全生命周期架构图</div>
        <Text type="secondary" style={{ fontSize: 'var(--text-xs)' }}>三泳道 · 6 态生命周期 + 审批闸门 · 治理贯穿</Text>
      </div>
      <div className="section-card-body" style={{ overflowX: 'auto' }}>
        <div style={{ display: 'grid', gridTemplateColumns: `100px repeat(${COLUMNS.length}, 1fr)`, minWidth: 1280, gap: 8 }}>
          {/* 表头：泳道名 + 状态列 + 闸门列 */}
          <div />
          {COLUMNS.map((c) => (
            <div
              key={c.key}
              style={{
                textAlign: 'center', fontSize: 'var(--text-xs)',
                color: c.key === 'gate' ? 'var(--status-warning)' : 'var(--text-primary)',
                fontWeight: 600,
                padding: '4px 2px', borderBottom: '1px solid var(--border-strong)',
              }}
            >
              {c.label}
            </div>
          ))}

          {/* 治理贯穿泳道 */}
          <div
            style={{
              display: 'flex', alignItems: 'center', justifyContent: 'center',
              fontSize: 'var(--text-xs)', fontWeight: 600,
              color: 'var(--status-info)', padding: 4,
            }}
          >
            治理贯穿
          </div>
          {COLUMNS.map((c) => (
            <div
              key={c.key}
              style={{
                border: '1px solid var(--border-strong)', borderRadius: 'var(--radius-sm)',
                padding: 6, minHeight: 44,
                fontSize: 'var(--text-xs)', color: 'var(--text-secondary)',
                background: c.key === 'gate' ? 'var(--status-warning-bg, #FFF7E6)' : 'var(--bg-subtle)',
              }}
            >
              {GOVERNANCE_LINE[c.key]}
            </div>
          ))}

          {/* 知识文档线 */}
          <div
            style={{
              display: 'flex', alignItems: 'center', fontWeight: 600,
              fontSize: 'var(--text-xs)', color: 'var(--text-primary)',
            }}
          >
            知识文档线
          </div>
          {COLUMNS.map((c) => {
            const cell = DOC_LINE[c.key];
            return (
              <div key={c.key} style={{ padding: 4 }}>
                <div
                  className={cell.tone === 'ok' ? 'pill-status success' : cell.tone === 'info' ? 'pill-status info' : 'tag-pill'}
                  style={{ width: '100%', textAlign: 'center', margin: 0, whiteSpace: 'normal' }}
                >
                  {cell.label}
                </div>
              </div>
            );
          })}

          {/* QA 线 */}
          <div
            style={{
              display: 'flex', alignItems: 'center', fontWeight: 600,
              fontSize: 'var(--text-xs)', color: 'var(--text-primary)',
            }}
          >
            QA 线
          </div>
          {COLUMNS.map((c) => {
            const cell = QA_LINE[c.key];
            return (
              <div key={c.key} style={{ padding: 4 }}>
                <div
                  className={cell.tone === 'ok' ? 'pill-status success' : cell.tone === 'info' ? 'pill-status info' : 'tag-pill'}
                  style={{ width: '100%', textAlign: 'center', margin: 0, whiteSpace: 'normal' }}
                >
                  {cell.label}
                </div>
              </div>
            );
          })}
        </div>
        <div style={{ marginTop: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
          说明：① 准入 = 审批通过后，以待审核语义呈现：未审批内容不进入检索，审批通过后进入发布；② 审批按风险分级：高风险（高密级/低质量/冲突）人工审批、常规自动发布；③ 生命周期阶段为 6 态，与后端一致；④ 过期 → 续期(renew) → 重新发布恢复召回；⑤ 淘汰（retired）为唯一终态（archived 为其别名）。
        </div>
      </div>
    </div>
  );
}
