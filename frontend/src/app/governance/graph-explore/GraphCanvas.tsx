'use client';

import React, { memo, useMemo } from 'react';
import ReactFlow, {
  Background,
  BackgroundVariant,
  Controls,
  Handle,
  MiniMap,
  Position,
} from 'reactflow';
import type { Edge, Node as RFNode, NodeProps } from 'reactflow';
import 'reactflow/dist/style.css';
import { useThemeTokens } from '@/components/governance/useThemeTokens';

/** 画布图谱节点状态 */
export interface GraphStateNode {
  id: string;
  name: string;
  labels: string[];
  level: number;
}

/** 画布图谱边状态 */
export interface GraphEdgeState {
  source: string;
  target: string;
  label: string;
}

/** 路径高亮集合（节点 id / 边 key） */
export interface PathHighlight {
  nodes: string[];
  edges: string[];
}

/** 边去重键（与后端无向关系一致，方向不敏感由调用方保证） */
export const edgeKey = (e: GraphEdgeState): string => `${e.source}|${e.target}|${e.label}`;

/** 实体节点判定：labels 含 Entity 或为空（兼容图谱未回填 labels 的情况） */
export const isEntityLabels = (labels: string[]): boolean =>
  labels.includes('Entity') || labels.length === 0;

interface GraphNodeData {
  nodeId: string;
  name: string;
  isEntity: boolean;
  level: number;
  dimmed: boolean;
  highlighted: boolean;
  onNodeClick: (nodeId: string, name: string) => void;
}

/**
 * 自定义图谱节点：实体节点可点击（查看详情 + 展开一跳邻域），知识项节点不可点击。
 * 配色来自 globals.css 设计 token（运行时解析），实体=--accent-primary，知识项=--accent-teal。
 */
const GraphEntityNode = memo(function GraphEntityNode({ data }: NodeProps<GraphNodeData>) {
  const t = useThemeTokens();
  const accent = data.isEntity ? t.brand : t.teal;
  const soft = data.isEntity ? 'var(--accent-primary-soft)' : 'var(--accent-teal-soft)';
  const borderColor = data.highlighted ? t.brand : accent;

  return (
    <div
      onClick={(e) => {
        if (!data.isEntity) return;
        e.stopPropagation();
        data.onNodeClick(data.nodeId, data.name);
      }}
      title={data.isEntity ? '点击查看实体详情并展开一跳邻域' : '知识条目节点'}
      style={{
        width: 150,
        padding: 'var(--space-2) var(--space-3)',
        borderRadius: 'var(--radius-md)',
        border: `2px solid ${borderColor}`,
        background: soft,
        boxShadow: data.highlighted ? 'var(--shadow-focus)' : 'var(--shadow-sm)',
        position: 'relative',
        fontSize: 'var(--text-sm)',
        color: 'var(--text-primary)',
        cursor: data.isEntity ? 'pointer' : 'default',
        opacity: data.dimmed ? 0.28 : 1,
        transition: 'opacity var(--transition-base), box-shadow var(--transition-base)',
      }}
    >
      <Handle type="target" position={Position.Left} style={{ background: accent, width: 7, height: 7 }} />
      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-1)', marginBottom: 2 }}>
        <span style={{ width: 8, height: 8, borderRadius: 'var(--radius-full)', background: accent, flexShrink: 0 }} />
        <span
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            height: 18,
            padding: '0 var(--space-2)',
            borderRadius: 'var(--radius-full)',
            background: data.isEntity ? 'var(--accent-primary-soft)' : 'var(--accent-teal-soft)',
            color: accent,
            fontSize: 'var(--text-xs)',
            fontWeight: 'var(--font-medium)',
          }}
        >
          {data.isEntity ? '实体' : '知识项'}
        </span>
      </div>
      <div style={{ fontWeight: 'var(--font-medium)', wordBreak: 'break-all' }}>{data.name}</div>
      <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 2 }}>
        L{data.level}
        {data.isEntity ? ' · 点击展开' : ''}
      </div>
      <Handle type="source" position={Position.Right} style={{ background: accent, width: 7, height: 7 }} />
    </div>
  );
});

const nodeTypes = { graphEntity: GraphEntityNode };

/** 按层级同心圆布局（level 0 居中，逐层外扩，按层内数量均分角度）；
 *  level 由调用方按「起始层级 + 最小跳距 hop」赋值，故 depth 2/3 的邻居会分布到不同同心圆层。 */
export function layoutGraph(
  nodes: Array<{ id: string; level: number }>,
): Record<string, { x: number; y: number }> {
  const center = { x: 400, y: 280 };
  const pos: Record<string, { x: number; y: number }> = {};
  const byLevel = new Map<number, Array<{ id: string; level: number }>>();
  for (const n of nodes) {
    const arr = byLevel.get(n.level) || [];
    arr.push(n);
    byLevel.set(n.level, arr);
  }
  for (const [level, list] of byLevel.entries()) {
    const radius = 130 + level * 150;
    const count = list.length;
    list.forEach((n, i) => {
      const angle = (2 * Math.PI * i) / Math.max(count, 1) - Math.PI / 2 + (level % 2) * 0.5;
      pos[n.id] = { x: center.x + radius * Math.cos(angle), y: center.y + radius * Math.sin(angle) };
    });
  }
  return pos;
}

interface GraphCanvasProps {
  nodes: GraphStateNode[];
  edges: GraphEdgeState[];
  highlight: PathHighlight | null;
  loading?: boolean;
  onNodeClick: (nodeId: string, name: string) => void;
}

/**
 * 图谱画布：ReactFlow + 同心圆布局 + 路径高亮。
 * 高亮路径的节点/边用 --accent-primary 呈现，其余元素降低透明度弱化。
 */
export default function GraphCanvas({ nodes, edges, highlight, loading = false, onNodeClick }: GraphCanvasProps) {
  const t = useThemeTokens();

  const rfNodes = useMemo<Array<RFNode<GraphNodeData>>>(() => {
    const positions = layoutGraph(nodes);
    const highlightNodes = highlight?.nodes ?? [];
    const highlighting = highlight != null;
    return nodes.map((n) => {
      const highlighted = highlightNodes.includes(n.id);
      return {
        id: n.id,
        type: 'graphEntity',
        position: positions[n.id] || { x: 0, y: 0 },
        draggable: true,
        data: {
          nodeId: n.id,
          name: n.name,
          isEntity: isEntityLabels(n.labels),
          level: n.level,
          highlighted,
          dimmed: highlighting && !highlighted,
          onNodeClick,
        },
      };
    });
  }, [nodes, highlight, onNodeClick]);

  const rfEdges = useMemo<Edge[]>(() => {
    const highlightEdges = highlight?.edges ?? [];
    const highlighting = highlight != null;
    return edges.map((e, i) => {
      const key = edgeKey(e);
      const highlighted = highlightEdges.includes(key);
      const dimmed = highlighting && !highlighted;
      return {
        id: `e-${i}-${e.source}-${e.target}-${e.label}`,
        source: e.source,
        target: e.target,
        type: 'smoothstep',
        label: e.label,
        animated: highlighted,
        style: {
          stroke: highlighted ? t.brand : t.borderStrong,
          strokeWidth: highlighted ? 2.5 : 1.5,
          opacity: dimmed ? 0.15 : 1,
        },
        labelStyle: { fill: t.textSecondary, fontSize: 'var(--text-xs)', opacity: dimmed ? 0.2 : 1 },
        labelBgStyle: { fill: 'var(--bg-surface)', opacity: dimmed ? 0.2 : 0.9 },
      };
    });
  }, [edges, highlight, t]);

  if (loading && nodes.length <= 1) {
    return (
      <div className="loading-state" style={{ height: 560 }}>
        <span className="loading-spinner" />
        <span className="loading-text">探查邻域…</span>
      </div>
    );
  }

  if (nodes.length === 0) {
    return (
      <div className="empty-state-v2" style={{ height: 560, justifyContent: 'center' }}>
        <div className="empty-illustration">
          <span style={{ fontSize: 'var(--text-lg)' }}>◎</span>
        </div>
        <div className="empty-title">暂无图谱</div>
        <div className="empty-desc">输入实体名后点击「邻域探查」，或在下方输入起终点查询多跳路径并选中高亮。</div>
      </div>
    );
  }

  return (
    <div style={{ width: '100%', height: 560 }}>
      <ReactFlow
        nodes={rfNodes}
        edges={rfEdges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        nodesDraggable
        nodesConnectable={false}
        elementsSelectable
        panOnDrag
        zoomOnScroll
        minZoom={0.3}
        maxZoom={1.6}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={16} size={1} color={t.border} />
        <Controls showInteractive={false} />
        <MiniMap nodeColor={(n) => ((n.data as GraphNodeData)?.isEntity ? t.brand : t.teal)} pannable zoomable />
      </ReactFlow>
    </div>
  );
}
