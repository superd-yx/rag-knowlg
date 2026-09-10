'use client';
import React, { useState, useCallback, useMemo } from 'react';
import { Card, Input, Button, Space, Tag, Typography, Empty, Spin, Alert, Table, message } from 'antd';
import { SearchOutlined, ReloadOutlined, ApartmentOutlined, NodeIndexOutlined, ExpandOutlined } from '@ant-design/icons';
import ReactFlow, { Background, Controls, MiniMap, BackgroundVariant, Handle, Position } from 'reactflow';
import type { Node as RFNode } from 'reactflow';
import 'reactflow/dist/style.css';
import { governanceApi } from '@/services/api';
import type { GraphNeighbor } from '@/types';

const { Text } = Typography;

/** 图谱探查节点（canvas 自定义节点） */
interface GraphNodeData {
  nodeId: string;
  name: string;
  isEntity: boolean;
  level: number;
  onExpand: (nodeId: string, name: string) => void;
}

function GraphEntityNode({ data }: { data: GraphNodeData }) {
  const color = data.isEntity ? '#4B3FE3' : '#2D6A4F';
  return (
    <div
      style={{
        width: 150, padding: '8px 10px', borderRadius: 8,
        border: `2px solid ${color}`, background: data.isEntity ? 'rgba(75,63,227,0.06)' : 'rgba(45,106,79,0.06)',
        boxShadow: '0 1px 4px rgba(0,0,0,0.08)', position: 'relative', fontSize: 12,
        cursor: data.isEntity ? 'pointer' : 'default',
      }}
      title={data.isEntity ? '点击展开一跳邻域' : '知识条目节点'}
      onClick={() => {
        if (data.isEntity) data.onExpand(data.nodeId, data.name);
      }}
    >
      <Handle type="target" position={Position.Left} style={{ background: '#555', width: 7, height: 7 }} />
      <div style={{ display: 'flex', alignItems: 'center', gap: 5, marginBottom: 2 }}>
        <span style={{ width: 8, height: 8, borderRadius: '50%', background: color, flexShrink: 0 }} />
        <Tag color={data.isEntity ? 'geekblue' : 'green'} style={{ margin: 0, fontSize: 10 }}>{data.isEntity ? '实体' : '知识项'}</Tag>
      </div>
      <div style={{ fontWeight: 500, color: '#333', wordBreak: 'break-all' }}>{data.name}</div>
      <div style={{ fontSize: 10, color: '#888', marginTop: 2 }}>L{data.level}{data.isEntity ? ' · 点击展开' : ''}</div>
      <Handle type="source" position={Position.Right} style={{ background: '#555', width: 7, height: 7 }} />
    </div>
  );
}

const nodeTypes = { graphEntity: GraphEntityNode };

/** 按层级同心圆布局（level 0 中心，逐层外扩） */
function layoutGraph(
  nodes: Array<{ id: string; name: string; labels: string[]; level: number }>,
): Record<string, { x: number; y: number }> {
  const center = { x: 400, y: 280 };
  const pos: Record<string, { x: number; y: number }> = {};
  const byLevel = new Map<number, typeof nodes>();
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

interface GraphStateNode {
  id: string;
  name: string;
  labels: string[];
  level: number;
  relationLabel?: string | null;
}

/**
 * 图谱探查页（P1-16 Task 12.5 / 方案 4.13.5）
 *
 * 实体检索（graph/explore）→ 邻域展开（点击实体节点展开一跳）→ 多跳路径（graph/paths）
 * + 图谱聚类可视化（ReactFlow，按层级同心圆布局，实体紫 / 知识项绿）。
 */
export default function GraphExplorePage() {
  const [entity, setEntity] = useState('');
  const [exploring, setExploring] = useState(false);
  const [available, setAvailable] = useState<boolean | null>(null);
  const [exploreError, setExploreError] = useState('');

  // 图谱状态（节点 + 边）
  const [gNodes, setGNodes] = useState<GraphStateNode[]>([]);
  const [gEdges, setGEdges] = useState<Array<{ source: string; target: string; label: string }>>([]);
  const [mentions, setMentions] = useState<Array<{ title?: string; score?: number }>>([]);

  // 多跳路径
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [pathData, setPathData] = useState<Array<{ nodes: Array<{ name?: string; labels?: string[] }>; relationships: string[] }>>([]);
  const [pathLoading, setPathLoading] = useState(false);
  const [pathError, setPathError] = useState('');

  const searchEntity = useCallback(async (name: string, parentLevel: number = 0, parentId?: string) => {
    setExploring(true);
    setExploreError('');
    try {
      const resp = await governanceApi.graphExplore(name, 1);
      const d = resp.data?.data || {};
      setAvailable(d.available !== false);
      if (d.available === false) {
        setExploreError(d.error || '知识图谱未启用/不可用');
        return;
      }
      const neighbors: GraphNeighbor[] = d.neighbors || [];
      setMentions(d.mentions || []);
      const level = parentLevel + 1;
      // 合并新节点（去重；已存在则仅补充关系边）
      setGNodes((prev) => {
        const map = new Map(prev.map((n) => [n.id, n]));
        // 确保父节点存在
        if (parentId) {
          map.set(parentId, map.get(parentId) || { id: parentId, name, labels: ['Entity'], level: parentLevel });
        }
        const newEdges: typeof gEdges = [];
        for (const nb of neighbors) {
          const nid = nb.id || nb.name;
          if (!map.has(nid)) {
            map.set(nid, {
              id: nid,
              name: nb.name || nid,
              labels: nb.labels || [],
              level,
              relationLabel: nb.relation_type,
            });
            if (parentId) newEdges.push({ source: parentId, target: nid, label: nb.relation_type || '关联' });
          } else if (parentId) {
            newEdges.push({ source: parentId, target: nid, label: nb.relation_type || '关联' });
          }
        }
        if (newEdges.length > 0) {
          setGEdges((prevE) => {
            const seen = new Set(prevE.map((e) => `${e.source}|${e.target}|${e.label}`));
            const merged = [...prevE];
            for (const e of newEdges) {
              if (!seen.has(`${e.source}|${e.target}|${e.label}`)) merged.push(e);
            }
            return merged;
          });
        }
        return Array.from(map.values());
      });
    } catch (err: any) {
      message.error(err.response?.data?.detail || '实体探查失败');
      setExploreError(err.response?.data?.detail || err.message || '');
    } finally {
      setExploring(false);
    }
  }, []);

  const handleSearch = () => {
    const kw = entity.trim();
    if (!kw) { message.warning('请输入实体名'); return; }
    setGNodes([]);
    setGEdges([]);
    setPathData([]);
    setPathError('');
    setGNodes([{ id: kw, name: kw, labels: ['Entity'], level: 0 }]);
    searchEntity(kw, 0, kw);
  };

  const handleExpand = useCallback((nodeId: string, name: string) => {
    searchEntity(name, 1, nodeId);
  }, [searchEntity]);

  const handleClear = () => {
    setGNodes([]);
    setGEdges([]);
    setMentions([]);
    setEntity('');
    setPathData([]);
    setPathError('');
    setAvailable(null);
  };

  const handlePathSearch = async () => {
    const f = from.trim();
    const t = to.trim();
    if (!f || !t) { message.warning('请输入起点与终点实体'); return; }
    setPathLoading(true);
    setPathError('');
    try {
      const resp = await governanceApi.graphPaths(f, t, 5);
      const d = resp.data?.data || {};
      setAvailable(d.available !== false);
      if (d.available === false) {
        setPathError(d.error || '知识图谱未启用/不可用');
        setPathData([]);
        return;
      }
      setPathData(d.paths || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '路径探查失败');
      setPathError(err.response?.data?.detail || err.message || '');
    } finally {
      setPathLoading(false);
    }
  };

  // ReactFlow 节点/边
  const rfNodes: RFNode<GraphNodeData>[] = useMemo(() => {
    const positions = layoutGraph(gNodes.map((n) => ({ id: n.id, name: n.name, labels: n.labels, level: n.level })));
    return gNodes.map((n) => ({
      id: n.id,
      type: 'graphEntity',
      position: positions[n.id] || { x: 0, y: 0 },
      data: { nodeId: n.id, name: n.name, isEntity: (n.labels || []).includes('Entity') || (n.labels || []).length === 0, level: n.level, onExpand: handleExpand },
    }));
  }, [gNodes, handleExpand]);

  const rfEdges = useMemo(() => {
    return gEdges.map((e, i) => ({
      id: `e-${i}-${e.source}-${e.target}`,
      source: e.source,
      target: e.target,
      type: 'smoothstep',
      label: e.label,
      style: { stroke: '#bfbfbf', strokeWidth: 1.5 },
    }));
  }, [gEdges]);

  const pathColumns = [
    { title: '#', key: 'idx', width: 40, render: (_: any, __: any, i: number) => i + 1 },
    { title: '路径', key: 'path', render: (_: any, p: { nodes: Array<{ name?: string; labels?: string[] }>; relationships: string[] }) => (
      <Space wrap size={4}>
        {p.nodes.map((n, i) => (
          <React.Fragment key={i}>
            <Tag color={(n.labels || []).includes('Entity') ? 'geekblue' : 'green'} style={{ margin: 0 }}>{n.name || '-'}</Tag>
            {i < p.relationships.length && <Text type="secondary" style={{ fontSize: 11 }}>{p.relationships[i]}</Text>}
          </React.Fragment>
        ))}
      </Space>
    )},
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>图谱探查</h1>
        <Button size="small" icon={<ReloadOutlined />} onClick={handleClear}>重置</Button>
      </div>

      <Card size="small" style={{ marginBottom: 16 }}>
        <Space wrap style={{ width: '100%', justifyContent: 'space-between' }}>
          <Space wrap>
            <Input
              allowClear
              placeholder="实体检索，如：泵 / 设备维护周期…"
              value={entity}
              onChange={(e) => setEntity(e.target.value)}
              onPressEnter={handleSearch}
              prefix={<SearchOutlined />}
              style={{ width: 260 }}
            />
            <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={exploring}>邻域探查</Button>
          </Space>
          <Space wrap>
            <Input allowClear placeholder="起点实体" value={from} onChange={(e) => setFrom(e.target.value)} style={{ width: 150 }} />
            <Text type="secondary">→</Text>
            <Input allowClear placeholder="终点实体" value={to} onChange={(e) => setTo(e.target.value)} style={{ width: 150 }} />
            <Button icon={<NodeIndexOutlined />} onClick={handlePathSearch} loading={pathLoading}>多跳路径</Button>
          </Space>
        </Space>
      </Card>

      {available === false && (
        <Alert type="warning" showIcon style={{ marginBottom: 16 }} message="知识图谱未启用/不可用" description={exploreError || pathError} />
      )}

      <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap' }}>
        {/* 图谱画布 */}
        <Card
          size="small"
          title={<Space><ApartmentOutlined />邻域图谱（点击实体节点展开一跳）</Space>}
          style={{ flex: 1, minWidth: 480 }}
          extra={<Tag>{gNodes.length} 节点 · {gEdges.length} 边</Tag>}
        >
          {exploring && gNodes.length <= 1 ? (
            <div style={{ textAlign: 'center', padding: 80 }}><Spin tip="探查邻域…" /></div>
          ) : gNodes.length === 0 ? (
            <Empty description="输入实体名后点击「邻域探查」，或在下方输入起终点查询多跳路径" style={{ height: 380, display: 'flex', flexDirection: 'column', justifyContent: 'center' }} />
          ) : (
            <div style={{ width: '100%', height: 520 }}>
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
                <Background variant={BackgroundVariant.Dots} gap={16} size={1} />
                <Controls showInteractive={false} />
                <MiniMap
                  nodeColor={(n) => ((n.data as GraphNodeData)?.isEntity ? '#4B3FE3' : '#2D6A4F')}
                  pannable
                  zoomable
                />
              </ReactFlow>
            </div>
          )}
          <div style={{ marginTop: 8, fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>
            紫色 = 实体（可点击展开一跳邻域） · 绿色 = 知识条目（MENTIONS 命中） · 连线标签 = 关系类型
          </div>
        </Card>

        {/* 右侧：路径结果 + 提及 */}
        <div style={{ width: 380, display: 'flex', flexDirection: 'column', gap: 16, flex: '0 1 380px' }}>
          <Card size="small" title={<Space><NodeIndexOutlined />多跳路径（shortestPath）</Space>} extra={pathData.length > 0 ? <Tag>找到 {pathData.length} 条</Tag> : null}>
            {pathLoading ? (
              <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
            ) : pathError ? (
              <Empty description={pathError} />
            ) : pathData.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="输入起终点实体，查询两实体间的多跳路径" />
            ) : (
              <Table
                rowKey={(_, i) => String(i)}
                size="small"
                columns={pathColumns}
                dataSource={pathData}
                pagination={false}
                locale={{ emptyText: '无路径' }}
              />
            )}
          </Card>

          <Card size="small" title={<Space><ExpandOutlined />实体提及（MENTIONS）</Space>} extra={mentions.length > 0 ? <Tag>{mentions.length}</Tag> : null}>
            {mentions.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无提及条目" />
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 240, overflowY: 'auto' }}>
                {mentions.map((m, i) => (
                  <div key={i} style={{ background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px', display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'center' }}>
                    <Text style={{ fontSize: 12 }} ellipsis={{ tooltip: m.title }}>{m.title || '-'}</Text>
                    {m.score != null && <Tag color="geekblue" style={{ margin: 0, fontSize: 11 }}>{Math.round(m.score * 100)}%</Tag>}
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>
    </div>
  );
}
