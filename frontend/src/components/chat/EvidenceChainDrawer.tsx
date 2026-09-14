'use client';
import React from 'react';
import { Drawer, Tag, Typography, Empty, Tooltip, Collapse, Table } from 'antd';
import {
  QuestionCircleOutlined,
  PartitionOutlined,
  SearchOutlined,
  MergeCellsOutlined,
  SortAscendingOutlined,
  RobotOutlined,
} from '@ant-design/icons';
import type { ChainTrace, ChainRecallItem } from '@/types';

const { Text, Paragraph } = Typography;

/** 状态 Tag 颜色映射 */
const STATUS_COLORS: Record<string, string> = {
  success: 'green',
  failed: 'red',
  skipped: 'default',
};

const STATUS_LABELS: Record<string, string> = {
  success: '成功',
  failed: '失败',
  skipped: '跳过',
};

/** 召回源元信息 */
const RECALL_META: Record<string, { label: string; color: string }> = {
  vector: { label: '向量检索', color: 'blue' },
  keyword: { label: '关键词检索', color: 'geekblue' },
  graph: { label: '知识图谱', color: 'purple' },
  database: { label: '数据查询', color: 'cyan' },
};

const ROUTE_LABELS: Record<string, string> = {
  hybrid: '混合检索',
  multi_query: '多路查询',
  cache: '精确缓存命中',
  negative_cache: '负缓存命中',
  chitchat: '闲聊',
  attachment: '附件问答',
};

/** 链路阶段图标 */
const STAGE_ICONS = {
  question: <QuestionCircleOutlined />,
  route: <PartitionOutlined />,
  recall: <SearchOutlined />,
  fusion: <MergeCellsOutlined />,
  rerank: <SortAscendingOutlined />,
  generation: <RobotOutlined />,
};

/**
 * 推理链 / 证据链可视化（纯渲染，供聊天证据链抽屉与审计追溯详情复用）
 *
 * 结构对齐后端 retriever.chain_trace / chat.py done 事件：
 * 问题 → 路由(route) → 召回(recall 各来源 count/status/duration_ms)
 * → 融合(fusion) → 重排(rerank) → 生成(generation)
 */
export function ChainTraceView({ chain, questionFallback }: {
  chain?: ChainTrace | Record<string, any> | null;
  questionFallback?: string;
}) {
  if (!chain) {
    return (
      <Empty
        image={Empty.PRESENTED_IMAGE_SIMPLE}
        description="暂无推理链数据（该回答可能未走检索链路）"
      />
    );
  }
  const recall: ChainRecallItem[] = Array.isArray(chain.recall) ? chain.recall : [];
  const rerank = chain.rerank || null;
  const generation = chain.generation || null;
  const route = chain.route ? (ROUTE_LABELS[chain.route] || chain.route) : null;
  const question = chain.question || questionFallback || null;

  const renderStatusTag = (status?: string) => {
    if (!status) return null;
    return (
      <Tag color={STATUS_COLORS[status] || 'default'} style={{ margin: 0, fontSize: 11 }}>
        {STATUS_LABELS[status] || status}
      </Tag>
    );
  };

  const renderDuration = (ms?: number | null) =>
    ms != null ? <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>{ms}ms</span> : null;

  /** 数据类召回卡片（database 证据卡） */
  const renderDataCard = (r: ChainRecallItem) => {
    const hitCount = r.row_count ?? r.count ?? 0;
    const rows = Array.isArray(r.rows_sample) ? r.rows_sample : [];
    const columns = (Array.isArray(r.columns) && r.columns.length > 0)
      ? r.columns
      : rows.length > 0 ? Object.keys(rows[0]) : [];

    const tableCols = columns.map((c) => ({
      title: c,
      dataIndex: c,
      key: c,
      render: (v: unknown) => (v == null ? '-' : String(v)),
    }));

    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '10px 12px' }}>
        {/* 头部：来源 + 表名 + 命中行数 + 状态 + 耗时 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <Tag color="cyan" style={{ margin: 0, fontSize: 11 }}>数据查询</Tag>
          <Text strong style={{ fontSize: 13, color: 'var(--text-primary, #1A1A2E)' }}>{r.data_source || '数据库'}</Text>
          {r.schema_table && (
            <Tag color="cyan" style={{ margin: 0, fontSize: 11, fontFamily: 'var(--font-mono)' }}>{r.schema_table}</Tag>
          )}
          <span style={{ fontSize: 12, color: 'var(--text-secondary, #5A5A6E)' }}>
            命中 <Text strong>{hitCount}</Text> 行
          </span>
          {renderStatusTag(r.status)}
          {renderDuration(r.duration_ms)}
        </div>

        {/* 失败原因 */}
        {r.status === 'failed' && ((r as any).reason || r.error) && (
          <Paragraph type="danger" style={{ fontSize: 12, marginBottom: 0, color: 'var(--text-tertiary, #8E8E9E)' }}>
            {(r as any).reason || (r as any).error}
          </Paragraph>
        )}

        {/* SQL */}
        {r.sql ? (
          <Collapse
            items={[{
              key: 'sql',
              label: '查看 SQL',
              children: (
                <pre style={{
                  margin: 0,
                  fontFamily: 'var(--font-mono)',
                  fontSize: 12,
                  whiteSpace: 'pre-wrap',
                  wordBreak: 'break-all',
                  background: 'var(--bg-subtle, #F0EFEB)',
                  color: 'var(--text-secondary, #5A5A6E)',
                  padding: 8,
                  borderRadius: 4,
                  overflowX: 'auto',
                }}>{r.sql}</pre>
              ),
            }]}
            size="small"
            ghost
            style={{ fontSize: 12 }}
          />
        ) : null}

        {/* 命中明细表 */}
        {rows.length > 0 ? (
          <Table
            rowKey={(_, idx) => String(idx)}
            dataSource={rows.map((row, idx) => ({ ...row, __idx: idx }))}
            columns={[
              { title: '#', key: '__idx', width: 40, render: (_: unknown, __: unknown, idx: number) => <span style={{ color: 'var(--text-tertiary, #8E8E9E)' }}>{idx + 1}</span> },
              ...tableCols,
            ]}
            pagination={{ pageSize: 8, simple: true }}
            size="small"
            scroll={{ x: true }}
          />
        ) : null}
      </div>
    );
  };

  const stageRow = (icon: React.ReactNode, label: string, content: React.ReactNode, extra?: React.ReactNode) => (
    <div style={{ display: 'flex', gap: 10, alignItems: 'flex-start' }}>
      <div
        style={{
          width: 26,
          height: 26,
          borderRadius: 'var(--radius-full, 9999px)',
          background: 'var(--accent-primary-soft, #E8EAF0)',
          color: 'var(--accent-primary, #2D3B5E)',
          display: 'inline-flex',
          alignItems: 'center',
          justifyContent: 'center',
          flexShrink: 0,
          marginTop: 2,
        }}
      >
        <span style={{ fontSize: 13 }}>{icon}</span>
      </div>
      <div style={{ flex: 1, minWidth: 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
          <Text strong style={{ fontSize: 13, color: 'var(--text-primary, #1A1A2E)' }}>{label}</Text>
          {extra}
        </div>
        <div style={{ fontSize: 13, color: 'var(--text-secondary, #5A5A6E)', lineHeight: 1.6 }}>{content}</div>
      </div>
    </div>
  );

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 18 }}>
      {/* 步骤 1：问题 */}
      {stageRow(
        STAGE_ICONS.question,
        '问题',
        <Text style={{ fontSize: 13, color: 'var(--text-primary, #1A1A2E)' }}>{question || '-'}</Text>,
      )}

      {/* 步骤 2：路由 */}
      {stageRow(
        STAGE_ICONS.route,
        '意图路由',
        route ? (
          <Tag color="geekblue" style={{ margin: 0, fontSize: 12 }}>{route}</Tag>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
      )}

      {/* 步骤 3：召回 */}
      {stageRow(
        STAGE_ICONS.recall,
        '多路召回',
        recall.length === 0 ? (
          <Text type="secondary" style={{ fontSize: 12 }}>未执行召回（缓存命中/闲聊等路径）</Text>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {recall.map((r, i) => {
              if (r.source === 'database') {
                return <div key={i}>{renderDataCard(r)}</div>;
              }
              const meta = RECALL_META[r.source] || { label: r.source, color: 'default' };
              return (
                <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px' }}>
                  <Tag color={meta.color} style={{ margin: 0, fontSize: 11 }}>{meta.label}</Tag>
                  <span style={{ fontSize: 12, color: 'var(--text-secondary, #5A5A6E)' }}>召回 <Text strong>{r.count ?? 0}</Text> 条</span>
                  {renderStatusTag(r.status)}
                  {renderDuration(r.duration_ms)}
                  {r.error && (
                    <Tooltip title={r.error}>
                      <Text type="danger" style={{ fontSize: 11 }}>异常</Text>
                    </Tooltip>
                  )}
                </div>
              );
            })}
          </div>
        ),
      )}

      {/* 步骤 4：融合 */}
      {stageRow(
        STAGE_ICONS.fusion,
        '融合',
        chain.fusion ? (
          <Tag color="cyan" style={{ margin: 0, fontSize: 12 }}>{chain.fusion.toUpperCase()}</Tag>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
      )}

      {/* 步骤 5：重排 */}
      {stageRow(
        STAGE_ICONS.rerank,
        '重排',
        rerank ? (
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Tag color={rerank.enabled ? 'purple' : 'default'} style={{ margin: 0, fontSize: 11 }}>
              {rerank.enabled ? '已启用' : '未启用'}
            </Tag>
            <span style={{ fontSize: 12, color: 'var(--text-secondary, #5A5A6E)' }}>
              重排后保留 <Text strong>{rerank.count ?? 0}</Text> 条
            </span>
            {renderStatusTag(rerank.status)}
          </div>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
      )}

      {/* 步骤 6：生成 */}
      {stageRow(
        STAGE_ICONS.generation,
        '生成',
        generation ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Tag color="green" style={{ margin: 0, fontSize: 11 }}>{generation.model || 'LLM'}</Tag>
              {renderStatusTag(generation.status)}
              {renderDuration(generation.duration_ms)}
            </div>
            {(generation.reason || generation.error) && (
              <Paragraph type="secondary" style={{ fontSize: 12, marginBottom: 0, color: 'var(--text-tertiary, #8E8E9E)' }}>
                {generation.error || generation.reason}
              </Paragraph>
            )}
          </div>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
      )}
    </div>
  );
}

export interface EvidenceChainDrawerProps {
  open: boolean;
  chainTrace?: ChainTrace | Record<string, any> | null;
  question?: string;
  onClose: () => void;
}

/**
 * 证据链 / 推理链可视化抽屉
 * 数据来源：聊天 SSE done 事件的 chain_trace
 */
export default function EvidenceChainDrawer({ open, chainTrace, question, onClose }: EvidenceChainDrawerProps) {
  return (
    <Drawer
      title="证据链 / 推理链"
      placement="right"
      open={open}
      onClose={onClose}
      width={540}
      styles={{ body: { padding: 16, background: 'var(--bg-canvas, #FAFAF8)', overflowY: 'auto' } }}
    >
      <ChainTraceView chain={chainTrace} questionFallback={question} />
    </Drawer>
  );
}
