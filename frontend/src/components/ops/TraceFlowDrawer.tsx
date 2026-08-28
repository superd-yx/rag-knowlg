'use client';
import React, { useEffect, useState, useMemo, useCallback } from 'react';
import { Drawer, Spin, Empty, Tag, Space, Typography, message, Button } from 'antd';
import ReactFlow, { Background, Controls, MiniMap, BackgroundVariant } from 'reactflow';
import type { Node } from 'reactflow';
import 'reactflow/dist/style.css';
import { opsApi } from '@/services/api';
import type { ChatTraceNode } from '@/types';
import TraceNode, { TraceNodeData } from './TraceNode';

const { Text } = Typography;

export interface TraceFlowDrawerProps {
  open: boolean;
  traceId: string | null;
  onClose: () => void;
  /** 当用户点击失败节点时触发 AI 诊断 Modal */
  onDiagnoseNode?: (nodeName: string, node: ChatTraceNode) => void;
}

const STATUS_COLOR_HEX: Record<string, string> = {
  success: '#52c41a',
  failed: '#ff4d4f',
  skipped: '#bfbfbf',
};

/**
 * 对话链路追踪抽屉：使用 reactflow 横向渲染 13 个必经数据节点
 * 失败节点红点 / 成功节点绿点 / 跳过节点灰点
 * 点击失败节点触发 AI 诊断
 */
export default function TraceFlowDrawer({ open, traceId, onClose, onDiagnoseNode }: TraceFlowDrawerProps) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<ChatTraceNode[]>([]);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || !traceId) return;
    setLoading(true);
    setError('');
    setNodes([]);
    opsApi
      .getChatTraceNodes(traceId)
      .then((resp) => {
        const data = resp.data?.data || {};
        const list: ChatTraceNode[] = data.nodes || [];
        // 按 node_order 排序
        list.sort((a, b) => a.node_order - b.node_order);
        setNodes(list);
      })
      .catch((err: any) => {
        setError(err.response?.data?.detail || err.message || '加载链路节点失败');
      })
      .finally(() => setLoading(false));
  }, [open, traceId]);

  const handleDiagnose = useCallback(
    (nodeName: string) => {
      const n = nodes.find((x) => x.node_name === nodeName);
      if (n && onDiagnoseNode) onDiagnoseNode(nodeName, n);
    },
    [nodes, onDiagnoseNode],
  );

  // 构造 reactflow 节点：横向排列，13 节点 × 180px 间距
  const rfNodes: Node<TraceNodeData>[] = useMemo(() => {
    return nodes.map((n) => ({
      id: n.node_name,
      type: 'traceNode',
      position: { x: (n.node_order - 1) * 180, y: 80 },
      data: { node: n, onDiagnose: handleDiagnose },
      draggable: false,
      connectable: false,
    }));
  }, [nodes, handleDiagnose]);

  // 构造边：按 order 顺序串联，跳过节点也串联（视觉上呈现"被跳过"的灰色）
  const rfEdges = useMemo(() => {
    const sorted = [...nodes].sort((a, b) => a.node_order - b.node_order);
    const edges: any[] = [];
    for (let i = 0; i < sorted.length - 1; i++) {
      const cur = sorted[i];
      const next = sorted[i + 1];
      const isCurFailed = cur.status === 'failed';
      edges.push({
        id: `e-${cur.node_name}-${next.node_name}`,
        source: cur.node_name,
        target: next.node_name,
        type: 'smoothstep',
        animated: isCurFailed,
        style: {
          stroke: isCurFailed ? '#ff4d4f' : '#bfbfbf',
          strokeWidth: 2,
        },
      });
    }
    return edges;
  }, [nodes]);

  const nodeTypes = useMemo(() => ({ traceNode: TraceNode }), []);

  // 顶部统计
  const stats = useMemo(() => {
    const success = nodes.filter((n) => n.status === 'success').length;
    const failed = nodes.filter((n) => n.status === 'failed').length;
    const skipped = nodes.filter((n) => n.status === 'skipped').length;
    const totalMs = nodes.reduce((sum, n) => sum + (n.duration_ms || 0), 0);
    return { success, failed, skipped, totalMs };
  }, [nodes]);

  // 从节点数据提取 intent 和 user_query（后端冗余写入每个节点）
  const traceMeta = useMemo(() => {
    let intent: string | undefined;
    let userQuery: string | undefined;
    for (const n of nodes) {
      if (!intent && n.intent) intent = n.intent;
      if (!userQuery && n.user_query) userQuery = n.user_query;
      if (intent && userQuery) break;
    }
    return { intent, userQuery };
  }, [nodes]);

  // intent → Tag 颜色映射
  const intentColorMap: Record<string, string> = {
    knowledge_qa: 'blue',
    chitchat: 'orange',
    data_query: 'cyan',
    calculation: 'purple',
    other: 'default',
  };

  return (
    <Drawer
      open={open}
      onClose={onClose}
      title={
        <Space wrap>
          <span>对话链路追踪图</span>
          {traceMeta.intent && (
            <Tag color={intentColorMap[traceMeta.intent] || 'default'}>{traceMeta.intent}</Tag>
          )}
          {traceMeta.userQuery && (
            <Text type="secondary" style={{ fontSize: 12, maxWidth: 300 }} ellipsis={{ tooltip: traceMeta.userQuery }}>
              {traceMeta.userQuery}
            </Text>
          )}
          {traceId && <Text type="secondary" copyable style={{ fontSize: 12 }}>{traceId}</Text>}
        </Space>
      }
      width="90%"
      styles={{ body: { padding: 0, position: 'relative' } }}
      destroyOnClose
    >
      {/* 顶部统计条 */}
      <div
        style={{
          padding: '12px 20px',
          borderBottom: '1px solid #f0f0f0',
          background: '#fafafa',
        }}
      >
        <Space size="large" wrap>
          <span>
            <Text type="secondary">节点总数：</Text>
            <Text strong>{nodes.length}</Text>
          </span>
          <span>
            <Tag color="#2D6A4F">成功 {stats.success}</Tag>
          </span>
          <span>
            <Tag color="#B91C1C">失败 {stats.failed}</Tag>
          </span>
          <span>
            <Tag>跳过 {stats.skipped}</Tag>
          </span>
          <span>
            <Text type="secondary">累计耗时：</Text>
            <Text strong>{stats.totalMs}ms</Text>
          </span>
          <Text type="secondary" style={{ fontSize: 12 }}>
            （点击红色失败节点可触发 AI 诊断）
          </Text>
        </Space>
      </div>

      {loading ? (
        <div style={{ textAlign: 'center', padding: 60 }}>
          <Spin tip="加载链路数据中…" />
        </div>
      ) : error ? (
        <div style={{ padding: 24 }}>
          <Empty description={error} />
        </div>
      ) : nodes.length === 0 ? (
        <div style={{ padding: 24 }}>
          <Empty description="暂无链路节点数据" />
        </div>
      ) : (
        <div style={{ width: '100%', height: 'calc(100vh - 180px)', minHeight: 400 }}>
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.15 }}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            panOnDrag
            zoomOnScroll
            minZoom={0.3}
            maxZoom={1.5}
          >
            <Background variant={BackgroundVariant.Dots} gap={16} size={1} />
            <Controls showInteractive={false} />
            <MiniMap
              nodeColor={(n) => {
                const data = n.data as TraceNodeData;
                return STATUS_COLOR_HEX[data?.node?.status || 'skipped'] || '#bfbfbf';
              }}
              pannable
              zoomable
            />
          </ReactFlow>
        </div>
      )}

      <div style={{ padding: '8px 20px', borderTop: '1px solid #f0f0f0', textAlign: 'right' }}>
        <Button onClick={onClose}>关闭</Button>
      </div>
    </Drawer>
  );
}
