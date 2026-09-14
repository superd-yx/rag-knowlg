'use client';

import React from 'react';
import { Alert } from 'antd';
import { CloseOutlined, NodeIndexOutlined } from '@ant-design/icons';
import type { GraphEntityDetail } from '@/types';

interface EntityDetailPanelProps {
  entity: string | null;
  detail: GraphEntityDetail | null;
  loading: boolean;
  error: string | null;
  /** 图谱确认阈值（低于该值的关系统一用 --status-warning 标记） */
  threshold: number | null;
  onOpenKnowledge: (knowledgeId: string, title?: string | null) => void;
  onClose: () => void;
}

const asText = (v: unknown): string => {
  if (v === null || v === undefined) return '—';
  if (typeof v === 'boolean') return v ? '是' : '否';
  return String(v);
};

/** 实体详情侧栏：属性（键值）/ 关系（类型 + 对端 + 置信度）/ 来源知识条目（可跳转） */
export default function EntityDetailPanel({
  entity,
  detail,
  loading,
  error,
  threshold,
  onOpenKnowledge,
  onClose,
}: EntityDetailPanelProps) {
  const props = detail?.properties;
  const attributes = props?.attributes || {};
  const entries: Array<[string, string]> = [];
  if (props?.name) entries.push(['名称', asText(props.name)]);
  if (props?.type) entries.push(['类型', asText(props.type)]);
  if (props?.labels && props.labels.length > 0) entries.push(['标签', props.labels.join(' / ')]);
  for (const [k, v] of Object.entries(attributes)) entries.push([k, asText(v)]);

  const relations = detail?.relations || [];
  const sources = detail?.sources || [];

  return (
    <div className="section-card">
      <div className="section-card-header">
        <div className="section-card-title">
          <NodeIndexOutlined />
          实体详情
          {entity ? <span className="tag-pill primary">{entity}</span> : null}
        </div>
        {entity ? (
          <button type="button" className="btn-text" onClick={onClose} title="关闭实体详情">
            <CloseOutlined />
          </button>
        ) : null}
      </div>

      <div className="section-card-body">
        {!entity ? (
          <div className="empty-state-v2" style={{ padding: 'var(--space-6) var(--space-3)' }}>
            <div className="empty-desc">点击画布中的实体节点查看属性、关系与来源知识条目</div>
          </div>
        ) : loading ? (
          <div className="loading-state" style={{ padding: 'var(--space-6) 0' }}>
            <span className="loading-spinner" />
            <span className="loading-text">加载实体详情…</span>
          </div>
        ) : error ? (
          <Alert type="warning" showIcon message="实体详情加载失败" description={error} />
        ) : !detail ? (
          <div className="empty-state-v2" style={{ padding: 'var(--space-6) var(--space-3)' }}>
            <div className="empty-desc">暂无实体详情</div>
          </div>
        ) : detail.available === false ? (
          <Alert type="warning" showIcon message="知识图谱未启用/不可用" description={detail.error || '无法查询实体详情'} />
        ) : detail.found === false ? (
          <div className="empty-state-v2" style={{ padding: 'var(--space-6) var(--space-3)' }}>
            <div className="empty-title">未找到实体「{entity}」</div>
            <div className="empty-desc">该实体可能尚未进入知识图谱，或名称不匹配。</div>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
            {/* 属性 */}
            <div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-2)' }}>
                属性
              </div>
              {entries.length === 0 ? (
                <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>无属性</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
                  {entries.map(([k, v]) => (
                    <div key={k} style={{ display: 'flex', gap: 'var(--space-2)', fontSize: 'var(--text-sm)', lineHeight: 'var(--leading-normal)' }}>
                      <span style={{ color: 'var(--text-tertiary)', minWidth: 56, flexShrink: 0 }}>{k}</span>
                      <span style={{ color: 'var(--text-primary)', wordBreak: 'break-all' }}>{v}</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* 关系 */}
            <div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-2)' }}>
                关系（{detail.stats?.relation_count ?? relations.length}）
              </div>
              {relations.length === 0 ? (
                <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>暂无关系</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
                  {relations.map((r, i) => {
                    const conf = typeof r.confidence === 'number' ? r.confidence : null;
                    const low = conf != null && threshold != null && conf < threshold;
                    return (
                      <div
                        key={`${r.relation_type}-${r.target_id}-${i}`}
                        style={{
                          display: 'flex',
                          alignItems: 'center',
                          justifyContent: 'space-between',
                          gap: 'var(--space-2)',
                          background: 'var(--bg-subtle)',
                          borderRadius: 'var(--radius-sm)',
                          padding: 'var(--space-1) var(--space-2)',
                        }}
                      >
                        <span style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', minWidth: 0 }}>
                          <span className="tag-pill primary">{r.relation_type}</span>
                          <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                            {r.target_name || r.target_id || '—'}
                          </span>
                        </span>
                        <span
                          className={`pill-status ${low ? 'warning' : 'muted'}`}
                          title={low ? `低于图谱确认阈值 ${threshold}` : '置信度'}
                        >
                          {conf != null ? conf.toFixed(2) : '—'}
                        </span>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            {/* 来源知识条目 */}
            <div>
              <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-2)' }}>
                来源知识条目（{detail.stats?.source_count ?? sources.length}）
              </div>
              {sources.length === 0 ? (
                <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>暂无来源条目</div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)' }}>
                  {sources.map((s) => (
                    <button
                      key={s.knowledge_id}
                      type="button"
                      className="btn-text"
                      style={{ justifyContent: 'flex-start', height: 'auto', padding: 'var(--space-1) var(--space-2)', width: '100%', textAlign: 'left' }}
                      title={`跳转知识页 · ID: ${s.knowledge_id}`}
                      onClick={() => onOpenKnowledge(s.knowledge_id, s.title)}
                    >
                      <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                        {s.title || '未命名文档'}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
