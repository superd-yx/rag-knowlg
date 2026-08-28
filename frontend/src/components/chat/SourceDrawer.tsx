'use client';
import React from 'react';
import { Drawer, Tag, Typography } from 'antd';
import { PaperClipOutlined } from '@ant-design/icons';

const { Text, Paragraph } = Typography;

export interface SourceItem {
  title: string;
  chunk_id: string;
  content?: string;
  chunk_index?: number;
  relevance_score?: number;
  start_line?: number;
  end_line?: number;
  source?: string;
}

export interface SourceDrawerProps {
  open: boolean;
  source: SourceItem | null;
  onClose: () => void;
}

/**
 * 引用来源抽屉
 *
 * Phase B 改动：
 * - SourceItem 新增 start_line / end_line 字段
 * - 渲染文档行号区间 Tag
 * - 相关度百分比显示（保留并强化）
 * - 底部说明文字动态包含行号区间
 */
export default function SourceDrawer({ open, source, onClose }: SourceDrawerProps) {
  const relevancePct = source?.relevance_score != null
    ? Math.round((source.relevance_score || 0) * 100)
    : null;
  const hasLineRange = source?.start_line != null && source?.end_line != null;

  return (
    <Drawer
      title="参考来源详情"
      placement="right"
      open={open}
      onClose={onClose}
      width={480}
      bodyStyle={{ padding: 16, background: 'var(--bg-canvas, #FAFAF8)' }}
    >
      {source && (
        <div>
          {/* ===== v2 trace-doc 卡片 ===== */}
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

            {/* 元信息 Tag 区 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap', marginBottom: 12 }}>
              {source.chunk_index != null && (
                <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>
                  片段 #{source.chunk_index + 1}
                </Tag>
              )}
              {source.source === 'qa_pair' && <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>问答对</Tag>}
              {source.source === 'vector' && <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>向量检索</Tag>}
              {source.source === 'keyword' && <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>关键词检索</Tag>}
              {(source.source === 'document' || (source.source !== 'vector' && source.source !== 'keyword' && source.source !== 'qa_pair')) && <Tag style={{ fontSize: 11, margin: 0, background: 'var(--bg-subtle, #F0EFEB)', border: 'none', color: 'var(--text-secondary, #5A5A6E)', borderRadius: 'var(--radius-sm, 4px)' }}>文档检索</Tag>}
            </div>

            {/* 内容片段预览 */}
            <div style={{
              fontSize: 'var(--text-sm, 12px)',
              color: 'var(--text-secondary, #5A5A6E)',
              lineHeight: 1.5,
              display: '-webkit-box',
              WebkitLineClamp: 3,
              WebkitBoxOrient: 'vertical',
              overflow: 'hidden',
              background: 'var(--bg-subtle, #F0EFEB)',
              borderRadius: 'var(--radius-sm, 4px)',
              padding: 'var(--space-2, 8px)',
              marginBottom: 12,
            }}>
              <Text style={{ fontSize: 13, color: 'var(--text-secondary, #5A5A6E)' }}>{source.content || '暂无内容'}</Text>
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
          </div>

          {/* 说明区 */}
          {hasLineRange && (
            <div style={{ marginTop: 12, padding: 12, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 'var(--radius-md, 8px)' }}>
              <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0, color: 'var(--text-secondary, #5A5A6E)' }}>
                该片段来自知识库文档。片段位于原文档第 <Text strong>{source.start_line}</Text>-<Text strong>{source.end_line}</Text> 行。
                {relevancePct != null && <>经检索重排计算，该片段与用户问题的相关度为 <Text strong>{relevancePct}%</Text>。</>}
              </Paragraph>
            </div>
          )}
        </div>
      )}
    </Drawer>
  );
}
