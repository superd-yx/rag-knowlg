'use client';
import React, { useEffect, useState, useMemo, useCallback } from 'react';
import { Spin, Empty, Tag, Space, Typography, Button, message, Tooltip } from 'antd';
import { ZoomInOutlined, RobotOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';
import type { ChatTraceNode } from '@/types';

const { Text } = Typography;

export interface TraceFlowDiagramProps {
  /** 传入则加载指定 trace；不传/为 null 时展示空态占位 */
  traceId?: string | null;
  /** 点击"放大查看"回调（打开抽屉查看大图） */
  onExpand?: (traceId: string) => void;
  /** 点击失败/慢节点触发 AI 诊断 */
  onDiagnoseNode?: (nodeName: string, node: ChatTraceNode) => void;
  /** 允许重新加载（加载失败时显示重试按钮） */
  reloadKey?: number;
}

/** 节点状态归一化：慢节点按耗时阈值判定（≥1000ms 视为 slow） */
const SLOW_MS = 1000;

type NodeState = 'ok' | 'failed' | 'slow' | 'skipped';

function normalizeState(n: ChatTraceNode): NodeState {
  if (n.status === 'failed') return 'failed';
  if (n.status === 'skipped') return 'skipped';
  if (n.status === 'success' && (n.duration_ms ?? 0) >= SLOW_MS) return 'slow';
  return 'ok';
}

/** 节点状态 → 名称/耗时样式 */
const STATE_TEXT: Record<NodeState, string> = {
  ok: '正常',
  failed: '失败',
  slow: '慢',
  skipped: '跳过',
};

function formatDuration(ms?: number): string {
  if (ms == null) return '0ms';
  return `${ms}ms`;
}

/** 仅显示时分秒毫秒：HH:mm:ss.SSS */
function formatClock(iso?: string): string {
  if (!iso) return '-';
  try {
    const d = new Date(iso);
    const hh = String(d.getHours()).padStart(2, '0');
    const mm = String(d.getMinutes()).padStart(2, '0');
    const ss = String(d.getSeconds()).padStart(2, '0');
    const ms = String(d.getMilliseconds()).padStart(3, '0');
    return `${hh}:${mm}:${ss}.${ms}`;
  } catch {
    return '-';
  }
}

/** 状态 → 数据表格 tag 类名 */
function statusTagClass(state: NodeState): string {
  switch (state) {
    case 'ok':
      return 'tag-success';
    case 'failed':
      return 'tag-error';
    case 'slow':
      return 'tag-warning';
    default:
      return 'tag-default';
  }
}

const Arrow = () => (
  <span className="trace-arrow">
    <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round">
      <path d="m9 18 6-6-6-6" />
    </svg>
  </span>
);

/**
 * 对话链路流程图（对齐 ops.html .trace-flow）：
 * - 链路流程：节点（序号图标 + 名称 + 耗时）横向排列，箭头连接；
 *   失败/慢节点附带「🤖 AI 诊断」按钮，点击触发诊断
 * - 耗时分解：步骤名/开始时间/结束时间/耗时/状态表格（含总计行）
 */
export default function TraceFlowDiagram({
  traceId,
  onExpand,
  onDiagnoseNode,
  reloadKey = 0,
}: TraceFlowDiagramProps) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<ChatTraceNode[]>([]);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!traceId) {
      setNodes([]);
      setError('');
      return;
    }
    let cancelled = false;
    setLoading(true);
    setError('');
    opsApi
      .getChatTraceNodes(traceId)
      .then((resp) => {
        if (cancelled) return;
        const list: ChatTraceNode[] = resp.data?.data?.nodes || [];
        list.sort((a, b) => a.node_order - b.node_order);
        setNodes(list);
      })
      .catch((err: any) => {
        if (cancelled) return;
        setError(err.response?.data?.detail || err.message || '加载链路节点失败');
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [traceId, reloadKey]);

  const handleDiagnose = useCallback(
    (nodeName: string) => {
      const n = nodes.find((x) => x.node_name === nodeName);
      if (n && onDiagnoseNode) onDiagnoseNode(nodeName, n);
    },
    [nodes, onDiagnoseNode],
  );

  /** 为耗时分解表推导每节点开始/结束时间（按耗时顺序累加，起点为首个节点 created_at） */
  const timeline = useMemo(() => {
    if (nodes.length === 0) return { rows: [] as any[], totalMs: 0 };
    const base = nodes[0]?.created_at ? new Date(nodes[0].created_at).getTime() : Date.now();
    const rows = nodes.map((n, i) => {
      const startMs = base + nodes.slice(0, i).reduce((s, x) => s + (x.duration_ms || 0), 0);
      const endMs = startMs + (n.duration_ms || 0);
      return {
        name: n.node_label || n.node_name,
        state: normalizeState(n),
        start: new Date(startMs).toISOString(),
        end: new Date(endMs).toISOString(),
        dur: n.duration_ms ?? 0,
      };
    });
    const totalMs = nodes.reduce((s, n) => s + (n.duration_ms || 0), 0);
    return { rows, totalMs };
  }, [nodes]);

  if (!traceId) {
    return (
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <RobotOutlined />
            <span>对话链路节点图</span>
          </div>
          <span className="tag tag-default">暂无追踪数据</span>
        </div>
        <div className="section-card-body">
          <Empty description="发起一次对话或从下方列表选择一条追踪记录后自动展示链路状态" />
        </div>
      </div>
    );
  }

  return (
    <Space direction="vertical" size={16} style={{ width: '100%' }}>
      {/* 链路流程 */}
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <RobotOutlined />
            <span>链路流程</span>
          </div>
          <Space size={8}>
            <span className="tag tag-default">Trace: {traceId.slice(0, 8)}…</span>
            {onExpand && (
              <Button size="small" icon={<ZoomInOutlined />} onClick={() => onExpand(traceId)}>
                放大查看
              </Button>
            )}
          </Space>
        </div>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 48 }}>
            <Spin tip="加载链路数据中…" />
          </div>
        ) : error ? (
          <div className="section-card-body">
            <Empty description={error} />
          </div>
        ) : nodes.length === 0 ? (
          <div className="section-card-body">
            <Empty description="暂无链路节点数据" />
          </div>
        ) : (
          <div className="trace-flow">
            {nodes.map((n, i) => {
              const state = normalizeState(n);
              return (
                <React.Fragment key={n.id || n.node_name}>
                  {i > 0 && <Arrow />}
                  <Tooltip title={n.error_message || (state === 'skipped' ? '该节点被跳过' : undefined)}>
                    <div className={`trace-node ${state}`}>
                      <div
                        className="trace-node-icon"
                        onClick={state === 'failed' ? () => handleDiagnose(n.node_name) : undefined}
                      >
                        {n.node_order}
                      </div>
                      <span className="trace-node-name">{n.node_label || n.node_name}</span>
                      <span className="trace-node-duration">
                        {state === 'skipped' ? '跳过' : formatDuration(n.duration_ms)}
                      </span>
                      {(state === 'failed' || state === 'slow') && (
                        <button className="trace-diag-btn" onClick={() => handleDiagnose(n.node_name)}>
                          <RobotOutlined style={{ fontSize: 10 }} /> AI 诊断
                        </button>
                      )}
                    </div>
                  </Tooltip>
                </React.Fragment>
              );
            })}
          </div>
        )}
      </div>

      {/* 耗时分解 */}
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">
            <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ width: 15, height: 15 }}>
              <path d="M3 3v18h18" />
              <path d="M18 17V9" />
              <path d="M13 17V5" />
              <path d="M8 17v-3" />
            </svg>
            <span>耗时分解</span>
          </div>
          <span className="tag tag-default">{timeline.rows.length} 个步骤</span>
        </div>
        {loading ? (
          <div style={{ textAlign: 'center', padding: 40 }}>
            <Spin />
          </div>
        ) : timeline.rows.length === 0 ? (
          <div className="section-card-body">
            <Empty description="暂无节点数据" />
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>步骤名</th>
                  <th>开始时间</th>
                  <th>结束时间</th>
                  <th>耗时</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {timeline.rows.map((r, i) => (
                  <tr key={i}>
                    <td className="font-medium">{r.name}</td>
                    <td className="font-mono text-sm">{formatClock(r.start)}</td>
                    <td className="font-mono text-sm">{formatClock(r.end)}</td>
                    <td className="font-mono">{formatDuration(r.dur)}</td>
                    <td>
                      <span className={`tag ${statusTagClass(r.state)}`}>
                        {STATE_TEXT[r.state] === '正常' ? '正常' : STATE_TEXT[r.state] === '慢' ? '慢' : STATE_TEXT[r.state]}
                      </span>
                    </td>
                  </tr>
                ))}
                <tr>
                  <td className="font-semibold">总计</td>
                  <td className="font-mono text-sm">{timeline.rows.length > 0 ? formatClock(timeline.rows[0].start) : '-'}</td>
                  <td className="font-mono text-sm">{timeline.rows.length > 0 ? formatClock(timeline.rows[timeline.rows.length - 1].end) : '-'}</td>
                  <td className="font-mono font-semibold">{formatDuration(timeline.totalMs)}</td>
                  <td>
                    <span className="tag tag-primary">完成</span>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        )}
      </div>
    </Space>
  );
}
