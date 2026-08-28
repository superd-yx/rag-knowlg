'use client';
import React from 'react';
import { Button } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';

interface ErrorStateProps {
  icon?: React.ReactNode;
  title?: string;
  description?: string;
  /** 等宽字体错误码，展示在描述下方 */
  code?: string;
  /** 重试按钮文案，不传则不显示重试按钮 */
  onRetry?: () => void;
  retryText?: string;
  className?: string;
}

/**
 * v2.1 错误状态组件（对齐 design-enhance.css .error-state）
 */
export default function ErrorState({
  icon,
  title = '出错了',
  description,
  code,
  onRetry,
  retryText = '重试',
  className,
}: ErrorStateProps) {
  return (
    <div className={`error-state ${className || ''}`}>
      <div className="error-illustration">{icon || null}</div>
      <div className="error-title">{title}</div>
      {description && <div className="error-desc">{description}</div>}
      {code && <div className="error-desc">{code}</div>}
      {onRetry && (
        <div className="error-action">
          <Button icon={<ReloadOutlined />} onClick={onRetry}>
            {retryText}
          </Button>
        </div>
      )}
    </div>
  );
}