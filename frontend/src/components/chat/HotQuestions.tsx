'use client';
import React from 'react';
import { Card, Typography } from 'antd';
import { FireOutlined } from '@ant-design/icons';
import { HotQuestion } from '@/types';

const { Text } = Typography;

export interface HotQuestionsProps {
  questions: HotQuestion[];
  onSelect: (question: string) => void;
}

/**
 * 热门问题组件
 * 从 chat/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function HotQuestions({ questions, onSelect }: HotQuestionsProps) {
  if (questions.length === 0) return null;
  return (
    <div style={{ width: '100%', maxWidth: 640 }}>
      <Text strong style={{ fontSize: 16, display: 'block', marginBottom: 16 }}>
        <FireOutlined style={{ color: '#ff4d4f', marginRight: 6 }} />
        热门问题
      </Text>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12 }}>
        {questions.map((q) => (
          <Card
            key={q.id}
            hoverable
            size="small"
            onClick={() => onSelect(q.question)}
            style={{ cursor: 'pointer' }}
          >
            <Text>{q.question}</Text>
          </Card>
        ))}
      </div>
    </div>
  );
}
