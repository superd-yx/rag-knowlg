'use client';
import React from 'react';
import { Pie } from '@ant-design/charts';

export interface PieChartProps {
  data: any[];
  angleField: string;
  colorField: string;
  height?: number;
  [key: string]: any;
}

/**
 * 饼图通用组件（包装 @ant-design/charts Pie）
 * 统一图表配置，接收 data/angleField/colorField 等基础 props。
 */
export default function PieChart(props: PieChartProps) {
  return <Pie {...props} />;
}
