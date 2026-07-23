'use client';
import React, { useEffect, useState, useMemo, useCallback } from 'react';
import { Card, Spin, Empty, Tag, Space, Typography, Button, message } from 'antd';
import { ApartmentOutlined, ZoomInOutlined, RobotOutlined } from '@ant-design/icons';
import ReactFlow, { Background, Controls, MiniMap, BackgroundVariant } from 'reactflow';
import type { Node } from 'reactflow';
import 'reactflow/dist/style.css';
import { opsApi } from '@/services/api';
import type { ChatTraceNode } from '@/types';
import TraceNode, { TraceNodeData } from './TraceNode';

const { Text } = Typography;

export interface TraceFlowPanelProps {
  /** 传入则加载指定 trace；不传则展示 10 节点定义示意图 */
  traceId?: string | null;
  /** 顶部标题 */
  title?: string;
  /** 点击"放大"按钮回调（父组件打开抽屉查看大图） */
  onExpand?: (traceId: string) => void;
  /** 点击失败节点触发 AI 诊断 */
  onDiagnoseNode?: (nodeName: string, node: ChatTraceNode) => void;
  /** 高度 */
  height?: number | string;
}

// 13 个必经数据节点定义（与后端 _TraceCollector.NODE_DEFINITIONS 对齐）
const NODE_DEFINITIONS: { name: string; label: string; order: number }[] = [
  { name: 'session_check', label: '会话校验', order: 1 },
  { name: 'intent_recognition', label: '意图识别', order: 2 },
  { name: 'cache_exact', label: '精确缓存查询', order: 3 },
  { name: 'cache_semantic', label: '语义缓存查询', order: 4 },
  { name: 'query_rewrite', label: '查询改写', order: 5 },
  { name: 'embedding', label: 'Query 向量化', order: 6 },
  { name: 'vector_search', label: '向量检索', order: 7 },
  { name: 'keyword_search', label: '关键词检索', order: 8 },
  { name: 'graph_search', label: '知识图谱检索', order: 9 },
  { name: 'rerank', label: '重排', order: 10 },
  { name: 'rag_retrieval', label: 'RAG 检索汇总', order: 11 },
  { name: 'llm_generate', label: 'LLM 流式生成', order: 12 },
  { name: 'persist', label: '持久化+缓存回写', order: 13 },
];

// 13 节点横向排列，间距 180px（总宽 2340px，配合 fitView 自适应缩放）
const NODE_SPACING = 180;

const STATUS_COLOR_HEX: Record<string, string> = {
  success: '#52c41a',
  failed: '#ff4d4f',
  skipped: '#bfbfbf',
  pending: '#faad14', // 未触发
};

/**
 * 内嵌版节点流程图面板：
 * - 有 traceId 时：加载并渲染该 trace 的 13 节点实时状态
 * - 无 traceId 时：渲染 13 节点定义示意图（pending 黄色状态）
 * 失败节点可点击触发 AI 诊断
 */
export default function TraceFlowPanel({
  traceId,
  title = '对话链路节点图',
  onExpand,
  onDiagnoseNode,
  height = 420,
}: TraceFlowPanelProps) {
  const [loading, setLoading] = useState(false);
  const [nodes, setNodes] = useState<ChatTraceNode[]>([]);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!traceId) {
      // 无 traceId：清空，使用节点定义示意图
      setNodes([]);
      setError('');
      return;
    }
    setLoading(true);
    setError('');
    opsApi
      .getChatTraceNodes(traceId)
      .then((resp) => {
        const data = resp.data?.data || {};
        const list: ChatTraceNode[] = data.nodes || [];
        list.sort((a, b) => a.node_order - b.node_order);
        setNodes(list);
      })
      .catch((err: any) => {
        setError(err.response?.data?.detail || err.message || '加载链路节点失败');
      })
      .finally(() => setLoading(false));
  }, [traceId]);

  const handleDiagnose = useCallback(
    (nodeName: string) => {
      const n = nodes.find((x) => x.node_name === nodeName);
      if (n && onDiagnoseNode) onDiagnoseNode(nodeName, n);
    },
    [nodes, onDiagnoseNode],
  );

  // 构造 reactflow 节点
  const rfNodes: Node<TraceNodeData>[] = useMemo(() => {
    if (nodes.length > 0) {
      // 有数据：渲染实际节点
      return nodes.map((n) => ({
        id: n.node_name,
        type: 'traceNode',
        position: { x: (n.node_order - 1) * NODE_SPACING, y: 80 },
        data: { node: n, onDiagnose: handleDiagnose },
        draggable: false,
        connectable: false,
      }));
    }
    // 无数据：渲染节点定义示意图（pending 状态）
    return NODE_DEFINITIONS.map((def) => {
      const placeholderNode: ChatTraceNode = {
        id: `def-${def.name}`,
        node_name: def.name,
        node_label: def.label,
        node_order: def.order,
        status: 'skipped',
        duration_ms: undefined,
        error_message: undefined,
        node_metadata: undefined,
        created_at: undefined,
      };
      return {
        id: def.name,
        type: 'traceNode',
        position: { x: (def.order - 1) * NODE_SPACING, y: 80 },
        data: { node: placeholderNode, onDiagnose: undefined },
        draggable: false,
        connectable: false,
      };
    });
  }, [nodes, handleDiagnose]);

  const rfEdges = useMemo(() => {
    // 用节点定义顺序构造边（无论有无数据），保证示意图也是 13 节点串联
    const defs =
      nodes.length > 0
        ? [...nodes].sort((a, b) => a.node_order - b.node_order)
        : NODE_DEFINITIONS.map((d) => ({ node_name: d.name, node_order: d.order, status: 'skipped' }));
    const edges: any[] = [];
    for (let i = 0; i < defs.length - 1; i++) {
      const cur = defs[i];
      const next = defs[i + 1];
      const isCurFailed = (cur as any).status === 'failed';
      edges.push({
        id: `e-${(cur as any).node_name}-${(next as any).node_name}`,
        source: (cur as any).node_name,
        target: (next as any).node_name,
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

  // 统计
  const stats = useMemo(() => {
    if (nodes.length === 0) return null;
    const success = nodes.filter((n) => n.status === 'success').length;
    const failed = nodes.filter((n) => n.status === 'failed').length;
    const skipped = nodes.filter((n) => n.status === 'skipped').length;
    const totalMs = nodes.reduce((sum, n) => sum + (n.duration_ms || 0), 0);
    return { success, failed, skipped, totalMs };
  }, [nodes]);

  return (
    <Card
      size="small"
      title={
        <Space>
          <ApartmentOutlined />
          <span>{title}</span>
          {traceId ? (
            <Text type="secondary" copyable style={{ fontSize: 12 }}>
              {traceId}
            </Text>
          ) : (
            <Tag color="default">节点定义示意图（暂无追踪数据）</Tag>
          )}
        </Space>
      }
      extra={
        <Space>
          {onExpand && traceId && (
            <Button
              size="small"
              icon={<ZoomInOutlined />}
              onClick={() => onExpand(traceId)}
            >
              放大查看
            </Button>
          )}
          {!traceId && (
            <Text type="secondary" style={{ fontSize: 12 }}>
              发起一次对话后将自动展示链路状态
            </Text>
          )}
        </Space>
      }
      styles={{ body: { padding: 0, position: 'relative' } }}
    >
      {/* 统计条 */}
      {stats && (
        <div style={{ padding: '10px 16px', borderBottom: '1px solid #f0f0f0', background: '#fafafa' }}>
          <Space size="large" wrap>
            <span>
              <Text type="secondary">节点：</Text>
              <Text strong>{nodes.length}</Text>
            </span>
            <Tag color="success">成功 {stats.success}</Tag>
            <Tag color="error">失败 {stats.failed}</Tag>
            <Tag>跳过 {stats.skipped}</Tag>
            <span>
              <Text type="secondary">累计：</Text>
              <Text strong>{stats.totalMs}ms</Text>
            </span>
            <Text type="secondary" style={{ fontSize: 12 }}>
              （点击红色失败节点可触发 AI 诊断）
            </Text>
          </Space>
        </div>
      )}

      {loading ? (
        <div style={{ textAlign: 'center', padding: 60 }}>
          <Spin tip="加载链路数据中…" />
        </div>
      ) : error ? (
        <div style={{ padding: 24 }}>
          <Empty description={error} />
        </div>
      ) : (
        <div style={{ width: '100%', height, minHeight: 360 }}>
          <ReactFlow
            nodes={rfNodes}
            edges={rfEdges}
            nodeTypes={nodeTypes}
            fitView
            fitViewOptions={{ padding: 0.1 }}
            nodesDraggable={false}
            nodesConnectable={false}
            elementsSelectable
            panOnDrag
            zoomOnScroll
            minZoom={0.2}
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
    </Card>
  );
}
