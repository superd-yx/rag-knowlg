'use client';
import React from 'react';
import { Drawer, Tag, Typography, Divider } from 'antd';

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
    >
      {source && (
        <div>
          <div style={{ marginBottom: 16 }}>
            <Text strong style={{ fontSize: 15 }}>{source.title}</Text>
          </div>

          {/* 元信息 Tag 区 */}
          <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {source.chunk_index != null && (
              <Tag color="orange">文档片段 #{source.chunk_index + 1}</Tag>
            )}
            {relevancePct != null && (
              <Tag
                style={{
                  color: relevancePct >= 70 ? '#1677ff' : '#66707A',
                  background: relevancePct >= 70 ? '#E6F4FF' : '#F2F4F7',
                  border: `1px solid ${relevancePct >= 70 ? '#91CAFF' : '#E6EBF1'}`,
                }}
              >
                文档相关度: {relevancePct}%
              </Tag>
            )}
            {hasLineRange && (
              <Tag color="cyan">文档位置: 第 {source.start_line}-{source.end_line} 行</Tag>
            )}
            {source.source === 'qa_pair' && <Tag color="purple">问答对</Tag>}
            {source.source === 'vector' && <Tag color="geekblue">向量检索</Tag>}
            {source.source === 'keyword' && <Tag color="geekblue">关键词检索</Tag>}
            {(source.source === 'document' || (source.source !== 'vector' && source.source !== 'keyword' && source.source !== 'qa_pair')) && <Tag color="geekblue">文档检索</Tag>}
          </div>

          <Divider style={{ margin: '12px 0' }} />

          {/* 内容区 */}
          <div style={{
            padding: 16,
            background: '#E6F4FF',
            border: '1px solid #91CAFF',
            borderRadius: 8,
            borderLeft: '4px solid #1677ff',
          }}>
            <Text style={{ fontSize: 13, color: '#333', whiteSpace: 'pre-wrap' }}>
              {source.content || '暂无内容'}
            </Text>
          </div>

          {/* 说明区 */}
          <div style={{ marginTop: 16, padding: 12, background: '#f6f8fa', borderRadius: 8 }}>
            <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0 }}>
              该片段来自知识库文档，蓝色左边框标注表示此内容为 AI 回答的引用来源。
              {hasLineRange && <>片段位于原文档第 <Text strong>{source.start_line}</Text>-<Text strong>{source.end_line}</Text> 行。</>}
              {relevancePct != null && <>经检索重排计算，该片段与用户问题的相关度为 <Text strong>{relevancePct}%</Text>。</>}
            </Paragraph>
          </div>
        </div>
      )}
    </Drawer>
  );
}
