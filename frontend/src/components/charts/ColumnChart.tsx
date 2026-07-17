'use client';
import React from 'react';
import { Column } from '@ant-design/charts';

export interface ColumnChartProps {
  data: any[];
  xField: string;
  yField: string;
  height?: number;
  [key: string]: any;
}

/**
 * 柱状图通用组件（包装 @ant-design/charts Column）
 * 统一图表配置，接收 data/xField/yField 等基础 props。
 */
export default function ColumnChart(props: ColumnChartProps) {
  return <Column {...props} />;
}
