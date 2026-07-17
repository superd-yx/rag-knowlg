'use client';
import React from 'react';
import { Drawer, Tag, Typography } from 'antd';

const { Text } = Typography;

export interface SourceItem {
  title: string;
  chunk_id: string;
  content?: string;
  chunk_index?: number;
  relevance_score?: number;
  source?: string;
}

export interface SourceDrawerProps {
  open: boolean;
  source: SourceItem | null;
  onClose: () => void;
}

/**
 * 引用来源抽屉
 * 从 chat/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function SourceDrawer({ open, source, onClose }: SourceDrawerProps) {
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
          {source.chunk_index != null && (
            <div style={{ marginBottom: 12 }}>
              <Tag color="orange">文档片段 #{source.chunk_index + 1}</Tag>
              <Tag color="blue">相关度: {Math.round((source.relevance_score || 0) * 100)}%</Tag>
              {source.source === 'qa_pair' && <Tag color="green">问答对</Tag>}
            </div>
          )}
          <div style={{
            padding: 16,
            background: '#fffbe6',
            border: '1px solid #ffe58f',
            borderRadius: 8,
            borderLeft: '4px solid #ff4d4f',
          }}>
            <Text style={{ fontSize: 13, color: '#333', whiteSpace: 'pre-wrap' }}>
              {source.content || '暂无内容'}
            </Text>
          </div>
          <div style={{ marginTop: 16, padding: 12, background: '#f6f8fa', borderRadius: 8 }}>
            <Text type="secondary" style={{ fontSize: 12 }}>
              该片段来自知识库文档，红色左边框标注表示此内容为 AI 回答的引用来源。
              片段内容来自文档切片，可能是原始文档的一部分。
            </Text>
          </div>
        </div>
      )}
    </Drawer>
  );
}
