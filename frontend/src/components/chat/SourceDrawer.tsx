'use client';
import React, { useMemo } from 'react';
import { Drawer, Tag, Typography } from 'antd';
import { PaperClipOutlined, FileTextOutlined, ClusterOutlined } from '@ant-design/icons';

const { Text } = Typography;

export interface SourceItem {
  title: string;
  chunk_id: string;
  content?: string;
  chunk_index?: number;
  relevance_score?: number;
  start_line?: number;
  end_line?: number;
  source?: string;
  // P0-03: 版本追溯 / 密级 / 知识条目归属（后端 sources 新增字段）
  version?: number;
  classification?: string;
  item_id?: string;
  kb_name?: string;
  // M9: 脱敏披露标记（无权限敏感片段：content 为脱敏摘要，需申请访问）
  masked?: boolean;
  need_approval?: boolean;
}

export interface SourceDrawerProps {
  open: boolean;
  source: SourceItem | null;
  onClose: () => void;
  /** 用户提问原文：用于在原文快照中做关键词命中高亮 */
  question?: string;
}

/** 来源标签（vector/keyword/document/qa_pair → 中文名 + 颜色） */
const SOURCE_LABELS: Record<string, { label: string; color: string }> = {
  vector: { label: '向量检索', color: 'blue' },
  keyword: { label: '关键词检索', color: 'geekblue' },
  graph: { label: '知识图谱', color: 'purple' },
  qa_pair: { label: '问答对', color: 'cyan' },
  document: { label: '文档检索', color: 'default' },
};

/** 密级标签映射（与 knowledge 页保持一致） */
const CLASSIFICATION_LABELS: Record<string, string> = {
  public: '外部公开',
  internal: '内部公开',
  confidential: '机密',
  secret: '绝密',
};
const CLASSIFICATION_COLORS: Record<string, string> = {
  public: 'green',
  internal: 'blue',
  confidential: 'orange',
  secret: 'red',
};

/** 从提问中提取命中关键词（去停用词/短词，去重，最多 8 个） */
function extractKeywords(question?: string): string[] {
  if (!question) return [];
  const tokens = question
    .split(/[\s,，。;；:：、!！?？"'（）()\[\]【】<>《》/\\|·~`@#$%^&*_+=\-]+/)
    .map((t) => t.trim())
    .filter((t) => t.length >= 2);
  const seen = new Set<string>();
  const out: string[] = [];
  for (const t of tokens) {
    const key = t.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(t);
    if (out.length >= 8) break;
  }
  return out;
}

/** 原文快照 + 命中文本高亮（按行号区间或关键词匹配） */
function HighlightedContent({ content, question, startLine, endLine }: {
  content: string;
  question?: string;
  startLine?: number;
  endLine?: number;
}) {
  const keywords = useMemo(() => extractKeywords(question), [question]);
  const parts = useMemo(() => {
    if (keywords.length === 0 || !content) return [{ text: content || '', hit: false }];
    // 关键词按长度降序，避免长词被短词抢先截断
    const sorted = [...keywords].sort((a, b) => b.length - a.length);
    const regex = new RegExp(`(${sorted.map((k) => k.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|')})`, 'gi');
    const lowerKeywords = sorted.map((k) => k.toLowerCase());
    return content.split(regex).map((seg) => ({
      text: seg,
      // 命中判断：与任一关键词大小写不敏感相等（避免全局正则 lastIndex 状态问题）
      hit: lowerKeywords.some((k) => seg.toLowerCase() === k),
    })).filter((s) => s.text !== '');
  }, [content, keywords]);

  const hasLineRange = startLine != null && endLine != null;

  return (
    <div>
      {hasLineRange && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 8, fontSize: 12, color: 'var(--text-secondary, #5A5A6E)' }}>
          <ClusterOutlined style={{ color: 'var(--accent-primary, #2D3B5E)' }} />
          <span>
            命中段落：原文第 <Text strong>{startLine}</Text>-<Text strong>{endLine}</Text> 行
          </span>
          {keywords.length > 0 && (
            <Tag style={{ margin: 0, fontSize: 11, background: 'var(--accent-primary-soft, #E8EAF0)', border: 'none', color: 'var(--accent-primary, #2D3B5E)' }}>
              关键词命中 {keywords.length} 组
            </Tag>
          )}
        </div>
      )}
      <div
        style={{
          fontSize: 13,
          color: 'var(--text-primary, #1A1A2E)',
          lineHeight: 1.7,
          whiteSpace: 'pre-wrap',
          wordBreak: 'break-word',
          overflowWrap: 'break-word',
          background: hasLineRange ? 'var(--bg-subtle, #F0EFEB)' : 'transparent',
          borderLeft: hasLineRange ? '3px solid var(--accent-primary, #2D3B5E)' : 'none',
          padding: hasLineRange ? '8px 10px' : 0,
          borderRadius: hasLineRange ? '0 6px 6px 0' : 0,
        }}
      >
        {parts.map((p, i) =>
          p.hit ? (
            <mark key={i} style={{ background: '#FFE58F', color: 'inherit', padding: '0 1px', borderRadius: 2, fontWeight: 500 }}>
              {p.text}
            </mark>
          ) : (
            <span key={i}>{p.text}</span>
          ),
        )}
      </div>
    </div>
  );
}

/**
 * 引用来源抽屉（P0-03 升级）
 *
 * 能力：
 * - 原文快照全文预览（超出可滚动）
 * - 命中段落高亮（按 start_line/end_line 标注行号区间；提供 question 时额外做关键词命中高亮）
 * - 版本号（version）/ 来源（source）/ 相关度（relevance_score）/ 密级（classification）
 */
export default function SourceDrawer({ open, source, onClose, question }: SourceDrawerProps) {
  const relevancePct = source?.relevance_score != null
    ? Math.round((source.relevance_score || 0) * 100)
    : null;
  const hasLineRange = source?.start_line != null && source?.end_line != null;
  const sourceMeta = source?.source ? SOURCE_LABELS[source.source] : null;

  return (
    <Drawer
      title="参考来源详情"
      placement="right"
      open={open}
      onClose={onClose}
      width={520}
      styles={{ body: { padding: 16, background: 'var(--bg-canvas, #FAFAF8)' } }}
    >
      {source && (
        <div>
          {/* ===== 来源卡片 ===== */}
          <div style={{
            border: '1px solid var(--border-default, #E8E6E1)',
            borderRadius: 'var(--radius-md, 8px)',
            padding: 'var(--space-4, 16px)',
            background: 'var(--bg-surface, #FFFFFF)',
            boxShadow: 'var(--shadow-sm, 0 1px 3px rgba(26,26,46,0.04))',
          }}>
            {/* 文档名 */}
            <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 8, marginBottom: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 'var(--text-sm, 12px)', fontWeight: 500, color: 'var(--text-primary, #1A1A2E)', lineHeight: 1.4, minWidth: 0 }}>
                <PaperClipOutlined style={{ fontSize: 13, color: 'var(--text-tertiary, #8E8E9E)', flexShrink: 0 }} />
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{source.title}</span>
              </div>
            </div>

            {/* 元信息 Tag 区：来源 / 版本 / 密级 / 片段 / 行号区间 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
              {source.chunk_index != null && (
                <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>
                  片段 #{source.chunk_index + 1}
                </Tag>
              )}
              {sourceMeta && (
                <Tag color={sourceMeta.color} style={{ fontSize: 11, margin: 0, borderRadius: 'var(--radius-sm, 4px)' }}>
                  {sourceMeta.label}
                </Tag>
              )}
              {source.version != null && (
                <Tag color="geekblue" style={{ fontSize: 11, margin: 0, borderRadius: 'var(--radius-sm, 4px)' }}>
                  v{source.version}
                </Tag>
              )}
              {source.classification && (
                <Tag color={CLASSIFICATION_COLORS[source.classification] || 'default'} style={{ fontSize: 11, margin: 0, borderRadius: 'var(--radius-sm, 4px)' }}>
                  {CLASSIFICATION_LABELS[source.classification] || source.classification}
                </Tag>
              )}
              {/* M9: 脱敏披露标记——无权限敏感片段需申请访问 */}
              {source.masked && (
                <Tag color="red" style={{ fontSize: 11, margin: 0, borderRadius: 'var(--radius-sm, 4px)', fontWeight: 600 }}>
                  需申请访问
                </Tag>
              )}
              {source.kb_name && (
                <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>
                  {source.kb_name}
                </Tag>
              )}
            </div>

            {/* 原文快照 + 命中高亮（全文可滚动预览） */}
            <div style={{
              maxHeight: 340,
              overflowY: 'auto',
              overscrollBehavior: 'contain',
              background: 'var(--bg-subtle, #F0EFEB)',
              borderRadius: 'var(--radius-sm, 4px)',
              padding: 'var(--space-3, 12px)',
              marginBottom: 12,
            }}>
              {/* M9: 脱敏披露提示——无权限敏感片段仅展示脱敏摘要 */}
              {source.masked && (
                <div style={{
                  marginBottom: 10, padding: '8px 10px',
                  background: 'rgba(255,77,79,0.08)', border: '1px solid rgba(255,77,79,0.25)',
                  borderRadius: 'var(--radius-sm, 4px)',
                  fontSize: 12, color: '#cf1322', lineHeight: 1.5,
                }}>
                  该片段为{CLASSIFICATION_LABELS[source.classification] || source.classification}密级内容，
                  您暂无访问权限。以下为脱敏摘要，如需查看原文请申请访问审批。
                </div>
              )}
              <HighlightedContent
                content={source.content || (source.masked ? '存在相关密级内容，需申请访问' : '暂无内容')}
                question={question}
                startLine={source.start_line}
                endLine={source.end_line}
              />
            </div>

            {/* 相关度进度条 */}
            {relevancePct != null && (
              <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                <div style={{ flex: 1, height: 4, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 'var(--radius-full, 9999px)', overflow: 'hidden' }}>
                  <div style={{
                    height: '100%',
                    borderRadius: 'var(--radius-full, 9999px)',
                    background: 'var(--accent-primary, #2D3B5E)',
                    width: `${Math.min(relevancePct, 100)}%`,
                    transition: 'width var(--transition-slow, 320ms)',
                  }} />
                </div>
                <span style={{ fontSize: 11, fontWeight: 600, color: 'var(--accent-primary, #2D3B5E)', fontFamily: 'var(--font-mono)', minWidth: 32, textAlign: 'right' }}>
                  {relevancePct}%
                </span>
              </div>
            )}

            {/* 片段 ID / 条目 ID（供审计追溯） */}
            {(source.chunk_id || source.item_id) && (
              <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--border-subtle, #F0EFEB)', display: 'flex', flexDirection: 'column', gap: 3 }}>
                {source.chunk_id && (
                  <Text type="secondary" style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-tertiary, #8E8E9E)' }}>
                    片段 ID: {source.chunk_id}
                  </Text>
                )}
                {source.item_id && (
                  <Text type="secondary" style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-tertiary, #8E8E9E)' }}>
                    知识条目 ID: {source.item_id}
                  </Text>
                )}
              </div>
            )}
          </div>

          {/* 说明区 */}
          {(hasLineRange || relevancePct != null) && (
            <div style={{ marginTop: 12, padding: 12, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 'var(--radius-md, 8px)' }}>
              <div style={{ fontSize: 12, marginBottom: 0, color: 'var(--text-secondary, #5A5A6E)', lineHeight: 1.6 }}>
                {hasLineRange && (
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <FileTextOutlined style={{ color: 'var(--text-tertiary, #8E8E9E)' }} />
                    <span>该片段来自知识库文档，位于原文档第 <Text strong>{source.start_line}</Text>-<Text strong>{source.end_line}</Text> 行。</span>
                  </div>
                )}
                {relevancePct != null && (
                  <div style={{ marginTop: hasLineRange ? 4 : 0 }}>
                    经检索重排计算，该片段与用户问题的相关度为 <Text strong>{relevancePct}%</Text>。
                  </div>
                )}
              </div>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
