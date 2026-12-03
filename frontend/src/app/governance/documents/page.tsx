'use client';

import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Button,
  Checkbox,
  DatePicker,
  Input,
  Modal,
  Popconfirm,
  Select,
  Spin,
  Tag,
  Tooltip,
  message,
} from 'antd';
import {
  CheckCircleOutlined,
  FileSearchOutlined,
  InboxOutlined,
  ReloadOutlined,
  RollbackOutlined,
  SearchOutlined,
  WarningOutlined,
} from '@ant-design/icons';
import { governanceApi, knowledgeApi } from '@/services/api';
import dayjs from 'dayjs';
import type {
  DocumentActionResponse,
  DocumentActionType,
  DocumentGovernanceDetail,
  DocumentGovernanceRow,
  DocumentLifecycleStats,
  KnowledgeBase,
} from '@/types';
import {
  DOCUMENT_ACTION_LABELS,
  LIFECYCLE_STAGE_LABELS,
  QUALITY_GRADE_LABELS,
  REVIEW_STATUS_LABELS,
  REVIEW_TAG_LABELS,
} from '@/types';
import DocumentQualityPanel from './DocumentQualityPanel';
import {
  DIMENSION_LABELS_FALLBACK,
  LIFECYCLE_STAGE_ORDER,
  gradeTone,
  stageTone,
} from './DocumentLifecycleTrack';

/** 质量分档展示顺序（pending 表示尚未解析正文，不计入合格率分母） */
const QUALITY_GRADE_ORDER: Array<'high' | 'medium' | 'low' | 'pending'> = [
  'high',
  'medium',
  'low',
  'pending',
];

const STAGE_FILTER_OPTIONS = [
  { value: '', label: '全部' },
  ...LIFECYCLE_STAGE_ORDER.map((s) => ({ value: s as string, label: LIFECYCLE_STAGE_LABELS[s] })),
];

const REVIEW_FILTER_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'ok', label: REVIEW_STATUS_LABELS.ok },
  { value: 'due', label: REVIEW_STATUS_LABELS.due },
  { value: 'overdue', label: REVIEW_STATUS_LABELS.overdue },
];

/** 复核标签筛选项（可选） */
const REVIEW_TAG_FILTER_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'needs_review', label: REVIEW_TAG_LABELS.needs_review },
  { value: 'qa_error', label: REVIEW_TAG_LABELS.qa_error },
  { value: 'doc_issue', label: REVIEW_TAG_LABELS.doc_issue },
];

const GRADE_FILTER_OPTIONS = [
  { value: '', label: '全部' },
  { value: 'high', label: QUALITY_GRADE_LABELS.high },
  { value: 'medium', label: QUALITY_GRADE_LABELS.medium },
  { value: 'low', label: QUALITY_GRADE_LABELS.low },
];

/** 质量分布条填充色（仅使用 globals.css token） */
const QUALITY_BAR_COLORS: Record<string, string> = {
  high: 'var(--status-success)',
  medium: 'var(--accent-primary)',
  low: 'var(--status-warning)',
  pending: 'var(--text-disabled)',
};

/** 阶段分布条填充色：发布 → success；过期 → error；准入/加工 → info */
const STAGE_BAR_COLORS: Record<string, string> = {
  admission: 'var(--status-info)',
  processing: 'var(--status-info)',
  published: 'var(--status-success)',
  reviewing: 'var(--accent-primary)',
  expired: 'var(--status-error)',
  retired: 'var(--text-disabled)',
};

/** 统一解析接口异常（403 → 只读降级；其余取后端 detail/message） */
function describeError(err: unknown, fallback: string): { status?: number; message: string } {
  const e = err as {
    response?: { status?: number; data?: { detail?: unknown; message?: string } };
    message?: string;
  };
  const status = e?.response?.status;
  const detail = e?.response?.data?.detail;
  if (typeof detail === 'string' && detail.trim()) return { status, message: detail };
  const backendMessage = e?.response?.data?.message;
  if (backendMessage) return { status, message: backendMessage };
  if (e?.message) return { status, message: e.message };
  return { status, message: fallback };
}

/** 筛选 chip 组（复用 globals.css .filter-chips / .filter-chip） */
function ChipGroup({
  label,
  options,
  value,
  onChange,
  disabled,
}: {
  label: string;
  options: Array<{ value: string; label: string }>;
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
}) {
  return (
    <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
      <span
        style={{
          fontSize: 'var(--text-xs)',
          color: 'var(--text-tertiary)',
          fontWeight: 'var(--font-medium)',
          whiteSpace: 'nowrap',
        }}
      >
        {label}
      </span>
      <div className="filter-chips">
        {options.map((o) => (
          <button
            key={o.value || 'all'}
            type="button"
            className={`filter-chip${value === o.value ? ' active' : ''}`}
            style={{ fontFamily: 'inherit' }}
            disabled={disabled}
            onClick={() => onChange(o.value)}
          >
            {o.label}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function DocumentGovernancePage() {
  // ===== 统计 =====
  const [stats, setStats] = useState<DocumentLifecycleStats | null>(null);
  const [statsLoading, setStatsLoading] = useState(false);
  const [statsError, setStatsError] = useState('');

  // ===== 列表 =====
  const [rows, setRows] = useState<DocumentGovernanceRow[]>([]);
  const [listLoading, setListLoading] = useState(false);
  const [listError, setListError] = useState('');
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  // ===== 筛选 =====
  const [stage, setStage] = useState('');
  const [reviewStatus, setReviewStatus] = useState('');
  const [reviewTag, setReviewTag] = useState('');
  const [grade, setGrade] = useState('');
  const [onlyFailed, setOnlyFailed] = useState(false);
  const [kbId, setKbId] = useState('');
  const [keyword, setKeyword] = useState('');
  const [appliedKeyword, setAppliedKeyword] = useState('');
  const [bases, setBases] = useState<KnowledgeBase[]>([]);

  // ===== 两级筛选：知识条目（Task7：选中知识库后加载该库条目） =====
  const [itemId, setItemId] = useState('');
  const [itemOptions, setItemOptions] = useState<Array<{ id: string; title: string; kb_name?: string }>>([]);
  const [itemLoading, setItemLoading] = useState(false);

  // ===== 阈值（合格线 / 复核提醒，均取自后端，不硬编码） =====
  const [passThreshold, setPassThreshold] = useState<number | null>(null);
  const [remindDays, setRemindDays] = useState<number | null>(null);

  // ===== 选中 =====
  const [selectedId, setSelectedId] = useState('');
  const [checkedIds, setCheckedIds] = useState<string[]>([]);

  // ===== 详情 =====
  const [detail, setDetail] = useState<DocumentGovernanceDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [detailError, setDetailError] = useState('');

  // ===== 权限（403 → 只读） =====
  const [readOnly, setReadOnly] = useState(false);

  // ===== 处置 =====
  const [actionState, setActionState] = useState<{
    action: DocumentActionType;
    ids: string[];
  } | null>(null);
  const [actionNote, setActionNote] = useState('');
  const [acting, setActing] = useState(false);
  const [actionResult, setActionResult] = useState<DocumentActionResponse | null>(null);
  // 治理整改 Task 11：文档续期弹窗（单条目）
  const [renewOpen, setRenewOpen] = useState(false);
  const [renewTargetId, setRenewTargetId] = useState<string | null>(null);
  const [renewExpireAt, setRenewExpireAt] = useState<dayjs.Dayjs | null>(null);
  const [renewReason, setRenewReason] = useState('');
  const [renewSaving, setRenewSaving] = useState(false);
  // 续期目标当前生命周期信息（SubTask 8.4）
  const [renewLifecycle, setRenewLifecycle] = useState<{
    effective_at?: string | null;
    expire_at?: string | null;
    review_interval_days?: number | null;
  } | null>(null);
  const [renewLifecycleLoading, setRenewLifecycleLoading] = useState(false);

  const handleApiError = useCallback((err: unknown, fallback: string) => {
    const info = describeError(err, fallback);
    if (info.status === 403) {
      setReadOnly(true);
      message.error('需治理角色：当前账号无文档治理权限，页面已切换为只读');
      return;
    }
    message.error(info.message);
  }, []);

  // ===== 统计 =====
  const loadStats = useCallback(async () => {
    setStatsLoading(true);
    setStatsError('');
    try {
      const res = await governanceApi.getDocumentStats();
      const data = res.data?.data as DocumentLifecycleStats | null;
      setStats(data ?? null);
      if (data && typeof data.pass_threshold === 'number') setPassThreshold(data.pass_threshold);
    } catch (err) {
      const info = describeError(err, '统计加载失败');
      if (info.status === 403) setReadOnly(true);
      setStats(null);
      setStatsError(info.message);
    } finally {
      setStatsLoading(false);
    }
  }, []);

  // ===== 阈值 =====
  const loadThresholds = useCallback(async () => {
    try {
      const res = await governanceApi.getThresholds();
      const values = res.data?.data?.values as
        | { doc_quality_pass_threshold?: number; review_remind_days?: number }
        | undefined;
      if (values && typeof values.doc_quality_pass_threshold === 'number') {
        setPassThreshold(values.doc_quality_pass_threshold);
      }
      if (values && typeof values.review_remind_days === 'number') {
        setRemindDays(values.review_remind_days);
      }
    } catch {
      // 阈值加载失败不阻断页面：合格线回退到列表/统计接口下发的 pass_threshold
    }
  }, []);

  // ===== 知识库下拉 =====
  const loadBases = useCallback(async () => {
    try {
      const res = await knowledgeApi.listBases();
      setBases((res.data?.data?.items as KnowledgeBase[]) || []);
    } catch {
      setBases([]);
    }
  }, []);

  // ===== 知识条目下拉（Task7：二级依赖知识库，选中 kbId 后加载该库条目） =====
  const loadItemOptions = useCallback(async (kb: string) => {
    if (!kb) { setItemOptions([]); return; }
    setItemLoading(true);
    try {
      const res = await knowledgeApi.listItems({ kb_id: kb, page_size: 200 });
      const data = res.data?.data as { items?: Array<{ id: string; title: string; kb_name?: string }> } | null;
      setItemOptions(data?.items || []);
    } catch {
      setItemOptions([]);
    } finally {
      setItemLoading(false);
    }
  }, []);

  // kbId 变化 → 重载该库条目并清空二级选择
  useEffect(() => {
    setItemId('');
    loadItemOptions(kbId);
  }, [kbId, loadItemOptions]);

  // ===== 列表 =====
  const loadList = useCallback(async () => {
    setListLoading(true);
    setListError('');
    try {
      const res = await governanceApi.listDocuments({
        page,
        page_size: pageSize,
        lifecycle_stage: stage || undefined,
        review_status: reviewStatus || undefined,
        review_tag: reviewTag || undefined,
        grade: grade || undefined,
        kb_id: kbId || undefined,
        item_id: itemId || undefined,
        only_failed: onlyFailed || undefined,
        keyword: appliedKeyword || undefined,
      });
      const data = res.data?.data as
        | {
            items?: DocumentGovernanceRow[];
            total?: number;
            pass_threshold?: number;
          }
        | null;
      setRows(data?.items || []);
      setTotal(data?.total || 0);
      if (data && typeof data.pass_threshold === 'number') setPassThreshold(data.pass_threshold);
    } catch (err) {
      const info = describeError(err, '文档列表加载失败');
      if (info.status === 403) setReadOnly(true);
      setRows([]);
      setTotal(0);
      setListError(info.message);
    } finally {
      setListLoading(false);
    }
  }, [page, pageSize, stage, reviewStatus, reviewTag, grade, kbId, itemId, onlyFailed, appliedKeyword]);

  // ===== 详情 =====
  const fetchDetail = useCallback(
    async (knowledgeId: string) => {
      setDetailLoading(true);
      setDetailError('');
      try {
        const res = await governanceApi.getDocument(knowledgeId);
        const data = res.data?.data as DocumentGovernanceDetail | null;
        setDetail(data ?? null);
      } catch (err) {
        const info = describeError(err, '文档详情加载失败');
        if (info.status === 403) setReadOnly(true);
        setDetail(null);
        setDetailError(info.message);
      } finally {
        setDetailLoading(false);
      }
    },
    [],
  );

  useEffect(() => {
    loadStats();
    loadThresholds();
    loadBases();
  }, [loadStats, loadThresholds, loadBases]);

  useEffect(() => {
    loadList();
  }, [loadList]);

  // 列表刷新后：选中项不在当前页时默认选中第一条
  useEffect(() => {
    setSelectedId((cur) =>
      cur && rows.some((r) => r.knowledge_id === cur) ? cur : rows[0]?.knowledge_id || '',
    );
  }, [rows]);

  useEffect(() => {
    if (selectedId) fetchDetail(selectedId);
    else setDetail(null);
  }, [selectedId, fetchDetail]);

  // ===== 筛选交互 =====
  const resetPage = () => setPage(1);

  const handleSearch = () => {
    setAppliedKeyword(keyword.trim());
    resetPage();
  };

  const resetFilters = () => {
    setStage('');
    setReviewStatus('');
    setReviewTag('');
    setGrade('');
    setOnlyFailed(false);
    setKbId('');
    setItemId('');
    setItemOptions([]);
    setKeyword('');
    setAppliedKeyword('');
    resetPage();
  };

  const filtersActive = Boolean(
    stage || reviewStatus || reviewTag || grade || onlyFailed || kbId || itemId || appliedKeyword,
  );

  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  // ===== 多选 =====
  const toggleChecked = (id: string) => {
    setCheckedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const allPageChecked = rows.length > 0 && rows.every((r) => checkedIds.includes(r.knowledge_id));

  const toggleCheckAllPage = () => {
    const pageIds = rows.map((r) => r.knowledge_id);
    setCheckedIds((prev) =>
      pageIds.every((id) => prev.includes(id))
        ? prev.filter((id) => !pageIds.includes(id))
        : Array.from(new Set([...prev, ...pageIds])),
    );
  };

  // ===== 处置 =====
  const openAction = (action: DocumentActionType, ids: string[]) => {
    if (ids.length === 0) return;
    setActionNote('');
    setActionState({ action, ids });
  };

  const closeAction = () => {
    if (acting) return;
    setActionState(null);
    setActionNote('');
  };

  const titleOf = (id: string): string => {
    const fromRows = rows.find((r) => r.knowledge_id === id);
    if (fromRows) return fromRows.title;
    if (detail && detail.knowledge_id === id) return detail.title;
    return id.slice(0, 8);
  };

  const submitAction = async () => {
    if (!actionState) return;
    setActing(true);
    try {
      const res = await governanceApi.documentActions({
        action: actionState.action,
        knowledge_ids: actionState.ids,
        note: actionNote.trim() || undefined,
      });
      const data = res.data?.data as DocumentActionResponse | null;
      const result: DocumentActionResponse =
        data ?? { action: actionState.action, processed: 0, results: [] };
      setActionResult(result);

      const failed = result.results.filter((r) => !r.success).length;
      if (failed === 0) {
        message.success(`已处置 ${result.processed} 项`);
      } else if (result.processed === 0) {
        message.error(`处置失败 ${failed} 项，请查看下方处置结果明细`);
      } else {
        message.warning(`成功 ${result.processed} 项、失败 ${failed} 项，请查看下方处置结果明细`);
      }

      setActionState(null);
      setActionNote('');
      setCheckedIds([]);
      await Promise.all([
        loadList(),
        loadStats(),
        selectedId ? fetchDetail(selectedId) : Promise.resolve(),
      ]);
    } catch (err) {
      handleApiError(err, '处置失败');
    } finally {
      setActing(false);
    }
  };

  // 治理整改 Task 11：文档续期（单条目）
  const openDocRenew = (ids: string[]) => {
    if (readOnly || ids.length !== 1) return;
    const id = ids[0];
    setRenewTargetId(id);
    setRenewExpireAt(null);
    setRenewReason('');
    setRenewLifecycle(null);
    setRenewLifecycleLoading(true);
    setRenewOpen(true);
    // SubTask 8.4：拉取续期目标当前生命周期字段（列表行仅有 lifecycle_stage，expire_at 等需详情接口）
    knowledgeApi
      .getItem(id)
      .then((res) => {
        const data = res.data?.data as
          | { effective_at?: string | null; expire_at?: string | null; review_interval_days?: number | null }
          | undefined;
        if (data) {
          setRenewLifecycle({
            effective_at: data.effective_at,
            expire_at: data.expire_at,
            review_interval_days: data.review_interval_days,
          });
        }
      })
      .catch(() => {
        /* 拉取不到生命周期信息不阻断续期，仅展示降级 */
      })
      .finally(() => setRenewLifecycleLoading(false));
  };
  const handleDocRenewSave = async () => {
    if (!renewTargetId) return;
    if (!renewExpireAt) { message.warning('请选择新的失效时间'); return; }
    if (!renewReason.trim()) { message.warning('请填写续期原因'); return; }
    setRenewSaving(true);
    try {
      await knowledgeApi.renewItem(renewTargetId, {
        new_expire_at: renewExpireAt.toISOString(),
        reason: renewReason.trim(),
      });
      message.success('文档续期成功');
      setRenewOpen(false);
      await Promise.all([loadList(), loadStats(), selectedId ? fetchDetail(selectedId) : Promise.resolve()]);
    } catch (err) {
      handleApiError(err, '续期失败');
    } finally {
      setRenewSaving(false);
    }
  };
  const detailActionIds = selectedId ? [selectedId] : [];

  const renderActionButtons = (ids: string[]) => {
    const disabled = readOnly || ids.length === 0;
    return (
      <>
        <Button
          size="small"
          icon={<ReloadOutlined />}
          disabled={disabled}
          onClick={() => openAction('reprocess', ids)}
        >
          {DOCUMENT_ACTION_LABELS.reprocess}
        </Button>
        <Button
          size="small"
          icon={<RollbackOutlined />}
          disabled={disabled}
          onClick={() => openAction('return_revision', ids)}
        >
          {DOCUMENT_ACTION_LABELS.return_revision}
        </Button>
        <Button
          size="small"
          icon={<CheckCircleOutlined />}
          disabled={disabled}
          onClick={() => openAction('mark_reviewed', ids)}
        >
          {DOCUMENT_ACTION_LABELS.mark_reviewed}
        </Button>
        <Popconfirm
          title="确认归档淘汰？"
          description="归档后进入「淘汰」终态，不再参与治理统计与检索使用。"
          okText="继续"
          cancelText="取消"
          disabled={disabled}
          onConfirm={() => openAction('archive', ids)}
        >
          <Button size="small" danger icon={<InboxOutlined />} disabled={disabled}>
            {DOCUMENT_ACTION_LABELS.archive}
          </Button>
        </Popconfirm>
        {/* 治理整改 Task 11：续期（仅单条目标；续期走独立 /knowledge/items/{id}/renew） */}
        <Button
          size="small"
          icon={<ReloadOutlined />}
          disabled={readOnly || ids.length !== 1}
          onClick={() => openDocRenew(ids)}
        >
          续期
        </Button>
      </>
    );
  };

  // ===== 统计派生 =====
  const pendingCount = stats?.quality_distribution?.pending ?? 0;
  const passRateText =
    stats == null || stats.pass_rate == null ? '—' : `${Math.round(stats.pass_rate * 100)}%`;
  const qualityMax = useMemo(
    () =>
      Math.max(
        1,
        ...QUALITY_GRADE_ORDER.map((g) => stats?.quality_distribution?.[g] ?? 0),
      ),
    [stats],
  );
  const stageMax = useMemo(
    () =>
      Math.max(
        1,
        ...LIFECYCLE_STAGE_ORDER.map((s) => stats?.stage_distribution?.[s] ?? 0),
      ),
    [stats],
  );

  const actionResultFailed = actionResult
    ? actionResult.results.filter((r) => !r.success).length
    : 0;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
      {/* 顶部标题 */}
      <div>
        <h1 className="page-title">文档治理</h1>
        <div className="page-subtitle" style={{ marginTop: 'var(--space-1)' }}>
          文档级质量评分（五维度加权）与全生命周期（准入 → 加工 → 发布 → 复核 → 过期 → 淘汰）双主线治理
        </div>
      </div>

      {readOnly && (
        <Alert
          type="warning"
          showIcon
          message="只读模式：需治理角色"
          description="当前账号没有文档治理操作权限，处置动作已禁用，仅可查看质量与生命周期数据。"
        />
      )}

      {/* 统计条 */}
      {statsError ? (
        <div className="section-card">
          <div className="error-state">
            <div className="error-illustration">
              <WarningOutlined />
            </div>
            <div className="error-title">统计加载失败</div>
            <div className="error-desc">{statsError}</div>
            <div className="error-action">
              <Button onClick={loadStats} loading={statsLoading}>
                重试
              </Button>
            </div>
          </div>
        </div>
      ) : (
        <div className="stat-row">
          <div className="stat-card-block">
            <div className="stat-block-label">文档总数</div>
            <div className="stat-block-value">{statsLoading && !stats ? '—' : stats?.total ?? '—'}</div>
            <div className="stat-block-sub">其中待加工 {pendingCount} 篇（未解析正文）</div>
          </div>
          <div className="stat-card-block">
            <div className="stat-block-label">文档质量合格率</div>
            <div className="stat-block-value">{passRateText}</div>
            <div className="stat-block-sub">
              合格 {stats?.pass_passed ?? 0} / 已评估 {stats?.pass_evaluated ?? 0} · 分母排除待加工文档
            </div>
          </div>
          <div className="stat-card-block">
            <div className="stat-block-label">复核逾期</div>
            <div
              className="stat-block-value"
              style={{ color: stats?.review_overdue ? 'var(--status-warning)' : undefined }}
            >
              {stats?.review_overdue ?? '—'}
            </div>
            <div className="stat-block-sub">
              临近到期 {stats?.review_due ?? 0} 篇
              {remindDays != null ? ` · 提前 ${remindDays} 天提醒` : ''}
            </div>
          </div>
          <div className="stat-card-block">
            <div className="stat-block-label">已过期</div>
            <div
              className="stat-block-value"
              style={{ color: stats?.expired ? 'var(--status-error)' : undefined }}
            >
              {stats?.expired ?? '—'}
            </div>
            <div className="stat-block-sub">已淘汰 {stats?.archived ?? 0} 篇</div>
          </div>
        </div>
      )}

      {/* 治理概览：质量 / 阶段分布 + 阈值口径 */}
      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title">治理概览</div>
          <div style={{ display: 'flex', gap: 'var(--space-2)', alignItems: 'center', flexWrap: 'wrap' }}>
            <span className="tag-pill default mono">
              合格线 {passThreshold != null ? passThreshold.toFixed(2) : '—'}
            </span>
            <span className="tag-pill default mono">
              复核提醒 {remindDays != null ? `${remindDays} 天` : '—'}
            </span>
            <Button
              size="small"
              className="btn-ghost"
              icon={<ReloadOutlined />}
              loading={statsLoading}
              onClick={loadStats}
            >
              刷新
            </Button>
          </div>
        </div>
        <div className="section-card-body">
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 'var(--space-5)' }}>
            <div>
              <div className="history-section-title">质量分布</div>
              <div className="bar-chart">
                {QUALITY_GRADE_ORDER.map((g) => {
                  const count = stats?.quality_distribution?.[g] ?? 0;
                  const pct = Math.round((count / qualityMax) * 100);
                  return (
                    <div className="bar-chart-row" key={g}>
                      <span className="bar-chart-label">{QUALITY_GRADE_LABELS[g]}</span>
                      <div className="bar-chart-track">
                        <div
                          className="bar-chart-fill"
                          style={{ width: `${pct}%`, background: QUALITY_BAR_COLORS[g] }}
                        />
                      </div>
                      <div className="bar-chart-value">
                        <span className="count">{count}</span>
                        <span className="pct">{pct}%</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
            <div>
              <div className="history-section-title">阶段分布</div>
              <div className="bar-chart">
                {LIFECYCLE_STAGE_ORDER.map((s) => {
                  const count = stats?.stage_distribution?.[s] ?? 0;
                  const pct = Math.round((count / stageMax) * 100);
                  return (
                    <div className="bar-chart-row" key={s}>
                      <span className="bar-chart-label">{LIFECYCLE_STAGE_LABELS[s]}</span>
                      <div className="bar-chart-track">
                        <div
                          className="bar-chart-fill"
                          style={{ width: `${pct}%`, background: STAGE_BAR_COLORS[s] }}
                        />
                      </div>
                      <div className="bar-chart-value">
                        <span className="count">{count}</span>
                        <span className="pct">{pct}%</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          </div>
          <div
            style={{
              marginTop: 'var(--space-3)',
              fontSize: 'var(--text-xs)',
              color: 'var(--text-tertiary)',
              lineHeight: 'var(--leading-relaxed)',
            }}
          >
            质量合格率 = 合格文档数 / 已评估文档数，分母排除待加工（未解析正文）文档；当前已评估{' '}
            {stats?.pass_evaluated ?? 0} 篇、待加工 {stats?.pass_pending ?? 0} 篇。总分 ≥ 合格线
            {passThreshold != null ? ` ${passThreshold.toFixed(2)}` : ''} 视为合格。
          </div>
        </div>
      </div>

      {/* 处置结果逐条反馈 */}
      {actionResult && (
        <div className="section-card">
          <div className="section-card-header">
            <div className="section-card-title">
              处置结果 · {DOCUMENT_ACTION_LABELS[actionResult.action] || actionResult.action}
            </div>
            <Button className="btn-ghost" size="small" onClick={() => setActionResult(null)}>
              关闭
            </Button>
          </div>
          <div className="section-card-body">
            <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
              成功 {actionResult.processed} 项 / 共 {actionResult.results.length} 项，失败{' '}
              <span style={{ color: actionResultFailed ? 'var(--status-error)' : 'inherit' }}>
                {actionResultFailed}
              </span>{' '}
              项
            </div>
            <div
              style={{
                marginTop: 'var(--space-2)',
                display: 'flex',
                flexDirection: 'column',
                gap: 'var(--space-1)',
              }}
            >
              {actionResult.results.map((r) => (
                <div
                  key={r.knowledge_id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 'var(--space-2)',
                    flexWrap: 'wrap',
                    fontSize: 'var(--text-sm)',
                  }}
                >
                  <span className={`tag-pill ${r.success ? 'success' : 'error'}`}>
                    {r.success ? '成功' : '失败'}
                  </span>
                  <span style={{ color: 'var(--text-primary)' }}>{titleOf(r.knowledge_id)}</span>
                  {r.error && (
                    <span style={{ color: 'var(--status-error)' }}>原因：{r.error}</span>
                  )}
                  {r.run_id && (
                    <span
                      className="mono"
                      style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}
                    >
                      run {r.run_id}
                    </span>
                  )}
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {/* 筛选行 */}
      <div className="section-card">
        <div className="section-card-body" style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
          <ChipGroup
            label="生命周期"
            options={STAGE_FILTER_OPTIONS}
            value={stage}
            onChange={(v) => {
              setStage(v);
              resetPage();
            }}
          />
          <ChipGroup
            label="复核状态"
            options={REVIEW_FILTER_OPTIONS}
            value={reviewStatus}
            onChange={(v) => {
              setReviewStatus(v);
              resetPage();
            }}
          />
          <ChipGroup
            label="复核标签"
            options={REVIEW_TAG_FILTER_OPTIONS}
            value={reviewTag}
            onChange={(v) => {
              setReviewTag(v);
              resetPage();
            }}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-4)', flexWrap: 'wrap' }}>
            <ChipGroup
              label="质量分档"
              options={GRADE_FILTER_OPTIONS}
              value={grade}
              onChange={(v) => {
                setGrade(v);
                resetPage();
              }}
            />
            <div className="filter-chips">
              <button
                type="button"
                className={`filter-chip${onlyFailed ? ' active' : ''}`}
                style={{ fontFamily: 'inherit' }}
                onClick={() => {
                  setOnlyFailed((v) => !v);
                  resetPage();
                }}
              >
                仅看不合格
              </button>
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-3)', flexWrap: 'wrap' }}>
            <Select
              placeholder="选择知识库"
              allowClear
              style={{ width: 200 }}
              value={kbId || undefined}
              onChange={(v) => {
                setKbId(v || '');
                resetPage();
              }}
              options={bases.map((b) => ({ label: b.name, value: b.id }))}
            />
            {/* 两级筛选：知识条目（Task7：依赖知识库，选中后按 item_id 过滤文档） */}
            <Select
              placeholder="选择知识条目"
              allowClear
              loading={itemLoading}
              disabled={!kbId}
              optionFilterProp="label"
              showSearch
              style={{ width: 220 }}
              value={itemId || undefined}
              onChange={(v) => {
                setItemId(v || '');
                resetPage();
              }}
              options={itemOptions.map((it) => ({ label: it.title, value: it.id }))}
              notFoundContent={!kbId ? '请先选择知识库' : itemOptions.length === 0 ? '该库暂无条目' : '未找到匹配条目'}
            />
            <div className="search-box">
              <SearchOutlined />
              <Input
                placeholder="搜索文档标题"
                value={keyword}
                allowClear
                onChange={(e) => setKeyword(e.target.value)}
                onPressEnter={handleSearch}
              />
            </div>
            <Button type="primary" icon={<SearchOutlined />} onClick={handleSearch}>
              搜索
            </Button>
            {filtersActive && (
              <Button className="btn-ghost" onClick={resetFilters}>
                清空筛选
              </Button>
            )}
            <span
              style={{
                marginLeft: 'auto',
                fontSize: 'var(--text-xs)',
                color: 'var(--text-tertiary)',
              }}
            >
              共 {total} 篇文档 · 第 {page} / {totalPages} 页
            </span>
          </div>
        </div>
      </div>

      {/* 主从布局：左列表 / 右质量详情 */}
      <div style={{ display: 'flex', gap: 'var(--space-4)', alignItems: 'flex-start' }}>
        {/* 左：文档列表 */}
        <div className="section-card" style={{ width: '42%', flexShrink: 0 }}>
          <div className="section-card-header">
            <div className="section-card-title">文档列表</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 'var(--space-2)', flexWrap: 'wrap' }}>
              <Checkbox checked={allPageChecked} onChange={toggleCheckAllPage} disabled={rows.length === 0}>
                本页全选
              </Checkbox>
              <span style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                已选 {checkedIds.length} 项
              </span>
            </div>
          </div>
          <div className="section-card-body">
            {checkedIds.length > 0 && (
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  gap: 'var(--space-2)',
                  flexWrap: 'wrap',
                  padding: 'var(--space-2) var(--space-3)',
                  marginBottom: 'var(--space-3)',
                  borderRadius: 'var(--radius-md)',
                  background: 'var(--bg-subtle)',
                  border: '1px solid var(--border-default)',
                }}
              >
                <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
                  批量处置（{checkedIds.length}）
                </span>
                {renderActionButtons(checkedIds)}
                <Button size="small" className="btn-ghost" onClick={() => setCheckedIds([])}>
                  清空选择
                </Button>
              </div>
            )}

            {listLoading ? (
              <div className="loading-state">
                <div className="loading-spinner" />
                <div className="loading-text">加载文档列表…</div>
              </div>
            ) : listError ? (
              <div className="error-state">
                <div className="error-illustration">
                  <WarningOutlined />
                </div>
                <div className="error-title">文档列表加载失败</div>
                <div className="error-desc">{listError}</div>
                <div className="error-action">
                  <Button onClick={loadList}>重试</Button>
                </div>
              </div>
            ) : rows.length === 0 ? (
              <div className="empty-state-v2">
                <div className="empty-illustration">
                  <FileSearchOutlined />
                </div>
                <div className="empty-title">
                  {filtersActive ? '没有符合条件的文档' : '暂无可治理文档'}
                </div>
                <div className="empty-desc">
                  {filtersActive
                    ? '当前筛选条件下未匹配到文档，可尝试放宽生命周期/复核/质量分档条件，或清空关键词后重试。'
                    : '在知识库中上传文档后，加工流水线会自动生成质量评分与生命周期阶段，可在此进行文档级治理。'}
                </div>
                <div className="empty-action">
                  {filtersActive ? (
                    <Button onClick={resetFilters}>清空筛选</Button>
                  ) : (
                    <Button onClick={loadList} icon={<ReloadOutlined />}>
                      刷新
                    </Button>
                  )}
                </div>
              </div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)' }}>
                {rows.map((row) => {
                  const active = selectedId === row.knowledge_id;
                  const belowPass =
                    row.total_score != null &&
                    passThreshold != null &&
                    row.total_score < passThreshold;
                  const scoreColor =
                    row.total_score == null
                      ? 'var(--text-tertiary)'
                      : belowPass
                        ? 'var(--status-warning)'
                        : 'var(--status-success)';
                  const bg = active
                    ? 'var(--accent-primary-soft)'
                    : row.is_violation
                      ? 'var(--status-error-bg)'
                      : 'var(--bg-surface)';
                  const leftBorder = active
                    ? 'var(--accent-primary)'
                    : row.is_violation
                      ? 'var(--status-error)'
                      : 'transparent';
                  const shownTags = row.issue_tags.slice(0, 2);
                  return (
                    <div
                      key={row.knowledge_id}
                      onClick={() => setSelectedId(row.knowledge_id)}
                      style={{
                        padding: 'var(--space-3)',
                        cursor: 'pointer',
                        borderRadius: 'var(--radius-card)',
                        border: `1px solid ${
                          active ? 'var(--accent-primary-border)' : 'var(--border-default)'
                        }`,
                        borderLeft: `3px solid ${leftBorder}`,
                        background: bg,
                        transition: 'background 120ms, border-color 120ms',
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'flex-start', gap: 'var(--space-2)' }}>
                        <span
                          onClick={(e) => e.stopPropagation()}
                          style={{ display: 'inline-flex', paddingTop: 'var(--space-1)' }}
                        >
                          <Checkbox
                            checked={checkedIds.includes(row.knowledge_id)}
                            onChange={() => toggleChecked(row.knowledge_id)}
                          />
                        </span>
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div
                            style={{
                              fontSize: 'var(--text-base)',
                              fontWeight: 'var(--font-medium)',
                              color: 'var(--text-primary)',
                              lineHeight: 'var(--leading-tight)',
                            }}
                          >
                            {row.title}
                          </div>
                          <div
                            style={{
                              marginTop: 'var(--space-1)',
                              fontSize: 'var(--text-xs)',
                              color: 'var(--text-tertiary)',
                            }}
                          >
                            {row.kb_name || '未知知识库'}
                          </div>
                        </div>
                        <span
                          className="mono"
                          style={{
                            flexShrink: 0,
                            fontSize: 'var(--text-md)',
                            fontWeight: 'var(--font-semibold)',
                            color: scoreColor,
                            fontVariantNumeric: 'tabular-nums',
                          }}
                        >
                          {row.total_score == null ? QUALITY_GRADE_LABELS.pending : row.total_score.toFixed(2)}
                        </span>
                      </div>
                      <div
                        style={{
                          marginTop: 'var(--space-2)',
                          display: 'flex',
                          alignItems: 'center',
                          gap: 'var(--space-1)',
                          flexWrap: 'wrap',
                        }}
                      >
                        <span className={`tag-pill ${stageTone(row.lifecycle_stage)}`}>
                          {row.lifecycle_stage_label ||
                            LIFECYCLE_STAGE_LABELS[row.lifecycle_stage] ||
                            row.lifecycle_stage}
                        </span>
                        {row.review_status && (
                          <span
                            className={`tag-pill ${
                              row.review_status === 'overdue'
                                ? 'warning'
                                : row.review_status === 'due'
                                  ? 'info'
                                  : 'success'
                            }`}
                          >
                            {row.review_status_label ||
                              REVIEW_STATUS_LABELS[row.review_status] ||
                              row.review_status}
                          </span>
                        )}
                        {row.review_tag && (
                          <span className="tag-pill warning">
                            {REVIEW_TAG_LABELS[row.review_tag] || row.review_tag}
                          </span>
                        )}
                        <span className={`tag-pill ${gradeTone(row.grade)}`}>
                          {QUALITY_GRADE_LABELS[row.grade] || row.grade}
                        </span>
                        {shownTags.map((t, i) => (
                          <span
                            key={`${t.dimension || 'dim'}-${i}`}
                            className="tag-pill default"
                            title={t.description}
                          >
                            {DIMENSION_LABELS_FALLBACK[t.dimension || ''] || t.dimension || '问题'}
                          </span>
                        ))}
                        {row.issue_count > shownTags.length && (
                          <span className="tag-pill default">+{row.issue_count - shownTags.length}</span>
                        )}
                      </div>
                      {row.is_violation && row.violations.length > 0 && (
                        <div
                          style={{
                            marginTop: 'var(--space-1)',
                            display: 'flex',
                            alignItems: 'center',
                            gap: 'var(--space-2)',
                            flexWrap: 'wrap',
                            fontSize: 'var(--text-xs)',
                            color: 'var(--status-error)',
                          }}
                        >
                          <span>违规：{row.violations[0].reason}</span>
                          {row.violations.length > 1 && (
                            <Tooltip
                              title={row.violations
                                .slice(1)
                                .map((v) => `${v.rule}：${v.reason}`)
                                .join('\n')}
                            >
                              <span>等 {row.violations.length} 条</span>
                            </Tooltip>
                          )}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            {/* 分页 */}
            {rows.length > 0 && (
              <div className="pagination-bar">
                <span className="pagination-info">
                  共 {total} 条 · 第 {page} / {totalPages} 页
                </span>
                <div className="pagination-ctrl">
                  <button
                    type="button"
                    className="page-btn"
                    disabled={page <= 1}
                    onClick={() => setPage((p) => Math.max(1, p - 1))}
                  >
                    上一页
                  </button>
                  <button
                    type="button"
                    className="page-btn"
                    disabled={page >= totalPages}
                    onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
                  >
                    下一页
                  </button>
                  <Select
                    size="small"
                    className="page-size-select"
                    value={pageSize}
                    onChange={(v) => {
                      setPageSize(v);
                      resetPage();
                    }}
                    options={[
                      { label: '10 条/页', value: 10 },
                      { label: '20 条/页', value: 20 },
                      { label: '50 条/页', value: 50 },
                    ]}
                  />
                </div>
              </div>
            )}
          </div>
        </div>

        {/* 右：质量详情 */}
        <div className="section-card" style={{ flex: 1, minWidth: 0 }}>
          <div className="section-card-header">
            <div className="section-card-title">文档质量详情</div>
          </div>
          <div className="section-card-body">
            {detailLoading ? (
              <div className="loading-state">
                <div className="loading-spinner" />
                <div className="loading-text">加载文档质量详情…</div>
              </div>
            ) : detailError ? (
              <div className="error-state">
                <div className="error-illustration">
                  <WarningOutlined />
                </div>
                <div className="error-title">文档详情加载失败</div>
                <div className="error-desc">{detailError}</div>
                <div className="error-action">
                  <Button onClick={() => selectedId && fetchDetail(selectedId)}>重试</Button>
                </div>
              </div>
            ) : !detail ? (
              <div className="empty-state-v2">
                <div className="empty-illustration">
                  <FileSearchOutlined />
                </div>
                <div className="empty-title">请选择文档</div>
                <div className="empty-desc">
                  在左侧列表选择一篇文档，查看质量总分、五维度明细、问题项、生命周期轨道、血缘与处置历史。
                </div>
              </div>
            ) : (
              <DocumentQualityPanel
                detail={detail}
                passThreshold={passThreshold}
                footer={renderActionButtons(detailActionIds)}
              />
            )}
          </div>
        </div>
      </div>

      {/* 处置确认弹框 */}
      <Modal
        open={!!actionState}
        title={actionState ? `处置：${DOCUMENT_ACTION_LABELS[actionState.action]}` : '处置'}
        onOk={submitAction}
        confirmLoading={acting}
        onCancel={closeAction}
        okText="确认处置"
        cancelText="取消"
        okButtonProps={actionState?.action === 'archive' ? { danger: true } : undefined}
        width={520}
        maskClosable={!acting}
      >
        {actionState?.action === 'archive' && (
          <Alert
            type="error"
            showIcon
            message="归档淘汰为不可逆终态动作"
            description="目标文档将进入「淘汰」阶段，不再参与治理统计与检索使用。"
            style={{ marginBottom: 'var(--space-4)' }}
          />
        )}
        <div
          style={{
            fontSize: 'var(--text-base)',
            color: 'var(--text-secondary)',
            marginBottom: 'var(--space-3)',
          }}
        >
          将对 {actionState?.ids.length ?? 0} 篇文档执行「
          {actionState ? DOCUMENT_ACTION_LABELS[actionState.action] : ''}」：
        </div>
        <div
          style={{
            maxHeight: 160,
            overflow: 'auto',
            display: 'flex',
            flexDirection: 'column',
            gap: 'var(--space-1)',
            marginBottom: 'var(--space-4)',
          }}
        >
          {(actionState?.ids ?? []).map((id) => (
            <div key={id} style={{ fontSize: 'var(--text-sm)', color: 'var(--text-primary)' }}>
              · {titleOf(id)}
            </div>
          ))}
        </div>
        <div
          style={{
            fontSize: 'var(--text-xs)',
            color: 'var(--text-tertiary)',
            marginBottom: 'var(--space-1)',
          }}
        >
          处置备注（可选，将写入处置留痕）
        </div>
        <Input.TextArea
          rows={3}
          value={actionNote}
          maxLength={200}
          onChange={(e) => setActionNote(e.target.value)}
          placeholder="填写处置原因 / 说明"
        />
      </Modal>

      {/* 治理整改 Task 11：文档续期弹窗 */}
      <Modal
        open={renewOpen}
        title="文档续期"
        onOk={handleDocRenewSave}
        confirmLoading={renewSaving}
        onCancel={() => setRenewOpen(false)}
        okText="确认续期"
        cancelText="取消"
        width={520}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-4)' }}>
          {/* SubTask 8.4：当前生命周期展示 */}
          {(() => {
            const row = renewTargetId ? rows.find((r) => r.knowledge_id === renewTargetId) : undefined;
            const stageLabel =
              row?.lifecycle_stage_label ||
              (row?.lifecycle_stage && LIFECYCLE_STAGE_LABELS[row.lifecycle_stage]) ||
              row?.lifecycle_stage ||
              '—';
            const expire = renewLifecycle?.expire_at ? dayjs(renewLifecycle.expire_at) : null;
            const expired = expire ? expire.isBefore(dayjs()) : false;
            const remainingDays = expire && !expired ? Math.max(0, Math.ceil(expire.diff(dayjs(), 'day', true))) : null;
            return (
              <div
                style={{
                  padding: 'var(--space-3) var(--space-4)',
                  border: '1px solid var(--line-default, #e8e8e8)',
                  borderRadius: 8,
                  background: 'var(--surface-muted, #fafafa)',
                }}
              >
                <div
                  style={{
                    fontSize: 'var(--text-xs)',
                    color: 'var(--text-tertiary)',
                    marginBottom: 'var(--space-2)',
                  }}
                >
                  当前生命周期
                </div>
                {renewLifecycleLoading ? (
                  <Spin size="small" />
                ) : (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 'var(--text-base)' }}>
                      <span style={{ color: 'var(--text-secondary)' }}>有效性：</span>
                      {renewLifecycle && !expire ? (
                        <span style={{ color: 'var(--text-primary)' }}>长期有效</span>
                      ) : expired ? (
                        <Tag color="red" bordered={false}>已过期</Tag>
                      ) : (
                        <span style={{ color: 'var(--text-primary)' }}>
                          当前有效期剩余 <strong style={{ color: '#d46b08' }}>{remainingDays} 天</strong>
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>
                      生命周期阶段：{stageLabel}
                    </div>
                    <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)' }}>
                      生效时间：{renewLifecycle?.effective_at ? dayjs(renewLifecycle.effective_at).format('YYYY-MM-DD') : '—'}
                      {'　·　'}失效时间：{expire ? expire.format('YYYY-MM-DD') : '长期有效'}
                      {'　·　'}复核周期：{renewLifecycle?.review_interval_days != null ? `${renewLifecycle.review_interval_days} 天` : '—'}
                    </div>
                  </div>
                )}
              </div>
            );
          })()}
          <div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-1)' }}>
              新的失效时间
            </div>
            <DatePicker
              showTime
              style={{ width: '100%' }}
              value={renewExpireAt}
              onChange={(v) => setRenewExpireAt(v)}
              disabledDate={(d) => d && d.isBefore(dayjs(), 'day')}
            />
          </div>
          <div>
            <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-1)' }}>
              续期原因（必填，将计入审计留痕）
            </div>
            <Input.TextArea
              rows={3}
              value={renewReason}
              maxLength={500}
              onChange={(e) => setRenewReason(e.target.value)}
              placeholder="填写续期原因"
            />
          </div>
        </div>
      </Modal>
    </div>
  );
}
