'use client';
import React from 'react';
import { Card, Statistic } from 'antd';

export interface StatCardProps {
  title: string;
  value: string | number;
  prefix?: React.ReactNode;
  valueStyle?: React.CSSProperties;
  /** 左侧强调色边框，默认主色 */
  borderLeftColor?: string;
}

/**
 * 指标卡通用组件（包装 Statistic + Card）
 * 统一带左侧色条样式的指标卡。
 */
export default function StatCard({ title, value, prefix, valueStyle, borderLeftColor = '#1677ff' }: StatCardProps) {
  return (
    <Card style={{ borderLeft: `3px solid ${borderLeftColor}` }}>
      <Statistic title={title} value={value} prefix={prefix} valueStyle={valueStyle} />
    </Card>
  );
}
