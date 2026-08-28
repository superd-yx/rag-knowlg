'use client';

import React from 'react';
import { StarFilled, StarOutlined } from '@ant-design/icons';

interface RatingStarsProps {
  value: number;
  onClick?: () => void;
  title?: string;
  fontSize?: number;
}

/**
 * 星星评分条 — 对齐高保真设计稿：
 * 按具体分值填色（整数星全填、小数星按比例左填金），0 分时 5 星均为空描边。
 */
export default function RatingStars({
  value,
  onClick,
  title,
  fontSize = 13,
}: RatingStarsProps) {
  const max = 5;
  return (
    <span
      className="rating-stars"
      onClick={onClick}
      title={title}
      style={{ fontSize, cursor: onClick ? 'pointer' : 'default' }}
    >
      {Array.from({ length: max }).map((_, i) => {
        const fraction = Math.max(0, Math.min(value - i, 1));
        return (
          <span className="rating-stars-cell" key={i}>
            <StarOutlined className="rating-stars-char rating-stars-char--empty" />
            {fraction > 0 && (
              <span className="rating-stars-fill" style={{ width: `${fraction * 100}%` }}>
                <StarFilled className="rating-stars-char" />
              </span>
            )}
          </span>
        );
      })}
    </span>
  );
}