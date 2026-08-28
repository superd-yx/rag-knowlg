'use client';
import React from 'react';

interface LoadingStateProps {
  text?: string;
  className?: string;
}

/**
 * v2.1 加载状态组件（对齐 design-enhance.css .loading-state）
 */
export default function LoadingState({ text = '加载中…', className }: LoadingStateProps) {
  return (
    <div className={`loading-state ${className || ''}`}>
      <div className="loading-spinner" aria-hidden="true" />
      <div className="loading-text">{text}</div>
    </div>
  );
}