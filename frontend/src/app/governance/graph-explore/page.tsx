'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useRouter } from 'next/navigation';
import { Alert, Button, Input, Select, Space, Table, message } from 'antd';
import {
  ApartmentOutlined,
  ClearOutlined,
  NodeIndexOutlined,
  ReloadOutlined,
  SearchOutlined,
} from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type {
  EnqueueGraphRelationsPayload,
  EnqueueGraphRelationsResult,
  GraphEntityDetail,
  GraphEntitySource,
  GraphExploreData,
  GraphExploreStats,
  GraphHealth,
  GraphPathData,
  GraphRelationInput,
} from '@/types';
import GraphCanvas, { edgeKey, isEntityLabels } from './GraphCanvas';
import type { GraphEdgeState, GraphStateNode, PathHighlight } from './GraphCanvas';
import EntityDetailPanel from './EntityDetailPanel';
import GraphHealthPanel from './GraphHealthPanel';

const errStatus = (err: unknown): number | undefined => (err as { response?: { status?: number } })?.response?.status;
const errDetail = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return typeof detail === 'string' && detail ? detail : fallback;
};

/** 单条多跳路径（复用类型定义，避免 any） */
type GraphPath = NonNullable<GraphPathData['paths']>[number];

const DEPTH_OPTIONS = [
  { value: 1, label: '1 跳' },
  { value: 2, label: '2 跳' },
  { value: 3, label: '3 跳' },
];

/**
 * 图谱探查（治理域）
 *
 * 实体邻域探查（graph/explore，支持 depth 1-3 + 关系类型过滤）→ 画布点击实体节点展开一跳并查看详情
 * → 多跳路径（graph/paths）选中后画布高亮 → 实体详情（graph/entity）→ 图谱健康度（graph/health）
 * 及低置信关系一键转入确认队列（relations/enqueue-review）。
 */
export default function GraphExplorePage() {
  const router = useRouter();

  // 实体邻域
  const [entity, setEntity] = useState('');
  const [depth, setDepth] = useState<1 | 2 | 3>(1);
  const [relationFilter, setRelationFilter] = useState('');
  const [exploring, setExploring] = useState(false);
  const [available, setAvailable] = useState<boolean | null>(null);
  const [exploreError, setExploreError] = useState('');
  const [stats, setStats] = useState<GraphExploreStats | null>(null);

  // 画布图谱
  const [gNodes, setGNodes] = useState<GraphStateNode[]>([]);
  const [gEdges, setGEdges] = useState<GraphEdgeState[]>([]);
  const [mentions, setMentions] = useState<NonNullable<GraphExploreData['mentions']>>([]);

  // 多跳路径
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const [pathData, setPathData] = useState<NonNullable<GraphPathData['paths']>>([]);
  const [pathLoading, setPathLoading] = useState(false);
  const [pathError, setPathError] = useState('');
  const [selectedPathIdx, setSelectedPathIdx] = useState<number | null>(null);

  // 实体详情
  const [detailEntity, setDetailEntity] = useState<string | null>(null);
  const [detail, setDetail] = useState<GraphEntityDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState<string | null>(null);

  // 图谱健康度 / 阈值 / 权限
  const [health, setHealth] = useState<GraphHealth | null>(null);
  const [healthLoading, setHealthLoading] = useState(false);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [threshold, setThreshold] = useState<number | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [enqueuing, setEnqueuing] = useState(false);

  /** 命中 403 → 只读降级（仅首次提示） */
  const markForbidden = useCallback((detailMsg?: string) => {
    setForbidden(true);
    message.error(detailMsg || '需治理角色，当前页面操作已置为只读');
  }, []);

  const loadThresholds = useCallback(async () => {
    try {
      const res = await governanceApi.getThresholds();
      const value = res.data?.data?.values?.graph_confirm_threshold;
      if (typeof value === 'number') setThreshold(value);
    } catch (err) {
      // 阈值读取失败：回退 graph/health 下发的 graph_confirm_threshold
      if (errStatus(err) === 403) setForbidden(true);
    }
  }, []);

  const loadHealth = useCallback(async () => {
    setHealthLoading(true);
    setHealthError(null);
    try {
      const res = await governanceApi.graphHealth();
      const d: GraphHealth | undefined = res.data?.data;
      if (!d) {
        setHealthError('图谱健康度响应为空');
        return;
      }
      setHealth(d);
      if (typeof d.graph_confirm_threshold === 'number') {
        setThreshold((prev) => (typeof prev === 'number' ? prev : d.graph_confirm_threshold));
      }
    } catch (err) {
      const status = errStatus(err);
      const detailMsg = errDetail(err, '图谱健康度加载失败');
      setHealthError(detailMsg);
      if (status === 403) markForbidden('需治理角色，图谱健康度不可读');
      else message.error(detailMsg);
    } finally {
      setHealthLoading(false);
    }
  }, [markForbidden]);

  useEffect(() => {
    loadHealth();
    loadThresholds();
  }, [loadHealth, loadThresholds]);

  const loadDetail = useCallback(
    async (name: string) => {
      setDetailEntity(name);
      setDetailLoading(true);
      setDetailError(null);
      setDetail(null);
      try {
        const res = await governanceApi.graphEntity(name);
        const d: GraphEntityDetail | undefined = res.data?.data;
        if (!d) {
          setDetailError('实体详情响应为空');
          return;
        }
        setDetail(d);
        if (d.available === false) setDetailError(d.error || '知识图谱未启用/不可用');
      } catch (err) {
        const status = errStatus(err);
        const detailMsg = errDetail(err, '实体详情加载失败');
        setDetailError(detailMsg);
        if (status === 403) markForbidden(detailMsg);
        else message.error(detailMsg);
      } finally {
        setDetailLoading(false);
      }
    },
    [markForbidden],
  );

  /** 邻域探查/展开：合并新节点与边（按 source|target|label 去重） */
  const explore = useCallback(
    async (name: string, parentLevel: number, parentId: string | undefined, hop: number) => {
      setExploring(true);
      setExploreError('');
      try {
        const res = await governanceApi.graphExplore(name, hop, {
          relation_type: relationFilter.trim() || undefined,
        });
        const d: GraphExploreData | undefined = res.data?.data;
        if (!d) {
          setExploreError('邻域探查响应为空');
          return;
        }
        setAvailable(d.available !== false);
        if (d.available === false) {
          setExploreError(d.error || '知识图谱未启用/不可用');
          return;
        }
        const neighbors = d.neighbors || [];
        setMentions(d.mentions || []);
        setStats(d.stats || null);

        setGNodes((prev) => {
          const map = new Map(prev.map((n) => [n.id, n]));
          if (parentId && !map.has(parentId)) {
            map.set(parentId, { id: parentId, name, labels: ['Entity'], level: parentLevel });
          }
          for (const nb of neighbors) {
            const nid = nb.id || nb.name;
            if (!nid || map.has(nid)) continue;
            // 按最小跳距分层：level = 起始层级 + hop；旧响应缺 hop 时回退为一跳
            const hop = typeof nb.hop === 'number' && nb.hop > 0 ? nb.hop : 1;
            map.set(nid, { id: nid, name: nb.name || nid, labels: nb.labels || [], level: parentLevel + hop });
          }
          return Array.from(map.values());
        });

        setGEdges((prev) => {
          if (!parentId) return prev;
          const seen = new Set(prev.map(edgeKey));
          const merged = [...prev];
          for (const nb of neighbors) {
            const nid = nb.id || nb.name;
            if (!nid) continue;
            const e: GraphEdgeState = { source: parentId, target: nid, label: nb.relation_type || '关联' };
            if (!seen.has(edgeKey(e))) {
              seen.add(edgeKey(e));
              merged.push(e);
            }
          }
          return merged;
        });
      } catch (err) {
        const status = errStatus(err);
        const detailMsg = errDetail(err, '实体探查失败');
        setExploreError(detailMsg);
        if (status === 403) markForbidden(detailMsg);
        else message.error(detailMsg);
      } finally {
        setExploring(false);
      }
    },
    [relationFilter, markForbidden],
  );

  const handleSearch = () => {
    const kw = entity.trim();
    if (!kw) {
      message.warning('请输入实体名');
      return;
    }
    setGNodes([{ id: kw, name: kw, labels: ['Entity'], level: 0 }]);
    setGEdges([]);
    setMentions([]);
    setStats(null);
    setSelectedPathIdx(null);
    setDetail(null);
    setDetailEntity(null);
    setDetailError(null);
    explore(kw, 0, kw, depth);
  };

  const handleNodeClick = useCallback(
    (nodeId: string, name: string) => {
      const node = gNodes.find((n) => n.id === nodeId);
      loadDetail(name);
      explore(name, node?.level ?? 0, nodeId, 1);
    },
    [gNodes, loadDetail, explore],
  );

  const handleClear = () => {
    setGNodes([]);
    setGEdges([]);
    setMentions([]);
    setStats(null);
    setEntity('');
    setFrom('');
    setTo('');
    setPathData([]);
    setPathError('');
    setSelectedPathIdx(null);
    setAvailable(null);
    setExploreError('');
    setDetail(null);
    setDetailEntity(null);
    setDetailError(null);
  };

  const handlePathSearch = async () => {
    const f = from.trim();
    const t = to.trim();
    if (!f || !t) {
      message.warning('请输入起点与终点实体');
      return;
    }
    setPathLoading(true);
    setPathError('');
    setSelectedPathIdx(null);
    try {
      const res = await governanceApi.graphPaths(f, t, 5);
      const d: GraphPathData | undefined = res.data?.data;
      setAvailable(d?.available !== false);
      if (!d || d.available === false) {
        setPathError(d?.error || '知识图谱未启用/不可用');
        setPathData([]);
        return;
      }
      setPathData(d.paths || []);
    } catch (err) {
      const status = errStatus(err);
      const detailMsg = errDetail(err, '路径探查失败');
      setPathError(detailMsg);
      if (status === 403) markForbidden(detailMsg);
      else message.error(detailMsg);
    } finally {
      setPathLoading(false);
    }
  };

  /** 选中某条路径：并入画布（缺失节点/边）并高亮 */
  const selectPath = (idx: number) => {
    const p = pathData[idx];
    if (!p) return;
    setSelectedPathIdx(idx);
    const pNodes = p.nodes || [];
    const pRels = p.relationships || [];

    setGNodes((prev) => {
      const map = new Map(prev.map((n) => [n.id, n]));
      pNodes.forEach((pn, i) => {
        const nid = pn.id || pn.name;
        if (!nid || map.has(nid)) return;
        map.set(nid, { id: nid, name: pn.name || nid, labels: pn.labels || [], level: i });
      });
      return Array.from(map.values());
    });
    setGEdges((prev) => {
      const seen = new Set(prev.map(edgeKey));
      const merged = [...prev];
      for (let i = 1; i < pNodes.length; i += 1) {
        const a = pNodes[i - 1];
        const b = pNodes[i];
        const aid = a.id || a.name;
        const bid = b.id || b.name;
        if (!aid || !bid) continue;
        const e: GraphEdgeState = { source: aid, target: bid, label: pRels[i - 1] || '关联' };
        if (!seen.has(edgeKey(e))) {
          seen.add(edgeKey(e));
          merged.push(e);
        }
      }
      return merged;
    });
  };

  const highlight = useMemo<PathHighlight | null>(() => {
    if (selectedPathIdx == null) return null;
    const p = pathData[selectedPathIdx];
    if (!p) return null;
    const nodeIds = new Set<string>();
    for (const pn of p.nodes || []) {
      const match = gNodes.find((n) => n.id === pn.id || (pn.name != null && n.name === pn.name));
      const nid = match?.id || pn.id || pn.name;
      if (nid) nodeIds.add(nid);
    }
    const relSet = new Set(p.relationships || []);
    const edges = gEdges
      .filter((e) => nodeIds.has(e.source) && nodeIds.has(e.target) && relSet.has(e.label))
      .map(edgeKey);
    return { nodes: Array.from(nodeIds), edges };
  }, [selectedPathIdx, pathData, gNodes, gEdges]);

  const openKnowledge = (knowledgeId: string, title?: string | null) => {
    message.info(`知识条目：${title || '未命名文档'}（ID: ${knowledgeId}）`);
    router.push('/knowledge');
  };

  const submitEnqueue = useCallback(
    async (payload: EnqueueGraphRelationsPayload): Promise<EnqueueGraphRelationsResult | null> => {
      setEnqueuing(true);
      try {
        const res = await governanceApi.enqueueGraphRelations(payload);
        const d: EnqueueGraphRelationsResult | undefined = res.data?.data;
        if (!d) {
          message.error('入队响应为空');
          return null;
        }
        message.success(`已入队 ${d.created} 条低置信关系`);
        await loadHealth();
        return d;
      } catch (err) {
        const status = errStatus(err);
        const detailMsg = errDetail(err, '转入确认队列失败');
        if (status === 403) markForbidden('需治理角色，无法转入确认队列');
        else message.error(detailMsg);
        return null;
      } finally {
        setEnqueuing(false);
      }
    },
    [loadHealth, markForbidden],
  );

  /** 低置信关系候选（来自当前选中实体详情，按图谱确认阈值过滤） */
  const lowConfCandidates = useMemo<GraphRelationInput[]>(() => {
    const th = threshold ?? health?.graph_confirm_threshold ?? null;
    if (!detail || !detail.found || th == null) return [];
    return (detail.relations || [])
      .filter((r) => typeof r.confidence === 'number' && (r.confidence as number) < th)
      .map((r) => ({
        subject: detail.entity,
        predicate: r.relation_type,
        object: r.target_name || r.target_id,
        confidence: r.confidence ?? null,
      }));
  }, [detail, threshold, health]);

  const detailSources = useMemo<GraphEntitySource[]>(() => detail?.sources || [], [detail]);

  const graphUnavailable = available === false;

  const pathColumns = [
    { title: '#', key: 'idx', width: 44, render: (_: unknown, __: unknown, i: number) => i + 1 },
    {
      title: '路径',
      key: 'path',
      render: (_: unknown, p: GraphPath) => (
        <Space wrap size={4}>
          {(p.nodes || []).map((n, i) => (
            <React.Fragment key={`${n.id || n.name}-${i}`}>
              <span className={`tag-pill ${isEntityLabels(n.labels || []) ? 'primary' : 'info'}`}>{n.name || '-'}</span>
              {i < (p.relationships || []).length && (
                <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>{p.relationships[i]}</span>
              )}
            </React.Fragment>
          ))}
        </Space>
      ),
    },
  ];

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      {/* 顶部标题 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 'var(--space-4)' }}>
        <div>
          <h1 className="page-title">图谱探查</h1>
          <div className="page-subtitle" style={{ marginTop: 'var(--space-1)' }}>
            实体邻域探查（支持 1-3 跳与关系类型过滤）、多跳路径高亮、实体详情与图谱健康度，低置信关系可一键转入确认队列。
          </div>
        </div>
        <button type="button" className="btn-ghost" onClick={handleClear}>
          <ReloadOutlined />
          重置
        </button>
      </div>

      {forbidden && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 'var(--space-4)' }}
          message="需治理角色"
          description="当前账号无治理角色权限，图谱数据可查看但不可转入确认队列，操作按钮已置为只读。"
        />
      )}

      {graphUnavailable && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 'var(--space-4)' }}
          message="知识图谱未启用/不可用"
          description={exploreError || pathError || health?.error || '邻域探查与路径查询暂不可用，页面其余内容不受影响。'}
        />
      )}

      {/* 查询区 */}
      <div className="section-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="section-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)', paddingTop: 'var(--space-4)' }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)', alignItems: 'center' }}>
            <div className="search-box" style={{ width: 260 }}>
              <SearchOutlined />
              <Input
                allowClear
                placeholder="实体检索，如：泵 / 设备维护周期…"
                value={entity}
                onChange={(e) => setEntity(e.target.value)}
                onPressEnter={handleSearch}
              />
            </div>
            <Select
              value={depth}
              onChange={(v) => setDepth(v)}
              options={DEPTH_OPTIONS}
              style={{ width: 96 }}
              title="邻域跳数"
            />
            <Input
              allowClear
              placeholder="关系类型过滤（逗号分隔，如：MENTIONS,RELATED_TO）"
              value={relationFilter}
              onChange={(e) => setRelationFilter(e.target.value)}
              style={{ width: 320 }}
            />
            <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch} loading={exploring}>
              邻域探查
            </Button>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 'var(--space-2)', alignItems: 'center' }}>
            <Input allowClear placeholder="起点实体" value={from} onChange={(e) => setFrom(e.target.value)} style={{ width: 180 }} />
            <span style={{ color: 'var(--text-tertiary)' }}>→</span>
            <Input allowClear placeholder="终点实体" value={to} onChange={(e) => setTo(e.target.value)} style={{ width: 180 }} />
            <Button icon={<NodeIndexOutlined />} onClick={handlePathSearch} loading={pathLoading}>
              多跳路径
            </Button>
          </div>
        </div>
      </div>

      {/* 主体：画布 + 侧栏 */}
      <div style={{ display: 'flex', gap: 'var(--space-4)', flexWrap: 'wrap', alignItems: 'flex-start' }}>
        <div className="section-card" style={{ flex: '1 1 560px', minWidth: 480 }}>
          <div className="section-card-header">
            <div className="section-card-title">
              <ApartmentOutlined />
              邻域图谱
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', fontWeight: 'var(--font-normal)' }}>
                点击实体节点查看详情并展开一跳
              </span>
            </div>
            <span className="tag-pill default">
              节点 {stats?.node_count ?? gNodes.length} · 边 {stats?.edge_count ?? gEdges.length}
              {typeof stats?.max_hop === 'number' && stats.max_hop > 0 ? ` · 最大跳距 ${stats.max_hop}` : ''}
            </span>
          </div>
          <div className="section-card-body">
            <GraphCanvas
              nodes={gNodes}
              edges={gEdges}
              highlight={highlight}
              loading={exploring}
              onNodeClick={handleNodeClick}
            />
            <div style={{ marginTop: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
              <span className="tag-pill primary">实体</span> 可点击展开一跳邻域 · <span className="tag-pill info">知识项</span> MENTIONS 命中 · 连线标签 = 关系类型
            </div>
          </div>
        </div>

        {/* 侧栏 */}
        <div style={{ flex: '0 1 400px', minWidth: 340, display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <EntityDetailPanel
            entity={detailEntity}
            detail={detail}
            loading={detailLoading}
            error={detailError}
            threshold={threshold ?? health?.graph_confirm_threshold ?? null}
            onOpenKnowledge={openKnowledge}
            onClose={() => {
              setDetailEntity(null);
              setDetail(null);
              setDetailError(null);
            }}
          />

          <GraphHealthPanel
            health={health}
            loading={healthLoading}
            error={healthError}
            forbidden={forbidden}
            entityName={detail?.found ? detail.entity : null}
            candidates={lowConfCandidates}
            sources={detailSources}
            enqueuing={enqueuing}
            onRefresh={loadHealth}
            onSubmit={submitEnqueue}
          />

          <div className="section-card">
            <div className="section-card-header">
              <div className="section-card-title">
                <NodeIndexOutlined />
                实体提及（MENTIONS）
              </div>
              <span className="tag-pill default">{mentions.length}</span>
            </div>
            <div className="section-card-body">
              {mentions.length === 0 ? (
                <div className="empty-state-v2" style={{ padding: 'var(--space-4) var(--space-2)' }}>
                  <div className="empty-desc">暂无提及条目</div>
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)', maxHeight: 260, overflowY: 'auto' }}>
                  {mentions.map((m, i) => (
                    <div
                      key={m.item_id || `${m.title}-${i}`}
                      style={{
                        background: 'var(--bg-subtle)',
                        borderRadius: 'var(--radius-sm)',
                        padding: 'var(--space-1) var(--space-2)',
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 'var(--space-2)',
                        alignItems: 'center',
                      }}
                    >
                      <span
                        style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                        title={m.title}
                      >
                        {m.title || '-'}
                      </span>
                      {typeof m.score === 'number' && <span className="tag-pill info">{Math.round(m.score * 100)}%</span>}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>

      {/* 多跳路径 */}
      <div className="section-card" style={{ marginTop: 'var(--space-4)' }}>
        <div className="section-card-header">
          <div className="section-card-title">
            <NodeIndexOutlined />
            多跳路径（shortestPath）
            {pathData.length > 0 ? <span className="tag-pill default">找到 {pathData.length} 条</span> : null}
            {selectedPathIdx != null ? <span className="tag-pill primary">已高亮第 {selectedPathIdx + 1} 条</span> : null}
          </div>
          {selectedPathIdx != null ? (
            <button type="button" className="btn-text" onClick={() => setSelectedPathIdx(null)}>
              <ClearOutlined />
              取消高亮
            </button>
          ) : null}
        </div>
        <div className="section-card-body">
          {pathLoading ? (
            <div className="loading-state" style={{ padding: 'var(--space-6) 0' }}>
              <span className="loading-spinner" />
              <span className="loading-text">查询多跳路径…</span>
            </div>
          ) : pathError ? (
            <div className="empty-state-v2" style={{ padding: 'var(--space-6) var(--space-3)' }}>
              <div className="empty-desc">{pathError}</div>
            </div>
          ) : pathData.length === 0 ? (
            <div className="empty-state-v2" style={{ padding: 'var(--space-6) var(--space-3)' }}>
              <div className="empty-desc">输入起终点实体，查询两实体间的多跳路径；选中某条路径可在画布高亮。</div>
            </div>
          ) : (
            <Table
              rowKey={(_, i) => String(i)}
              size="small"
              columns={pathColumns}
              dataSource={pathData}
              pagination={false}
              rowSelection={{
                type: 'radio',
                selectedRowKeys: selectedPathIdx == null ? [] : [selectedPathIdx],
                onChange: (keys) => {
                  const idx = Number(keys[0]);
                  if (!Number.isNaN(idx)) selectPath(idx);
                },
              }}
            />
          )}
        </div>
      </div>
    </div>
  );
}
