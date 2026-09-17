'use client';
import React, { useState, useEffect, useMemo } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';
import { Card, Button, Modal, Form, Input, InputNumber, Upload, Select, Tag, Space, message, Tabs, Drawer, Switch, Progress, Alert, DatePicker, Table } from 'antd';
import { PlusOutlined, UploadOutlined, SearchOutlined, DeleteOutlined, EditOutlined, HistoryOutlined, ExclamationCircleOutlined, SettingOutlined, InboxOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { knowledgeApi, analyticsApi, approvalApi, API_BASE, adminApi } from '@/services/api';
import { KnowledgeBase, KnowledgeItem, KnowledgeVersion, VersionDiff, KnowledgeGroup, CLASSIFICATION_LABELS, CLASSIFICATION_CARD_COLORS } from '@/types';
import { toBeijingDayjs } from '@/lib/time';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import KnowledgeTable from '@/components/knowledge/KnowledgeTable';
import VersionDrawer from '@/components/knowledge/VersionDrawer';
import KbManageDrawer from '@/components/knowledge/KbManageDrawer';
import UserMultiSelect from '@/components/common/UserMultiSelect';
import QAPairsTab from './qa-pairs-tab';

const CATEGORY_LABELS: Record<string, string> = {
  sop: '标准作业程序 (SOP)',
  technical_spec: '技术规格书',
  regulation: '法规标准',
  general: '通用知识',
};

// M1: 密级级别映射（public=0 < internal=1 < confidential=2 < secret=3）
const CLASSIFICATION_LEVELS: Record<string, number> = {
  public: 0,
  internal: 1,
  confidential: 2,
  secret: 3,
};

export default function KnowledgePage() {
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [selectedBase, setSelectedBase] = useState<string | null>(null);
  const [searchKeyword, setSearchKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState<string | null>(null);
  const [baseSearchKeyword, setBaseSearchKeyword] = useState('');
  // 所属部门：部门列表（表单/筛选可选）+ 列表按部门筛选值（空字符串表示全部）
  const [departments, setDepartments] = useState<any[]>([]);
  const [deptFilter, setDeptFilter] = useState<string>('');
  const [form] = Form.useForm();
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<KnowledgeItem | null>(null);
  const [editForm] = Form.useForm();
  // Task 13.6: 版本历史抽屉相关状态
  const [versionDrawerOpen, setVersionDrawerOpen] = useState(false);
  const [versionItem, setVersionItem] = useState<KnowledgeItem | null>(null);
  const [versions, setVersions] = useState<KnowledgeVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [diffModalOpen, setDiffModalOpen] = useState(false);
  const [diffData, setDiffData] = useState<VersionDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffTitle, setDiffTitle] = useState('');
  // 模块 A/A+B: 上传文档（含批量，收敛到同一入口）密级选择 + KB 管理抽屉
  const [uploadClassification, setUploadClassification] = useState<string>('internal');
  const [uploadOwnerGroup, setUploadOwnerGroup] = useState<string | null>(null);
  const [uploadAutoApprove, setUploadAutoApprove] = useState(false);
  const [uploadFileList, setUploadFileList] = useState<File[]>([]);
  const [uploading, setUploading] = useState(false);
  // P0-02: 上传时统一指定知识有效期（生效/失效，UTC 提交）
  const [uploadEffectiveAt, setUploadEffectiveAt] = useState<dayjs.Dayjs | null>(null);
  const [uploadExpireAt, setUploadExpireAt] = useState<dayjs.Dayjs | null>(null);
  const [uploadProgress, setUploadProgress] = useState<{ done: number; total: number; success: number; failed: number; errors: string[] }>({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
  const [kbManageOpen, setKbManageOpen] = useState(false);
  const [managingKb, setManagingKb] = useState<KnowledgeBase | null>(null);
  // B12: 驳回重新上传弹窗
  const [reuploadModalOpen, setReuploadModalOpen] = useState(false);
  const [reuploadItem, setReuploadItem] = useState<KnowledgeItem | null>(null);
  const [reuploadFile, setReuploadFile] = useState<File | null>(null);
  const [reuploadClassification, setReuploadClassification] = useState<string>('internal');
  // M8: 编辑授权申请弹窗（时长/原因）
  const [editRequestModalOpen, setEditRequestModalOpen] = useState(false);
  const [editRequestItem, setEditRequestItem] = useState<KnowledgeItem | null>(null);
  const [editRequestSubmitting, setEditRequestSubmitting] = useState(false);
  const [editRequestForm] = Form.useForm();
  // M8: 责任岗配置弹窗（维护责任人组）
  const [groupModalOpen, setGroupModalOpen] = useState(false);
  const [groups, setGroups] = useState<KnowledgeGroup[]>([]);
  const [groupLoading, setGroupLoading] = useState(false);
  const [groupName, setGroupName] = useState('');
  const [groupDesc, setGroupDesc] = useState('');
  const [groupKbIds, setGroupKbIds] = useState<string[]>([]);
  const [groupMemberIds, setGroupMemberIds] = useState<string[]>([]);
  const [groupSubmitting, setGroupSubmitting] = useState(false);
  // 编辑态：非空表示当前为编辑该责任岗，空表示新建
  const [editingGroup, setEditingGroup] = useState<KnowledgeGroup | null>(null);
  // 左侧知识库树实时统计：条目总数 + 每个知识库条目数（依据 list_items 的 total）
  const [totalItemCount, setTotalItemCount] = useState(0);
  const [baseItemCounts, setBaseItemCounts] = useState<Record<string, number>>({});
  const [reuploading, setReuploading] = useState(false);
  const router = useRouter();
  const searchParams = useSearchParams();

  // P0-12 主导航「QA 加工确认」深链：/knowledge?tab=qa 直达「知识问答对」页签
  const activeTab = (() => {
    const t = searchParams.get('tab');
    return t === 'qa' || t === 'bases' ? t : 'items';
  })();
  const handleTabChange = (key: string) => {
    const params = new URLSearchParams(searchParams.toString());
    if (key === 'items') params.delete('tab');
    else params.set('tab', key);
    router.push(`/knowledge${params.toString() ? '?' + params.toString() : ''}`);
  };

  useEffect(() => {
    loadBases();
    loadItems();
  }, []);

  // 部门列表（用于「所属部门」表单选项与列表按部门筛选）
  // 治理整改 Task 6：优先调轻量接口 /knowledge/departments（免 user:manage 高权限），
  // 失败回退 admin 接口；兼容 data 为数组或 {items} 两种返回；部门为空时下拉提示先建部门。
  useEffect(() => {
    const parseDepts = (data: any) => (Array.isArray(data) ? data : (data?.items || []));
    const loadFromAdmin = () =>
      adminApi.listDepartments()
        .then((res) => setDepartments(parseDepts(res.data?.data)))
        .catch(() => { /* 部门加载失败不影响知识库主流程 */ });
    knowledgeApi.listDepartments()
      .then((res) => setDepartments(parseDepts(res.data?.data)))
      .catch(loadFromAdmin);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // 实时统计：知识条目新增/删除后（items 变化）或知识库列表变化后，刷新左侧树的总数与每库条目数。
  // 轻量实现——按库请求 page_size=1 读取 list_items 返回的 total，避免拉取全部条目。
  const refreshCounts = async () => {
    if (!bases.length) return;
    try {
      const calls = [
        knowledgeApi.listItems({ page_size: 1 }),
        ...bases.map((b) => knowledgeApi.listItems({ kb_id: b.id, page_size: 1 })),
      ];
      const results = await Promise.all(calls);
      setTotalItemCount(results[0].data.data?.total ?? results[0].data.data?.items?.length ?? 0);
      setBaseItemCounts(
        Object.fromEntries(bases.map((b, i) => [b.id, results[i + 1].data.data?.total ?? results[i + 1].data.data?.items?.length ?? 0]))
      );
    } catch {}
  };
  useEffect(() => {
    if (bases.length) refreshCounts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [bases, items]);

  const loadBases = async (departmentId?: string) => {
    // 未显式传入时沿用当前筛选；空字符串表示「全部」
    const dept = departmentId !== undefined ? departmentId : deptFilter;
    try {
      const res = await knowledgeApi.listBases(dept ? { department_id: dept } : undefined);
      setBases(res.data.data.items || []);
    } catch {}
  };

  const [editBaseModalOpen, setEditBaseModalOpen] = useState(false);
  const [editingBase, setEditingBase] = useState<KnowledgeBase | null>(null);
  const [editBaseForm] = Form.useForm();

  const handleEditBase = (record: KnowledgeBase) => {
    setEditingBase(record);
    editBaseForm.setFieldsValue({
      name: record.name,
      description: record.description,
      category: record.category,
      chunk_strategy: record.chunk_strategy,
      // M1: 密级上限
      max_classification: record.max_classification || record.default_classification || 'internal',
      department_id: record.department_id ?? undefined,
    });
    setEditBaseModalOpen(true);
  };

  // M1: 密级选项按 KB 密级上限过滤（超过上限的选项禁用）
  const classificationOptionsWithin = (maxCls?: string) => {
    const maxLevel = CLASSIFICATION_LEVELS[maxCls || 'internal'] ?? 1;
    return Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({
      value: v,
      label,
      disabled: (CLASSIFICATION_LEVELS[v] ?? 1) > maxLevel,
    }));
  };

  const handleEditBaseSubmit = async () => {
    if (!editingBase) return;
    try {
      const values = await editBaseForm.validateFields();
      // 清空部门时统一传 null，便于后端解除分配
      await knowledgeApi.updateBase(editingBase.id, { ...values, department_id: values.department_id ?? null });
      message.success('更新成功');
      setEditBaseModalOpen(false);
      setEditingBase(null);
      loadBases();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleDeleteBase = (record: KnowledgeBase) => {
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除知识库"${record.name}"吗？该操作不可恢复。`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await knowledgeApi.deleteBase(record.id);
          message.success('删除成功');
          loadBases();
          loadItems();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '删除失败');
        }
      },
    });
  };

  const loadItems = async (kbId?: string) => {
    setLoading(true);
    try {
      const res = await knowledgeApi.listItems({ kb_id: kbId, page_size: 50 });
      setItems(res.data.data.items || []);
    } catch {} finally {
      setLoading(false);
    }
  };

  const handleCreateBase = async () => {
    try {
      const values = await form.validateFields();
      // 留空表示未分配，统一传 null
      await knowledgeApi.createBase({ ...values, department_id: values.department_id ?? null });
      message.success('知识库创建成功');
      setCreateModalOpen(false);
      form.resetFields();
      loadBases();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      } else if (err.errorFields) {
        // form validation error, ignore
      } else {
        message.error('操作失败');
      }
    }
  };

  // 打开上传文档弹窗（收敛单文件 + 批量到同一入口），默认选中当前知识库
  const openUploadModal = () => {
    setSelectedBase(selectedBase);
    setUploadFileList([]);
    setUploadProgress({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
    setUploadClassification(selectedBase ? (bases.find((b) => b.id === selectedBase)?.default_classification || 'internal') : 'internal');
    setUploadOwnerGroup(null);
    setUploadEffectiveAt(null);
    setUploadExpireAt(null);
    setUploadModalOpen(true);
    // M8: 预载责任岗列表（供密级条目选择维护责任人组）
    knowledgeApi.listGroups().then((resp) => setGroups(resp.data?.data?.items ?? [])).catch(() => {});
  };

  // P0-02: 将 antd DatePicker 的 dayjs 值转为后端可接受的 UTC ISO 字符串（null 表示清除限制）
  const toUtcIso = (v: dayjs.Dayjs | null | undefined): string | null => {
    if (!v) return null;
    return v.toISOString();
  };

  // 统一上传处理：单文件走单文件接口（保留覆盖/版本提示），多文件走批量接口（自动按 50 个/批分片）
  // M9: 智能分级建议展示（AUTO_CLASSIFY_ENABLED 时后端返回 classification_suggestion：
  //     含建议密级/置信度/原因；低置信度提示人工确认密级）
  const showClassificationSuggestion = (suggestion?: any) => {
    if (!suggestion || typeof suggestion !== 'object') return;
    const label = CLASSIFICATION_LABELS[suggestion.classification as keyof typeof CLASSIFICATION_LABELS] || suggestion.classification;
    const pct = Math.round((suggestion.confidence || 0) * 100);
    const reasons = (suggestion.reasons || []).join('；');
    if (suggestion.low_confidence) {
      message.warning(`建议密级置信度低（${pct}%），请人工确认密级（系统建议：${label}）。原因：${reasons}`);
    } else {
      message.info(`系统建议密级：${label}（置信度 ${pct}%）。原因：${reasons}`);
    }
  };

  const startUpload = async () => {
    if (!selectedBase) {
      message.warning('请先选择知识库');
      return;
    }
    if (uploadFileList.length === 0) {
      message.warning('请先选择文件');
      return;
    }
    setUploading(true);
    const lifecycle = { effective_at: toUtcIso(uploadEffectiveAt), expire_at: toUtcIso(uploadExpireAt) };
    // 是否存在失败文件：有失败时保留弹窗与失败明细，避免「选了 N 个只入库 M 个」被当成整体成功
    let hasFailure = false;
    // M8: 机密/绝密上传必须指定维护责任人组
    if ((uploadClassification === 'confidential' || uploadClassification === 'secret') && !uploadOwnerGroup) {
      message.warning('机密/绝密文档必须指定维护责任人组');
      setUploading(false);
      return;
    }
    if (uploadFileList.length === 1) {
      const file = uploadFileList[0];
      try {
        const res = await knowledgeApi.uploadDocument(selectedBase, file, uploadClassification, lifecycle, uploadOwnerGroup || undefined);
        const data = res.data?.data || {};
        if (data.is_overwrite) {
          message.success(`已覆盖同名文件并创建新版本 v${data.new_version}，正在异步解析`);
        } else {
          message.success('文档已上传，正在异步解析');
        }
        // M9: 智能分级建议展示（含置信度/原因；低置信度提示人工确认）
        showClassificationSuggestion(data.classification_suggestion);
        // 埋点：上传文档
        try {
          analyticsApi.trackEvent({ event_type: 'knowledge_upload', event_data: { base_id: selectedBase } });
        } catch {}
      } catch (err: any) {
        hasFailure = true;
        message.error(err.response?.data?.detail || '上传失败');
      }
    } else {
      const BATCH_SIZE = 50; // 后端限制单次最多 50 个文件
      const total = uploadFileList.length;
      const batches: File[][] = [];
      for (let i = 0; i < total; i += BATCH_SIZE) {
        batches.push(uploadFileList.slice(i, i + BATCH_SIZE));
      }
      let success = 0;
      let failed = 0;
      const errors: string[] = [];
      for (let i = 0; i < batches.length; i++) {
        const batch = batches[i];
        try {
          const res = await knowledgeApi.uploadDocumentsBatch(selectedBase, batch, {
            classification: uploadClassification,
            autoApprove: uploadAutoApprove,
            effective_at: lifecycle.effective_at,
            expire_at: lifecycle.expire_at,
            owner_group_id: uploadOwnerGroup || undefined,
          });
          const data = res.data?.data || {};
          // 后端返回 success_count / error_count 与 items[{status, error}]；
          // 逐项统计，不再用 `|| batch.length` 兜底（会把 0 成功误报为整批成功）
          const items: any[] = Array.isArray(data.items) ? data.items : [];
          const failedItems = items.filter((it) => it.status === 'error');
          success += typeof data.success_count === 'number' ? data.success_count : items.length - failedItems.length;
          failed += typeof data.error_count === 'number' ? data.error_count : failedItems.length;
          failedItems.forEach((it) =>
            errors.push(`${it.filename || '文件'}：${it.error || '上传失败'}`),
          );
        } catch (err: any) {
          failed += batch.length;
          errors.push(`第 ${i + 1} 批上传失败: ${err.response?.data?.detail || err.message}`);
        }
        setUploadProgress({ done: i + 1, total: batches.length, success, failed, errors });
      }
      hasFailure = failed > 0;
      if (failed === 0) {
        message.success(`批量上传完成：${success} 个文件已提交，正在异步解析`);
      } else if (success === 0) {
        message.error(`批量上传失败：${failed} 个文件上传失败，失败原因见弹窗`);
      } else {
        message.warning(`批量上传部分成功：成功 ${success} 个，失败 ${failed} 个，失败原因见弹窗`);
      }
    }
    // 刷新列表（入库条数以服务端为准）
    loadBases();
    loadItems(selectedBase);
    if (hasFailure) {
      // 有失败：保留弹窗与已选文件，展示失败明细，便于用户修正后重试
      setUploading(false);
      return;
    }
    // 全部成功：关闭弹窗并清空状态
    setUploadModalOpen(false);
    setUploadFileList([]);
    setUploadProgress({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
    setUploading(false);
  };

  const handleDeleteItem = async (id: string) => {
    try {
      await knowledgeApi.deleteItem(id);
      message.success('删除成功');
      loadItems();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '删除失败');
    }
  };

  const handleDownload = async (record: KnowledgeItem) => {
    try {
      const token = localStorage.getItem('access_token');
      const response = await fetch(`${API_BASE}/api/v1/knowledge/items/${record.id}/file`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (response.status === 403) {
        const errData = await response.json().catch(() => ({}));
        const detail = errData.detail;
        if (detail && typeof detail === 'object' && detail.need_approval) {
          Modal.confirm({
            title: '需要审批才能下载',
            content: `该文档密级为${CLASSIFICATION_LABELS[detail.classification as keyof typeof CLASSIFICATION_LABELS] || detail.classification}，需要发起访问审批才能下载。是否现在发起审批？`,
            okText: '发起审批',
            cancelText: '取消',
            onOk: async () => {
              try {
                await knowledgeApi.requestDocumentAccess(record.id, 'download');
                message.success('访问审批已发起，请等待审批通过后下载');
              } catch (err: any) {
                message.error(err.response?.data?.detail || '发起审批失败');
              }
            },
          });
          return;
        }
        message.error(detail?.message || (typeof detail === 'string' ? detail : '没有下载权限'));
        return;
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        const detail = errData.detail;
        const errMsg = typeof detail === 'string' ? detail : (detail?.message || `下载失败 (HTTP ${response.status})`);
        message.error(errMsg);
        return;
      }
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const fileName = record.title || record.id;
      const fileType = record.file_type || '';
      a.download = fileType ? `${fileName}.${fileType}` : fileName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      message.error('下载失败');
    }
  };

  // M8: 申请编辑授权（edit 访问审批，需填写原因与时长）
  const handleRequestEdit = (record: KnowledgeItem) => {
    setEditRequestItem(record);
    setEditRequestModalOpen(true);
  };

  const handleEditRequestSubmit = async () => {
    if (!editRequestItem) return;
    const values = await editRequestForm.validateFields();
    setEditRequestSubmitting(true);
    try {
      await knowledgeApi.requestDocumentAccess(editRequestItem.id, 'edit', {
        reason: values.reason,
        duration_days: values.duration_days,
      });
      message.success('编辑授权申请已发起，请等待审批通过');
      setEditRequestModalOpen(false);
      setEditRequestItem(null);
      editRequestForm.resetFields();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '发起编辑授权申请失败');
    } finally {
      setEditRequestSubmitting(false);
    }
  };

  // M8: 责任岗配置（列表加载 / 创建 / 编辑 / 删除）
  const loadGroups = async () => {
    setGroupLoading(true);
    try {
      const resp = await knowledgeApi.listGroups();
      setGroups(resp.data?.data?.items ?? []);
    } catch {
      message.error('加载责任岗失败');
    } finally {
      setGroupLoading(false);
    }
  };
  // 重置表单回新建态
  const resetGroupForm = () => {
    setEditingGroup(null);
    setGroupName('');
    setGroupDesc('');
    setGroupKbIds([]);
    setGroupMemberIds([]);
  };
  const openGroupModal = () => {
    resetGroupForm();
    setGroupModalOpen(true);
    loadGroups();
  };
  // 进入编辑态并回填表单
  const handleEditGroup = (g: KnowledgeGroup) => {
    setEditingGroup(g);
    setGroupName(g.name || '');
    setGroupDesc(g.description || '');
    setGroupKbIds(g.kb_ids || []);
    setGroupMemberIds((g.members || []).map((m) => m.user_id));
  };
  const handleSubmitGroup = async () => {
    if (!groupName.trim()) {
      message.warning('请填写责任岗名称');
      return;
    }
    if (!groupKbIds.length) {
      message.warning('请至少选择一个所属知识库');
      return;
    }
    setGroupSubmitting(true);
    const payload = {
      name: groupName.trim(),
      description: groupDesc || undefined,
      kb_ids: groupKbIds,
      member_ids: groupMemberIds,
    };
    try {
      if (editingGroup) {
        await knowledgeApi.updateGroup(editingGroup.id, payload);
        message.success('责任岗已更新');
      } else {
        await knowledgeApi.createGroup(payload);
        message.success('责任岗创建成功');
      }
      resetGroupForm();
      loadGroups();
    } catch (err: any) {
      message.error(
        err.response?.data?.detail || (editingGroup ? '更新责任岗失败' : '创建责任岗失败'),
      );
    } finally {
      setGroupSubmitting(false);
    }
  };
  const handleDeleteGroup = (groupId: string) => {
    Modal.confirm({
      title: '确认删除该责任岗？',
      content: '被知识条目引用的责任岗无法删除。',
      okText: '删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await knowledgeApi.deleteGroup(groupId);
          message.success('责任岗已删除');
          loadGroups();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '删除责任岗失败');
        }
      },
    });
  };

  const handleEdit = (record: KnowledgeItem) => {
    setEditingItem(record);
    editForm.setFieldsValue({
      title: record.title,
      content: record.content,
      // P0-02: 回填效期（UTC 字符串 → 北京时间 dayjs，供 DatePicker 展示）
      effective_at: record.effective_at ? toBeijingDayjs(record.effective_at) : null,
      expire_at: record.expire_at ? toBeijingDayjs(record.expire_at) : null,
    });
    setEditModalOpen(true);
  };

  // P0-02: 编辑提交前把 DatePicker 的 dayjs 值转为 UTC ISO 字符串
  const prepareEditValues = async () => {
    const values = await editForm.validateFields();
    return {
      ...values,
      effective_at: toUtcIso(values.effective_at),
      expire_at: toUtcIso(values.expire_at),
    };
  };

  const handleEditSubmit = async () => {
    if (!editingItem) return;
    try {
      const values = await prepareEditValues();
      await knowledgeApi.updateItem(editingItem.id, values);
      message.success('更新成功');
      setEditModalOpen(false);
      setEditingItem(null);
      loadItems();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  // 驳回后修改并重新提交审批：先更新内容，再提交审批
  const handleEditAndResubmit = async () => {
    if (!editingItem) return;
    try {
      const values = await prepareEditValues();
      await knowledgeApi.updateItem(editingItem.id, values);
      await approvalApi.submitForApproval(editingItem.id);
      message.success('已修改并重新提交审批');
      setEditModalOpen(false);
      setEditingItem(null);
      loadItems();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  // Task6: 解析停滞时重新触发解析
  const handleReprocess = (record: KnowledgeItem) => {
    Modal.confirm({
      title: '重新解析',
      content: `确定对「${record.title}」重新触发解析吗？`,
      okText: '确认',
      cancelText: '取消',
      onOk: async () => {
        try {
          await knowledgeApi.reprocessItem(record.id);
          message.success('已重新提交解析');
          loadItems();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '重新解析失败');
        }
      },
    });
  };

  const handleResubmit = async (record: KnowledgeItem) => {
    Modal.confirm({
      title: '重新提交审批',
      icon: <ExclamationCircleOutlined />,
      content: `确定将「${record.title}」重新提交审批吗？`,
      okText: '确定',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.submitForApproval(record.id);
          message.success('已重新提交审批');
          loadItems();
        } catch (err: any) {
          if (err.response?.data?.detail) {
            message.error(err.response.data.detail);
          }
        }
      },
    });
  };

  // B12: 驳回重新上传
  const openReuploadModal = (record: KnowledgeItem) => {
    setReuploadItem(record);
    setReuploadFile(null);
    setReuploadClassification(record.classification || 'internal');
    setReuploadModalOpen(true);
  };

  const handleReupload = async () => {
    if (!reuploadItem || !reuploadFile) {
      message.warning('请先选择要上传的文件');
      return;
    }
    setReuploading(true);
    try {
      const res = await knowledgeApi.reuploadItem(reuploadItem.id, reuploadFile, reuploadClassification);
      message.success(res.data?.message || '文档已重新上传，正在异步解析并重新进入审批流程');
      setReuploadModalOpen(false);
      setReuploadItem(null);
      setReuploadFile(null);
      loadItems();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重新上传失败');
    } finally {
      setReuploading(false);
    }
  };

  // Task 13.6: 版本历史
  const handleViewVersions = async (record: KnowledgeItem) => {
    setVersionItem(record);
    setVersionDrawerOpen(true);
    setVersionsLoading(true);
    try {
      const res = await knowledgeApi.listVersions(record.id);
      setVersions(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载版本历史失败');
      setVersions([]);
    } finally {
      setVersionsLoading(false);
    }
  };

  const handleViewDiff = async (record: KnowledgeItem, version: KnowledgeVersion) => {
    // 对比：指定版本 -> 当前版本
    setDiffModalOpen(true);
    setDiffLoading(true);
    setDiffTitle(`版本差异：v${version.version} → 当前(v${record.version})`);
    setDiffData(null);
    try {
      const res = await knowledgeApi.getDiff(record.id, String(version.version), 'current');
      setDiffData(res.data.data);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载差异失败');
    } finally {
      setDiffLoading(false);
    }
  };

  const handleRollback = async (record: KnowledgeItem, version: KnowledgeVersion) => {
    try {
      await knowledgeApi.rollback(record.id, version.version);
      message.success(`已回滚到版本 ${version.version}`);
      // 刷新版本列表与条目列表
      handleViewVersions(record);
      loadItems();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '回滚失败');
    }
  };

  const filteredItems = useMemo(() => {
    let result = items;
    // 状态筛选
    if (statusFilter) {
      result = result.filter((item) => item.status === statusFilter);
    }
    // 关键词搜索
    if (searchKeyword.trim()) {
      const kw = searchKeyword.trim().toLowerCase();
      result = result.filter((item) =>
        (item.title || '').toLowerCase().includes(kw) ||
        (item.content || '').toLowerCase().includes(kw) ||
        (item.id || '').toLowerCase().includes(kw)
      );
    }
    return result;
  }, [items, searchKeyword, statusFilter]);

  const filteredBases = useMemo(() => {
    if (!baseSearchKeyword.trim()) return bases;
    const kw = baseSearchKeyword.trim().toLowerCase();
    return bases.filter((b) =>
      (b.name || '').toLowerCase().includes(kw) ||
      (b.description || '').toLowerCase().includes(kw) ||
      (b.category || '').toLowerCase().includes(kw)
    );
  }, [bases, baseSearchKeyword]);

  // 列表「按部门筛选」选项：全部（空字符串） + 部门列表
  const deptFilterOptions = useMemo(
    () => [
      { label: '全部部门', value: '' },
      ...departments.map((d) => ({ label: d.name, value: d.id })),
    ],
    [departments]
  );

  // 统计卡片：按知识库统计条目数 / 向量化进度
  const baseStats = useMemo(() => {
    const itemCount: Record<string, number> = {};
    const indexedCount: Record<string, number> = {};
    items.forEach((it) => {
      if (!it.kb_id) return;
      itemCount[it.kb_id] = (itemCount[it.kb_id] || 0) + 1;
      if (it.status === 'indexed') indexedCount[it.kb_id] = (indexedCount[it.kb_id] || 0) + 1;
    });
    return { itemCount, indexedCount };
  }, [items]);

  const kbStats = (kb: KnowledgeBase) => {
    const total = baseStats.itemCount[kb.id] || 0;
    const indexed = baseStats.indexedCount[kb.id] || 0;
    const progress = total > 0 ? Math.round((indexed / total) * 100) : (kb.status === 'active' ? 100 : 0);
    return { items: total, progress };
  };

  return (
    <div>
      <Tabs activeKey={activeTab} onChange={handleTabChange}>
        <Tabs.TabPane tab="知识条目" key="items">
          {/* 对齐设计稿 kb-layout：左侧知识库树 + 右侧条目表格 */}
          <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
            <aside
              className="kb-tree-panel"
              style={{ width: 224, flexShrink: 0, background: 'var(--bg-surface)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-card)', padding: 12, display: 'flex', flexDirection: 'column', gap: 4 }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '2px 4px 8px', fontSize: 13, fontWeight: 600, color: 'var(--text-primary)' }}>
                <span>知识库</span>
                <button type="button" title="新建知识库" onClick={() => setCreateModalOpen(true)}
                  style={{ width: 22, height: 22, border: 'none', background: 'transparent', borderRadius: 6, cursor: 'pointer', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', color: 'var(--text-secondary)' }}
                  onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--bg-hover)'; e.currentTarget.style.color = 'var(--text-primary)'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.color = 'var(--text-secondary)'; }}
                  aria-label="新建知识库"
                >
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M12 5v14"/><path d="M5 12h14"/></svg>
                </button>
              </div>
              <div
                onClick={() => { setSelectedBase(null); loadItems(null); }}
                style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 8px', borderRadius: 6, cursor: 'pointer', fontSize: 13, fontWeight: selectedBase == null ? 600 : 400, color: 'var(--text-primary)', background: selectedBase == null ? 'var(--bg-active)' : 'transparent' }}
                onMouseEnter={(e) => { if (selectedBase != null) e.currentTarget.style.background = 'var(--bg-hover)'; }}
                onMouseLeave={(e) => { if (selectedBase != null) e.currentTarget.style.background = 'transparent'; }}
              >
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><rect width="18" height="14" x="3" y="5" rx="2"/><path d="M3 10h18"/><path d="M7 15h4"/></svg>
                <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>全部知识库</span>
                <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>{totalItemCount}</span>
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 2, maxHeight: 'calc(100vh - 340px)', overflowY: 'auto' }}>
                {bases.map((kb) => {
                  const isSel = selectedBase === kb.id;
                  return (
                    <div
                      key={kb.id}
                      onClick={() => { setSelectedBase(kb.id); loadItems(kb.id); }}
                      style={{ display: 'flex', alignItems: 'center', gap: 8, padding: '6px 8px 6px 16px', borderRadius: 6, cursor: 'pointer', fontSize: 13, fontWeight: isSel ? 600 : 400, color: 'var(--text-primary)', background: isSel ? 'var(--bg-active)' : 'transparent' }}
                      onMouseEnter={(e) => { if (!isSel) e.currentTarget.style.background = 'var(--bg-hover)'; }}
                      onMouseLeave={(e) => { if (!isSel) e.currentTarget.style.background = 'transparent'; }}
                    >
                      <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ color: isSel ? 'var(--accent-primary)' : 'var(--text-tertiary)', flexShrink: 0 }}><path d="M4 20h16a2 2 0 0 0 2-2V8a2 2 0 0 0-2-2h-7.93a2 2 0 0 1-1.66-.9l-.82-1.2A2 2 0 0 0 7.93 3H4a2 2 0 0 0-2 2v13c0 1.1.9 2 2 2Z"/></svg>
                      <span style={{ flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{kb.name}</span>
                      <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>{baseItemCounts[kb.id] ?? 0}</span>
                    </div>
                  );
                })}
              </div>
            </aside>
            <div style={{ flex: 1, minWidth: 0 }}>
              <KnowledgeTable
                hideBaseFilter
                items={filteredItems}
                loading={loading}
                bases={bases}
                selectedBase={selectedBase}
                searchKeyword={searchKeyword}
                statusFilter={statusFilter}
                onBaseChange={(val) => { setSelectedBase(val); loadItems(val); }}
                onSearchChange={setSearchKeyword}
                onStatusFilterChange={setStatusFilter}
                onUploadClick={openUploadModal}
                onEdit={handleEdit}
                onViewVersions={handleViewVersions}
                onDelete={handleDeleteItem}
                onDownload={handleDownload}
                onResubmit={handleResubmit}
                onReupload={openReuploadModal}
                onRequestEdit={handleRequestEdit}
                onReprocess={handleReprocess}
              />
            </div>
          </div>
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识库管理" key="bases">
          <Card>
            <div style={{ marginBottom: 16, display: 'flex', alignItems: 'center', gap: 12 }}>
              <Input
                allowClear
                placeholder="搜索知识库…"
                value={baseSearchKeyword}
                onChange={(e) => setBaseSearchKeyword(e.target.value)}
                prefix={<SearchOutlined />}
                style={{ width: 300 }}
              />
              {/* 按所属部门筛选：选中后带 department_id 重新请求列表 */}
              <Select
                value={deptFilter}
                onChange={(v) => { setDeptFilter(v); loadBases(v); }}
                options={deptFilterOptions}
                placeholder={departments.length ? '按部门筛选' : '暂无部门，请先在系统管理创建'}
                style={{ width: 180 }}
              />
              {/* 右侧工具区：新建知识库紧邻责任岗配置，整体右侧靠齐 */}
              <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8 }}>
                <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>新建知识库</Button>
                {/* M8: 责任岗（维护责任人组）配置入口 */}
                <Button icon={<SettingOutlined />} onClick={openGroupModal}>责任岗配置</Button>
              </div>
            </div>
            {filteredBases.length === 0 ? (
              <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 13 }}>暂无知识库</div>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', gap: 16 }}>
                {filteredBases.map((kb) => {
                  const cls = (kb.default_classification || 'internal') as keyof typeof CLASSIFICATION_LABELS;
                  const clsLabel = CLASSIFICATION_LABELS[cls] || '内部公开';
                  const clsColor = CLASSIFICATION_CARD_COLORS[cls] || '#2D4A7E';
                  const stats = kbStats(kb);
                  return (
                    <div
                      key={kb.id}
                      onMouseEnter={(e) => { e.currentTarget.style.boxShadow = 'var(--shadow-md)'; }}
                      onMouseLeave={(e) => { e.currentTarget.style.boxShadow = 'none'; }}
                      style={{ background: 'var(--bg-surface)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-card)', padding: 20, transition: 'box-shadow 120ms, border-color 120ms' }}
                    >
                      <div style={{ fontFamily: 'var(--font-display)', fontSize: 16, fontWeight: 600, color: 'var(--text-primary)', marginBottom: 12 }}>{kb.name}</div>
                      <div style={{ display: 'flex', gap: 8, marginBottom: 16, flexWrap: 'wrap', alignItems: 'center' }}>
                        <span style={{ display: 'inline-flex', padding: '2px 8px', borderRadius: 4, fontSize: 11, fontWeight: 500, background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}>分类: {CATEGORY_LABELS[kb.category] || kb.category || '未分类'}</span>
                        <span style={{ display: 'inline-flex', padding: '2px 8px', borderRadius: 4, fontSize: 11, fontWeight: 500, background: 'var(--bg-subtle)', color: 'var(--text-secondary)' }}>所属部门: {kb.department_name || '未分配'}</span>
                        <Tag color={clsColor}>{clsLabel}</Tag>
                      </div>
                      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, 1fr)', marginBottom: 16 }}>
                        <div style={{ textAlign: 'center', padding: '0 8px', borderRight: '1px solid var(--border-subtle)' }}>
                          <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 4 }}>条目数</div>
                          <div style={{ fontWeight: 600, fontFamily: 'var(--font-display)', fontSize: 14 }}>{stats.items}</div>
                        </div>
                        <div style={{ textAlign: 'center', padding: '0 8px', borderRight: '1px solid var(--border-subtle)' }}>
                          <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 4 }}>文档数</div>
                          <div style={{ fontWeight: 600, fontFamily: 'var(--font-display)', fontSize: 14 }}>{kb.doc_count ?? 0}</div>
                        </div>
                        <div style={{ textAlign: 'center', padding: '0 8px' }}>
                          <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 4 }}>切片数</div>
                          <div style={{ fontWeight: 600, fontFamily: 'var(--font-display)', fontSize: 14 }}>{kb.chunk_count ?? 0}</div>
                        </div>
                      </div>
                      <div style={{ marginBottom: 12 }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                          <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>向量化进度</span>
                          <span style={{ fontSize: 11, color: 'var(--accent-primary)', fontWeight: 600 }}>{stats.progress}%</span>
                        </div>
                        <div style={{ height: 4, background: 'var(--bg-subtle)', borderRadius: 2, overflow: 'hidden' }}>
                          <div style={{ width: `${stats.progress}%`, height: '100%', background: 'var(--accent-primary)', borderRadius: 2, transition: 'width 300ms' }} />
                        </div>
                      </div>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <span style={{ fontSize: 11, color: 'var(--text-tertiary)' }}>
                          最后更新: {(() => {
                            const t = (kb as any).updated_at || kb.created_at;
                            return t ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(t)) : '-';
                          })()}
                        </span>
                        <div style={{ display: 'flex', gap: 4 }}>
                          <Button type="text" size="small" icon={<SettingOutlined />} title="配置" aria-label="配置" onClick={() => { setManagingKb(kb); setKbManageOpen(true); }} />
                          <Button type="text" size="small" icon={<EditOutlined />} title="编辑" aria-label="编辑" onClick={() => handleEditBase(kb)} />
                          <Button type="text" size="small" danger icon={<DeleteOutlined />} title="删除" aria-label="删除" onClick={() => handleDeleteBase(kb)} />
                        </div>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识问答对" key="qa">
          <QAPairsTab />
        </Tabs.TabPane>
      </Tabs>

      <Modal title="新建知识库" open={createModalOpen} onOk={handleCreateBase} onCancel={() => setCreateModalOpen(false)} styles={{ body: { overscrollBehavior: 'contain' } }}>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input placeholder="知识库名称" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="category" label="分类">
            <Select options={[
              { label: '标准作业程序(SOP)', value: 'sop' },
              { label: '技术规格书', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
              { label: '通用知识', value: 'general' },
            ]} />
          </Form.Item>
          <Form.Item name="chunk_strategy" label="切片策略" initialValue="default">
            <Select options={[
              { label: '默认', value: 'default' },
              { label: 'SOP专用', value: 'sop' },
              { label: '技术规格', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
            ]} />
          </Form.Item>
          <Form.Item name="default_classification" label="默认密级" initialValue="internal" tooltip="新建条目未指定密级时取此默认值；可在管理抽屉中修改">
            <Select options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))} />
          </Form.Item>
          {/* M1: 密级上限——库内条目密级不得超过该值 */}
          <Form.Item name="max_classification" label="密级上限" initialValue="internal" tooltip="库内条目密级不得超过该值；未指定时默认等于默认密级，仅管理员可修改">
            <Select options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))} />
          </Form.Item>
          {/* 所属部门：可留空表示未分配 */}
          <Form.Item name="department_id" label="所属部门" tooltip={departments.length ? "留空表示未分配部门" : "请先在系统管理创建部门"}>
            <Select allowClear placeholder={departments.length ? "选择所属部门" : "暂无部门，请先在系统管理创建"} options={departments.map((d) => ({ label: d.name, value: d.id }))} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="编辑知识库" open={editBaseModalOpen} onOk={handleEditBaseSubmit} onCancel={() => { setEditBaseModalOpen(false); setEditingBase(null); }}>
        <Form form={editBaseForm} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input placeholder="知识库名称" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="category" label="分类">
            <Select options={[
              { label: '标准作业程序(SOP)', value: 'sop' },
              { label: '技术规格书', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
              { label: '通用知识', value: 'general' },
            ]} />
          </Form.Item>
          <Form.Item name="chunk_strategy" label="切片策略">
            <Select options={[
              { label: '默认', value: 'default' },
              { label: 'SOP专用', value: 'sop' },
              { label: '技术规格', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
            ]} />
          </Form.Item>
          {/* M1: 密级上限——下调时后端会校验库内最高密级条目 */}
          <Form.Item name="max_classification" label="密级上限" tooltip="库内条目密级不得超过该值；下调前须先处理更高密级条目">
            <Select options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))} />
          </Form.Item>
          {/* 所属部门：可留空表示未分配 */}
          <Form.Item name="department_id" label="所属部门" tooltip={departments.length ? "留空表示未分配部门" : "请先在系统管理创建部门"}>
            <Select allowClear placeholder={departments.length ? "选择所属部门" : "暂无部门，请先在系统管理创建"} options={departments.map((d) => ({ label: d.name, value: d.id }))} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal
        title="上传文档"
        open={uploadModalOpen}
        onCancel={() => { if (!uploading) setUploadModalOpen(false); }}
        width={640}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
        footer={
          <Space>
            <Button onClick={() => setUploadModalOpen(false)} disabled={uploading}>取消</Button>
            <Button type="primary" icon={<UploadOutlined />} onClick={startUpload} loading={uploading} disabled={uploadFileList.length === 0}>
              开始上传 ({uploadFileList.length} 个文件)
            </Button>
          </Space>
        }
      >
        <Form layout="vertical">
          <Form.Item label="目标知识库" required>
            <Select
              value={selectedBase ?? undefined}
              placeholder="选择知识库"
              style={{ width: '100%' }}
              onChange={(val) => {
                setSelectedBase(val);
                // 自动取该 KB 的 default_classification 作为默认密级
                const kb = bases.find((b) => b.id === val);
                setUploadClassification(kb?.default_classification || 'internal');
              }}
              options={bases.map((b) => ({ label: b.name, value: b.id }))}
            />
          </Form.Item>
          <Form.Item label="密级" required tooltip="机密/绝密文档需走访问审批或 stricter 审批流程；超过知识库密级上限的选项不可选">
            <Select
              value={uploadClassification}
              onChange={setUploadClassification}
              options={classificationOptionsWithin(bases.find((b) => b.id === selectedBase)?.max_classification)}
            />
          </Form.Item>
          {/* M8: 维护责任人组（机密/绝密上传必填） */}
          {(uploadClassification === 'confidential' || uploadClassification === 'secret') && (
            <Form.Item label="维护责任人组" required tooltip="机密/绝密条目必须指定维护责任人组（责任岗），组内成员负责定期复核">
              <Select
                placeholder="选择责任岗"
                value={uploadOwnerGroup ?? undefined}
                onChange={setUploadOwnerGroup}
                options={groups.map((g) => ({ label: g.name, value: g.id }))}
                style={{ width: '100%' }}
              />
            </Form.Item>
          )}
          <Form.Item label="跳过自动审批" tooltip="勾选后不自动创建审批工单，后续可在审批工作台统一提交">
            <Switch
              checked={uploadAutoApprove}
              onChange={setUploadAutoApprove}
            />
          </Form.Item>
          {/* P0-02: 知识有效期（生效/失效，UTC 提交；不填表示不限制） */}
          <Form.Item label="知识有效期" tooltip="设置生效时间与失效时间（可只填其一），到期的知识条目将不再参与检索">
            <Space>
              <DatePicker
                showTime
                placeholder="生效时间"
                value={uploadEffectiveAt}
                onChange={setUploadEffectiveAt}
                style={{ width: 200 }}
              />
              <span style={{ color: '#999' }}>至</span>
              <DatePicker
                showTime
                placeholder="失效时间"
                value={uploadExpireAt}
                onChange={setUploadExpireAt}
                style={{ width: 200 }}
              />
            </Space>
          </Form.Item>
          <Form.Item label="选择文件" required>
            <Upload.Dragger
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt"
              multiple
              disabled={uploading}
              beforeUpload={(file) => {
                setUploadFileList((prev) => [...prev, file]);
                return false;
              }}
              onRemove={(file) => {
                setUploadFileList((prev) => prev.filter((f) => f.name !== file.name || f.size !== file.size));
              }}
              fileList={uploadFileList.map((f, i) => ({ uid: String(i), name: f.name, size: f.size }))}
            >
              <p><InboxOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
              <p>点击或拖拽文件到此区域（支持单文件 / 批量多选）</p>
              <p style={{ color: '#999', fontSize: 12 }}>
                支持 TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS/PPTX/PPT，单文件最大 10MB
              </p>
              <p style={{ color: '#999', fontSize: 12 }}>
                单次最多 50 个文件/批，超过将自动分批上传
              </p>
            </Upload.Dragger>
          </Form.Item>
          {uploadProgress.total > 0 && (
            <Alert
              type={uploadProgress.failed > 0 ? (uploadProgress.success > 0 ? 'warning' : 'error') : 'success'}
              showIcon
              message={
                <Space direction="vertical" style={{ width: '100%' }}>
                  <span>
                    进度：{uploadProgress.done}/{uploadProgress.total} 批，
                    成功 {uploadProgress.success} 个，失败 {uploadProgress.failed} 个
                  </span>
                  <Progress
                    percent={Math.round((uploadProgress.done / uploadProgress.total) * 100)}
                    status={uploadProgress.failed > 0 ? 'exception' : 'active'}
                    size="small"
                  />
                  {uploadProgress.errors.length > 0 && (
                    <ul style={{ margin: 0, paddingLeft: 20, fontSize: 12, color: '#999' }}>
                      {uploadProgress.errors.slice(-5).map((e, i) => (<li key={i}>{e}</li>))}
                    </ul>
                  )}
                </Space>
              }
            />
          )}
        </Form>
      </Modal>

      <Modal
        title="编辑知识条目"
        open={editModalOpen}
        onOk={handleEditSubmit}
        onCancel={() => { setEditModalOpen(false); setEditingItem(null); }}
        width={600}
        footer={
          <Space>
            <Button onClick={() => { setEditModalOpen(false); setEditingItem(null); }}>取消</Button>
            <Button type="primary" onClick={handleEditSubmit}>保存</Button>
            {editingItem?.status === 'rejected' && (
              <Button type="primary" style={{ background: '#52c41a', borderColor: '#52c41a' }} onClick={handleEditAndResubmit}>
                保存并重新提交审批
              </Button>
            )}
          </Space>
        }
      >
        {editingItem?.status === 'rejected' && (
          <Alert
            type="warning"
            showIcon
            message="该知识条目已被驳回"
            description="修改内容后可点击「保存并重新提交审批」重新进入审批流程。"
            style={{ marginBottom: 16 }}
          />
        )}
        <Form form={editForm} layout="vertical">
          <Form.Item label="标题" name="title" rules={[{ required: true, message: '请输入标题' }]}>
            <Input placeholder="知识条目标题" />
          </Form.Item>
          <Form.Item label="内容" name="content">
            <Input.TextArea rows={8} placeholder="知识条目内容" />
          </Form.Item>
          {/* P0-02: 知识有效期（生效/失效，UTC 提交；清空表示不限制） */}
          <Form.Item label="知识有效期" tooltip="设置生效时间与失效时间（可只填其一），到期的知识条目将不再参与检索">
            <Space>
              <Form.Item name="effective_at" noStyle>
                <DatePicker showTime placeholder="生效时间" style={{ width: 200 }} />
              </Form.Item>
              <span style={{ color: '#999' }}>至</span>
              <Form.Item name="expire_at" noStyle>
                <DatePicker showTime placeholder="失效时间" style={{ width: 200 }} />
              </Form.Item>
            </Space>
          </Form.Item>
        </Form>
      </Modal>

      {/* B12: 驳回重新上传 Modal */}
      <Modal
        title="重新上传文档"
        open={reuploadModalOpen}
        onCancel={() => { if (!reuploading) { setReuploadModalOpen(false); setReuploadItem(null); setReuploadFile(null); } }}
        footer={
          <Space>
            <Button onClick={() => { setReuploadModalOpen(false); setReuploadItem(null); setReuploadFile(null); }} disabled={reuploading}>取消</Button>
            <Button type="primary" onClick={handleReupload} loading={reuploading} disabled={!reuploadFile}>
              上传并重新提交审批
            </Button>
          </Space>
        }
        width={520}
        styles={{ body: { overscrollBehavior: 'contain' } }}
      >
        {reuploadItem?.status === 'rejected' && (
          <Alert
            type="warning"
            showIcon
            message="该知识条目已被驳回"
            description="上传新文件将替换原文档，创建新版本并重新进入审批流程。原文件将保存为历史版本快照。"
            style={{ marginBottom: 16 }}
          />
        )}
        <Form layout="vertical">
          <Form.Item label="当前知识条目" required>
            <Input value={reuploadItem?.title || ''} disabled />
          </Form.Item>
          <Form.Item label="当前版本" required>
            <Input value={`v${reuploadItem?.version || 0}`} disabled />
          </Form.Item>
          <Form.Item label="密级" required tooltip="机密/绝密文档需走访问审批或 stricter 审批流程；超过知识库密级上限的选项不可选">
            <Select
              value={reuploadClassification}
              onChange={setReuploadClassification}
              options={classificationOptionsWithin(
                reuploadItem ? bases.find((b) => b.id === reuploadItem.kb_id)?.max_classification : undefined
              )}
            />
          </Form.Item>
          <Form.Item label="选择新文件" required>
            <Upload.Dragger
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls"
              beforeUpload={(file) => { setReuploadFile(file); return false; }}
              onRemove={() => setReuploadFile(null)}
              fileList={reuploadFile ? [{ uid: '0', name: reuploadFile.name, size: reuploadFile.size }] : []}
            >
              <p><UploadOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
              <p>点击或拖拽文件到此区域</p>
              <p style={{ color: '#999', fontSize: 12 }}>
                支持 TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单文件最大 10MB
              </p>
            </Upload.Dragger>
          </Form.Item>
        </Form>
      </Modal>

      {/* M8: 编辑授权申请 Modal（时长/原因） */}
      <Modal
        title="申请编辑权限"
        open={editRequestModalOpen}
        onCancel={() => { setEditRequestModalOpen(false); setEditRequestItem(null); editRequestForm.resetFields(); }}
        footer={
          <Space>
            <Button onClick={() => { setEditRequestModalOpen(false); setEditRequestItem(null); editRequestForm.resetFields(); }} disabled={editRequestSubmitting}>取消</Button>
            <Button type="primary" onClick={handleEditRequestSubmit} loading={editRequestSubmitting}>
              发起申请
            </Button>
          </Space>
        }
        width={480}
      >
        <Alert
          type="info"
          showIcon
          message={`正在为「${editRequestItem?.title || ''}」申请编辑授权`}
          description="审批通过后将授予编辑权限（自动到期），审批人将排除该条目的维护责任人。"
          style={{ marginBottom: 16 }}
        />
        <Form form={editRequestForm} layout="vertical" initialValues={{ duration_days: 30 }}>
          <Form.Item
            name="reason"
            label="申请原因"
            required
            rules={[{ required: true, message: '请填写申请原因' }]}
          >
            <Input.TextArea rows={3} maxLength={500} placeholder="请说明需要编辑该文档的原因" />
          </Form.Item>
          <Form.Item
            name="duration_days"
            label="授权时长（天）"
            tooltip="到期后自动回收编辑权限"
            rules={[{ required: true, message: '请选择授权时长' }]}
          >
            <InputNumber min={1} max={365} style={{ width: '100%' }} />
          </Form.Item>
        </Form>
      </Modal>

      {/* M8: 责任岗配置 Modal（维护责任人组） */}
      <Modal
        title="责任岗配置（维护责任人组）"
        open={groupModalOpen}
        onCancel={() => { setGroupModalOpen(false); resetGroupForm(); }}
        footer={null}
        width={640}
      >
        <Alert
          type="info"
          showIcon
          message="机密/绝密条目必须指定维护责任人组；组内成员默认具备该条目编辑权并负责定期复核。"
          description={
            groups.length > 0 && !groups.some((g) => g.can_manage !== false)
              ? '仅 super_admin/admin 或所属知识库的知识库管理员及以上权限可配置。'
              : undefined
          }
          style={{ marginBottom: 16 }}
        />
        <Card size="small" title={editingGroup ? '编辑责任岗' : '新建责任岗'} style={{ marginBottom: 16 }}>
          <Space direction="vertical" style={{ width: '100%' }}>
            <Input placeholder="责任岗名称（必填）" value={groupName} onChange={(e) => setGroupName(e.target.value)} />
            <Input placeholder="描述（可选）" value={groupDesc} onChange={(e) => setGroupDesc(e.target.value)} />
            {/* 所属知识库（必填，可多选）：决定责任岗的生效范围 */}
            <Select
              mode="multiple"
              placeholder="所属知识库（必填，可多选）"
              value={groupKbIds}
              onChange={setGroupKbIds}
              options={bases.map((b) => ({ label: b.name, value: b.id }))}
              style={{ width: '100%' }}
              allowClear
            />
            {/* 成员：按当前第一个已选知识库的用户范围检索 */}
            <UserMultiSelect
              value={groupMemberIds}
              onChange={setGroupMemberIds}
              kbId={groupKbIds[0]}
              placeholder="搜索并选择成员（可选）"
              initialOptions={(editingGroup?.members || []).map((m) => ({
                label: m.display_name || m.username || m.user_id,
                value: m.user_id,
              }))}
            />
            <Space>
              <Button type="primary" icon={<PlusOutlined />} loading={groupSubmitting} onClick={handleSubmitGroup}>
                {editingGroup ? '保存修改' : '创建责任岗'}
              </Button>
              {editingGroup && (
                <Button onClick={resetGroupForm}>取消编辑</Button>
              )}
            </Space>
          </Space>
        </Card>
        <Table
          size="small"
          rowKey="id"
          loading={groupLoading}
          dataSource={groups}
          pagination={false}
          columns={[
            { title: '名称', dataIndex: 'name', key: 'name' },
            { title: '描述', dataIndex: 'description', key: 'description', ellipsis: true, render: (t: string) => t || '-' },
            {
              title: '所属知识库', dataIndex: 'kb_names', key: 'kb_names', ellipsis: true,
              render: (names: string[]) => (names && names.length ? names.join('、') : '-'),
            },
            { title: '成员数', dataIndex: 'member_count', key: 'member_count', width: 80 },
            {
              title: '操作', key: 'actions', width: 140,
              // can_manage === false 的行不渲染编辑/删除，改为灰色提示文本
              render: (_: any, g: KnowledgeGroup) =>
                g.can_manage === false ? (
                  <span style={{ color: '#999' }}>无配置权限</span>
                ) : (
                  <Space size={4}>
                    <Button type="link" size="small" onClick={() => handleEditGroup(g)}>编辑</Button>
                    <Button type="text" danger size="small" onClick={() => handleDeleteGroup(g.id)}>删除</Button>
                  </Space>
                ),
            },
          ]}
        />
      </Modal>

      {/* Task 13.6: 版本历史抽屉 */}
      <VersionDrawer
        open={versionDrawerOpen}
        item={versionItem}
        versions={versions}
        loading={versionsLoading}
        onClose={() => { setVersionDrawerOpen(false); setVersionItem(null); setVersions([]); }}
        onViewDiff={handleViewDiff}
        onRollback={handleRollback}
      />

      {/* 模块 A：知识库管理抽屉（成员管理 + 密级策略） */}
      <KbManageDrawer
        open={kbManageOpen}
        kb={managingKb}
        onClose={() => { setKbManageOpen(false); setManagingKb(null); }}
        onUpdated={() => loadBases()}
      />

      {/* Task 14.2 / 14.3: 版本差异展示 Modal */}
      <Modal
        title={diffTitle}
        open={diffModalOpen}
        onCancel={() => { setDiffModalOpen(false); setDiffData(null); }}
        footer={null}
        width={900}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
      >
        {diffLoading ? (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>加载中…</div>
        ) : diffData ? (
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
              从 <Tag color="blue">v{diffData.from_version}</Tag> 到 <Tag color="green">v{diffData.to_version}</Tag> 的差异：
            </div>
            <VersionDiffViewer
              fromContent={diffData.from_content}
              toContent={diffData.to_content}
              diffLines={diffData.diff}
            />
          </div>
        ) : (
          <div style={{ color: '#999', padding: 16 }}>无差异</div>
        )}
      </Modal>
    </div>
  );
}