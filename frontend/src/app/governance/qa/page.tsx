'use client';

import React, { useCallback, useEffect, useState } from 'react';
import {
  Alert, Button, DatePicker, Empty, Input, Modal, Popconfirm, Select, Space, Spin, Switch, Tag, Typography, message,
} from 'antd';
import { useRouter } from 'next/navigation';
import {
  CheckOutlined, CloseOutlined, DeleteOutlined, EditOutlined, FundOutlined,
  LinkOutlined, PlayCircleOutlined, SearchOutlined, WarningOutlined,
} from '@ant-design/icons';
import { governanceApi, knowledgeApi } from '@/services/api';
import type {
  QaStats, ReviewActionRecord, ReviewQueueItem, ReviewConfidenceBreakdown,
} from '@/types';
import { fmtTime } from '@/lib/time';
import dayjs from 'dayjs';
import ConfidenceBreakdown from '@/app/governance/processing-review/ConfidenceBreakdown';

const { Text } = Typography;

/** 治理整改 Task 9：QA 生命周期阶段文案（与后端 document_lifecycle 权威值一致） */
const QA_LIFECYCLE_META: Record<string, { label: string; tone: string }> = {
  admission: { label: '准入', tone: 'muted' },
  processing: { label: '加工', tone: 'info' },
  published: { label: '发布', tone: 'success' },
  reviewing: { label: '复核', tone: 'warning' },
  expired: { label: '过期', tone: 'failed' },
  retired: { label: '淘汰/归档', tone: 'default' },
};
const qaLifecycleTag = (stage?: string | null) => {
  const st = stage || '';
  return QA_LIFECYCLE_META[st] ? <span className={`status-tag ${QA_LIFECYCLE_META[st].tone}`}>{QA_LIFECYCLE_META[st].label}</span> : null;
};

/** 低置信阈值读取失败时的安全默认值 */
const LOW_CONF_FALLBACK = 0.85;

/** QA 状态文案 */
const STATUS_OPTIONS = [
  { value: '', label: '全部状态' },
  { value: 'pending_review', label: '待确认' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
];

/** QA 类型（常见枚举，保留自定义输入兼容） */
const QA_TYPE_OPTIONS = [
  { value: '', label: '全部类型' },
  { value: 'factual', label: 'factual' },
  { value: 'graph_confirm', label: 'graph_confirm' },
  { value: 'satisfaction', label: 'satisfaction' },
];

/** 质量分档筛选 */
const GRADE_OPTIONS = [
  { value: '', label: '全部质量分档' },
  { value: 'low', label: '低置信' },
  { value: 'pass', label: '达标' },
];

const fmtScore = (v?: number | null): string => (v == null ? '—' : Number(v).toFixed(2));

/** 分数 → 语义色 */
const scoreColor = (v?: number | null, threshold?: number | null) => {
  if (v == null) return 'default';
  if (threshold != null && v < threshold) return 'warning';
  return v >= 0.9 ? 'green' : v >= 0.7 ? 'blue' : 'orange';
};

/** 将 QA 条目映射为 ReviewQueueItem 形状，供 ConfidenceBreakdown 复用五维拆解 */
function toReviewQueueItem(qa: any, threshold: number | null): ReviewQueueItem {
  return {
    id: `qa:${qa.id}`,
    item_type: 'qa',
    item_id: qa.id,
    run_id: qa.run_id ?? qa.source_run_id ?? null,
    knowledge_id: qa.knowledge_id,
    knowledge_title: qa.knowledge_title,
    kb_id: qa.kb_id,
    confidence: qa.quality_score ?? null,
    confidence_breakdown: (qa as Record<string, unknown>).confidence_breakdown as ReviewConfidenceBreakdown | null | undefined ?? null,
    question: qa.question ?? '',
    answer: qa.answer ?? '',
    qa_type: qa.qa_type ?? null,
  };
}

/**
 * QA 治理页（阶段 D / /governance/qa）：
 * 左-QA 对列表（问题/答案摘要/类型/状态/置信度/来源标签），
 * 右-详情（问题/答案 + 置信度五维拆解 + 关联知识 + 来源批次 + 处置留痕）。
 * 支持统计条、多维筛选、批量确认/驳回/删除、编辑；确认队列动作复用 POST /governance/review-queue/actions。
 */
export default function QaGovernancePage() {
  const router = useRouter();

  // 统计条
  const [stats, setStats] = useState<QaStats | null>(null);
  const [statsLoading, setStatsLoading] = useState(true);

  // 低置信阈值（与治理阈值配置口径一致）
  const [threshold, setThreshold] = useState<number | null>(null);

  // 数据源下拉：知识库 / 知识条目
  const [bases, setBases] = useState<any[]>([]);
  const [items, setItems] = useState<any[]>([]);
  const [selectedBaseId, setSelectedBaseId] = useState('');
  const [selectedItemId, setSelectedItemId] = useState('');
  const [basesLoading, setBasesLoading] = useState(false);

  // 筛选
  const [keyword, setKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState('');
  const [qaTypeFilter, setQaTypeFilter] = useState('');
  const [gradeFilter, setGradeFilter] = useState('');
  const [lowConfidenceOnly, setLowConfidenceOnly] = useState(false);
  const [thresholdWarning, setThresholdWarning] = useState('');

  // 列表
  const [items_, setItems_] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(15);
  const [loading, setLoading] = useState(false);

  // 主从选中 / 批量
  const [activeId, setActiveId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [actionLoading, setActionLoading] = useState(false);

  // 详情留痕
  const [history, setHistory] = useState<ReviewActionRecord[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  // 编辑弹窗
  const [editOpen, setEditOpen] = useState(false);
  const [editQuestion, setEditQuestion] = useState('');
  const [editAnswer, setEditAnswer] = useState('');
  const [editSaving, setEditSaving] = useState(false);

  // 治理整改 Task 11：续期弹窗
  const [renewOpen, setRenewOpen] = useState(false);
  const [renewSaving, setRenewSaving] = useState(false);
  const [renewExpireAt, setRenewExpireAt] = useState<dayjs.Dayjs | null>(null);
  const [renewReason, setRenewReason] = useState('');

  const activeItem = items_.find((it) => it.id === activeId) ?? null;

  // 治理阈值
  useEffect(() => {
    let active = true;
    governanceApi.getThresholds()
      .then((res) => {
        if (!active) return;
        const v = res.data?.data?.values?.low_confidence_threshold;
        if (typeof v === 'number') setThreshold(v);
        else {
          setThreshold(LOW_CONF_FALLBACK);
          setThresholdWarning(`低置信阈值读取失败，已用默认值 ${LOW_CONF_FALLBACK}（注：QA 统计条/详情标注按此阈值）`);
        }
      })
      .catch(() => {
        if (!active) return;
        setThreshold(LOW_CONF_FALLBACK);
        setThresholdWarning(`低置信阈值读取失败，已用默认值 ${LOW_CONF_FALLBACK}`);
      });
    return () => { active = false; };
  }, []);

  // 统计条
  const loadStats = useCallback(async () => {
    setStatsLoading(true);
    try {
      const res = await governanceApi.getQaStats();
      setStats(res.data?.data ?? null);
    } catch {
      setStats(null);
    } finally {
      setStatsLoading(false);
    }
  }, []);
  useEffect(() => { loadStats(); }, [loadStats]);

  // 知识库 / 知识条目下拉
  const loadBases = useCallback(async () => {
    setBasesLoading(true);
    try {
      const res = await knowledgeApi.listBases();
      setBases(res.data?.data?.items || []);
    } catch { /* 可降级 */ } finally { setBasesLoading(false); }
  }, []);
  useEffect(() => {
    loadBases();
    knowledgeApi.listItems({ page_size: 100, status: 'approved' })
      .then((res) => setItems(res.data?.data?.items || []))
      .catch(() => {});
  }, [loadBases]);

  // 列表加载
  const loadList = useCallback(async (opts?: { resetPage?: boolean; q?: string }) => {
    setLoading(true);
    const params: any = { page: opts?.resetPage ? 1 : page, page_size: pageSize };
    try {
      // 仅低置信快捷：待确认 + 质量分 < 阈值，按置信度升序（最需人工确认优先）
      if (lowConfidenceOnly) {
        params.status = 'pending_review';
        params.max_quality_score = threshold ?? LOW_CONF_FALLBACK;
        params.sort = 'quality_score_asc';
      } else {
        if (statusFilter) params.status = statusFilter;
        if (qaTypeFilter) params.qa_type = qaTypeFilter;
        if (gradeFilter === 'low') params.max_quality_score = threshold ?? LOW_CONF_FALLBACK;
        else if (gradeFilter === 'pass') params.min_quality_score = threshold ?? LOW_CONF_FALLBACK;
      }
      if (selectedBaseId) params.kb_id = selectedBaseId;
      if (selectedItemId) params.knowledge_id = selectedItemId;
      const q = (opts?.q ?? keyword).trim();
      const res = q
        ? await knowledgeApi.searchQAPairs(q, { page: params.page, page_size: params.page_size })
        : await knowledgeApi.listQAPairs(params);
      const data = res.data?.data || {};
      setItems_(data.items || []);
      setTotal(data.total || 0);
      if (opts?.resetPage) setPage(1);
      // 保持选中项有效，否则自动选中第一条
      setActiveId((prev) => (data.items?.some((x: any) => x.id === prev) ? prev : (data.items?.[0]?.id ?? null)));
    } catch (err) {
      console.error('[QA治理] 列表加载失败', err);
      message.error('QA 列表加载失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, lowConfidenceOnly, statusFilter, qaTypeFilter, gradeFilter, selectedBaseId, selectedItemId, keyword, threshold]);

  useEffect(() => { loadList({ resetPage: true }); }, [loadList]);

  // 详情留痕
  const loadHistory = useCallback(async (id: string) => {
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const res = await governanceApi.listReviewActions({ source_type: 'qa', object_id: id, page_size: 20 });
      setHistory(res.data?.data?.items || []);
    } catch {
      setHistoryError('留痕加载失败');
      setHistory([]);
    } finally {
      setHistoryLoading(false);
    }
  }, []);
  useEffect(() => {
    if (activeId) loadHistory(activeId);
  }, [activeId, loadHistory]);

  // 基础动作：确认 / 驳回（映射 id → qa:{id}）
  const runAction = async (action: 'approve' | 'reject', ids: string[]) => {
    if (ids.length === 0) return;
    setActionLoading(true);
    try {
      const res = await governanceApi.actOnReviewQueue({
        action,
        items: ids.map((id) => ({ id: `qa:${id}` })),
      });
      const data = res.data?.data;
      const failed = data?.failed?.length || 0;
      const processed = data?.processed ?? ids.length;
      if (failed > 0) {
        message.warning(`已处理 ${processed - failed} 条，${failed} 条失败`);
      } else {
        message.success(`已${action === 'approve' ? '确认通过' : '驳回'} ${processed} 条`);
      }
      loadList();
      loadStats();
      setSelectedIds([]);
    } catch {
      message.error('处置失败');
    } finally {
      setActionLoading(false);
    }
  };

  // 批量删除（物理删除）
  const handleBatchDelete = async (ids: string[]) => {
    if (ids.length === 0) return;
    setActionLoading(true);
    try {
      const res = await knowledgeApi.batchDeleteQAPairs(ids);
      const deleted = res.data?.data?.deleted ?? res.data?.data?.count ?? ids.length;
      message.success(`已删除 ${deleted} 条 QA 对`);
      setSelectedIds([]);
      await loadList();
      loadStats();
    } catch {
      message.error('批量删除失败');
    } finally {
      setActionLoading(false);
    }
  };

  // 详情内编辑
  const openEdit = () => {
    if (!activeItem) return;
    setEditQuestion(activeItem.question ?? '');
    setEditAnswer(activeItem.answer ?? '');
    setEditOpen(true);
  };
  const handleEditSave = async () => {
    if (!activeItem) return;
    setEditSaving(true);
    try {
      await knowledgeApi.updateQAPair(activeItem.id, {
        question: editQuestion,
        answer: editAnswer,
      });
      message.success('编辑已保存');
      setEditOpen(false);
      loadList();
    } catch {
      message.error('编辑保存失败');
    } finally {
      setEditSaving(false);
    }
  };

  // 治理整改 Task 11：续期
  const openRenew = () => {
    if (!activeItem) return;
    setRenewExpireAt(activeItem.expire_at ? dayjs(activeItem.expire_at) : null);
    setRenewReason('');
    setRenewOpen(true);
  };
  const handleRenewSave = async () => {
    if (!activeItem) return;
    if (!renewExpireAt) { message.warning('请选择新的失效时间'); return; }
    if (!renewReason.trim()) { message.warning('请填写续期原因'); return; }
    setRenewSaving(true);
    try {
      await knowledgeApi.renewQAPair(activeItem.id, {
        new_expire_at: renewExpireAt.toISOString(),
        reason: renewReason.trim(),
      });
      message.success('QA 续期成功');
      setRenewOpen(false);
      loadList();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '续期失败');
    } finally {
      setRenewSaving(false);
    }
  };

  const selected = activeItem ? toReviewQueueItem(activeItem, threshold) : null;
  const selBreakdown = selected?.confidence_breakdown;

  return (
    <div style={{ maxWidth: 1360 }}>
      {/* 页头 */}
      <div style={{ display: 'flex', alignItems: 'flex-start', justifyContent: 'space-between', gap: 'var(--space-4)', marginBottom: 'var(--space-4)', flexWrap: 'wrap' }}>
        <div>
          <h2 className="page-title">QA 治理</h2>
          <Text className="page-subtitle" style={{ display: 'block', marginTop: 'var(--space-1)' }}>
            问答对总览 · 统计与筛选 · 详情五维置信拆解 · 确认/驳回/编辑/删除处置与留痕。
          </Text>
        </div>
        <Button icon={<PlayCircleOutlined />} onClick={() => router.push('/governance/pipeline?tab=review')}>
          前往加工确认
        </Button>
      </div>

      {thresholdWarning && (
        <Alert type="warning" showIcon style={{ marginBottom: 'var(--space-4)' }} message={thresholdWarning} />
      )}

      {/* 统计条 */}
      <div
        style={{
          display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))',
          gap: 'var(--space-4)', marginBottom: 'var(--space-4)',
        }}
      >
        {[
          { label: 'QA 总数', value: stats?.total },
          { label: '待确认', value: stats?.pending_review, warn: true },
          { label: '低置信', value: stats?.low_confidence, warn: true },
          { label: '已通过', value: stats?.approved },
        ].map((c) => (
          <div className="stat-card" key={c.label}>
            <div className="stat-card-label">{c.label}</div>
            <div className="stat-card-value" style={{ color: c.warn ? 'var(--accent-warning, #d48806)' : undefined }}>
              {statsLoading && stats == null ? <Spin size="small" /> : (c.value ?? '—')}
            </div>
          </div>
        ))}
        <div className="stat-card">
          <div className="stat-card-label">来源分布</div>
          <div className="stat-card-value" style={{ fontSize: 'var(--text-md)', flexDirection: 'column', alignItems: 'stretch', width: '100%' }}>
            {(() => {
              const src = (stats?.by_source || {}) as { auto?: number; manual?: number; graph?: number };
              const rows = [
                { name: '自动', count: Number(src.auto) || 0, color: '#1677ff' },
                { name: '人工', count: Number(src.manual) || 0, color: '#52c41a' },
                { name: '图谱', count: Number(src.graph) || 0, color: '#722ed1' },
              ];
              const total = rows.reduce((s, r) => s + r.count, 0);
              return (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, width: '100%' }}>
                  {rows.map((r) => (
                    <div key={r.name} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                      <span style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, color: 'var(--text-secondary)' }}>
                        <span>{r.name}</span>
                        <span>{total > 0 ? `${r.count}（${((r.count / total) * 100).toFixed(0)}%）` : `${r.count}`}</span>
                      </span>
                      <div className="resource-bar">
                        <div className="resource-bar-fill" style={{ width: total > 0 ? `${((r.count / total) * 100).toFixed(1)}%` : '0%', background: r.color }} />
                      </div>
                    </div>
                  ))}
                </div>
              );
            })()}
          </div>
        </div>
      </div>

      {/* 筛选区 */}
      <div className="section-card" style={{ marginBottom: 'var(--space-4)' }}>
        <div className="section-card-body" style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
          <Select
            style={{ width: 180 }}
            placeholder="知识库"
            value={selectedBaseId || undefined}
            loading={basesLoading}
            allowClear
            onChange={(v) => { setSelectedBaseId(v || ''); setSelectedItemId(''); }}
            options={(bases || []).map((b) => ({ value: b.id, label: b.name || b.id }))}
          />
          <Select
            style={{ width: 200 }}
            placeholder="知识条目"
            value={selectedItemId || undefined}
            allowClear
            disabled={!selectedBaseId && items.length === 0}
            onChange={(v) => { setSelectedItemId(v || ''); setPage(1); }}
            options={items
              .filter((it) => !selectedBaseId || it.kb_id === selectedBaseId)
              .map((it) => ({ value: it.id, label: it.title || it.id }))}
          />
          <Select
            style={{ width: 130 }}
            value={statusFilter}
            onChange={(v) => { setStatusFilter(v); setPage(1); }}
            options={STATUS_OPTIONS}
          />
          <Select
            style={{ width: 150 }}
            value={qaTypeFilter}
            onChange={(v) => { setQaTypeFilter(v); setPage(1); }}
            options={QA_TYPE_OPTIONS}
          />
          <Select
            style={{ width: 140 }}
            value={gradeFilter}
            onChange={(v) => { setGradeFilter(v); setPage(1); }}
            options={GRADE_OPTIONS}
          />
          <Space size={6}>
            <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>仅低置信</span>
            <Switch size="small" checked={lowConfidenceOnly} onChange={(v) => { setLowConfidenceOnly(v); setPage(1); }} />
          </Space>
          <Input.Search
            style={{ width: 240 }}
            placeholder="关键词搜索问答"
            allowClear
            enterButton={<SearchOutlined />}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onSearch={(v) => { setKeyword(v); setPage(1); loadList({ resetPage: true, q: v }); }}
          />
          {/* 批量处置操作区 */}
          {selectedIds.length > 0 && (
            <Space wrap style={{ marginLeft: 'auto' }}>
              <span className="tag-pill info">已选 {selectedIds.length} 条</span>
              <Button size="small" icon={<CheckOutlined />} loading={actionLoading} onClick={() => runAction('approve', selectedIds)}>
                批量确认
              </Button>
              <Button size="small" danger icon={<CloseOutlined />} loading={actionLoading} onClick={() => runAction('reject', selectedIds)}>
                批量驳回
              </Button>
              <Popconfirm title={`确认删除已选 ${selectedIds.length} 条 QA 对？`} onConfirm={() => handleBatchDelete(selectedIds)}>
                <Button size="small" danger icon={<DeleteOutlined />} loading={actionLoading}>
                  批量删除
                </Button>
              </Popconfirm>
            </Space>
          )}
        </div>
      </div>

      {/* 主从布局 */}
      <div style={{ display: 'flex', gap: 'var(--space-4)', alignItems: 'flex-start' }}>
        {/* 左：列表 */}
        <div style={{ width: '40%', flexShrink: 0, minWidth: 340 }}>
          <div className="section-card">
            <div className="section-card-header">
              <div className="section-card-title">QA 对列表</div>
              <span className="muted" style={{ fontSize: 'var(--text-xs)' }}>共 {total} 条</span>
            </div>
            <div className="section-card-body" style={{ maxHeight: 720, overflowY: 'auto', paddingTop: 'var(--space-3)' }}>
              {loading ? (
                <div className="loading-state" style={{ padding: 'var(--space-8) var(--space-4)' }}>
                  <div className="loading-spinner" />
                  <span className="loading-text">列表加载中…</span>
                </div>
              ) : items_.length === 0 ? (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无 QA 对" />
              ) : (
                items_.map((qa) => {
                  const active = activeId === qa.id;
                  const checked = selectedIds.includes(qa.id);
                  const low = threshold != null && qa.quality_score != null && qa.quality_score < threshold;
                  return (
                    <div
                      key={qa.id}
                      onClick={() => setActiveId(qa.id)}
                      style={{
                        padding: 'var(--space-3)',
                        cursor: 'pointer', borderRadius: 'var(--radius-card)',
                        border: `1px solid ${active ? 'var(--accent-primary-border)' : 'var(--border-default)'}`,
                        borderLeft: `3px solid ${active ? 'var(--accent-primary)' : 'transparent'}`,
                        background: active ? 'var(--accent-primary-soft)' : 'var(--bg-surface)',
                        marginBottom: 'var(--space-2)',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
                        <input
                          type="checkbox" className="cb"
                          checked={checked}
                          title="加入批量处置"
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => {
                            setSelectedIds((prev) => checked ? prev.filter((x) => x !== qa.id) : [...prev, qa.id]);
                          }}
                        />
                        <span className="tag-pill info">{qa.qa_type || 'qa'}</span>
                        <span className={`status-tag ${qa.status === 'approved' ? 'success' : qa.status === 'rejected' ? 'failed' : 'warning'}`}>
                          {qa.status === 'approved' ? '已通过' : qa.status === 'rejected' ? '已驳回' : '待确认'}
                        </span>
                        {qaLifecycleTag(qa.lifecycle_stage)}
                        <span
                          style={{
                            marginLeft: 'auto', fontFamily: 'var(--font-mono)', fontSize: 'var(--text-sm)',
                            fontWeight: 'var(--font-semibold)', color: low ? 'var(--status-warning)' : 'var(--text-secondary)',
                          }}
                        >
                          {fmtScore(qa.quality_score)}
                        </span>
                      </div>
                      <div
                        style={{
                          fontSize: 'var(--text-base)', fontWeight: 'var(--font-medium)', color: 'var(--text-primary)',
                          margin: 'var(--space-2) 0', lineHeight: 'var(--leading-normal)',
                          display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden',
                        }}
                      >
                        {qa.question}
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                        {qa.answer ? (
                          <span style={{ maxWidth: 220, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{qa.answer}</span>
                        ) : (
                          <span>（无答案）</span>
                        )}
                        {qa.run_id && <span className="mono">批次 {String(qa.run_id).slice(0, 10)}…</span>}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
            {total > 0 && (
              <div className="pagination-bar">
                <span className="pagination-info">共 {total} 条，第 {page} 页</span>
                <div className="pagination-ctrl">
                  <button className="page-btn" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>上一页</button>
                  <button className="page-btn" disabled={page >= Math.ceil(total / pageSize)} onClick={() => setPage((p) => p + 1)}>下一页</button>
                  <select className="page-size-select" value={pageSize} onChange={(e) => { setPageSize(Number(e.target.value)); setPage(1); }}>
                    <option value={10}>10 条/页</option>
                    <option value={15}>15 条/页</option>
                    <option value={30}>30 条/页</option>
                  </select>
                </div>
              </div>
            )}
          </div>
        </div>

        {/* 右：详情 */}
        <div className="section-card" style={{ flex: 1, minWidth: 0 }}>
          {!activeItem || !selected ? (
            <div style={{ padding: 'var(--space-10)', textAlign: 'center', color: 'var(--text-tertiary)' }}>
              <FundOutlined style={{ fontSize: 28 }} />
              <div style={{ marginTop: 'var(--space-2)' }}>请选择左侧 QA 对查看详情</div>
            </div>
          ) : (
            <>
              <div className="section-card-header">
                <div className="section-card-title">
                  <Space>
                    <span className="tag-pill info">{activeItem.qa_type || 'qa'}</span>
                    <span className={`status-tag ${activeItem.status === 'approved' ? 'success' : activeItem.status === 'rejected' ? 'failed' : 'warning'}`}>
                      {activeItem.status === 'approved' ? '已通过' : activeItem.status === 'rejected' ? '已驳回' : '待确认'}
                    </span>
                    <span className="mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>{activeItem.id}</span>
                  </Space>
                </div>
                <span className="muted" style={{ fontSize: 'var(--text-xs)' }}>创建于 {fmtTime(activeItem.created_at)}</span>
              </div>

              <div className="section-card-body" style={{ paddingTop: 'var(--space-4)' }}>
                {/* 问题 / 答案 */}
                <div className="history-section">
                  <div className="history-section-title">问题 / 答案</div>
                  <div style={{ fontSize: 'var(--text-md)', fontWeight: 'var(--font-medium)', color: 'var(--text-primary)', lineHeight: 'var(--leading-relaxed)' }}>
                    {activeItem.question || '—'}
                  </div>
                  {activeItem.answer?.trim() ? (
                    <div className="history-output-box" style={{ marginTop: 'var(--space-2)' }}>{activeItem.answer}</div>
                  ) : (
                    <div className="muted">（无答案）</div>
                  )}
                </div>

                {/* 置信度五维拆解（复用 ConfidenceBreakdown；无拆解时降级为分数展示） */}
                <div className="history-section">
                  <div className="history-section-title">置信度拆解</div>
                  {selBreakdown?.dimensions?.length ? (
                    <ConfidenceBreakdown item={selected} threshold={threshold} />
                  ) : (
                    <div>
                      <Space style={{ marginBottom: 'var(--space-2)' }}>
                        <span className={`pill-status ${scoreColor(selected.confidence, threshold) === 'warning' ? 'warning' : 'info'}`}>
                          置信度 {fmtScore(selected.confidence)} / 1.00
                        </span>
                        <span className="muted" style={{ fontSize: 'var(--text-xs)' }}>
                          {threshold == null
                            ? '阈值未知，请人工判断'
                            : selected.confidence == null
                              ? '无分数'
                              : selected.confidence < threshold
                                ? `低于阈值 ${threshold.toFixed(2)}，建议复核`
                                : `达到阈值 ${threshold.toFixed(2)}，可确认`}
                        </span>
                      </Space>
                      {selected.confidence != null && (
                        <div className="resource-bar">
                          <div className="resource-bar-fill" style={{ width: `${(selected.confidence * 100).toFixed(1)}%`, background: 'var(--accent-primary)' }} />
                        </div>
                      )}
                    </div>
                  )}
                </div>

                {/* 关联知识 / 来源批次 */}
                <div className="history-section">
                  <div className="history-section-title">来源</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
                    <div>
                      关联知识条目：{activeItem.knowledge_title || '—'}
                      <span className="mono" style={{ marginLeft: 'var(--space-2)', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>{activeItem.knowledge_id}</span>
                      <button
                        className="btn-text"
                        style={{ marginLeft: 'var(--space-3)' }}
                        onClick={() => activeItem.knowledge_id && router.push(`/governance/lineage-trace?asset_id=${activeItem.knowledge_id}`)}
                      >
                        <LinkOutlined /> 查看血缘
                      </button>
                    </div>
                    {activeItem.kb_id && <div>所属知识库（kb_id）：<span className="mono">{activeItem.kb_id}</span></div>}
                    <div>QA 类型：{activeItem.qa_type || '—'}</div>
                    <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 'var(--space-2)' }}>
                      <span>来源批次（run_id）：</span>
                      <span className="mono">{activeItem.run_id || activeItem.source_run_id || '—'}</span>
                      {(activeItem.run_id || activeItem.source_run_id) && (
                        <button
                          className="btn-text"
                          onClick={() => router.push(`/governance/lineage-trace?run_id=${activeItem.run_id || activeItem.source_run_id}`)}
                        >
                          <LinkOutlined /> 按批次查血缘
                        </button>
                      )}
                    </div>
                    {activeItem.source && <div>来源载体：{activeItem.source}</div>}
                  </div>
                </div>

                {/* 处置留痕 */}
                <div className="history-section">
                  <div className="history-section-title">处置留痕</div>
                  {historyLoading ? (
                    <div className="loading-state" style={{ padding: 'var(--space-4)' }}>
                      <div className="loading-spinner" />
                      <span className="loading-text">留痕加载中…</span>
                    </div>
                  ) : historyError ? (
                    <div style={{ color: 'var(--status-error)', fontSize: 'var(--text-sm)' }}>
                      <span>{historyError}</span>
                      <button className="btn-text" onClick={() => loadHistory(activeItem.id)}>重试</button>
                    </div>
                  ) : history.length === 0 ? (
                    <div className="muted" style={{ fontSize: 'var(--text-sm)' }}>暂无处置记录。</div>
                  ) : (
                    <div>
                      {history.map((r) => (
                        <div key={r.id} style={{ padding: 'var(--space-3) 0', borderBottom: '1px solid var(--border-subtle)' }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                            <span className="tag-pill default">{r.action}</span>
                            <span>处置人：{r.actor_id || '系统'}</span>
                            <span className="mono">{fmtTime(r.created_at)}</span>
                          </div>
                          {r.note && <div className="muted" style={{ fontSize: 'var(--text-xs)', marginTop: 'var(--space-1)' }}>备注：{r.note}</div>}
                        </div>
                      ))}
                    </div>
                  )}
                </div>

                {/* 底部操作区 */}
                <div
                  style={{
                    display: 'flex', alignItems: 'center', justifyContent: 'flex-end', gap: 'var(--space-2)', flexWrap: 'wrap',
                    borderTop: '1px solid var(--border-subtle)', paddingTop: 'var(--space-4)', marginTop: 'var(--space-4)',
                  }}
                >
                  <Button icon={<WarningOutlined />} onClick={() => { setLowConfidenceOnly(true); setPage(1); }}>
                    低置信快捷
                  </Button>
                  <Button icon={<EditOutlined />} onClick={openEdit}>编辑</Button>
                  <Button icon={<FundOutlined />} onClick={openRenew}>续期</Button>
                  <Popconfirm title="确认驳回该 QA 对？" onConfirm={() => runAction('reject', [activeItem.id])}>
                    <Button danger icon={<CloseOutlined />} disabled={actionLoading}>驳回</Button>
                  </Popconfirm>
                  <Button
                    type="primary" className="btn-confirm-approve" icon={<CheckOutlined />}
                    loading={actionLoading} disabled={actionLoading}
                    onClick={() => runAction('approve', [activeItem.id])}
                  >
                    确认通过
                  </Button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>

      {/* 编辑弹窗 */}
      <Modal
        title="编辑 QA 对"
        open={editOpen}
        onCancel={() => setEditOpen(false)}
        onOk={handleEditSave}
        confirmLoading={editSaving}
        okText="保存"
        width={680}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div>
            <div className="history-section-title">问题</div>
            <Input.TextArea rows={2} value={editQuestion} onChange={(e) => setEditQuestion(e.target.value)} />
          </div>
          <div>
            <div className="history-section-title">答案</div>
            <Input.TextArea rows={4} value={editAnswer} onChange={(e) => setEditAnswer(e.target.value)} />
          </div>
        </div>
      </Modal>

      {/* 治理整改 Task 11：续期弹窗 */}
      <Modal
        title="QA 续期"
        open={renewOpen}
        onCancel={() => setRenewOpen(false)}
        onOk={handleRenewSave}
        confirmLoading={renewSaving}
        okText="确认续期"
        width={520}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          <div>
            <div className="history-section-title">新的失效时间</div>
            <DatePicker
              showTime
              style={{ width: '100%' }}
              value={renewExpireAt}
              onChange={(v) => setRenewExpireAt(v)}
              disabledDate={(d) => d && d.isBefore(dayjs(), 'day')}
            />
          </div>
          <div>
            <div className="history-section-title">续期原因（必填）</div>
            <Input.TextArea rows={3} value={renewReason} onChange={(e) => setRenewReason(e.target.value)} placeholder="填写续期原因，将计入审计留痕" />
          </div>
        </div>
      </Modal>
    </div>
  );
}