'use client';
import React from 'react';
import { Typography } from 'antd';
import { MessageOutlined } from '@ant-design/icons';
import { HotQuestion } from '@/types';
import { CHAT_THEME } from './theme';

const { Text } = Typography;

export interface HotQuestionsProps {
  questions: HotQuestion[];
  onSelect: (question: string) => void;
}

/**
 * 热门问题组件
 *
 * 美化重构：
 * - 标题图标由红色火焰改为品牌蓝 MessageOutlined（红色留给危险语义）
 * - 卡片改为白底细描边 chip 卡，hover 主色描边 + 浅主色底 + 轻微抬升
 * - 前 3 条增加 TOP 角标
 * - 宽度统一为 maxWidth 720（与输入区一致）
 */
export default function HotQuestions({ questions, onSelect }: HotQuestionsProps) {
  if (questions.length === 0) return null;
  return (
    <div style={{ width: '100%', maxWidth: 720 }}>
      <div style={{ fontSize: 16, fontWeight: 600, color: CHAT_THEME.textPrimary, display: 'flex', alignItems: 'center', marginBottom: 16 }}>
        <MessageOutlined style={{ color: CHAT_THEME.primary, marginRight: 6 }} />
        热门问题
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, 1fr)', gap: 12 }}>
        {questions.map((q, idx) => (
          <div
            key={q.id}
            onClick={() => onSelect(q.question)}
            style={{
              cursor: 'pointer',
              background: CHAT_THEME.bubbleAssistantBg,
              border: `1px solid ${CHAT_THEME.sidebarBorder}`,
              borderRadius: 10,
              padding: '12px 16px',
              display: 'flex',
              alignItems: 'flex-start',
              gap: 8,
              transition: 'border-color 0.15s ease, background 0.15s ease, transform 0.15s ease, box-shadow 0.15s ease',
            }}
            onMouseEnter={(e) => {
              e.currentTarget.style.borderColor = CHAT_THEME.primary;
              e.currentTarget.style.background = CHAT_THEME.primaryWeak;
              e.currentTarget.style.transform = 'translateY(-1px)';
              e.currentTarget.style.boxShadow = '0 2px 8px rgba(15,23,42,0.06)';
            }}
            onMouseLeave={(e) => {
              e.currentTarget.style.borderColor = CHAT_THEME.sidebarBorder;
              e.currentTarget.style.background = CHAT_THEME.bubbleAssistantBg;
              e.currentTarget.style.transform = 'translateY(0)';
              e.currentTarget.style.boxShadow = 'none';
            }}
          >
            {idx < 3 && (
              <span
                style={{
                  flexShrink: 0,
                  fontSize: 10,
                  fontWeight: 600,
                  color: '#fff',
                  background: CHAT_THEME.primary,
                  borderRadius: 4,
                  padding: '1px 6px',
                  marginTop: 2,
                  lineHeight: '16px',
                }}
              >
                TOP{idx + 1}
              </span>
            )}
            <Text style={{ fontSize: 13, color: CHAT_THEME.textPrimary, lineHeight: '20px', flex: 1, minWidth: 0 }}>
              {q.question}
            </Text>
          </div>
        ))}
      </div>
    </div>
  );
}
