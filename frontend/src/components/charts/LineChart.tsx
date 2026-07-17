'use client';
import React from 'react';
import { Line } from '@ant-design/charts';

export interface LineChartProps {
  data: any[];
  xField: string;
  yField: string;
  height?: number;
  smooth?: boolean;
  [key: string]: any;
}

/**
 * 折线图通用组件（包装 @ant-design/charts Line）
 * 统一图表配置，接收 data/xField/yField 等基础 props。
 */
export default function LineChart(props: LineChartProps) {
  return <Line {...props} />;
}
