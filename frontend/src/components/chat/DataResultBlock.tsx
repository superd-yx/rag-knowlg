'use client';
import React, { useMemo } from 'react';
import { Column, Line } from '@ant-design/charts';
import { Collapse, Table, Tag, Tooltip } from 'antd';
import { DatabaseOutlined, BarChartOutlined, LineChartOutlined } from '@ant-design/icons';
import { DataResult } from '@/types';
import { CHAT_THEME } from './theme';

/**
 * P1-08: 数据类回答结构化结果块
 *
 * 渲染：数据源标签 + 数据表格（columns/rows）+ 柱状图/折线图（复用 @ant-design/charts）
 * 数据为空时展示"无数据"占位。
 */
export default function DataResultBlock({ data }: { data: DataResult }) {
  const { table, chart } = data;
  const columns = table?.columns || [];
  const rows = table?.rows || [];

  const antColumns = useMemo(
    () =>
      columns.map((col) => ({
        title: col,
        dataIndex: col,
        key: col,
        ellipsis: true,
        width: Math.max(120, Math.floor(640 / Math.max(columns.length, 1))),
        render: (v: any) => {
          if (v === null || v === undefined) return <span style={{ color: '#bbb' }}>-</span>;
          if (typeof v === 'number') return v.toLocaleString();
          return String(v);
        },
      })),
    [columns],
  );

  const chartData = useMemo(() => {
    if (!chart || !chart.type || !chart.x || !chart.y) return [];
    return rows.map((r) => ({
      [chart.x!]: String(r[chart.x!] ?? ''),
      [chart.y!]: Number(r[chart.y!] ?? 0),
    }));
  }, [chart, rows]);

  return (
    <div
      style={{
        marginTop: 12,
        border: `1px solid ${CHAT_THEME.divider}`,
        borderRadius: 10,
        overflow: 'hidden',
        background: '#fff',
        maxWidth: '100%',
      }}
    >
      {/* 头部：数据源 + 行数 + 图表类型 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 8,
          flexWrap: 'wrap',
          padding: '8px 12px',
          borderBottom: `1px solid ${CHAT_THEME.divider}`,
          background: '#F7F9FB',
        }}
      >
        <DatabaseOutlined style={{ color: CHAT_THEME.primary, fontSize: 13 }} />
        <span style={{ fontSize: 12, fontWeight: 600, color: CHAT_THEME.textPrimary }}>
          {data.data_source || '数据查询结果'}
        </span>
        {data.row_count != null && (
          <Tag style={{ marginInlineEnd: 0, fontSize: 11 }} color="blue">
            {data.row_count} 行
          </Tag>
        )}
        {data.route === 'mixed' && (
          <Tag style={{ marginInlineEnd: 0, fontSize: 11 }} color="purple">
            文档+数据融合
          </Tag>
        )}
        {chart?.type === 'bar' && (
          <Tooltip title="柱状图">
            <BarChartOutlined style={{ color: CHAT_THEME.textSecondary }} />
          </Tooltip>
        )}
        {chart?.type === 'line' && (
          <Tooltip title="折线图">
            <LineChartOutlined style={{ color: CHAT_THEME.textSecondary }} />
          </Tooltip>
        )}
        <span style={{ marginLeft: 'auto', fontSize: 11, color: CHAT_THEME.textTertiary }}>
          {data.elapsed_ms != null ? `${data.elapsed_ms}ms` : ''}
        </span>
      </div>

      {/* P1-08 溯源：数据来源明细（表名 / SQL 查询口径），点击展开 */}
      {(data.table_name || data.sql) && (
        <div style={{ padding: '4px 12px', borderBottom: `1px solid ${CHAT_THEME.divider}`, background: '#FAFBFD' }}>
          <Collapse
            ghost
            size="small"
            style={{ background: 'transparent' }}
            items={[{
              key: 'src',
              label: (
                <span style={{ fontSize: 12, color: CHAT_THEME.textSecondary }}>
                  <DatabaseOutlined style={{ marginRight: 6 }} />
                  数据来源：{data.data_source || '业务库'}
                  {data.table_name ? ` · ${data.table_name}` : ''}
                  {data.row_count != null ? ` · ${data.row_count} 行` : ''}
                </span>
              ),
              children: (
                <div style={{ fontSize: 12, color: CHAT_THEME.textPrimary }}>
                  {data.table_name && (
                    <div style={{ marginBottom: 6 }}>
                      表：<code style={{ background: '#F0F2F5', padding: '1px 6px', borderRadius: 4 }}>{data.table_name}</code>
                    </div>
                  )}
                  {data.sql && (
                    <div>
                      <div style={{ marginBottom: 4 }}>查询口径（SQL）：</div>
                      <pre style={{ background: '#F0F2F5', padding: 8, borderRadius: 6, fontSize: 11, overflowX: 'auto', margin: 0, lineHeight: 1.6 }}>{data.sql}</pre>
                    </div>
                  )}
                </div>
              ),
            }]}
          />
        </div>
      )}

      {rows.length === 0 ? (
        <div style={{ padding: 20, textAlign: 'center', color: CHAT_THEME.textTertiary, fontSize: 13 }}>
          查询完成，未返回数据
        </div>
      ) : (
        <div style={{ padding: 12, display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* 图表：仅当 chart.type 有效且数据 ≥2 行时渲染 */}
          {chart?.type && chart.x && chart.y && chartData.length >= 2 && (
            <div style={{ height: 240, width: '100%' }}>
              {chart.type === 'bar' ? (
                <Column
                  data={chartData}
                  xField={chart.x}
                  yField={chart.y}
                  height={240}
                  autoFit
                  color={CHAT_THEME.primary}
                  columnStyle={{ radius: [4, 4, 0, 0] }}
                  label={{ position: 'top', style: { fontSize: 10 } }}
                  xAxis={{ label: { autoRotate: true, style: { fontSize: 10 } } }}
                />
              ) : (
                <Line
                  data={chartData}
                  xField={chart.x}
                  yField={chart.y}
                  height={240}
                  autoFit
                  color={CHAT_THEME.primary}
                  point={{ size: 3, shape: 'circle' }}
                  xAxis={{ label: { autoRotate: true, style: { fontSize: 10 } } }}
                />
              )}
            </div>
          )}

          {/* 数据表格（最多展示 30 行，超出折叠滚动） */}
          <div style={{ maxHeight: 320, overflow: 'auto', borderRadius: 8 }}>
            <Table
              size="small"
              columns={antColumns}
              dataSource={rows.slice(0, 30).map((r, i) => ({ key: i, ...r }))}
              pagination={false}
              scroll={{ x: 'max-content' }}
            />
            {rows.length > 30 && (
              <div style={{ padding: '6px 10px', fontSize: 11, color: CHAT_THEME.textTertiary, textAlign: 'center' }}>
                仅展示前 30 行，共 {rows.length} 行
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
