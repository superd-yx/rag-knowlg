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
  admission: { label: '上传/创建即纳入治理，未审批的内容不进入检索；解析、清洗、切片、校验在审批前完成' },
  processing: { label: '系统自动解析、清洗、切片、向量化，并按质量/生命周期规则评估分档', tone: 'ok' },
  gate: { label: '审批闸门——高风险（涉密/低质量/资料冲突）人工审批通过后才生效；常规资料自动生效', tone: 'info' },
  published: { label: '审批通过，正式生效，可被检索召回' },
  reviewing: { label: '到期/已到期进入复核；复核通过重新发布', tone: 'info' },
  expired: { label: '超过失效日期自动下线（可续期恢复生效）' },
  retired: { label: '终态，不再召回，全程留痕（「归档 archived」为其别名）', tone: 'ok' },
};

/* QA 线：各阶段标记 */
const QA_LINE: Record<string, { label: string; tone?: 'info' | 'ok' }> = {
  admission: { label: '问答自动生成并打分，待确认；未确认不进入检索' },
  processing: { label: '质检评估（低置信/图谱分流进加工确认队列）', tone: 'ok' },
  gate: { label: '加工确认/审核——人工确认通过后才向量化·发布', tone: 'info' },
  published: { label: '确认通过（审批通过）→ 向量化 → 可被检索问答' },
  reviewing: { label: '续期 / 过期旁路', tone: 'info' },
  expired: { label: '已过期' },
  retired: { label: '驳回/归档终态（不再召回/审核）', tone: 'ok' },
};

/* 治理贯穿行：各阶段标记 */
const GOVERNANCE_LINE: Record<string, string> = {
  admission: '接入即开始留痕（审计起点）',
  processing: '按质量/生命周期规则评估分档',
  gate: '审批闸门：加工在审批前，正式生效在审批通过后',
  published: '分档分级发布',
  reviewing: '周期复查（到期/已到期扫描）+ 可续期',
  expired: '过期旁路',
  retired: '全程留痕',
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
              <div key={c.key} style={{ padding: 4, height: '100%' }}>
                <div
                  style={{
                    width: '100%', height: '100%', textAlign: 'center', boxSizing: 'border-box',
                    padding: '5px 6px', borderRadius: 'var(--radius-sm, 6px)',
                    fontSize: 'var(--text-xs, 12px)', lineHeight: 1.45, whiteSpace: 'normal', wordBreak: 'break-word',
                    color: cell.tone === 'ok' ? 'var(--status-success, #2d6a4f)'
                        : cell.tone === 'info' ? 'var(--status-info, #2d4a7e)' : 'var(--text-secondary, #5a5a6e)',
                    background: cell.tone === 'ok' ? 'var(--status-success-bg, #e8f5ee)'
                        : cell.tone === 'info' ? 'var(--status-info-bg, #e8eef5)' : 'var(--bg-subtle, #f5f4f1)',
                  }}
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
              <div key={c.key} style={{ padding: 4, height: '100%' }}>
                <div
                  style={{
                    width: '100%', height: '100%', textAlign: 'center', boxSizing: 'border-box',
                    padding: '5px 6px', borderRadius: 'var(--radius-sm, 6px)',
                    fontSize: 'var(--text-xs, 12px)', lineHeight: 1.45, whiteSpace: 'normal', wordBreak: 'break-word',
                    color: cell.tone === 'ok' ? 'var(--status-success, #2d6a4f)'
                        : cell.tone === 'info' ? 'var(--status-info, #2d4a7e)' : 'var(--text-secondary, #5a5a6e)',
                    background: cell.tone === 'ok' ? 'var(--status-success-bg, #e8f5ee)'
                        : cell.tone === 'info' ? 'var(--status-info-bg, #e8eef5)' : 'var(--bg-subtle, #f5f4f1)',
                  }}
                >
                  {cell.label}
                </div>
              </div>
            );
          })}
        </div>
        <div style={{ marginTop: 'var(--space-3)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
          说明：① 资料未审批通过前不进入检索/问答，审批通过后正式生效；② 按风险分级审批：涉密/低质量/资料冲突走人工审批，常规资料自动生效；③ 生效后有时间期限，到点复查，可续期恢复或下线；④ 下线（淘汰）为终点，全程可追溯。
        </div>
      </div>
    </div>
  );
}
