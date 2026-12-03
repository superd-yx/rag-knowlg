'use client';
import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { Card, Table, Button, Tag, Space, message, Modal, Input, Tabs, Steps, Spin, Typography, Select, DatePicker, Row, Col, Badge, Popover, List, Empty, Upload, Tooltip } from 'antd';
import { CheckOutlined, CloseOutlined, BellOutlined, EyeOutlined, ClockCircleOutlined, CheckCircleOutlined, CloseCircleOutlined, CalendarOutlined, FieldTimeOutlined, ArrowUpOutlined, ArrowDownOutlined, DownloadOutlined, SearchOutlined, PlusOutlined, UploadOutlined, InboxOutlined, ToolOutlined, DeleteOutlined, FormOutlined } from '@ant-design/icons';
import dynamic from 'next/dynamic';
import { Line } from '@ant-design/charts';
import { approvalApi, analyticsApi, knowledgeApi, adminApi } from '@/services/api';
import { ApprovalRequest, VersionDiff, QAPair, ApprovalNotification, ApprovalStats, ApprovalStatsTrend, KnowledgeBase, KnowledgeGroup, CLASSIFICATION_LABELS, KnowledgeClassification } from '@/types';
import { useAuthStore } from '@/stores';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import ApprovalTable from '@/components/approval/ApprovalTable';
import TenantApplicationsPanel from '@/components/approval/TenantApplicationsPanel';
import ApproveModal, { KnowledgeItemPreview, QaDeletionPreview } from '@/components/approval/ApproveModal';
import { fmtTime } from '@/lib/time';

const FilePreview = dynamic(() => import('@/components/knowledge/FilePreview'), { ssr: false, loading: () => <Spin size="small" /> });
const { Paragraph, Text } = Typography;
const { RangePicker } = DatePicker;

// 密级级别映射（public=0 < internal=1 < confidential=2 < secret=3），与知识库页一致
const CLASSIFICATION_LEVELS: Record<string, number> = { public: 0, internal: 1, confidential: 2, secret: 3 };

export default function ApprovalPage() {
  const [pending, setPending] = useState<ApprovalRequest[]>([]);
  const [history, setHistory] = useState<ApprovalRequest[]>([]);
  const [mySubmissions, setMySubmissions] = useState<ApprovalRequest[]>([]);
  // 真实总数（取消“按当前页 .length 固定显示”的口径，徽标/统计卡改读 total）
  const [pendingTotal, setPendingTotal] = useState(0);
  const [mySubmissionsTotal, setMySubmissionsTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [comment, setComment] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [currentAction, setCurrentAction] = useState<'approve' | 'reject' | null>(null);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [currentRequest, setCurrentRequest] = useState<ApprovalRequest | null>(null);
  const [approveDiffData, setApproveDiffData] = useState<VersionDiff | null>(null);
  const [approveDiffLoading, setApproveDiffLoading] = useState(false);
  const [qaPairsList, setQaPairsList] = useState<QAPair[]>([]);
  const [qaPairsLoading, setQaPairsLoading] = useState(false);
  const [itemPreview, setItemPreview] = useState<KnowledgeItemPreview | null>(null);
  const [itemLoading, setItemLoading] = useState(false);
  const [qaDeletionPreview, setQaDeletionPreview] = useState<QaDeletionPreview | null>(null);
  const [qaDeletionLoading, setQaDeletionLoading] = useState(false);
  const [previewModalOpen, setPreviewModalOpen] = useState(false);
  const [previewItem, setPreviewItem] = useState<KnowledgeItemPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [activeTab, setActiveTab] = useState('pending');

  // 新建审批单：自助上传文档发起审批（上传即自动创建 knowledge_item 审批流）
  const [createReqOpen, setCreateReqOpen] = useState(false);
  const [reqBases, setReqBases] = useState<KnowledgeBase[]>([]);
  const [reqGroups, setReqGroups] = useState<KnowledgeGroup[]>([]);
  const [reqKbId, setReqKbId] = useState<string | null>(null);
  const [reqTitle, setReqTitle] = useState('');
  const [reqClassification, setReqClassification] = useState<string>('internal');
  const [reqOwnerGroup, setReqOwnerGroup] = useState<string | null>(null);
  const [reqFile, setReqFile] = useState<File | null>(null);
  const [reqNote, setReqNote] = useState('');
  const [reqSubmitting, setReqSubmitting] = useState(false);

  // 审批流配置（仅超管/管理员可见）
  const currentUser = useAuthStore((s) => s.user);
  const isWfAdmin = ['super_admin', 'admin', 'tenant_admin'].includes(currentUser?.role || '');
  const [wfConfigOpen, setWfConfigOpen] = useState(false);
  const [workflows, setWorkflows] = useState<any[]>([]);
  const [workflowsLoading, setWorkflowsLoading] = useState(false);
  const [wfFormOpen, setWfFormOpen] = useState(false);
  const [editingWf, setEditingWf] = useState<any | null>(null);
  const [wfName, setWfName] = useState('');
  const [wfSteps, setWfSteps] = useState<{ name: string; type: 'manual' | 'auto'; approver_ids: string[]; role: string; approver_scope: 'kb_admin' | 'dept_leader' | 'any' }[]>([{ name: '', type: 'manual', approver_ids: [], role: '', approver_scope: 'any' }]);
  const [wfSaving, setWfSaving] = useState(false);
  const [userOptions, setUserOptions] = useState<{ label: string; value: string }[]>([]);
  // 审批人范围 → 候选审批人缓存（kb_admin / dept_leader / any），按范围切换直接取缓存避免串台
  const [approverCandidates, setApproverCandidates] = useState<Record<string, { label: string; value: string }[]>>({});

  // Filters
  const [filterType, setFilterType] = useState<string | undefined>(undefined);
  const [filterKeyword, setFilterKeyword] = useState('');
  const [filterDateRange, setFilterDateRange] = useState<[any, any] | null>(null);
  // 筛选增强：历史结果 / 我的提交状态 / 待审批优先级
  const [filterResult, setFilterResult] = useState<string | undefined>(undefined);
  const [filterPriority, setFilterPriority] = useState<string | undefined>(undefined);
  const [filterStatus, setFilterStatus] = useState<string | undefined>(undefined);

  // Stats
  const [stats, setStats] = useState<ApprovalStats | null>(null);
  const [statsLoading, setStatsLoading] = useState(false);
  // 统计增强（设计稿独立统计 Tab）
  const [trend, setTrend] = useState<ApprovalStatsTrend | null>(null);
  const [trendLoading, setTrendLoading] = useState(false);

  // Notifications
  const [notifications, setNotifications] = useState<ApprovalNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifLoading, setNotifLoading] = useState(false);

  // History detail (read-only modal)
  const [historyDetailOpen, setHistoryDetailOpen] = useState(false);

  const filterParams = useMemo(() => ({
    request_type: filterType,
    keyword: filterKeyword || undefined,
    start_date: filterDateRange?.[0]?.format('YYYY-MM-DD'),
    end_date: filterDateRange?.[1]?.format('YYYY-MM-DD'),
    // 筛选增强：按 Tab 生效（各后端端点忽略无关参数）
    result: filterResult,
    priority: filterPriority,
    status: filterStatus,
  }), [filterType, filterKeyword, filterDateRange, filterResult, filterPriority, filterStatus]);

  const loadData = useCallback((tab?: string) => {
    const t = tab || activeTab;
    if (t === 'pending') loadPending();
    else if (t === 'history') loadHistory();
    else if (t === 'my_submissions') loadMySubmissions();
    else if (t === 'stats') loadStats();
  }, [activeTab, filterParams]);

  useEffect(() => {
    loadPending();
    loadHistory();
    loadMySubmissions();
    loadNotifications();
    loadStats();
    loadStatsTrend();
  }, []);

  useEffect(() => {
    if (activeTab === 'stats') {
      loadStats();
      loadStatsTrend();
    }
    else loadData(activeTab);
  }, [filterParams, activeTab]);

  // silent=true 时不置 loading（用于轮询静默刷新，避免表格 loading 闪烁）
  const loadPending = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await approvalApi.listPending(filterParams);
      setPending(res.data.data.items || []);
      setPendingTotal(res.data.data.total ?? res.data.data.items?.length ?? 0);
    } catch {} finally { if (!silent) setLoading(false); }
  };

  const loadHistory = async () => {
    try {
      const res = await approvalApi.listHistory(filterParams);
      setHistory(res.data.data.items || []);
    } catch {}
  };

  // silent=true 时不置 loading（用于轮询静默刷新，避免表格 loading 闪烁）
  const loadMySubmissions = async (silent = false) => {
    if (!silent) setLoading(true);
    try {
      const res = await approvalApi.listPending({ ...filterParams, scope: 'my_submissions' });
      setMySubmissions(res.data.data.items || []);
      setMySubmissionsTotal(res.data.data.total ?? res.data.data.items?.length ?? 0);
    } catch {} finally { if (!silent) setLoading(false); }
  };

  const loadStats = async () => {
    setStatsLoading(true);
    try {
      const res = await approvalApi.getStats();
      setStats(res.data.data);
    } catch {} finally { setStatsLoading(false); }
  };

  const exportHistoryCsv = () => {
    if (!history.length) { message.warning('暂无可导出的审批历史'); return; }
    const columns: { key: string; title: string }[] = [
      { key: 'id', title: '电子流ID' },
      { key: 'request_type', title: '审批类型' },
      { key: 'title', title: '标题' },
      { key: 'priority', title: '优先级' },
      { key: 'status', title: '状态' },
      { key: 'submitter_name', title: '提交人' },
      { key: 'created_at', title: '提交时间' },
      { key: 'completed_at', title: '完成时间' },
    ];
    const esc = (v: any) => {
      const s = String(v ?? '');
      return /[",\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
    };
    const rows = [
      columns.map(c => c.title).join(','),
      ...history.map(r => columns.map(c => esc((r as any)[c.key])).join(',')),
    ];
    const csv = '\uFEFF' + rows.join('\n');
    const blob = new Blob([csv], { type: 'text/csv;charset=utf-8;' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `审批历史_${new Date().toISOString().slice(0, 10)}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    message.success('审批历史已导出');
  };

  const loadStatsTrend = async () => {
    setTrendLoading(true);
    try {
      const res = await approvalApi.getStatsTrend({ days: 30 });
      setTrend(res.data.data);
    } catch {} finally { setTrendLoading(false); }
  };

  const loadNotifications = async () => {
    setNotifLoading(true);
    try {
      const res = await approvalApi.listNotifications({ page_size: 20 });
      setNotifications(res.data.data.items || []);
      setUnreadCount(res.data.data.unread_count || 0);
    } catch {} finally { setNotifLoading(false); }
  };

  const handleMarkNotifRead = async (id: string) => {
    try {
      await approvalApi.markNotificationRead(id);
      loadNotifications();
    } catch {}
  };

  const handleMarkAllRead = async () => {
    try {
      await approvalApi.markAllNotificationsRead();
      loadNotifications();
    } catch {}
  };

  const loadApproveDiff = async (req: ApprovalRequest) => {
    setApproveDiffData(null);
    setApproveDiffLoading(true);
    try {
      const versionsRes = await knowledgeApi.listVersions(req.knowledge_id);
      const versionsList = versionsRes.data.data.items || [];
      if (versionsList.length >= 2) {
        const current = versionsList[0];
        const prev = versionsList[1];
        const diffRes = await knowledgeApi.getDiff(req.knowledge_id, String(prev.version), String(current.version));
        setApproveDiffData(diffRes.data.data);
      }
    } catch {} finally { setApproveDiffLoading(false); }
  };

  const loadQaPairs = async (req: ApprovalRequest) => {
    setQaPairsList([]);
    setQaPairsLoading(true);
    try {
      const res = await approvalApi.listRequestQAPairs(req.id);
      setQaPairsList(res.data.data.items || []);
    } catch {} finally { setQaPairsLoading(false); }
  };

  const loadItemPreview = async (req: ApprovalRequest) => {
    setItemPreview(null);
    setItemLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      setItemPreview(res.data.data);
    } catch (err: any) {
      // 权限隔离：无权限用户预览接口返回 403，展示友好提示
      if (err?.response?.status === 403) message.error('无权限查看该审批内容，请联系管理员');
    } finally { setItemLoading(false); }
  };

  const loadQaDeletionPreview = async (req: ApprovalRequest) => {
    setQaDeletionPreview(null);
    setQaDeletionLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      const data = res.data.data;
      if (data && data.request_type === 'qa_deletion') {
        setQaDeletionPreview(data);
      }
    } catch {} finally { setQaDeletionLoading(false); }
  };

  const handlePreviewFile = async (req: ApprovalRequest) => {
    setPreviewModalOpen(true);
    setPreviewItem(null);
    setQaDeletionPreview(null);
    setPreviewLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      const data = res.data.data;
      if (data && (data.request_type === 'qa_deletion' || data.request_type === 'qa_pairs')) {
        setQaDeletionPreview(data);
      } else {
        setPreviewItem(data);
      }
    } catch (err: any) {
      // 权限隔离：无权限用户预览接口返回 403，展示友好提示
      if (err?.response?.status === 403) message.error('无权限查看该审批内容，请联系管理员');
    } finally { setPreviewLoading(false); }
  };

  const handleAction = (record: ApprovalRequest, action: 'approve' | 'reject') => {
    setCurrentId(record.id);
    setCurrentRequest(record);
    setCurrentAction(action);
    setComment('');
    setApproveDiffData(null);
    setQaPairsList([]);
    setItemPreview(null);
    setQaDeletionPreview(null);
    setModalOpen(true);
    if (record.request_type === 'qa_pairs') {
      loadQaPairs(record);
    } else if (record.request_type === 'qa_deletion') {
      loadQaDeletionPreview(record);
    } else if (record.request_type === 'document_access') {
      // document_access: also load item preview for document content
      loadItemPreview(record);
    } else {
      loadItemPreview(record);
      loadApproveDiff(record);
    }
  };

  const handleHistoryDetail = (record: ApprovalRequest) => {
    setCurrentRequest(record);
    setCurrentAction(null);
    setHistoryDetailOpen(true);
    setApproveDiffData(null);
    setQaPairsList([]);
    setItemPreview(null);
    setQaDeletionPreview(null);
    if (record.request_type === 'qa_pairs') {
      loadQaPairs(record);
    } else if (record.request_type === 'qa_deletion') {
      loadQaDeletionPreview(record);
    } else if (record.request_type !== 'document_access') {
      loadItemPreview(record);
      loadApproveDiff(record);
    } else {
      loadItemPreview(record);
    }
  };

  const handleWithdraw = (record: ApprovalRequest) => {
    Modal.confirm({
      title: '确认撤回',
      content: `确定要撤回审批电子流 ${record.ticket_id || record.id} 吗？撤回后该审批将终止。`,
      okText: '确认撤回',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.withdraw(record.id);
          message.success('审批已撤回');
          loadPending();
          loadHistory();
          loadMySubmissions();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '撤回失败');
        }
      },
    });
  };

  // ===== 恢复已删除数据（SubTask 8.5：仅知识删除 / QA对删除审批历史） =====
  const handleRestoreDeletion = (record: ApprovalRequest) => {
    const isDeletion =
      record.request_type === 'knowledge_deletion' || record.request_type === 'qa_deletion';
    if (!isDeletion) return;
    Modal.confirm({
      title: '确认恢复',
      content:
        '该数据已删除，可在 30 天后悔期内恢复；超过 30 天将无法恢复，确认恢复？',
      okText: '确认恢复',
      okType: 'primary',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.restoreDeletion(record.id);
          message.success('恢复成功');
          loadHistory();
        } catch (err: any) {
          message.error(err?.response?.data?.detail || '恢复失败');
        }
      },
    });
  };

  // ===== 催单 =====
  const handleRemind = (record: ApprovalRequest) => {
    Modal.confirm({
      title: '催办',
      content: `确定要对审批电子流 ${record.ticket_id || record.id} 发起催单吗？将通知当前审批人。`,
      okText: '确认催单',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.remind(record.id);
          message.success('已催办');
          loadMySubmissions();
          loadPending();
          loadHistory();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '催单失败');
        }
      },
    });
  };

  // ===== 知识条目解析失败重试 =====
  // 审批已通过但条目向量化解析失败时，重新派发解析/向量化
  const handleRetryReprocess = async (record: ApprovalRequest) => {
    try {
      await knowledgeApi.reprocessItem(record.knowledge_id);
      message.success('已重新提交解析，完成后将自动更新状态');
      loadData(activeTab);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重试失败');
    }
  };

  // ===== 被驳回电子流重新提交 =====
  // 复用同一审批请求，重置回待审批重新走审批；如需修改内容，提交人可先到知识页面修改后再点「重新提交」
  const handleResubmit = (record: ApprovalRequest) => {
    Modal.confirm({
      title: '重新提交审批',
      content: `确定要重新提交被驳回的电子流 ${record.ticket_id || record.id} 吗？将重置回待审批并再次进入审批流程。如需修改内容，请先在知识页面完成修改后再重新提交。`,
      okText: '直接提交',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.resubmit(record.id);
          message.success('审批已重新提交');
          loadPending();
          loadHistory();
          loadMySubmissions();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '重新提交失败');
        }
      },
    });
  };

  // ===== 解析中条目静默轮询 =====
  // 当前激活 tab 的列表是否存在「等待向量化推进」的知识条目（解析中）
  const hasWaitingItem = useMemo(() => {
    const list = activeTab === 'pending' ? pending : activeTab === 'my_submissions' ? mySubmissions : activeTab === 'history' ? history : [];
    return list.some((r) => r.request_type === 'knowledge_item' && ['pending', 'parsed'].includes(r.item_status || ''));
  }, [activeTab, pending, mySubmissions, history]);

  // 存在解析中条目时每 5 秒静默刷新当前 tab（不置 loading）；不存在时停止轮询
  useEffect(() => {
    if (!hasWaitingItem) return;
    const timer = window.setInterval(() => {
      if (activeTab === 'pending') loadPending(true);
      else if (activeTab === 'my_submissions') loadMySubmissions(true);
      else if (activeTab === 'history') loadHistory();
    }, 5000);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activeTab, hasWaitingItem, filterParams]);

  // ===== 审批流配置 =====
  const loadWorkflows = async () => {
    setWorkflowsLoading(true);
    try {
      const res = await approvalApi.listWorkflows();
      setWorkflows(res.data.data || []);
    } catch { message.error('加载审批流失败'); }
    finally { setWorkflowsLoading(false); }
  };

  // 加载三种审批人范围的候选审批人并缓存（一次并发请求，切换范围时直接取缓存）
  const loadApproverCandidates = async () => {
    const scopes: ('kb_admin' | 'dept_leader' | 'any')[] = ['kb_admin', 'dept_leader', 'any'];
    const entries: [string, { label: string; value: string }[]][] = await Promise.all(scopes.map(async (scope) => {
      try {
        const res = await approvalApi.listWorkflowApproverCandidates({ scope });
        const items: any[] = res.data?.data?.items || [];
        const opts = items.map((u) => ({
          label: `${u.name || u.display_name || u.username || u.id}（${u.employee_no || u.id}）${u.department ? ` · ${u.department}` : ''}`,
          value: u.id,
        }));
        return [scope, opts] as [string, { label: string; value: string }[]];
      } catch {
        return [scope, []] as [string, { label: string; value: string }[]];
      }
    }));
    setApproverCandidates(Object.fromEntries(entries));
  };

  const openWfConfig = async () => {
    setWfConfigOpen(true);
    await loadWorkflows();
    loadApproverCandidates();
    try {
      const res = await adminApi.getSimpleUsers({ limit: 100 });
      const users: any[] = res.data?.data || [];
      setUserOptions(users.map((u) => ({
        label: `${u.display_name || u.username}（${u.employee_no || u.username}）`,
        value: u.id,
      })));
    } catch { /* 用户选项加载失败不影响流程列表 */ }
  };

  const openWfCreate = () => {
    setEditingWf(null);
    setWfName('');
    setWfSteps([{ name: '', type: 'manual', approver_ids: [], role: '', approver_scope: 'any' }]);
    setWfFormOpen(true);
  };

  const openWfEdit = (wf: any) => {
    setEditingWf(wf);
    setWfName(wf.name || '');
    setWfSteps((wf.steps || []).map((s: any) => ({
      name: s.name || '',
      type: s.type === 'auto' ? 'auto' : 'manual',
      approver_ids: s.approver_ids || [],
      role: s.role || '',
      approver_scope: s.approver_scope || 'any',
    })));
    if ((wf.steps || []).length === 0) setWfSteps([{ name: '', type: 'manual', approver_ids: [], role: '', approver_scope: 'any' }]);
    setWfFormOpen(true);
  };

  const updateStep = (idx: number, patch: Partial<{ name: string; type: 'manual' | 'auto'; approver_ids: string[]; role: string; approver_scope: 'kb_admin' | 'dept_leader' | 'any' }>) => {
    setWfSteps((prev) => prev.map((s, i) => (i === idx ? { ...s, ...patch } : s)));
  };

  // 步骤「审批人」选项：按该步骤的审批人范围取候选（缓存未命中回退全量用户），
  // 并合并已选但不在候选中的用户，保证编辑已有流程时 approver_ids 能正确回显
  const approverOptionsFor = (scope: string, selectedIds: string[]) => {
    const base = approverCandidates[scope] || (scope === 'any' ? userOptions : []);
    const have = new Set(base.map((o) => o.value));
    const extra = selectedIds
      .filter((id) => !have.has(id))
      .map((id) => userOptions.find((u) => u.value === id) || { label: id, value: id });
    return [...base, ...extra];
  };

  const saveWorkflow = async () => {
    if (!wfName.trim()) { message.warning('请填写流程名称'); return; }
    if (wfSteps.some((s) => !s.name.trim())) { message.warning('每个步骤都需要填写名称'); return; }
    for (const s of wfSteps) {
      if (s.type === 'manual' && s.approver_ids.length === 0 && !s.role.trim()) {
        message.warning(`步骤「${s.name}」需选择审批人或填写角色`);
        return;
      }
    }
    const payload = {
      name: wfName.trim(),
      steps: wfSteps.map((s) => ({
        name: s.name.trim(),
        type: s.type,
        approver_ids: s.type === 'manual' ? (s.role.trim() ? undefined : s.approver_ids) : undefined,
        role: s.type === 'manual' ? s.role.trim() || undefined : undefined,
        approver_scope: s.type === 'manual' ? (s.approver_scope || 'any') : undefined,
      })),
    };
    setWfSaving(true);
    try {
      if (editingWf) {
        await approvalApi.updateWorkflow(editingWf.id, payload);
      } else {
        await approvalApi.createWorkflow(payload);
      }
      message.success(editingWf ? '流程已更新' : '流程已创建');
      setWfFormOpen(false);
      loadWorkflows();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally { setWfSaving(false); }
  };

  const handleDeleteWorkflow = (wf: any) => {
    Modal.confirm({
      title: '确认停用/删除流程',
      content: `确定要停用并删除审批流程「${wf.name}」吗？`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          const res = await approvalApi.deleteWorkflow(wf.id);
          const d = res.data?.data;
          if (d?.status === 'disabled' && d?.id) {
            message.info('流程已停用（关联数据保留）');
          } else {
            message.info('流程已删除');
          }
          loadWorkflows();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '删除失败');
        }
      },
    });
  };

  // ===== 新建审批单：自助上传文档发起审批 =====
  const openCreateRequestModal = async () => {
    setReqKbId(null);
    setReqTitle('');
    setReqClassification('internal');
    setReqOwnerGroup(null);
    setReqFile(null);
    setReqNote('');
    setCreateReqOpen(true);
    try {
      // 知识库列表 + 责任岗（维护责任人组）列表：机密/绝密上传时责任岗必填
      const [basesRes, groupsRes] = await Promise.all([
        knowledgeApi.listBases(),
        knowledgeApi.listGroups(),
      ]);
      setReqBases(basesRes.data.data.items || []);
      setReqGroups(groupsRes.data?.data?.items ?? []);
    } catch {
      message.error('加载知识库/责任岗失败，请重试');
    }
  };

  const handleCreateRequest = async () => {
    if (!reqKbId) { message.warning('请选择目标知识库'); return; }
    if (!reqFile) { message.warning('请选择要上传的文档'); return; }
    // M8: 机密/绝密文档必须指定责任岗（维护责任人组），与上传接口契约一致
    if ((reqClassification === 'confidential' || reqClassification === 'secret') && !reqOwnerGroup) {
      message.warning('机密/绝密文档必须指定责任岗（维护责任人组）');
      return;
    }
    let uploadFile = reqFile;
    // 标题：后端以文件名作为条目标题，填写标题则重命名文件（保留扩展名）
    const title = reqTitle.trim();
    if (title) {
      const dot = reqFile.name.lastIndexOf('.');
      const ext = dot > 0 ? reqFile.name.slice(dot) : '';
      uploadFile = new File([reqFile], `${title}${ext}`, { type: reqFile.type });
    }
    setReqSubmitting(true);
    try {
      await knowledgeApi.uploadDocument(reqKbId, uploadFile, reqClassification, undefined, reqOwnerGroup || undefined, reqNote.trim() || undefined);
      message.success('审批单已提交，可在「我的申请」中查看进度');
      setCreateReqOpen(false);
      loadPending();
      loadHistory();
      loadMySubmissions();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '提交失败，请稍后重试');
    } finally {
      setReqSubmitting(false);
    }
  };

  // 密级选项：按所选知识库密级上限过滤（超过上限的选项禁用）
  const reqClassificationOptions = useMemo(() => {
    const kb = reqBases.find((b) => b.id === reqKbId);
    const maxLevel = CLASSIFICATION_LEVELS[kb?.max_classification || 'internal'] ?? 1;
    return (Object.keys(CLASSIFICATION_LABELS) as KnowledgeClassification[]).map((v) => ({
      value: v,
      label: CLASSIFICATION_LABELS[v],
      disabled: (CLASSIFICATION_LEVELS[v] ?? 1) > maxLevel,
    }));
  }, [reqBases, reqKbId]);

  const confirmAction = async () => {
    if (!currentId || !currentAction) return;
    try {
      if (currentAction === 'approve') {
        await approvalApi.approve(currentId, comment);
        message.success('审批已通过');
      } else {
        await approvalApi.reject(currentId, comment);
        message.success('审批已驳回');
      }
      try {
        analyticsApi.trackEvent({ event_type: 'approval_action', event_data: { request_id: currentId, action: currentAction } });
      } catch {}
      setModalOpen(false);
      loadPending();
      loadHistory();
      loadMySubmissions();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };

  const stepsItems = useMemo(() => {
    if (!currentRequest) return [];
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) return [{ title: '审批' }];
    return ws.map((s: any) => {
      let description: React.ReactNode = '';
      const approvers: any[] = s.approvers || [];
      if (approvers.length > 0) {
        // 有工号显示「姓名（工号）」，无工号只显示姓名；成员较多时截断 + hover 看全
        const labelOf = (a: any) => (a.employee_no ? `${a.name}（${a.employee_no}）` : `${a.name}`);
        const shown = approvers.slice(0, 3);
        const restCount = approvers.length - shown.length;
        description = (
          <span>
            审批人：{shown.map(labelOf).join('、')}
            {restCount > 0 && (
              <Tooltip title={approvers.map(labelOf).join('、')}>
                <span style={{ color: 'var(--accent-primary, #1677ff)', cursor: 'default' }}>
                  {' '}等 {approvers.length} 人（+{restCount}）
                </span>
              </Tooltip>
            )}
          </span>
        );
      } else if (s.role) {
        description = `按角色 ${s.role}`;
      } else if (s.type === 'auto') {
        description = '系统自动审核';
      }
      return { title: s?.name || '审批步骤', description };
    });
  }, [currentRequest]);

  const currentStepIndex = useMemo(() => {
    if (!currentRequest) return 0;
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) return 0;
    return Math.min(currentRequest.current_step, ws.length - 1);
  }, [currentRequest]);

  const typeOptions = [
    { label: '全部类型', value: undefined },
    { label: '知识条目', value: 'knowledge_item' },
    { label: 'QA对批量', value: 'qa_pairs' },
    { label: 'QA对删除', value: 'qa_deletion' },
    { label: '文档访问', value: 'document_access' },
    { label: '知识条目删除', value: 'knowledge_deletion' },
  ];

  // 审批类型展示名 / 条形图配色（对齐设计稿水平条形图）
  const REQUEST_TYPE_LABELS: Record<string, string> = {
    knowledge_item: '知识条目',
    knowledge_deletion: '知识条目删除',
    qa_pairs: 'QA对批量',
    qa_deletion: 'QA对删除',
    document_access: '文档访问',
  };
  const REQUEST_TYPE_COLORS = ['#2D3B5E', '#2D6A6A', '#B7791F', '#2D4A7E', '#8E8E9E', '#6B5B95', '#C2680A'];

  // 构造较上月 delta（null → 无环比；0 → 持平；其余 → 箭头+文本）
  const mkDelta = (v: number | null | undefined, unit: string, goodWhenDown = false) => {
    if (v == null) return { deltaText: null as string | null, deltaIcon: undefined as 'up' | 'down' | undefined, deltaGood: undefined as boolean | undefined };
    if (v === 0) return { deltaText: '持平 较上月', deltaIcon: undefined, deltaGood: undefined };
    const up = v > 0;
    return {
      deltaText: `${up ? '+' : ''}${v}${unit} 较上月`,
      deltaIcon: up ? 'up' as const : 'down' as const,
      deltaGood: goodWhenDown ? !up : up,
    };
  };

  // 内联统计：今日已审 / 本周已审（优先用后端按 completed_at 统计的指标，本地按完成时间兜底）
  const reviewStats = useMemo(() => {
    if (stats && typeof stats.today_reviewed === 'number' && typeof stats.week_reviewed === 'number') {
      return { today: stats.today_reviewed, week: stats.week_reviewed };
    }
    const now = new Date();
    const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
    // 本周一
    const day = now.getDay() || 7;
    const startOfWeek = new Date(now.getFullYear(), now.getMonth(), now.getDate() - (day - 1)).getTime();
    let today = 0, week = 0;
    const decided = history.filter((r) => r.status === 'approved' || r.status === 'rejected');
    decided.forEach((r) => {
      const t = new Date(r.completed_at || r.created_at).getTime();
      if (t >= startOfToday) today += 1;
      if (t >= startOfWeek) week += 1;
    });
    return { today, week };
  }, [history, stats]);

  // 本月审批类型分布（优先 trend.by_type，兜底 stats.type_counts）
  const byTypeList = useMemo(() => {
    if (trend?.by_type?.length) return trend.by_type;
    const tc = stats?.type_counts || {};
    const total = Object.values(tc).reduce((a, b) => a + (b || 0), 0) || 1;
    return Object.entries(tc).map(([type, count]) => ({
      type,
      count: count as number,
      pct: Math.round(((count as number) * 100 / total) * 10) / 10,
    }));
  }, [trend, stats]);

  // 近 30 天审批趋势：提交数 / 完成数 双折线数据
  const trendSeries = useMemo(() => {
    if (!trend?.trend?.length) return [];
    return trend.trend.flatMap((d) => [
      { date: d.date, 指标: '提交数', value: d.created },
      { date: d.date, 指标: '完成数', value: d.completed },
    ]);
  }, [trend]);

  const quickOpinions = ['同意发布', '需修改后重新提交', '信息不完整，请补充'];

  /** 高保真紧凑统计卡（对齐设计稿 .kpi-stat：名称/图标 + 数值/单位 + 可选环比 delta） */
  const KpiStat: React.FC<{
    label: string;
    value: React.ReactNode;
    unit?: string;
    color: string;
    icon?: React.ReactNode;
    deltaPct?: number | null;
    deltaLabel?: string;
  }> = ({ label, value, unit, color, icon, deltaPct, deltaLabel }) => {
    const up = (deltaPct ?? 0) >= 0;
    return (
      <div style={{
        background: 'var(--bg-surface, #fff)',
        border: '1px solid var(--border-default, #e5e6eb)',
        borderRadius: 12,
        padding: '16px 20px',
        transition: 'box-shadow .2s, transform .2s',
      }}>
        <div style={{ fontSize: 12, color: 'var(--text-tertiary, #8c8c8c)', fontWeight: 500, marginBottom: 8, display: 'flex', alignItems: 'center', gap: 6 }}>
          {icon && <span style={{ color, fontSize: 14 }}>{icon}</span>}
          {label}
        </div>
        <div style={{ fontSize: 24, fontWeight: 600, color: 'var(--text-primary, #1f2329)', lineHeight: 1.2, fontVariantNumeric: 'tabular-nums' }}>
          {value}
          {unit && <span style={{ fontSize: 13, color: 'var(--text-tertiary, #8c8c8c)', fontWeight: 400, marginLeft: 2 }}> {unit}</span>}
        </div>
        {deltaPct != null && (
          <div style={{ fontSize: 12, fontWeight: 600, marginTop: 4, color: up ? 'var(--status-success, #52c41a)' : 'var(--status-error, #ff4d4f)', display: 'flex', alignItems: 'center', gap: 3 }}>
            {up ? <ArrowUpOutlined /> : <ArrowDownOutlined />}
            <span>{up ? '+' : ''}{deltaPct}%</span>
            <span style={{ fontWeight: 400, color: 'var(--text-tertiary, #8c8c8c)' }}>{deltaLabel ?? '较上月'}</span>
          </div>
        )}
      </div>
    );
  };

  // 高保真 stat-compact 指标卡片
  const statCards = [
    { label: '我的待办', value: pendingTotal, unit: '件', color: 'var(--status-info, #1677ff)', icon: <ClockCircleOutlined /> },
    { label: '今日已审', value: reviewStats.today, unit: '件', color: 'var(--status-success, #52c41a)', icon: <CheckCircleOutlined /> },
    { label: '本周已审', value: reviewStats.week, unit: '件', color: 'var(--status-warning, #13c2c2)', icon: <CalendarOutlined /> },
    { label: '平均耗时', value: stats?.avg_processing_hours != null ? `${stats.avg_processing_hours}` : '—', unit: stats?.avg_processing_hours != null ? 'h' : '', color: 'var(--status-error, #722ed1)', icon: <FieldTimeOutlined /> },
  ];
  const inlineStats = (
    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 16, marginBottom: 20 }}>
      {statCards.map((s) => (
        <KpiStat key={s.label} label={s.label} value={s.value} unit={s.unit} color={s.color} icon={s.icon} />
      ))}
    </div>
  );

  /** 设计稿 .stat-card：指标名 + 大数值（含单位）+ 较上月环比 delta（箭头+文本，利好方向绿） */
  const StatCard: React.FC<{
    label: string;
    value: React.ReactNode;
    unit?: string;
    deltaText?: string | null;
    deltaIcon?: 'up' | 'down' | undefined;
    deltaGood?: boolean | undefined;
  }> = ({ label, value, unit, deltaText, deltaIcon, deltaGood }) => {
    const color = deltaGood == null ? 'var(--text-tertiary)' : deltaGood ? 'var(--status-success)' : 'var(--status-error)';
    return (
      <div className="stat-card">
        <div className="stat-card-label">{label}</div>
        <div className="stat-card-value">
          {value}
          {unit && <span className="stat-card-unit">{unit}</span>}
        </div>
        {deltaText != null && (
          <div className="stat-card-delta" style={{ color }}>
            {deltaIcon === 'up' && <ArrowUpOutlined />}
            {deltaIcon === 'down' && <ArrowDownOutlined />}
            {deltaText}
          </div>
        )}
      </div>
    );
  };

  const filterBar = (
    <Space wrap style={{ marginBottom: 16 }}>
      <Select
        placeholder="审批类型"
        allowClear
        style={{ width: 150 }}
        value={filterType}
        onChange={setFilterType}
        options={typeOptions}
      />
      <Input
        placeholder="搜索知识条目"
        allowClear
        style={{ width: 200 }}
        value={filterKeyword}
        onChange={(e) => setFilterKeyword(e.target.value)}
        onPressEnter={() => loadData(activeTab)}
      />
      <RangePicker
        value={filterDateRange}
        onChange={(dates) => setFilterDateRange(dates as [any, any] | null)}
      />
      {activeTab === 'pending' && (
        <Select
          placeholder="优先级"
          allowClear
          style={{ width: 130 }}
          value={filterPriority}
          onChange={setFilterPriority}
          options={[
            { value: 'high', label: '高优先级' },
            { value: 'medium', label: '中优先级' },
            { value: 'low', label: '低优先级' },
          ]}
        />
      )}
      {activeTab === 'my_submissions' && (
        <Select
          placeholder="状态"
          allowClear
          style={{ width: 150 }}
          value={filterStatus}
          onChange={setFilterStatus}
          options={[
            { value: 'pending', label: '待审批' },
            { value: 'approved', label: '已通过' },
            { value: 'rejected', label: '已驳回' },
            { value: 'withdrawn', label: '已撤回' },
          ]}
        />
      )}
      {activeTab === 'history' && (
        <Select
          placeholder="审批结果"
          allowClear
          style={{ width: 130 }}
          value={filterResult}
          onChange={setFilterResult}
          options={[
            { value: 'approved', label: '已通过' },
            { value: 'rejected', label: '已驳回' },
            { value: 'withdrawn', label: '已撤回' },
          ]}
        />
      )}
      {activeTab === 'history' && (
        <Button icon={<DownloadOutlined />} onClick={exportHistoryCsv}>导出 CSV</Button>
      )}
    </Space>
  );

  const notifContent = (
    <div style={{ width: 350, maxHeight: 400, overflow: 'auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <Text strong>通知</Text>
        {unreadCount > 0 && (
          <Button type="link" size="small" onClick={handleMarkAllRead}>全部已读</Button>
        )}
      </div>
      {notifLoading ? (
        <div style={{ textAlign: 'center', padding: 20 }}><Spin /></div>
      ) : notifications.length === 0 ? (
        <Empty description="暂无通知" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <List
          size="small"
          dataSource={notifications}
          renderItem={(n) => (
            <List.Item
              style={{ background: n.is_read ? 'transparent' : '#f0f5ff', cursor: 'pointer', padding: '8px 12px' }}
              onClick={() => !n.is_read && handleMarkNotifRead(n.id)}
            >
              <List.Item.Meta
                title={<Text style={{ fontSize: 13, fontWeight: n.is_read ? 'normal' : 'bold' }}>{n.title}</Text>}
                description={
                  <div>
                    <div style={{ fontSize: 12, color: '#666' }}>{n.content}</div>
                    <div style={{ fontSize: 11, color: '#999', marginTop: 2 }}>{fmtTime(n.created_at)}</div>
                  </div>
                }
              />
            </List.Item>
          )}
        />
      )}
    </div>
  );

  return (
    <div>
      {/* 顶部工具条：自助上传文档发起审批（新建审批单）+ 审批流配置（仅超管/管理员） */}
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 16, gap: 8 }}>
        {isWfAdmin && (
          <Button icon={<ToolOutlined />} onClick={openWfConfig}>审批流配置</Button>
        )}
        <Button type="primary" icon={<PlusOutlined />} onClick={openCreateRequestModal}>新建审批单</Button>
      </div>
      <Tabs activeKey={activeTab} onChange={setActiveTab}>
        <Tabs.TabPane tab={<span>我的待办{pendingTotal > 0 && <span className="tab-badge">{pendingTotal}</span>}</span>} key="pending">
          <Card>
            {inlineStats}
            {filterBar}
            <ApprovalTable dataSource={pending} loading={loading} showActions onAction={handleAction} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} onRetry={handleRetryReprocess} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab={<span>我的申请{mySubmissionsTotal > 0 && <span className="tab-badge">{mySubmissionsTotal}</span>}</span>} key="my_submissions">
          <Card>
            {filterBar}
            <ApprovalTable dataSource={mySubmissions} loading={loading} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} onRemind={handleRemind} onRetry={handleRetryReprocess} onResubmit={handleResubmit} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="审批历史" key="history">
          <div className="approval-table-card">
            <div className="history-filters">
              <div className="history-filter-group">
                <span className="history-filter-label">日期</span>
                <RangePicker
                  value={filterDateRange}
                  onChange={(dates) => setFilterDateRange(dates as [any, any] | null)}
                  size="small"
                  allowClear
                />
              </div>
              <div className="history-filter-group">
                <span className="history-filter-label">类型</span>
                <Select
                  placeholder="全部类型"
                  allowClear
                  style={{ width: 140 }}
                  value={filterType}
                  onChange={setFilterType}
                  options={typeOptions}
                />
              </div>
              <div className="history-filter-group">
                <span className="history-filter-label">结果</span>
                <Select
                  placeholder="全部结果"
                  allowClear
                  style={{ width: 120 }}
                  value={filterResult}
                  onChange={setFilterResult}
                  options={[
                    { value: 'approved', label: '通过' },
                    { value: 'rejected', label: '驳回' },
                    { value: 'withdrawn', label: '撤回' },
                  ]}
                />
              </div>
              <div className="search-box">
                <SearchOutlined />
                <Input
                  placeholder="搜索审批标题、申请人…"
                  allowClear
                  variant="borderless"
                  value={filterKeyword}
                  onChange={(e) => setFilterKeyword(e.target.value)}
                  onPressEnter={() => loadHistory()}
                />
              </div>
            </div>
            <div className="table-toolbar">
              <div className="table-count">共 <strong>{history.length}</strong> 条审批记录</div>
              <div className="table-toolbar-right">
                <Button className="filter-btn" icon={<DownloadOutlined />} onClick={exportHistoryCsv}>导出 CSV</Button>
              </div>
            </div>
            <ApprovalTable dataSource={history} onDetail={handleHistoryDetail} onWithdraw={handleWithdraw} onRowClick={handleHistoryDetail} onRetry={handleRetryReprocess} onRestore={handleRestoreDeletion} />
          </div>
        </Tabs.TabPane>
        <Tabs.TabPane tab="审批统计" key="stats">
          <Card loading={statsLoading || trendLoading}>
            {stats && (
              <>
                <div className="stat-strip" style={{ marginBottom: 20 }}>
                  <StatCard label="本月审批总数" value={trend?.month_total ?? stats.total_approved ?? 0} {...mkDelta(trend?.month_delta_pct, '%')} />
                  <StatCard label="通过率" value={trend?.pass_rate ?? 0} unit="%" {...mkDelta(trend?.pass_rate_delta, '%')} />
                  <StatCard
                    label="平均耗时"
                    value={trend?.avg_processing_hours != null ? trend.avg_processing_hours : stats.avg_processing_hours != null ? stats.avg_processing_hours : '—'}
                    unit={trend?.avg_processing_hours != null || stats.avg_processing_hours != null ? 'h' : ''}
                    {...mkDelta(trend?.avg_hours_delta, 'h', true)}
                  />
                  <StatCard label="驳回率" value={trend?.reject_rate ?? 0} unit="%" {...mkDelta(trend?.reject_rate_delta, '%', true)} />
                </div>
                <Card size="small" title="审批类型分布" style={{ marginBottom: 24 }}>
                  {byTypeList.length > 0 ? (
                    <div className="bar-chart">
                      {byTypeList.map((t, i) => (
                        <div className="bar-chart-row" key={t.type}>
                          <span className="bar-chart-label">{REQUEST_TYPE_LABELS[t.type] ?? t.type}</span>
                          <div className="bar-chart-track">
                            <div
                              className="bar-chart-fill"
                              style={{ width: `${Math.max(t.pct, 2)}%`, background: REQUEST_TYPE_COLORS[i % REQUEST_TYPE_COLORS.length] }}
                            />
                          </div>
                          <div className="bar-chart-value">
                            <span className="count">{t.count}</span>
                            <span className="pct">{t.pct}%</span>
                          </div>
                        </div>
                      ))}
                    </div>
                  ) : <Text type="secondary">暂无数据</Text>}
                </Card>
                <Card size="small" title="近 30 天审批趋势">
                  {trendLoading ? <Spin /> : trendSeries.some((d) => d.value > 0) ? (
                    <div className="trend-chart-wrap">
                      <div className="trend-legend">
                        <div className="trend-legend-item"><span className="trend-legend-dot" style={{ background: '#2D3B5E' }} />提交数</div>
                        <div className="trend-legend-item"><span className="trend-legend-dot" style={{ background: '#2D6A6A' }} />完成数</div>
                      </div>
                      <Line
                        data={trendSeries}
                        xField="date"
                        yField="value"
                        seriesField="指标"
                        height={300}
                        smooth
                        legend={false}
                        scale={{ color: { range: ['#2D3B5E', '#2D6A6A'] } }}
                        axis={{ y: { title: null, grid: true }, x: { title: null, tickCount: 6 } }}
                      />
                    </div>
                  ) : <Text type="secondary">暂无趋势数据</Text>}
                </Card>
              </>
            )}
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="租户申请" key="tenant_apps">
          <Card size="small">
            <TenantApplicationsPanel />
          </Card>
        </Tabs.TabPane>
      </Tabs>

      {/* 新建审批单：自助上传文档发起审批 */}
      <Modal
        title="新建审批单"
        open={createReqOpen}
        onCancel={() => { if (!reqSubmitting) setCreateReqOpen(false); }}
        width={640}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
        footer={
          <Space>
            <Button onClick={() => setCreateReqOpen(false)} disabled={reqSubmitting}>取消</Button>
            <Button type="primary" icon={<UploadOutlined />} onClick={handleCreateRequest} loading={reqSubmitting} disabled={!reqFile}>
              提交审批
            </Button>
          </Space>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>目标知识库 <span style={{ color: '#ff4d4f' }}>*</span></div>
            <Select
              placeholder="选择知识库"
              style={{ width: '100%' }}
              value={reqKbId ?? undefined}
              onChange={(val) => {
                setReqKbId(val);
                // 自动取该 KB 的 default_classification 作为默认密级
                const kb = reqBases.find((b) => b.id === val);
                setReqClassification(kb?.default_classification || 'internal');
                setReqOwnerGroup(null);
              }}
              options={reqBases.map((b) => ({ label: b.name, value: b.id }))}
            />
          </div>
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>标题</div>
            <Input
              placeholder="填写标题（不填则使用文件名）"
              value={reqTitle}
              maxLength={200}
              onChange={(e) => setReqTitle(e.target.value)}
            />
          </div>
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>密级 <span style={{ color: '#ff4d4f' }}>*</span></div>
            <Select
              style={{ width: '100%' }}
              value={reqClassification}
              onChange={setReqClassification}
              options={reqClassificationOptions}
            />
            <div style={{ marginTop: 6, fontSize: 12, color: '#999' }}>
              默认取目标知识库的默认密级；机密/绝密文档需指定责任岗，并走严格审批流程
            </div>
          </div>
          {/* M8: 责任岗（维护责任人组）——机密/绝密必填 */}
          {(reqClassification === 'confidential' || reqClassification === 'secret') && (
            <div>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>责任岗（维护责任人组） <span style={{ color: '#ff4d4f' }}>*</span></div>
              <Select
                placeholder="选择责任岗"
                style={{ width: '100%' }}
                value={reqOwnerGroup ?? undefined}
                onChange={setReqOwnerGroup}
                options={reqGroups.map((g) => ({ label: g.name, value: g.id }))}
              />
            </div>
          )}
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>文档 <span style={{ color: '#ff4d4f' }}>*</span></div>
            <Upload.Dragger
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt"
              maxCount={1}
              disabled={reqSubmitting}
              beforeUpload={(file) => { setReqFile(file); return false; }}
              onRemove={() => setReqFile(null)}
              fileList={reqFile ? [{ uid: '0', name: reqFile.name, size: reqFile.size }] : []}
            >
              <p><InboxOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
              <p>点击或拖拽文件到此区域（仅支持 1 个文件）</p>
              <p style={{ color: '#999', fontSize: 12 }}>
                支持 TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS/PPTX/PPT
              </p>
            </Upload.Dragger>
          </div>
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
              说明 <span style={{ color: '#999', fontWeight: 400 }}>（可选）</span>
            </div>
            <Input.TextArea
              placeholder="填写补充说明（如文档用途、变更原因等），随审批单提交"
              value={reqNote}
              maxLength={500}
              rows={3}
              onChange={(e) => setReqNote(e.target.value)}
            />
          </div>
        </div>
      </Modal>

      <ApproveModal
        open={modalOpen}
        action={currentAction}
        request={currentRequest}
        comment={comment}
        onCommentChange={setComment}
        onOk={confirmAction}
        onCancel={() => setModalOpen(false)}
        diffData={approveDiffData}
        diffLoading={approveDiffLoading}
        stepsItems={stepsItems}
        currentStepIndex={currentStepIndex}
        qaPairs={qaPairsList}
        qaPairsLoading={qaPairsLoading}
        itemData={itemPreview}
        itemLoading={itemLoading}
        qaDeletionData={qaDeletionPreview}
        qaDeletionLoading={qaDeletionLoading}
        quickOpinions={quickOpinions}
        onSuccess={() => {
          setModalOpen(false);
          loadPending();
          loadHistory();
          loadMySubmissions();
        }}
      />

      {/* History detail modal (read-only) */}
      <ApproveModal
        open={historyDetailOpen}
        action={null}
        request={currentRequest}
        comment=""
        onCommentChange={() => {}}
        onOk={() => setHistoryDetailOpen(false)}
        onCancel={() => setHistoryDetailOpen(false)}
        diffData={approveDiffData}
        diffLoading={approveDiffLoading}
        stepsItems={stepsItems}
        currentStepIndex={currentStepIndex}
        qaPairs={qaPairsList}
        qaPairsLoading={qaPairsLoading}
        itemData={itemPreview}
        itemLoading={itemLoading}
        qaDeletionData={qaDeletionPreview}
        qaDeletionLoading={qaDeletionLoading}
        readOnly
      />

      <Modal
        title={qaDeletionPreview ? (qaDeletionPreview.request_type === 'qa_deletion' ? '待删除 QA 对预览' : '待审批 QA 对预览') : '文件预览'}
        open={previewModalOpen}
        onCancel={() => { setPreviewModalOpen(false); setPreviewItem(null); setQaDeletionPreview(null); }}
        footer={null}
        width={900}
        styles={{ body: { maxHeight: '75vh', overflow: 'auto' } }}
      >
        {previewLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}><Spin tip="加载中…" /></div>
        ) : qaDeletionPreview ? (
          <div>
            <div style={{ marginBottom: 16, padding: 12, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13, fontWeight: 500 }}>
                所属知识条目（仅供参考，不会被删除）：
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <span style={{ fontWeight: 500 }}>{qaDeletionPreview.knowledge_item.title}</span>
                {qaDeletionPreview.knowledge_item.file_type && <Tag>{qaDeletionPreview.knowledge_item.file_type}</Tag>}
                <Tag color="blue">v{qaDeletionPreview.knowledge_item.version}</Tag>
                {qaDeletionPreview.knowledge_item.kb_name && <Tag color="geekblue">{qaDeletionPreview.knowledge_item.kb_name}</Tag>}
              </div>
            </div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
              {qaDeletionPreview.request_type === 'qa_deletion' ? '待删除' : '待审批'} QA 对（共 {qaDeletionPreview.qa_count} 条）：
            </div>
            {qaDeletionPreview.qa_pairs.length > 0 ? (
              <div>
                {qaDeletionPreview.qa_pairs.map((qa, idx) => {
                  const isDeletion = qaDeletionPreview.request_type === 'qa_deletion';
                  return (
                    <div key={qa.id} style={{
                      marginBottom: 12, padding: 12,
                      background: isDeletion ? '#fffbe6' : '#f6ffed',
                      borderRadius: 4,
                      border: `1px solid ${isDeletion ? '#ffe58f' : '#b7eb8f'}`,
                    }}>
                      <div style={{ marginBottom: 4 }}>
                        <Tag color={isDeletion ? 'red' : 'green'}>{isDeletion ? '删除' : '审批'}</Tag>
                        <Text strong>Q{idx + 1}: {qa.question}</Text>
                      </div>
                      <div style={{ color: '#666', fontSize: 13, whiteSpace: 'pre-wrap' }}>
                        <Text type="secondary">A:</Text> {qa.answer}
                      </div>
                      <div style={{ marginTop: 4, fontSize: 11, color: '#999' }}>
                        类型: {qa.qa_type || '-'} · 质量分: {qa.quality_score?.toFixed(2) ?? '-'} · 创建: {fmtTime(qa.created_at)}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ color: '#999', padding: 16, background: '#fafafa', borderRadius: 4 }}>
                暂无{qaDeletionPreview.request_type === 'qa_deletion' ? '待删除' : '待审批'}的 QA 对
              </div>
            )}
          </div>
        ) : previewItem ? (
          <div>
            <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <span style={{ fontWeight: 500 }}>{previewItem.title}</span>
              {previewItem.file_type && <Tag>{previewItem.file_type}</Tag>}
              <Tag color="blue">v{previewItem.version}</Tag>
              {previewItem.file_size && <span style={{ color: '#999', fontSize: 12 }}>({(previewItem.file_size / 1024).toFixed(1)} KB)</span>}
            </div>
            {previewItem.file_url ? (
              <FilePreview fileUrl={previewItem.file_url} fileType={previewItem.file_type} fileName={previewItem.title} content={previewItem.content} />
            ) : (
              <div style={{ padding: 16, background: '#fafafa', borderRadius: 4 }}>
                <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{previewItem.content || '(无内容)'}</Paragraph>
              </div>
            )}
          </div>
        ) : (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无内容</div>
        )}
      </Modal>

      {/* 审批流配置（仅超管/管理员） */}
      <Modal
        title="审批流配置"
        open={wfConfigOpen}
        onCancel={() => setWfConfigOpen(false)}
        width={720}
        footer={null}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
      >
        <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 12 }}>
          <Button type="primary" icon={<PlusOutlined />} onClick={openWfCreate}>新建流程</Button>
        </div>
        <Table
          rowKey="id"
          loading={workflowsLoading}
          dataSource={workflows}
          pagination={false}
          columns={[
            { title: '名称', dataIndex: 'name', key: 'name' },
            { title: '步骤数', key: 'steps', width: 90,
              render: (_: any, r: any) => (r.steps || []).length },
            { title: '状态', dataIndex: 'status', key: 'status', width: 90,
              render: (s: string) => <Tag color={s === 'active' ? 'success' : 'default'}>{s === 'active' ? '启用' : (s || '启用')}</Tag> },
            { title: '操作', key: 'actions', width: 160,
              render: (_: any, r: any) => (
                <Space>
                  <Button size="small" type="link" icon={<FormOutlined />} onClick={() => openWfEdit(r)}>编辑</Button>
                  {r.status === 'active' ? (
                    <Button size="small" type="link" danger icon={<DeleteOutlined />} onClick={() => handleDeleteWorkflow(r)}>停用</Button>
                  ) : (
                    <Button size="small" type="link" danger icon={<DeleteOutlined />} onClick={() => handleDeleteWorkflow(r)}>删除</Button>
                  )}
                </Space>
              ) },
          ]}
        />
      </Modal>

      {/* 新建/编辑审批流 */}
      <Modal
        title={editingWf ? '编辑审批流' : '新建审批流'}
        open={wfFormOpen}
        onCancel={() => { if (!wfSaving) setWfFormOpen(false); }}
        width={720}
        okText={editingWf ? '保存' : '创建'}
        okButtonProps={{ loading: wfSaving }}
        onOk={saveWorkflow}
      >
        <div style={{ marginBottom: 16 }}>
          <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>流程名称 <span style={{ color: '#ff4d4f' }}>*</span></div>
          <Input placeholder="如：机密文档发布审批" value={wfName} onChange={(e) => setWfName(e.target.value)} maxLength={100} />
        </div>
        <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>审批步骤</div>
        {wfSteps.map((s, idx) => (
          <div key={idx} style={{ padding: 12, border: '1px solid #f0f0f0', borderRadius: 6, marginBottom: 12, background: '#fafafa' }}>
            <Space style={{ width: '100%', justifyContent: 'space-between', marginBottom: 8 }} align="center">
              <Text strong>步骤 {idx + 1}</Text>
              {wfSteps.length > 1 && (
                <Button size="small" type="text" danger icon={<DeleteOutlined />} onClick={() => setWfSteps((prev) => prev.filter((_, i) => i !== idx))}>删除</Button>
              )}
            </Space>
            <div style={{ display: 'flex', gap: 8, marginBottom: 8 }}>
              <Input
                placeholder="步骤名称（如：主管审批）"
                value={s.name}
                style={{ flex: 1 }}
                onChange={(e) => updateStep(idx, { name: e.target.value })}
              />
              <Select
                style={{ width: 120 }}
                value={s.type}
                onChange={(v) => updateStep(idx, { type: v })}
                options={[
                  { value: 'manual', label: '人工审批' },
                  { value: 'auto', label: '自动审批' },
                ]}
              />
            </div>
            {s.type === 'manual' && (
              <>
                <div style={{ marginBottom: 4, color: '#666', fontSize: 12 }}>
                  审批人范围
                  <span style={{ marginLeft: 6, color: '#999' }}>（可选项随范围变化，切换会清空已选）</span>
                </div>
                <Select
                  style={{ width: '100%', marginBottom: 8 }}
                  value={s.approver_scope || 'any'}
                  onChange={(v) => {
                    // 切换范围后候选列表变化：清空已选，避免残留范围外审批人被服务端拒绝
                    updateStep(idx, { approver_scope: v, approver_ids: [] });
                  }}
                  options={[
                    { value: 'kb_admin', label: '知识库管理员及以上' },
                    { value: 'dept_leader', label: '部门主管' },
                    { value: 'any', label: '不限' },
                  ]}
                />
                <div style={{ marginBottom: 4, color: '#666', fontSize: 12 }}>审批人</div>
                <Select
                  mode="multiple"
                  allowClear
                  style={{ width: '100%', marginBottom: 8 }}
                  placeholder="选择审批人（可多选）"
                  value={s.approver_ids}
                  onChange={(v) => updateStep(idx, { approver_ids: v as string[] })}
                  options={approverOptionsFor(s.approver_scope || 'any', s.approver_ids)}
                />
                <Input
                  placeholder="或填写审批角色（与审批人二选一）"
                  value={s.role}
                  onChange={(e) => updateStep(idx, { role: e.target.value })}
                  maxLength={50}
                />
              </>
            )}
            {s.type === 'auto' && (
              <Text type="secondary" style={{ fontSize: 12 }}>系统自动审核，无需指定审批人</Text>
            )}
          </div>
        ))}
        <Button block type="dashed" icon={<PlusOutlined />} onClick={() => setWfSteps((prev) => [...prev, { name: '', type: 'manual', approver_ids: [], role: '', approver_scope: 'any' }])}>
          添加步骤
        </Button>
      </Modal>
    </div>
  );
}
