'use client';
import React from 'react';
import { Typography } from 'antd';
import { HotQuestion } from '@/types';

const { Text } = Typography;

export interface HotQuestionsProps {
  questions: HotQuestion[];
  onSelect: (question: string) => void;
}

const TAG_COLORS: Record<string, { bg: string; color: string }> = {
  teal: { bg: 'var(--accent-teal-soft, #E0EDED)', color: 'var(--accent-teal, #2D6A6A)' },
  gold: { bg: 'var(--accent-gold-soft, #FEF6E4)', color: 'var(--accent-gold, #B7791F)' },
  navy: { bg: 'var(--accent-primary-soft, #E8EAF0)', color: 'var(--accent-primary, #2D3B5E)' },
  green: { bg: 'var(--status-success-bg, #E8F5EE)', color: 'var(--status-success, #2D6A4F)' },
};

function getTagStyle(category?: string) {
  const key = (category || '').toLowerCase();
  if (key.includes('质量') || key.includes('品控')) return TAG_COLORS.teal;
  if (key.includes('客户') || key.includes('售后') || key.includes('人力')) return TAG_COLORS.gold;
  if (key.includes('安全') || key.includes('合规') || key.includes('法务')) return TAG_COLORS.navy;
  if (key.includes('数据') || key.includes('分析') || key.includes('报表')) return TAG_COLORS.green;
  // fallback: cycle through colors
  const fallback = [TAG_COLORS.teal, TAG_COLORS.gold, TAG_COLORS.navy, TAG_COLORS.green];
  const idx = (category?.length || 0) % fallback.length;
  return fallback[idx];
}

/**
 * 热门问题组件（v2 设计）
 *
 * - 3 列网格布局
 * - 每张卡片：问题文本（2行）+ 底部 meta（类别标签 pill + 使用次数）
 * - 入场动画 fadeInUp，逐张卡片延迟
 * - hover 上浮 + 主色边框 + 浅阴影
 */
export default function HotQuestions({ questions, onSelect }: HotQuestionsProps) {
  if (questions.length === 0) return null;

  return (
    <div className="hot-section" style={{ width: '100%', maxWidth: 720 }}>
      {/* 头部 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'baseline',
          justifyContent: 'space-between',
          marginBottom: 16,
          opacity: 0,
          animation: 'fadeInUp 0.5s ease 0.3s forwards',
        }}
      >
        <div
          style={{
            fontFamily: 'var(--font-display)',
            fontSize: 'var(--text-lg, 16px)',
            fontWeight: 'var(--font-semibold, 600)',
            color: 'var(--text-primary, #1A1A2E)',
            letterSpacing: 'var(--tracking-tight, -0.01em)',
          }}
        >
          热门问题
        </div>
        <span
          style={{
            fontSize: 'var(--text-sm, 12px)',
            color: 'var(--text-tertiary, #8E8E9E)',
          }}
        >
          试试这些问题开始对话
        </span>
      </div>

      {/* 3 列网格 */}
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(3, 1fr)',
          gap: 12,
        }}
      >
        {questions.map((q, idx) => {
          const tagStyle = getTagStyle(q.category);
          const delay = 0.35 + idx * 0.05;
          return (
            <div
              key={q.id}
              onClick={() => onSelect(q.question)}
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 12,
                background: 'var(--bg-surface, #FFFFFF)',
                border: '1px solid var(--border-default, #E8E6E1)',
                borderRadius: 'var(--radius-btn, 8px)',
                padding: 16,
                cursor: 'pointer',
                opacity: 0,
                animation: `fadeInUp 0.5s ease ${delay}s forwards`,
                transition: 'transform 200ms cubic-bezier(0.4, 0, 0.2, 1), background 200ms cubic-bezier(0.4, 0, 0.2, 1), border-color 200ms cubic-bezier(0.4, 0, 0.2, 1), box-shadow 200ms cubic-bezier(0.4, 0, 0.2, 1)',
              }}
              onMouseEnter={(e) => {
                e.currentTarget.style.transform = 'translateY(-1px)';
                e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)';
                e.currentTarget.style.borderColor = 'var(--accent-primary, #2D3B5E)';
                e.currentTarget.style.boxShadow = 'var(--shadow-sm, 0 1px 3px rgba(26,26,46,0.04))';
              }}
              onMouseLeave={(e) => {
                e.currentTarget.style.transform = 'translateY(0)';
                e.currentTarget.style.background = 'var(--bg-surface, #FFFFFF)';
                e.currentTarget.style.borderColor = 'var(--border-default, #E8E6E1)';
                e.currentTarget.style.boxShadow = 'none';
              }}
            >
              {/* 问题文本 */}
              <Text
                style={{
                  fontSize: 'var(--text-base, 13px)',
                  fontWeight: 'var(--font-medium, 500)',
                  color: 'var(--text-primary, #1A1A2E)',
                  lineHeight: 'var(--leading-normal, 1.5)',
                  minHeight: 40,
                }}
              >
                {q.question}
              </Text>

              {/* 底部 meta */}
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                }}
              >
                {q.category && (
                  <span
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      fontSize: 'var(--text-xs, 11px)',
                      fontWeight: 'var(--font-medium, 500)',
                      padding: '2px 8px',
                      borderRadius: 'var(--radius-full, 9999px)',
                      lineHeight: 1.5,
                      whiteSpace: 'nowrap',
                      background: tagStyle.bg,
                      color: tagStyle.color,
                    }}
                  >
                    {q.category}
                  </span>
                )}
                {q.usage_count !== undefined && (
                  <span
                    style={{
                      fontSize: 'var(--text-xs, 11px)',
                      color: 'var(--text-tertiary, #8E8E9E)',
                      fontVariantNumeric: 'tabular-nums',
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {q.usage_count.toLocaleString()} 次使用
                  </span>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
}