'use client';
import React from 'react';

interface EmptyStateProps {
  /** 图标（默认使用占位方块，可自定义 ReactNode/antd Icon） */
  icon?: React.ReactNode;
  title: string;
  description?: string;
  /** 搜索无结果变体 */
  variant?: 'default' | 'search';
  actions?: React.ReactNode;
  className?: string;
}

/**
 * v2.1 空状态组件（对齐 design-enhance.css .empty-state-v2）
 */
export default function EmptyState({
  icon,
  title,
  description,
  variant = 'default',
  actions,
  className,
}: EmptyStateProps) {
  return (
    <div className={`empty-state-v2 ${className || ''}`}>
      <div className={`empty-illustration${variant === 'search' ? ' search' : ''}`}>
        {icon || null}
      </div>
      <div className="empty-title">{title}</div>
      {description && <div className="empty-desc">{description}</div>}
      {actions && <div className="empty-action">{actions}</div>}
    </div>
  );
}