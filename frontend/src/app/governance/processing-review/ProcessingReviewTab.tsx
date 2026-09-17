'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Alert, Button, Checkbox, DatePicker, Input, Modal, Select, Spin, message } from 'antd';
import { ReloadOutlined } from '@ant-design/icons';
import dayjs, { type Dayjs } from 'dayjs';
import utc from 'dayjs/plugin/utc';
import { governanceApi, knowledgeApi } from '@/services/api';
import type {
  KnowledgeBase,
  LowConfidenceItem,
  ReviewActionRecord,
  ReviewQueueActionResult,
  ReviewQueueItem,
  ReviewQueueResponse,
  ReviewQueueSourceType,
} from '@/types';
import { REVIEW_ACTION_LABELS } from '@/types';
import ReviewQueueList from './ReviewQueueList';
import ReviewQueueDetail from './ReviewQueueDetail';

const { RangePicker } = DatePicker;

dayjs.extend(utc);

/** getReviewQueue 入参类型（复用 api 层签名，避免 any） */
type ReviewQueueQuery = NonNullable<Parameters<typeof governanceApi.getReviewQueue>[0]>;

/** 来源筛选 chips → source_type（空 / qa / graph / docissue） */
const SOURCE_CHIPS: Array<{ key: '' | ReviewQueueSourceType; label: string }> = [
  { key: '', label: '全部' },
  { key: 'qa', label: 'QA' },
  { key: 'graph', label: '图谱' },
  { key: 'docissue', label: '文档' },
];

const errStatus = (err: unknown): number | undefined => (err as { response?: { status?: number } })?.response?.status;
const errDetail = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
  return typeof detail === 'string' && detail ? detail : fallback;
};

/** 留痕查询对象：qa/graph 用问答主键，docissue 用知识条目主键（对齐后端 item_id 落库口径） */
const traceObjectId = (item: ReviewQueueItem): string =>
  item.item_type === 'docissue' ? item.knowledge_id : item.item_id;

/** 时间范围 → 后端 naive UTC 字符串（后端按 UTC naive 存储） */
const toUtcParam = (d: Dayjs, endOfDay: boolean): string =>
  dayjs.utc(endOfDay ? d.endOf('day') : d.startOf('day')).format('YYYY-MM-DD HH:mm:ss');

/**
 * 加工确认工作台（统一人工确认队列，信息架构重构 C1：并入加工流水线 review Tab）
 *
 * 聚合「流水线 QA 待确认 / 图谱确认项 / 文档级问题项」，支持来源与置信度筛选、
 * 批量确认/驳回（逐条反馈成败）、就地编辑后确认；阈值取 /governance/thresholds，
 * 非治理角色（403）降级为只读。
 */
export default function ProcessingReviewTab() {
  // 队列
  const [queue, setQueue] = useState<ReviewQueueResponse | null>(null);
  const [items, setItems] = useState<ReviewQueueItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  // 筛选
  const [sourceType, setSourceType] = useState<'' | ReviewQueueSourceType>('');
  const [lowConfFirst, setLowConfFirst] = useState(false);
  const [onlyToApproval, setOnlyToApproval] = useState(false);
  const [kbId, setKbId] = useState<string | undefined>(undefined);
  const [dateRange, setDateRange] = useState<[Dayjs, Dayjs] | null>(null);
  // 批次筛选：按 Run ID / 来源（知识条目标题）客户端过滤当前页队列项
  const [runIdFilter, setRunIdFilter] = useState('');
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);

  // 阈值（唯一低置信判定来源）
  const [threshold, setThreshold] = useState<number | null>(null);
  const [thresholdError, setThresholdError] = useState<string | null>(null);

  // 选择
  const [activeId, setActiveId] = useState<string | null>(null);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  // 处置
  const [actionLoading, setActionLoading] = useState(false);
  const [actionResult, setActionResult] = useState<ReviewQueueActionResult | null>(null);
  const [resultModalOpen, setResultModalOpen] = useState(false);

  // 详情：留痕 / 批次低置信项
  const [history, setHistory] = useState<ReviewActionRecord[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [historyTick, setHistoryTick] = useState(0);
  const [lowConfItems, setLowConfItems] = useState<LowConfidenceItem[] | null>(null);
  const [lowConfLoading, setLowConfLoading] = useState(false);
  const [lowConfError, setLowConfError] = useState<string | null>(null);

  // 权限降级（403）与其它依赖数据
  const [forbidden, setForbidden] = useState(false);
  const forbiddenNotified = useRef(false);
  const [bases, setBases] = useState<KnowledgeBase[]>([]);

  /** 命中 403 → 只读降级，仅首次提示，避免反复弹错 */
  const markForbidden = useCallback((detail?: string) => {
    setForbidden(true);
    if (!forbiddenNotified.current) {
      forbiddenNotified.current = true;
      message.error(detail || '需治理角色，当前页面操作已置为只读');
    }
  }, []);

  const loadThresholds = useCallback(async () => {
    try {
      const res = await governanceApi.getThresholds();
      const value = res.data?.data?.values?.low_confidence_threshold;
      if (typeof value === 'number') {
        setThreshold(value);
        setThresholdError(null);
      } else {
        setThresholdError('阈值响应缺少 low_confidence_threshold，已回退队列下发值');
      }
    } catch (err) {
      if (errStatus(err) === 403) markForbidden('需治理角色，阈值不可读');
      setThresholdError(errDetail(err, '阈值获取失败，已回退队列下发值'));
      message.error(errDetail(err, '治理阈值获取失败，已回退队列下发值'));
    }
  }, [markForbidden]);

  const loadBases = useCallback(async () => {
    try {
      const res = await knowledgeApi.listBases();
      setBases(res.data?.data?.items || []);
    } catch {
      // 知识库下拉失败不影响主流程（仅提示一次）
      message.warning('知识库列表加载失败，知识库筛选暂不可用');
    }
  }, []);

  const loadQueue = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const params: ReviewQueueQuery = {
        page,
        page_size: pageSize,
        order: lowConfFirst ? 'confidence_asc' : 'enqueued_desc',
      };
      if (sourceType) params.source_type = sourceType;
      if (kbId) params.kb_id = kbId;
      if (dateRange?.[0]) params.start = toUtcParam(dateRange[0], false);
      if (dateRange?.[1]) params.end = toUtcParam(dateRange[1], true);
      // 「仅已转审批」为服务端筛选：切页/切筛选均重新拉取，total/counts 与筛选口径一致
      if (onlyToApproval) params.to_approval = true;

      const res = await governanceApi.getReviewQueue(params);
      const data: ReviewQueueResponse | undefined = res.data?.data;
      const list = data?.items || [];
      setQueue(data || null);
      setItems(list);
      // 队列响应下发的阈值作为兜底（权威来源仍是 /governance/thresholds）
      const fallbackThreshold = data?.low_confidence_threshold;
      if (typeof fallbackThreshold === 'number') {
        setThreshold((prev) => (typeof prev === 'number' ? prev : fallbackThreshold));
      }
      setSelectedIds((prev) => prev.filter((id) => list.some((it) => it.id === id)));
    } catch (err) {
      const status = errStatus(err);
      const detail = errDetail(err, '确认队列加载失败，请稍后重试');
      setItems([]);
      setQueue(null);
      setLoadError(status === 403 ? '需治理角色权限，当前账号无权访问统一确认队列' : detail);
      if (status === 403) markForbidden(detail);
      else message.error(detail);
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, lowConfFirst, sourceType, kbId, dateRange, onlyToApproval, markForbidden]);

  useEffect(() => {
    loadQueue();
  }, [loadQueue]);

  // 治理整改：从 URL ?run=<run_id> 读取目标批次，预筛选「批次 Run ID / 来源」（加工批次人工确认节点跳转带来）
  useEffect(() => {
    if (typeof window === 'undefined') return;
    const run = new URLSearchParams(window.location.search).get('run');
    if (run) setRunIdFilter(run);
  }, []);

  useEffect(() => {
    loadThresholds();
    loadBases();
  }, [loadThresholds, loadBases]);

  /** 按批次 Run ID / 来源（知识条目标题）客户端过滤当前页队列项 */
  const visibleItems = useMemo(() => {
    const q = runIdFilter.trim().toLowerCase();
    if (!q) return items;
    return items.filter(
      (it) =>
        (it.run_id || '').toLowerCase().includes(q) ||
        (it.knowledge_title || '').toLowerCase().includes(q),
    );
  }, [items, runIdFilter]);

  const filtering = runIdFilter.trim().length > 0;
  const activeItem = useMemo(
    () => visibleItems.find((it) => it.id === activeId) ?? visibleItems[0] ?? null,
    [visibleItems, activeId],
  );

  // 详情留痕（object_id 用处置对象主键）
  useEffect(() => {
    let cancelled = false;
    if (!activeItem) {
      setHistory([]);
      setHistoryError(null);
      return;
    }
    setHistoryLoading(true);
    setHistoryError(null);
    governanceApi
      .listReviewActions({ object_id: traceObjectId(activeItem), page: 1, page_size: 10 })
      .then((res) => {
        if (!cancelled) setHistory(res.data?.data?.items || []);
      })
      .catch((err) => {
        if (cancelled) return;
        const detail = errDetail(err, '处置留痕加载失败');
        setHistory([]);
        setHistoryError(detail);
        if (errStatus(err) === 403) markForbidden(detail);
        else message.error(detail);
      })
      .finally(() => {
        if (!cancelled) setHistoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [activeItem, historyTick, markForbidden]);

  // 切换队列项时清空批次低置信项缓存
  useEffect(() => {
    setLowConfItems(null);
    setLowConfError(null);
  }, [activeItem?.id]);

  const toggleSelect = (id: string) =>
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));

  const pageIds = visibleItems.map((it) => it.id);
  const allPageSelected = pageIds.length > 0 && pageIds.every((id) => selectedIds.includes(id));
  const somePageSelected = pageIds.some((id) => selectedIds.includes(id));

  const toggleSelectAllPage = () => {
    setSelectedIds((prev) =>
      allPageSelected ? prev.filter((id) => !pageIds.includes(id)) : Array.from(new Set([...prev, ...pageIds])),
    );
  };

  /** 批量处置：逐条反馈成败（失败项不静默） */
  const runBatchAction = async (action: 'approve' | 'reject') => {
    if (forbidden) {
      message.warning('需治理角色，当前为只读');
      return;
    }
    if (!selectedIds.length) {
      message.warning('请先选择要处置的队列项');
      return;
    }
    setActionLoading(true);
    try {
      const res = await governanceApi.actOnReviewQueue({
        action,
        items: selectedIds.map((id) => ({ id })),
      });
      const data: ReviewQueueActionResult | undefined = res.data?.data;
      if (!data) {
        message.error('批量处置响应异常：缺少结果明细');
        return;
      }
      setActionResult(data);
      setResultModalOpen(true);
      if (data.failed?.length) {
        message.warning(`已处置 ${data.processed} 项，失败 ${data.failed.length} 项（详见结果明细）`);
      } else {
        message.success(`已处置 ${data.processed} 项，全部成功`);
      }
      setSelectedIds([]);
      await loadQueue();
      setHistoryTick((t) => t + 1);
    } catch (err) {
      const status = errStatus(err);
      const detail = errDetail(err, '批量处置失败');
      if (status === 403) markForbidden(detail);
      else message.error(detail);
    } finally {
      setActionLoading(false);
    }
  };

  /** 单条处置（确认通过 / 驳回 / 编辑后确认），复用批量接口并逐条反馈 */
  const runItemAction = async (action: 'approve' | 'reject' | 'edit_approve', question?: string, answer?: string) => {
    if (!activeItem) return;
    if (forbidden) {
      message.warning('需治理角色，当前为只读');
      return;
    }
    setActionLoading(true);
    try {
      const res = await governanceApi.actOnReviewQueue({
        action,
        items: [{ id: activeItem.id, ...(action === 'edit_approve' ? { question, answer } : {}) }],
      });
      const data: ReviewQueueActionResult | undefined = res.data?.data;
      if (!data) {
        message.error('处置响应异常：缺少结果明细');
        return;
      }
      const failed = data.failed?.[0];
      if (failed) {
        message.error(`处置失败：${failed.error || '未知原因'}`);
      } else {
        message.success(`${REVIEW_ACTION_LABELS[action]}成功`);
      }
      setActionResult(data);
      setResultModalOpen(true);
      setSelectedIds((prev) => prev.filter((id) => id !== activeItem.id));
      await loadQueue();
      setHistoryTick((t) => t + 1);
    } catch (err) {
      const status = errStatus(err);
      const detail = errDetail(err, '处置失败');
      if (status === 403) markForbidden(detail);
      else message.error(detail);
    } finally {
      setActionLoading(false);
    }
  };

  const loadLowConfidence = async () => {
    if (!activeItem?.run_id) return;
    setLowConfLoading(true);
    setLowConfError(null);
    try {
      const res = await governanceApi.getLowConfidence(activeItem.run_id);
      setLowConfItems(res.data?.data?.items || []);
    } catch (err) {
      const detail = errDetail(err, '批次低置信项加载失败');
      setLowConfItems(null);
      setLowConfError(detail);
      if (errStatus(err) === 403) markForbidden(detail);
      else message.error(detail);
    } finally {
      setLowConfLoading(false);
    }
  };

  const displayedThreshold = threshold != null ? threshold.toFixed(2) : '—';

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      {forbidden && (
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 'var(--space-4)' }}
          message="需治理角色"
          description="当前账号无治理角色权限（admin / 治理角色），队列与留痕可查看但不可处置，操作按钮已置为只读。"
        />
      )}

      {/* 筛选：来源 chips + 低置信优先 + 仅已转审批 + 生效阈值 */}
      <div className="filter-chips" style={{ marginBottom: 'var(--space-3)' }}>
        {SOURCE_CHIPS.map((chip) => (
          <span
            key={chip.key || 'all'}
            className={`filter-chip${sourceType === chip.key ? ' active' : ''}`}
            onClick={() => {
              setSourceType(chip.key);
              setPage(1);
            }}
          >
            {chip.label}
            {chip.key && queue?.counts ? <span className="chip-count">{queue.counts[chip.key] ?? 0}</span> : null}
          </span>
        ))}
        <span
          className={`filter-chip${lowConfFirst ? ' active' : ''}`}
          onClick={() => {
            setLowConfFirst((v) => !v);
            setPage(1);
          }}
        >
          低置信优先
        </span>
        <span
          className={`filter-chip${onlyToApproval ? ' active' : ''}`}
          onClick={() => {
            setOnlyToApproval((v) => !v);
            setPage(1);
          }}
          title="仅显示已转审批的队列项（服务端筛选，口径含 total/counts）"
        >
          仅已转审批
        </span>
        <span
          title="生效低置信阈值（GET /governance/thresholds）"
          style={{
            fontFamily: 'var(--font-mono)',
            fontSize: 'var(--text-xs)',
            color: thresholdError ? 'var(--status-warning)' : 'var(--text-tertiary)',
            border: '1px dashed var(--border-strong)',
            borderRadius: 'var(--radius-full)',
            padding: 'var(--space-1) var(--space-3)',
          }}
        >
          阈值 {displayedThreshold}
          {thresholdError ? '（回退）' : ''}
        </span>
      </div>

      {/* 知识库 / 时间范围 / 刷新 */}
      <div className="panel-toolbar">
        <div className="panel-toolbar-left">
          <Input
            placeholder="批次 Run ID / 来源"
            allowClear
            style={{ width: 220 }}
            value={runIdFilter}
            onChange={(e) => {
              setRunIdFilter(e.target.value);
              setPage(1);
            }}
          />
          <Select
            placeholder="选择知识库"
            allowClear
            style={{ width: 200 }}
            value={kbId}
            onChange={(v) => {
              setKbId(v);
              setPage(1);
            }}
            options={bases.map((b) => ({ label: b.name, value: b.id }))}
          />
          <RangePicker
            value={dateRange}
            onChange={(v) => {
              setDateRange(v && v[0] && v[1] ? [v[0], v[1]] : null);
              setPage(1);
            }}
          />
        </div>
        <div className="panel-toolbar-right">
          <button className="btn-ghost" onClick={() => { setPage(1); loadQueue(); }}>
            <ReloadOutlined /> 刷新
          </button>
        </div>
      </div>

      {/* 汇总操作条 */}
      <div className="card-toolbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
          <span>
            已选 <b style={{ color: 'var(--accent-primary)', fontWeight: 'var(--font-semibold)' }}>{selectedIds.length}</b> 项
          </span>
          <span>{lowConfFirst ? '按置信度升序' : '按入队时间倒序'}</span>
          {onlyToApproval && <span className="tag-pill warning">仅已转审批</span>}
          <span style={{ color: 'var(--text-tertiary)' }}>
            本页 {visibleItems.length} 项 / 共 {filtering ? visibleItems.length : queue?.total ?? 0} 项（需确认 {queue?.counts?.qa ?? 0} QA · {queue?.counts?.graph ?? 0} 图谱 · {queue?.counts?.docissue ?? 0} 文档）
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
          <Checkbox
            indeterminate={somePageSelected && !allPageSelected}
            checked={allPageSelected}
            disabled={forbidden || pageIds.length === 0}
            onChange={toggleSelectAllPage}
          >
            全选本页
          </Checkbox>
          <Button danger disabled={forbidden || !selectedIds.length} loading={actionLoading} onClick={() => runBatchAction('reject')}>
            批量驳回
          </Button>
          <Button
            type="primary"
            className="btn-confirm-approve"
            disabled={forbidden || !selectedIds.length}
            loading={actionLoading}
            onClick={() => runBatchAction('approve')}
          >
            批量确认通过
          </Button>
        </div>
      </div>

      {/* 主从布局：左队列 + 右详情 */}
      {loadError ? (
        <div className="error-state">
          <div className="error-illustration">!</div>
          <div className="error-title">确认队列加载失败</div>
          <div className="error-desc">{loadError}</div>
          <div className="error-action">
            <button className="btn-ghost" onClick={() => loadQueue()}>
              <ReloadOutlined /> 重新加载
            </button>
          </div>
        </div>
      ) : loading && items.length === 0 ? (
        <div className="loading-state">
          <div className="loading-spinner" />
          <span className="loading-text">确认队列加载中…</span>
        </div>
      ) : visibleItems.length === 0 ? (
        <div className="empty-state-v2">
          <div className="empty-illustration">?</div>
          <div className="empty-title">{filtering ? '当前批次筛选条件下暂无队列项' : '当前没有待人工确认的项'}</div>
          <div className="empty-desc">
            {filtering
              ? '未找到与「批次 Run ID / 来源」匹配的确认项，请调整筛选关键词或清空筛选。'
              : '统一队列聚合三类来源：① 流水线生成的待确认 QA（quality_score 低于生效阈值或需图谱确认）；② 图谱确认项（qa_type=graph_confirm）；③ 文档质量问题项（文档质量体检产出的未处置问题）。在「知识库 → 上传/加工」触发文档加工、或在治理链路中派发 PipelineRun 后，待确认项会自动进入本队列。'}
          </div>
        </div>
      ) : (
        <div style={{ display: 'flex', gap: 'var(--space-4)', alignItems: 'flex-start' }}>
          <ReviewQueueList
            items={visibleItems}
            total={filtering ? visibleItems.length : queue?.total ?? 0}
            page={page}
            pageSize={pageSize}
            loading={loading}
            threshold={threshold}
            activeId={activeItem?.id ?? null}
            selectedIds={selectedIds}
            onActivate={(item) => setActiveId(item.id)}
            onToggleSelect={toggleSelect}
            onPageChange={setPage}
            onPageSizeChange={(size) => {
              setPageSize(size);
              setPage(1);
            }}
          />
          <div style={{ flex: 1, minWidth: 0, display: 'flex', flexDirection: 'column' }}>
            {activeItem ? (
              <ReviewQueueDetail
                item={activeItem}
                threshold={threshold}
                readonly={forbidden}
                actionLoading={actionLoading}
                history={history}
                historyLoading={historyLoading}
                historyError={historyError}
                onReloadHistory={() => setHistoryTick((t) => t + 1)}
                onApprove={() => runItemAction('approve')}
                onReject={() => runItemAction('reject')}
                onEditApprove={(question, answer) => runItemAction('edit_approve', question, answer)}
                lowConfidenceItems={lowConfItems}
                lowConfidenceLoading={lowConfLoading}
                lowConfidenceError={lowConfError}
                onLoadLowConfidence={loadLowConfidence}
              />
            ) : (
              <div className="section-card" style={{ flex: 1, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                <div className="empty-state-v2">
                  <div className="empty-title">请选择左侧队列项</div>
                  <div className="empty-desc">选择一条待确认项后可查看问题/答案、置信度五维拆解、证据片段与处置留痕。</div>
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* 处置结果明细：逐条反馈成功 / 失败原因 */}
      <Modal
        title="处置结果明细"
        open={resultModalOpen}
        onCancel={() => setResultModalOpen(false)}
        footer={<Button onClick={() => setResultModalOpen(false)}>关闭</Button>}
        width={760}
      >
        {actionResult ? (
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap', marginBottom: 'var(--space-4)' }}>
              <span className="pill-status info">{REVIEW_ACTION_LABELS[actionResult.action] || actionResult.action}</span>
              <span className="pill-status success">成功 {actionResult.processed} 项</span>
              <span className={`pill-status ${actionResult.failed.length ? 'error' : 'muted'}`}>
                失败 {actionResult.failed.length} 项
              </span>
              {actionResult.graph_written > 0 && <span className="pill-status info">图谱写入 {actionResult.graph_written} 项</span>}
              {actionResult.qa_embedded.length > 0 && <span className="pill-status info">触发向量化 {actionResult.qa_embedded.length} 项</span>}
              {actionResult.publishing_runs.length > 0 && (
                <span className="pill-status info">批次转发布 {actionResult.publishing_runs.length} 个</span>
              )}
            </div>

            {actionResult.failed.length > 0 && (
              <div style={{ marginBottom: 'var(--space-4)' }}>
                <div className="history-section-title">失败项（{actionResult.failed.length}）</div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                  {actionResult.failed.map((f) => (
                    <div
                      key={f.id}
                      style={{
                        padding: 'var(--space-2) var(--space-3)',
                        borderRadius: 'var(--radius-md)',
                        background: 'var(--status-error-bg)',
                        border: '1px solid var(--status-error-border)',
                      }}
                    >
                      <div className="mono" style={{ fontSize: 'var(--text-xs)', color: 'var(--status-error)', wordBreak: 'break-all' }}>
                        {f.id}
                      </div>
                      <div style={{ fontSize: 'var(--text-sm)', color: 'var(--status-error)', marginTop: 'var(--space-1)' }}>
                        失败原因：{f.error || '未知原因'}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            )}

            <div>
              <div className="history-section-title">成功项（{actionResult.results.filter((r) => r.success).length}）</div>
              {actionResult.results.some((r) => r.success) ? (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-1)', fontFamily: 'var(--font-mono)', fontSize: 'var(--text-xs)', color: 'var(--text-secondary)' }}>
                  {actionResult.results
                    .filter((r) => r.success)
                    .map((r) => (
                      <div key={r.id}>{r.id}</div>
                    ))}
                </div>
              ) : (
                <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>本次没有成功处置的队列项。</div>
              )}
            </div>
          </div>
        ) : (
          <Spin />
        )}
      </Modal>
    </div>
  );
}