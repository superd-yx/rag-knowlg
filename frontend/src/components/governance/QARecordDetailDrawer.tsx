'use client';
import React from 'react';
import { Drawer, Tag, Typography, Spin, Empty, Tooltip, message } from 'antd';
import { FileProtectOutlined } from '@ant-design/icons';
import type { QARecord, QARecordHitChunk, QARecordCitation } from '@/types';
import { fmtTime } from '@/lib/time';
import { ChainTraceView } from '@/components/chat/EvidenceChainDrawer';

const { Text, Paragraph } = Typography;

/** 意图路由标签颜色（审计追溯 / 证据链共用） */
export const QA_INTENT_COLORS: Record<string, string> = {
  knowledge_qa: 'blue',
  chitchat: 'orange',
  data_query: 'cyan',
  calculation: 'purple',
  other: 'default',
  cache: 'green',
  negative_cache: 'magenta',
};

/** 命中切片来源中文标签 */
const SOURCE_LABELS: Record<string, string> = {
  vector: '向量检索',
  keyword: '关键词检索',
  graph: '知识图谱',
  document: '文档检索',
  qa_pair: '问答对',
};

/** 命中段落来源标签（两页列表/详情共用） */
export const renderQASourceTag = (src?: string | null) => {
  const label = (src && SOURCE_LABELS[src]) || src || '文档';
  const color = src === 'vector' ? 'blue' : src === 'keyword' ? 'geekblue' : src === 'graph' ? 'purple' : 'default';
  return <Tag color={color} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{label}</Tag>;
};

/** 保留标记（仅合规审计视角展示） */
export const renderQARetentionTag = (hold?: boolean, until?: string | null) => {
  if (!hold) return <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>-</Text>;
  return (
    <Tag color="gold" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
      保留{until ? `至 ${fmtTime(until, 'YYYY-MM-DD')}` : ''}
    </Tag>
  );
};

/** 详情区块容器（统一卡片面 / 边框 / 圆角 token） */
function Block({ title, extra, children }: { title?: React.ReactNode; extra?: React.ReactNode; children: React.ReactNode }) {
  return (
    <div style={{ background: 'var(--bg-surface)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-md)', padding: 'var(--space-3)' }}>
      {title != null && (
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 'var(--space-2)',
            fontSize: 'var(--text-base)',
            fontWeight: 'var(--font-semibold)',
            color: 'var(--text-primary)',
            marginBottom: 'var(--space-2)',
          }}
        >
          <span>{title}</span>
          {extra}
        </div>
      )}
      {children}
    </div>
  );
}

const fieldLabel = (text: string) => (
  <div style={{ fontSize: 'var(--text-base)', fontWeight: 'var(--font-semibold)', color: 'var(--text-primary)', marginBottom: 'var(--space-1)' }}>{text}</div>
);

export interface QARecordDetailDrawerProps {
  open: boolean;
  loading: boolean;
  record: QARecord | null;
  /**
   * 视角：
   * - audit：合规审计（保留标记 + 证据链引用 + 命中文档资产 ID 复制引导）
   * - evidence：可解释性（问题→答案→命中切片→检索推理链）
   */
  variant: 'audit' | 'evidence';
  onClose: () => void;
}

/**
 * QA 记录详情抽屉（证据链 / 审计追溯共用）
 *
 * 主体结构两页一致：提问人/时间/路由 → 问题/答案 → 命中文档（版本）→ 命中切片 → 推理链(chain_trace)；
 * 审计视角额外给出「保留标记」与「证据链引用（citations）」，并支持复制资产 ID 到血缘视图查询。
 */
export default function QARecordDetailDrawer({ open, loading, record, variant, onClose }: QARecordDetailDrawerProps) {
  const isAudit = variant === 'audit';

  return (
    <Drawer
      title={isAudit ? '审计追溯详情' : '证据链详情'}
      placement="right"
      open={open}
      onClose={onClose}
      width={isAudit ? 640 : 680}
      styles={{ body: { padding: 'var(--space-4)', background: 'var(--bg-canvas)', overflowY: 'auto' } }}
    >
      {loading ? (
        <div style={{ textAlign: 'center', padding: 'var(--space-6)' }}>
          <Spin />
        </div>
      ) : record ? (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          {/* 提问人 / 时间 / 路由 + 问题 / 答案 */}
          <Block>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', marginBottom: 'var(--space-3)' }}>
              <Tag color="geekblue" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
                提问人 {record.user_name || record.user_id?.slice(0, 8) || '-'}
              </Tag>
              <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>{fmtTime(record.created_at, 'YYYY-MM-DD HH:mm:ss')}</Tag>
              {record.intent_route && (
                <Tag color={QA_INTENT_COLORS[record.intent_route] || 'default'} style={{ margin: 0, fontSize: 'var(--text-xs)' }}>
                  路由: {record.intent_route}
                </Tag>
              )}
              {isAudit && renderQARetentionTag(record.retention_hold, record.retention_until)}
            </div>
            {fieldLabel('问题')}
            <Paragraph style={{ marginBottom: 'var(--space-3)', fontSize: 'var(--text-base)', color: 'var(--text-secondary)' }}>
              {record.question || '-'}
            </Paragraph>
            {fieldLabel('答案')}
            <div
              style={{
                maxHeight: 220,
                overflowY: 'auto',
                overscrollBehavior: 'contain',
                fontSize: 'var(--text-base)',
                lineHeight: 1.7,
                color: 'var(--text-secondary)',
                whiteSpace: 'pre-wrap',
                wordBreak: 'break-word',
              }}
            >
              {record.answer || '无'}
            </div>
          </Block>

          {/* 命中文档（版本） */}
          <Block title={`命中文档（版本）(${record.hit_documents?.length ?? 0})`}>
            {(record.hit_documents || []).length === 0 ? (
              <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>无</Text>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                {(record.hit_documents || []).map((d, i) => (
                  <div
                    key={i}
                    style={{
                      display: 'flex',
                      alignItems: 'center',
                      gap: 'var(--space-2)',
                      flexWrap: 'wrap',
                      background: 'var(--bg-subtle)',
                      borderRadius: 'var(--radius-sm)',
                      padding: 'var(--space-2) var(--space-3)',
                    }}
                  >
                    <span style={{ fontSize: 'var(--text-base)', color: 'var(--text-primary)' }}>{d.title || '-'}</span>
                    {d.version != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>v{d.version}</Tag>}
                    {isAudit && d.item_id && (
                      <Tooltip title="点击复制资产 ID，可在「血缘视图」按此 ID 查询血缘链">
                        <Text
                          type="secondary"
                          style={{ fontSize: 'var(--text-xs)', fontFamily: 'var(--font-mono)', cursor: 'pointer', wordBreak: 'break-all' }}
                          onClick={() => {
                            navigator.clipboard?.writeText(String(d.item_id));
                            message.success('已复制资产 ID，可在「血缘视图」查询');
                          }}
                        >
                          {d.item_id}
                        </Text>
                      </Tooltip>
                    )}
                  </div>
                ))}
              </div>
            )}
          </Block>

          {/* 命中切片（段落） */}
          <Block title={`命中切片 (${record.hit_chunks?.length ?? 0})`}>
            {(record.hit_chunks || []).length === 0 ? (
              <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>无</Text>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                {(record.hit_chunks || []).map((c: QARecordHitChunk, i: number) => (
                  <div
                    key={i}
                    style={{ border: '1px solid var(--border-subtle)', borderRadius: 'var(--radius-sm)', padding: 'var(--space-3)', display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}
                  >
                    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                      {renderQASourceTag(c.source)}
                      {c.start_line != null && c.end_line != null && (
                        <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>第 {c.start_line}-{c.end_line} 行</Tag>
                      )}
                      {c.relevance_score != null && (
                        <span style={{ fontSize: 'var(--text-xs)', fontFamily: 'var(--font-mono)', color: 'var(--accent-primary)' }}>
                          {Math.round(c.relevance_score * 100)}%
                        </span>
                      )}
                      {c.chunk_id && (
                        <Text type="secondary" style={{ fontSize: 'var(--text-xs)', fontFamily: 'var(--font-mono)' }}>
                          {c.chunk_id.slice(0, 12)}…
                        </Text>
                      )}
                    </div>
                    <Paragraph
                      type="secondary"
                      style={{ marginBottom: 0, fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}
                      ellipsis={{ rows: 3, expandable: true, symbol: '展开' }}
                    >
                      {c.paragraph || '-'}
                    </Paragraph>
                  </div>
                ))}
              </div>
            )}
          </Block>

          {/* 证据链引用（仅合规审计视角） */}
          {isAudit && (
            <Block title={`证据链引用 (${record.citations?.length ?? 0})`}>
              {(record.citations || []).length === 0 ? (
                <Text type="secondary" style={{ fontSize: 'var(--text-sm)' }}>无</Text>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                  {(record.citations || []).map((c: QARecordCitation, i: number) => (
                    <div
                      key={i}
                      style={{
                        display: 'flex',
                        alignItems: 'center',
                        gap: 'var(--space-2)',
                        flexWrap: 'wrap',
                        background: 'var(--bg-subtle)',
                        borderRadius: 'var(--radius-sm)',
                        padding: 'var(--space-2) var(--space-3)',
                      }}
                    >
                      <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)' }}>{c.title || '-'}</span>
                      {c.version != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 'var(--text-xs)' }}>v{c.version}</Tag>}
                      {renderQASourceTag(c.source)}
                      {c.start_line != null && c.end_line != null && (
                        <Tag style={{ margin: 0, fontSize: 'var(--text-xs)' }}>第 {c.start_line}-{c.end_line} 行</Tag>
                      )}
                      {c.relevance_score != null && (
                        <span style={{ fontSize: 'var(--text-xs)', fontFamily: 'var(--font-mono)', color: 'var(--accent-primary)' }}>
                          {Math.round(c.relevance_score * 100)}%
                        </span>
                      )}
                    </div>
                  ))}
                </div>
              )}
            </Block>
          )}

          {/* 推理链 chain_trace */}
          <Block
            title={
              <>
                <FileProtectOutlined style={{ marginRight: 'var(--space-1)' }} />推理链（chain_trace）
              </>
            }
          >
            <ChainTraceView chain={record.chain_trace} questionFallback={record.question} />
          </Block>
        </div>
      ) : (
        <Empty description="无详情数据" />
      )}
    </Drawer>
  );
}
