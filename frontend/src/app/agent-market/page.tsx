'use client';
import React, { useState, useEffect, useMemo, useCallback, useRef } from 'react';
import {
  Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message,
  Tabs, Tooltip, Statistic, Row, Col, Empty, Spin, Switch, Typography,
  Divider, Timeline, Steps, DatePicker, TimePicker, InputNumber, Alert,
  Collapse, Rate, Radio, Upload, Drawer, List, Descriptions,
} from 'antd';
import {
  PlusOutlined, RobotOutlined, DeleteOutlined, EditOutlined,
  ShopOutlined, UserOutlined, AppstoreOutlined, HistoryOutlined,
  PlayCircleOutlined, CheckCircleOutlined, StopOutlined,
  FileTextOutlined, ExperimentOutlined, ToolOutlined, BarChartOutlined,
  LoadingOutlined, CloseCircleOutlined, ExclamationCircleOutlined,
  RocketOutlined, CopyOutlined, SearchOutlined, StarFilled,
  DatabaseOutlined, FileWordOutlined, UploadOutlined, DownloadOutlined,
  CloudServerOutlined, ApiOutlined, TableOutlined, ReloadOutlined, ThunderboltOutlined,
  StarOutlined, ClockCircleOutlined, TeamOutlined, SettingOutlined,
  RightOutlined,
} from '@ant-design/icons';
import { agentApi, skillApi, knowledgeApi } from '@/services/api';
import {
  AgentTemplate, AgentSession, AgentStep, AgentDataSource, AgentDocxTemplate,
  AGENT_STATUS_LABELS, AGENT_STATUS_COLORS,
  AGENT_TEMPLATE_STATUS_LABELS, AGENT_TEMPLATE_STATUS_COLORS,
  AGENT_TASK_TYPE_LABELS, AGENT_TOOL_TYPE_LABELS,
} from '@/types';
import { showErrorMessage } from '@/utils/errorMessage';
import RatingStars from '@/components/RatingStars';
import MemberPermissionModal, { MemberItem } from '@/components/common/MemberPermissionModal';
import dayjs from 'dayjs';
import utc from 'dayjs/plugin/utc';
import timezone from 'dayjs/plugin/timezone';

dayjs.extend(utc);
dayjs.extend(timezone);

const { TextArea } = Input;
const { Text, Paragraph, Title } = Typography;

const ICON_MAP: Record<string, React.ReactNode> = {
  RobotOutlined: <RobotOutlined />,
  FileTextOutlined: <FileTextOutlined />,
  ExperimentOutlined: <ExperimentOutlined />,
  ToolOutlined: <ToolOutlined />,
};

function getIcon(name: string): React.ReactNode {
  return ICON_MAP[name] || <RobotOutlined />;
}

const ICON_OPTIONS = [
  { value: 'RobotOutlined', label: '机器人' },
  { value: 'FileTextOutlined', label: '文档' },
  { value: 'ExperimentOutlined', label: '实验' },
  { value: 'ToolOutlined', label: '工具' },
];

// 任务类型选项：系统预置兜底（实际运行时从 /agent/task-types 拉取，含用户自定义类型）
const DEFAULT_TASK_TYPE_OPTIONS = [
  { value: 'free_qa', label: '自由问答' },
  { value: 'multi_doc_summary', label: '多文档摘要' },
  { value: 'compare_analysis', label: '对比分析' },
  { value: 'fault_diagnosis', label: '故障诊断' },
  { value: 'data_report', label: '数据报告(docx)' },
  { value: 'report_generate', label: '结构化报告生成' },
  { value: 'single_skill', label: '单技能' },
];

const TOOL_TYPE_OPTIONS = [
  { value: 'rag_search', label: 'RAG检索' },
  { value: 'prompt_skill', label: '技能调用' },
  { value: 'function', label: '函数' },
];

const VISIBILITY_OPTIONS = [
  { value: 'private', label: '私有' },
  { value: 'marketplace', label: '市场' },
];

function taskTypeLabel(v?: string): string {
  return (v && AGENT_TASK_TYPE_LABELS[v]) || v || '-';
}

// W4：任务类型彩色标签（对齐 v2 agent-market.html task-type-tag--*，未匹配时回退 default）
const TASK_TYPE_COLOR: Record<string, string> = {
  free_qa: 'cyan',
  multi_doc_summary: 'gold',
  compare_analysis: 'green',
  fault_diagnosis: 'red',
  data_report: 'geekblue',
  report_generate: 'geekblue',
  single_skill: 'blue',
  summary: 'gold',
  chat: 'cyan',
  extraction: 'green',
  qa_generation: 'magenta',
  email_writer: 'geekblue',
  translation: 'cyan',
};

function taskTypeColor(v?: string): string {
  return TASK_TYPE_COLOR[v || ''] || 'default';
}

// W4：数据源类型彩色标签（对齐 v2 agent-market.html 数据源 pill）
const SOURCE_TYPE_COLOR: Record<string, string> = {
  postgres: 'blue',
  http_api: 'cyan',
  mysql: 'geekblue',
  orm: 'green',
  oracle: 'red',
  mongodb: 'gold',
  elasticsearch: 'purple',
  hdfs: 'volcano',
};

// 拼装预览 Prompt：系统提示词 + 需求描述 + 步骤列表
function buildPreviewPrompt(requirement: string, steps: any[], systemPrompt: string): string {
  const parts: string[] = [];
  if (systemPrompt) {
    parts.push(`【系统提示词】\n${systemPrompt}`);
  }
  if (requirement) {
    parts.push(`【需求描述】\n${requirement}`);
  }
  if (steps && steps.length > 0) {
    parts.push('【执行步骤】');
    steps.forEach((s: any, idx: number) => {
      const toolLabel = s.tool_type === 'rag_search' ? 'RAG检索'
        : s.tool_type === 'prompt_skill' ? '技能调用' : '函数';
      const skillInfo = s.skill_id ? ` -> 技能: ${s.skill_name || s.skill_id}` : '';
      const desc = s.description ? ` - ${s.description}` : '';
      parts.push(`${idx + 1}. ${s.step_name} [${toolLabel}${skillInfo}]${desc}`);
    });
  }
  return parts.join('\n\n');
}

export default function AgentMarketPage() {
  const [activeTab, setActiveTab] = useState('market');
  // 数据
  const [marketTemplates, setMarketTemplates] = useState<AgentTemplate[]>([]);
  const [myTemplates, setMyTemplates] = useState<AgentTemplate[]>([]);
  const [allTemplates, setAllTemplates] = useState<AgentTemplate[]>([]);
  const [sessions, setSessions] = useState<AgentSession[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState<string | null>(null);
  const [stats, setStats] = useState<Record<string, any>>({});
  const [marketSkills, setMarketSkills] = useState<any[]>([]);
  const [mySkills, setMySkills] = useState<any[]>([]);
  const [knowledgeItems, setKnowledgeItems] = useState<any[]>([]);
  // 加载状态
  const [marketLoading, setMarketLoading] = useState(false);
  const [myLoading, setMyLoading] = useState(false);
  const [templateLoading, setTemplateLoading] = useState(false);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [initialLoading, setInitialLoading] = useState(true);
  // 创建/编辑模板 Modal
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [editingTemplate, setEditingTemplate] = useState<AgentTemplate | null>(null);
  const [templateForm] = Form.useForm();
  const watchedTaskType = Form.useWatch('task_type', templateForm) || '';
  // 执行 Agent Modal
  const [executeModalOpen, setExecuteModalOpen] = useState(false);
  const [selectedTemplateForExec, setSelectedTemplateForExec] = useState<AgentTemplate | null>(null);
  const [execForm] = Form.useForm();
  const [executing, setExecuting] = useState(false);
  const [execResult, setExecResult] = useState('');
  const [execSteps, setExecSteps] = useState<any[]>([]);
  // 配置抽屉（我的 Agent：聚合详情/编辑/上架下架/删除/成员管理）
  const [configOpen, setConfigOpen] = useState(false);
  const [configTemplate, setConfigTemplate] = useState<AgentTemplate | null>(null);
  // 执行前确认（我的 Agent 卡片 / 会话重新执行：最后确认当前配置后直接执行）
  const [execConfirmOpen, setExecConfirmOpen] = useState(false);
  const [execConfirmTemplate, setExecConfirmTemplate] = useState<AgentTemplate | null>(null);
  // 确认弹窗内的调度配置（非 none 时保存到模板配置，不立即执行）
  const [execConfirmSchedule, setExecConfirmSchedule] = useState<string>('none');
  const [execConfirmTime, setExecConfirmTime] = useState<any>(dayjs('00:00', 'HH:mm'));
  const [execConfirmWeekday, setExecConfirmWeekday] = useState(0);
  const [execConfirmDay, setExecConfirmDay] = useState(1);
  // 确认执行的默认输入（会话重新执行时带上原输入，我的 Agent 默认为空）
  const [execConfirmDefaultInput, setExecConfirmDefaultInput] = useState('');
  // 停止：按模板 id 记录进行中的 SSE 请求，用于中断
  const execAbortRef = useRef<Record<string, AbortController>>({});
  // 会话详情 Modal
  const [sessionDetailOpen, setSessionDetailOpen] = useState(false);
  const [selectedSession, setSelectedSession] = useState<AgentSession | null>(null);
  const [sessionSteps, setSessionSteps] = useState<AgentStep[]>([]);
  const [sessionDetailLoading, setSessionDetailLoading] = useState(false);
  // 自动编排
  const [autoPlanning, setAutoPlanning] = useState(false);
  const [planRequirement, setPlanRequirement] = useState('');
  const [generatedSteps, setGeneratedSteps] = useState<any[]>([]);
  const [previewPrompt, setPreviewPrompt] = useState('');
  // 筛选（task_type + 关键词模糊搜索）
  const [marketTaskType, setMarketTaskType] = useState<string | undefined>();
  const [marketKeyword, setMarketKeyword] = useState('');
  const [myTaskType, setMyTaskType] = useState<string | undefined>();
  const [myKeyword, setMyKeyword] = useState('');
  const [allTaskType, setAllTaskType] = useState<string | undefined>();
  const [allKeyword, setAllKeyword] = useState('');
  // 评分弹框
  const [ratingModalOpen, setRatingModalOpen] = useState(false);
  const [ratingTemplate, setRatingTemplate] = useState<AgentTemplate | null>(null);
  const [ratingScore, setRatingScore] = useState(0);
  const [ratingComment, setRatingComment] = useState('');
  const [ratingSubmitting, setRatingSubmitting] = useState(false);
  const [userRating, setUserRating] = useState<{ score: number; comment: string | null } | null>(null);
  // 任务类型注册表（含用户自定义类型）
  const [taskTypeOptions, setTaskTypeOptions] = useState(DEFAULT_TASK_TYPE_OPTIONS);
  // 新增自定义任务类型弹窗
  const [taskTypeModalOpen, setTaskTypeModalOpen] = useState(false);
  const [taskTypeForm] = Form.useForm();
  // 成员权限管理（卡片"成员"按钮入口）
  const [members, setMembers] = useState<MemberItem[]>([]);
  const [memberModalOpen, setMemberModalOpen] = useState(false);
  const [memberTemplate, setMemberTemplate] = useState<AgentTemplate | null>(null);
  // 只读详情抽屉（v2 设计稿完整五块：执行流程/数据源/模板/调度）
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailTemplate, setDetailTemplate] = useState<AgentTemplate | null>(null);
  // 详情抽屉：最近一次会话的详细步骤（含耗时/输出，用于"做了什么+耗时"描述）
  const [detailSteps, setDetailSteps] = useState<any[]>([]);
  const [detailStepsLoading, setDetailStepsLoading] = useState(false);
  // 详情抽屉：输出模板真实预览（previewDocxTemplate 解析文本）
  const [detailPreview, setDetailPreview] = useState('');
  const [detailPreviewLoading, setDetailPreviewLoading] = useState(false);
  const [detailPreviewError, setDetailPreviewError] = useState(false);
  // 数据源 + docx 模板（Agent 报告生成）
  const [dataSources, setDataSources] = useState<AgentDataSource[]>([]);
  const [docxTemplates, setDocxTemplates] = useState<AgentDocxTemplate[]>([]);
  // 数据源管理弹窗
  const [dsManagerOpen, setDsManagerOpen] = useState(false);
  const [dsEditModalOpen, setDsEditModalOpen] = useState(false);
  const [dsForm] = Form.useForm();
  const [dsEditing, setDsEditing] = useState<AgentDataSource | null>(null);
  const [dsSaving, setDsSaving] = useState(false);
  const [dsTestModalOpen, setDsTestModalOpen] = useState(false);
  const [dsTestTarget, setDsTestTarget] = useState<AgentDataSource | null>(null);
  const [dsTestResult, setDsTestResult] = useState<string>('');
  const [dsTestLoading, setDsTestLoading] = useState(false);
  // 数据源成员权限（白名单：配置成员后仅成员可访问并调用）
  const [dsMemberOpen, setDsMemberOpen] = useState(false);
  const [dsMemberTarget, setDsMemberTarget] = useState<AgentDataSource | null>(null);
  const [dsMembers, setDsMembers] = useState<MemberItem[]>([]);
  // 新增/编辑表单内「试运行」（保存前验证当前配置）
  const [dsFormTestResult, setDsFormTestResult] = useState<string>('');
  const [dsFormTestLoading, setDsFormTestLoading] = useState(false);
  // docx 模板管理弹窗
  const [tplManagerOpen, setTplManagerOpen] = useState(false);
  const [uplTplName, setUplTplName] = useState('');
  const [uplTplDisplay, setUplTplDisplay] = useState('');
  const [uplTplDesc, setUplTplDesc] = useState('');
  const [uplTplFile, setUplTplFile] = useState<any>(null);
  const [uplTplLoading, setUplTplLoading] = useState(false);

  // ===== 高保真整改新增：收藏 / 暂停 / 会话统计 / 过滤 =====
  const [favorites, setFavorites] = useState<AgentTemplate[]>([]);
  const [favLoading, setFavLoading] = useState(false);
  // 市场 Tab：分类 chips + 排序
  const [marketSort, setMarketSort] = useState('usage_desc');
  // 我的 Agent Tab：状态 chips（全部/运行中/已暂停/错误）+ 排序
  const [myStatusFilter, setMyStatusFilter] = useState('all');
  const [mySort, setMySort] = useState('created_desc');
  // 会话记录 Tab：顶部统计 + 搜索/状态/时间过滤
  const [sessionStats, setSessionStats] = useState<Record<string, any>>({});
  const [sessionSearch, setSessionSearch] = useState('');
  const [sessionStatusFilter, setSessionStatusFilter] = useState<string | undefined>();
  const [sessionDays, setSessionDays] = useState<number | undefined>();
  const [sessionTemplateId, setSessionTemplateId] = useState<string | undefined>();

  const loadTaskTypes = useCallback(async () => {
    try {
      const res = await agentApi.listTaskTypes();
      const list = res.data || [];
      if (Array.isArray(list) && list.length > 0) {
        setTaskTypeOptions(list.map((t: any) => ({ value: t.value, label: t.label })));
      }
    } catch {
      // 接口不可用时使用默认选项
    }
  }, []);

  const loadMembers = useCallback(async (templateId: string) => {
    try {
      const res = await agentApi.listMembers(templateId);
      setMembers(res.data || []);
    } catch {
      setMembers([]);
    }
  }, []);

  const loadDataSources = useCallback(async () => {
    try {
      const res = await agentApi.listDataSources();
      setDataSources(res.data || []);
    } catch {
      setDataSources([]);
    }
  }, []);

  const loadDocxTemplates = useCallback(async () => {
    try {
      const res = await agentApi.listDocxTemplates();
      setDocxTemplates(res.data || []);
    } catch {
      setDocxTemplates([]);
    }
  }, []);

  // ====== 数据加载 ======
  const loadStats = useCallback(async () => {
    try {
      const res = await agentApi.getStats();
      setStats(res.data?.data || res.data || {});
    } catch (err: any) {
      showErrorMessage(err, '加载统计失败');
    }
  }, []);

  const loadMarketTemplates = useCallback(async () => {
    setMarketLoading(true);
    try {
      const res = await agentApi.listMarketTemplates();
      const resData = res.data;
      // 兼容新旧响应格式：ApiResponse 包裹格式 {success, data: {items, total}} 或直接数组
      if (Array.isArray(resData)) {
        setMarketTemplates(resData);
      } else if (resData.data && resData.data.items) {
        setMarketTemplates(resData.data.items || []);
      } else {
        setMarketTemplates(resData || []);
      }
    } catch (err: any) {
      showErrorMessage(err, '加载市场 Agent 失败');
    } finally {
      setMarketLoading(false);
    }
  }, []);

  const loadMyTemplates = useCallback(async () => {
    setMyLoading(true);
    try {
      const res = await agentApi.listMyTemplates();
      setMyTemplates(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载我的 Agent 失败');
    } finally {
      setMyLoading(false);
    }
  }, []);

  const loadAllTemplates = useCallback(async () => {
    setTemplateLoading(true);
    try {
      const res = await agentApi.listAllTemplates();
      setAllTemplates(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载模板失败');
    } finally {
      setTemplateLoading(false);
    }
  }, []);

  const loadSessions = useCallback(async (params?: { status?: string; keyword?: string; days?: number; template_id?: string }) => {
    setHistoryLoading(true);
    try {
      const res = await agentApi.listSessions({
        limit: 50,
        status: params?.status,
        keyword: params?.keyword,
        days: params?.days,
        template_id: params?.template_id,
      });
      const data = res.data || [];
      setSessions(data);
      // 默认选中第一条，保证右侧详情有内容
      setSelectedSessionId(prev => (data.length ? (data.some((s: AgentSession) => s.id === prev) ? prev : data[0].id) : null));
    } catch (err: any) {
      showErrorMessage(err, '加载执行历史失败');
    } finally {
      setHistoryLoading(false);
    }
  }, []);

  // ===== 高保真整改新增：收藏 / 会话统计 =====
  const loadFavorites = useCallback(async () => {
    setFavLoading(true);
    try {
      const res = await agentApi.listFavoriteTemplates();
      setFavorites(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载收藏失败');
    } finally {
      setFavLoading(false);
    }
  }, []);

  const loadSessionStats = useCallback(async () => {
    try {
      const res = await agentApi.getSessionStats();
      setSessionStats(res.data?.data || res.data || {});
    } catch {
      setSessionStats({});
    }
  }, []);

  const loadMarketSkills = useCallback(async () => {
    try {
      const res = await skillApi.listMarketSkills();
      const resData = res.data;
      if (Array.isArray(resData)) {
        setMarketSkills(resData);
      } else if (resData.data && resData.data.items) {
        setMarketSkills(resData.data.items || []);
      } else {
        setMarketSkills(resData || []);
      }
    } catch {
      // 静默失败，技能选择器非关键
    }
  }, []);

  const loadMySkills = useCallback(async () => {
    try {
      const res = await skillApi.listMySkills();
      const data = res.data;
      const list = Array.isArray(data) ? data : (data?.data || []);
      setMySkills(Array.isArray(list) ? list : []);
    } catch {
      setMySkills([]);
    }
  }, []);

  const loadKnowledgeItems = useCallback(async (keyword?: string) => {
    try {
      const res = await knowledgeApi.listItems({ keyword, limit: 200 });
      const data = res.data;
      const items = data?.data?.items || data?.items || data?.data || (Array.isArray(data) ? data : []);
      setKnowledgeItems(items);
    } catch {
      // 静默失败
    }
  }, []);

  useEffect(() => {
    // 首次加载：并行请求所有数据，全部完成后关闭全屏加载动画
    Promise.allSettled([
      loadStats(),
      loadMarketTemplates(),
      loadMyTemplates(),
      loadAllTemplates(),
      loadSessions(),
      loadMarketSkills(),
      loadMySkills(),
      loadKnowledgeItems(),
      loadTaskTypes(),
      loadDataSources(),
      loadDocxTemplates(),
      loadFavorites(),
      loadSessionStats(),
    ]).finally(() => setInitialLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reloadAll = useCallback(() => {
    loadStats();
    loadMarketTemplates();
    loadMyTemplates();
    loadAllTemplates();
    loadSessions();
    loadSessionStats();
  }, [loadStats, loadMarketTemplates, loadMyTemplates, loadAllTemplates, loadSessions, loadSessionStats]);

  // P2：卡片实时步骤进度轮询——当存在运行中的 Agent 时，周期性刷新市场/我的列表以推进卡片 step-flow
  const pollingRunningRef = useRef(false);
  pollingRunningRef.current = [...marketTemplates, ...myTemplates].some(t => t.latest_status === 'running');
  useEffect(() => {
    const id = window.setInterval(() => {
      if (pollingRunningRef.current) {
        loadMarketTemplates();
        loadMyTemplates();
      }
    }, 4000);
    return () => window.clearInterval(id);
  }, [loadMarketTemplates, loadMyTemplates]);

  // ====== 统计 ======
  const statsData = useMemo(() => {
    const marketCount = stats?.market_count ?? stats?.market_template_count ?? marketTemplates.length;
    const myCount = stats?.my_count ?? stats?.my_template_count ?? myTemplates.length;
    const templateCount = stats?.template_count ?? stats?.total_templates ?? allTemplates.length;
    const execCount = stats?.session_count ?? stats?.total_sessions ?? sessions.length;
    const successCount = stats?.success_count ?? sessions.filter(s => s.status === 'completed').length;
    const successRate = execCount > 0 ? (successCount / execCount) * 100 : 0;
    return { marketCount, myCount, templateCount, execCount, successCount, successRate };
  }, [stats, marketTemplates, myTemplates, allTemplates, sessions]);

  // ====== 客户端筛选（任务类型分类 + 关键词模糊搜索） ======
  const filteredMarketTemplates = useMemo(() => {
    let list = marketTemplates;
    if (marketTaskType) list = list.filter(t => t.task_type === marketTaskType);
    if (marketKeyword.trim()) {
      const kw = marketKeyword.trim().toLowerCase();
      list = list.filter(t =>
        (t.display_name || '').toLowerCase().includes(kw) ||
        (t.name || '').toLowerCase().includes(kw) ||
        (t.description || '').toLowerCase().includes(kw)
      );
    }
    // 排序：使用次数/更新时间/名称
    const sorted = [...list];
    if (marketSort === 'created_desc') sorted.sort((a, b) => dayjs(b.created_at).valueOf() - dayjs(a.created_at).valueOf());
    else if (marketSort === 'name_asc') sorted.sort((a, b) => (a.display_name || '').localeCompare(b.display_name || '', 'zh'));
    else sorted.sort((a, b) => (b.usage_count ?? 0) - (a.usage_count ?? 0));
    return sorted;
  }, [marketTemplates, marketTaskType, marketKeyword, marketSort]);

  const filteredMyTemplates = useMemo(() => {
    let list = myTemplates;
    if (myStatusFilter === 'running') list = list.filter(t => t.latest_status === 'running');
    else if (myStatusFilter === 'paused') list = list.filter(t => t.is_paused);
    else if (myStatusFilter === 'error') list = list.filter(t => t.latest_status === 'error');
    if (myKeyword.trim()) {
      const kw = myKeyword.trim().toLowerCase();
      list = list.filter(t =>
        (t.display_name || '').toLowerCase().includes(kw) ||
        (t.name || '').toLowerCase().includes(kw) ||
        (t.description || '').toLowerCase().includes(kw)
      );
    }
    // 排序：创建时间/运行次数/成功率
    const sorted = [...list];
    if (mySort === 'run_desc') sorted.sort((a, b) => (b.run_count ?? 0) - (a.run_count ?? 0));
    else if (mySort === 'success_desc') sorted.sort((a, b) => (b.success_rate ?? 0) - (a.success_rate ?? 0));
    else sorted.sort((a, b) => dayjs(b.created_at).valueOf() - dayjs(a.created_at).valueOf());
    return sorted;
  }, [myTemplates, myStatusFilter, myKeyword, mySort]);

  const filteredAllTemplates = useMemo(() => {
    let list = allTemplates;
    if (allTaskType) list = list.filter(t => t.task_type === allTaskType);
    if (allKeyword.trim()) {
      const kw = allKeyword.trim().toLowerCase();
      list = list.filter(t =>
        (t.display_name || '').toLowerCase().includes(kw) ||
        (t.name || '').toLowerCase().includes(kw) ||
        (t.description || '').toLowerCase().includes(kw)
      );
    }
    return list;
  }, [allTemplates, allTaskType, allKeyword]);

  // ====== 创建/编辑模板 ======
  const handleOpenCreateTemplate = () => {
    setEditingTemplate(null);
    templateForm.resetFields();
    templateForm.setFieldsValue({
      icon: 'RobotOutlined',
      task_type: 'free_qa',
      max_steps: 5,
      max_duration_ms: 60000,
      enable_rag: true,
      enable_memory: true,
      visibility: 'private',
      system_prompt: '',
      data_source_ids: [],
      docx_template_ids: [],
      orchestration_steps: [
        { step_name: '', tool_type: 'rag_search', skill_id: undefined, knowledge_item_ids: [], depends_on: [] },
      ],
    });
    // 重置自动编排相关状态
    setGeneratedSteps([]);
    setPreviewPrompt('');
    setPlanRequirement('');
    setTemplateModalOpen(true);
  };

  const handleOpenEditTemplate = (template: AgentTemplate) => {
    setEditingTemplate(template);
    const rawSteps = (template.plan_template?.steps as any[]) || [];
    templateForm.setFieldsValue({
      name: template.name,
      display_name: template.display_name,
      description: template.description,
      icon: template.icon || 'RobotOutlined',
      task_type: template.task_type,
      max_steps: template.max_steps,
      max_duration_ms: template.max_duration_ms,
      enable_rag: template.enable_rag,
      enable_memory: template.enable_memory,
      visibility: template.visibility,
      system_prompt: template.system_prompt || '',
      data_source_ids: template.data_source_ids || [],
      docx_template_ids: template.docx_template_ids || [],
      orchestration_steps: rawSteps.map((s: any) => ({
        step_name: s.step_name || s.name || '',
        tool_type: s.tool_type || 'rag_search',
        skill_id: s.skill_id || undefined,
        knowledge_item_ids: s.knowledge_item_ids || [],
        depends_on: s.depends_on || [],
      })),
    });
    // 重置自动编排相关状态
    setGeneratedSteps([]);
    setPreviewPrompt('');
    setPlanRequirement('');
    setTemplateModalOpen(true);
  };

  // 使用模板：基于现有模板预填充创建 Modal，name 留空由用户填写
  const handleUseTemplate = (template: AgentTemplate) => {
    setEditingTemplate(null);
    const rawSteps = (template.plan_template?.steps as any[]) || [];
    templateForm.resetFields();
    templateForm.setFieldsValue({
      name: '',
      display_name: template.display_name ? `${template.display_name} 副本` : '',
      description: template.description,
      icon: template.icon || 'RobotOutlined',
      task_type: template.task_type,
      max_steps: template.max_steps,
      max_duration_ms: template.max_duration_ms,
      enable_rag: template.enable_rag,
      enable_memory: template.enable_memory,
      visibility: 'private',
      system_prompt: template.system_prompt || '',
      data_source_ids: template.data_source_ids || [],
      docx_template_ids: template.docx_template_ids || [],
      orchestration_steps: rawSteps.length > 0
        ? rawSteps.map((s: any) => ({
            step_name: s.step_name || s.name || '',
            tool_type: s.tool_type || 'rag_search',
            skill_id: s.skill_id || undefined,
            knowledge_item_ids: s.knowledge_item_ids || [],
            depends_on: s.depends_on || [],
          }))
        : [{ step_name: '', tool_type: 'rag_search', skill_id: undefined, knowledge_item_ids: [], depends_on: [] }],
    });
    // 重置自动编排相关状态
    setGeneratedSteps([]);
    setPreviewPrompt('');
    setPlanRequirement('');
    setTemplateModalOpen(true);
  };

  // 自动编排：调用 LLM 根据需求描述生成步骤与系统提示词
  const handleAutoPlan = async () => {
    if (!planRequirement.trim()) {
      message.warning('请输入需求描述');
      return;
    }
    setAutoPlanning(true);
    try {
      const skills = agentSkills.map((s: any) => ({
        id: s.id,
        name: s.name || s.skill_name,
        display_name: s.display_name || s.skill_name || s.name,
        description: s.description,
      }));
      const res = await agentApi.autoPlan({ requirement: planRequirement, available_skills: skills });
      const data = res.data?.data || res.data || {};
      const steps = data.steps || [];
      setGeneratedSteps(steps);
      if (data.system_prompt) {
        templateForm.setFieldValue('system_prompt', data.system_prompt);
      }
      setPreviewPrompt(buildPreviewPrompt(planRequirement, steps, data.system_prompt || templateForm.getFieldValue('system_prompt') || ''));
      message.success('自动编排完成');
    } catch (e: any) {
      showErrorMessage(e, '自动编排失败');
    } finally {
      setAutoPlanning(false);
    }
  };

  const handleSaveTemplate = async () => {
    try {
      const values = await templateForm.validateFields();
      // data_report 用内置「数据源→docx 渲染」计划，步骤留空（避免误覆盖为技能/检索步骤）
      const isDataReport = values.task_type === 'data_report';
      const sourceSteps = isDataReport ? [] : (generatedSteps.length > 0
        ? generatedSteps
        : (values.orchestration_steps || []));
      const steps = sourceSteps.map((s: any, idx: number) => ({
        step_index: idx,
        step_name: s.step_name,
        tool_type: s.tool_type,
        skill_id: s.tool_type === 'prompt_skill' ? (s.skill_id || undefined) : undefined,
        knowledge_item_ids: s.knowledge_item_ids || [],
        depends_on: s.depends_on || [],
      }));
      const payload: any = {
        name: values.name,
        display_name: values.display_name,
        description: values.description,
        icon: values.icon,
        task_type: values.task_type,
        max_steps: values.max_steps,
        max_duration_ms: values.max_duration_ms,
        enable_rag: values.enable_rag,
        enable_memory: values.enable_memory,
        visibility: values.visibility,
        system_prompt: values.system_prompt,
        plan_template: { steps },
        data_source_ids: Array.isArray(values.data_source_ids) ? values.data_source_ids : [],
        docx_template_ids: Array.isArray(values.docx_template_ids) ? values.docx_template_ids : [],
        allowed_skill_ids: steps.map((s: any) => s.skill_id).filter(Boolean),
        allowed_tool_types: Array.from(new Set(steps.map((s: any) => s.tool_type).filter(Boolean))),
      };
      if (editingTemplate) {
        await agentApi.updateTemplate(editingTemplate.id, payload);
        message.success('Agent 已更新');
      } else {
        await agentApi.createTemplate(payload);
        message.success('Agent 已创建');
      }
      setTemplateModalOpen(false);
      setEditingTemplate(null);
      reloadAll();
    } catch (err: any) {
      if (err?.errorFields) return; // 表单校验错误
      showErrorMessage(err, '保存失败');
    }
  };

  const handleDeleteTemplate = (template: AgentTemplate) => {
    if (template.is_system) {
      message.warning('系统模板不可删除');
      return;
    }
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除 Agent "${template.display_name}" 吗？此操作不可恢复。`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await agentApi.deleteTemplate(template.id);
          message.success('删除成功');
          reloadAll();
        } catch (err: any) {
          showErrorMessage(err, '删除失败');
        }
      },
    });
  };

  const handlePublishTemplate = async (template: AgentTemplate) => {
    try {
      await agentApi.publishTemplate(template.id);
      message.success('Agent 已发布到市场');
      reloadAll();
    } catch (err: any) {
      showErrorMessage(err, '发布失败');
    }
  };

  const handleUnpublishTemplate = async (template: AgentTemplate) => {
    try {
      await agentApi.unpublishTemplate(template.id);
      message.success('Agent 已下架');
      reloadAll();
    } catch (err: any) {
      showErrorMessage(err, '下架失败');
    }
  };

  // ===== 高保真整改新增：收藏 / 暂停恢复 =====
  const patchFavoriteFlag = (list: AgentTemplate[], id: string, favorited: boolean) =>
    list.map(t => (t.id === id ? { ...t, is_favorited: favorited } : t));

  const handleToggleFavorite = async (template: AgentTemplate) => {
    try {
      const res = await agentApi.toggleTemplateFavorite(template.id);
      const favorited = !!res.data?.data?.favorited;
      setMarketTemplates(prev => patchFavoriteFlag(prev, template.id, favorited));
      setMyTemplates(prev => patchFavoriteFlag(prev, template.id, favorited));
      setAllTemplates(prev => patchFavoriteFlag(prev, template.id, favorited));
      message.success(favorited ? '已收藏' : '已取消收藏');
      if (activeTab === 'favorites') loadFavorites();
    } catch (err: any) {
      showErrorMessage(err, '收藏操作失败');
    }
  };

  // 卡片「详情」：按设计稿 btn-text → 打开只读详情抽屉（执行流程/数据源/模板/调度）
  const renderDetailButton = (template: AgentTemplate) => (
    <Button
      key="detail"
      size="small"
      type="text"
      icon={<RightOutlined />}
      iconPosition="end"
      onClick={() => handleOpenDetail(template)}
      className="agent-detail-btn"
    >
      详情
    </Button>
  );

  // 打开只读详情抽屉（对齐设计稿五块；并拉取最近会话步骤与输出模板真实预览）
  const handleOpenDetail = (template: AgentTemplate) => {
    setDetailTemplate(template);
    setDetailOpen(true);
    if (dataSources.length === 0) loadDataSources();
    if (docxTemplates.length === 0) loadDocxTemplates();
    // ① 最近一次会话的详细步骤（含耗时/输出）
    setDetailStepsLoading(true);
    setDetailSteps([]);
    (async () => {
      try {
        const sessRes = await agentApi.listSessions({ template_id: template.id, limit: 1 });
        const sess = (sessRes.data || [])[0];
        if (sess) {
          const stepRes = await agentApi.getSessionSteps(sess.id);
          setDetailSteps(stepRes.data || []);
        }
      } catch { /* 忽略：无可展示时使用 card recent_steps 兜底 */ }
      finally { setDetailStepsLoading(false); }
    })();
    // ② 输出模板真实预览（取第一个 docx 模板的解析文本）
    setDetailPreviewLoading(true);
    setDetailPreview('');
    setDetailPreviewError(false);
    (async () => {
      const tplId = template.docx_template_ids?.[0];
      if (!tplId) { setDetailPreviewLoading(false); return; }
      try {
        const res = await agentApi.previewDocxTemplate(tplId);
        const data = res.data?.data || res.data || {};
        setDetailPreview(data.content || '');
      } catch { setDetailPreviewError(true); }
      finally { setDetailPreviewLoading(false); }
    })();
  };

  // 打开配置抽屉（聚合：详情+编辑+上架下架+删除+成员）
  const handleOpenConfig = (template: AgentTemplate) => {
    setConfigTemplate(template);
    setConfigOpen(true);
    if (dataSources.length === 0) loadDataSources();
    if (docxTemplates.length === 0) loadDocxTemplates();
  };

  // 卡片执行/停止切换：运行中显示「停止」，否则显示「执行」
  const isAgentRunning = (template: AgentTemplate) => template.latest_status === 'running';

  // 打开执行确认弹窗（重置调度配置）
  const handleOpenExecConfirm = (template: AgentTemplate) => {
    setExecConfirmTemplate(template);
    setExecConfirmSchedule('none');
    setExecConfirmTime(dayjs('00:00', 'HH:mm'));
    setExecConfirmWeekday(0);
    setExecConfirmDay(1);
    setExecConfirmDefaultInput('');
    setExecConfirmOpen(true);
  };

  // 确认执行：如需调度则保存到模板配置；否则按当前配置立即执行
  const handleConfirmExecute = async () => {
    const t = execConfirmTemplate;
    if (!t) return;
    setExecConfirmOpen(false);
    // 配置了定时调度 → 保存到 Agent 配置，不立即执行
    if (execConfirmSchedule && execConfirmSchedule !== 'none') {
      const schedule = {
        type: execConfirmSchedule,
        time: execConfirmTime ? execConfirmTime.format('HH:mm') : '00:00',
        weekday: execConfirmWeekday ?? 0,
        day_of_month: execConfirmDay ?? 1,
        enabled: true,
      };
      try {
        await agentApi.updateTemplate(t.id, { schedule });
        message.success('已设置定时调度');
        loadMyTemplates();
        reloadAll();
      } catch (e: any) {
        showErrorMessage(e, '设置定时调度失败');
      }
      return;
    }
    // 立即执行：按当前 Agent 配置直接执行
    setSelectedTemplateForExec(t);
    setMyTemplates(prev => prev.map(x => (x.id === t.id ? { ...x, latest_status: 'running' } : x)));
    setExecResult('');
    setExecSteps([]);
    const values = {
      input_text: execConfirmDefaultInput || '',
      knowledge_item_ids: [],
      skill_ids: [],
    };
    await streamExecute(t, values);
    loadMyTemplates();
  };

  // 停止运行中的 Agent：中断客户端 SSE 并取消其后端运行会话
  const handleStopAgent = async (template: AgentTemplate) => {
    const ctrl = execAbortRef.current[template.id];
    if (ctrl) {
      try { ctrl.abort(); } catch { /* ignore */ }
      delete execAbortRef.current[template.id];
    }
    // 兜底：取消该模板的后端 running 会话
    try {
      const res = await agentApi.listSessions({ template_id: template.id, status: 'running', limit: 20 });
      const running = res.data || [];
      for (const s of running) {
        try { await agentApi.cancelSession(s.id); } catch { /* ignore */ }
      }
    } catch { /* ignore */ }
    setExecuting(false);
    setMyTemplates(prev => prev.map(x => (x.id === template.id ? { ...x, latest_status: 'idle' } : x)));
    message.success('已停止');
  };

  // 查看某 Agent 的会话记录（切换到会话记录 Tab 并按其过滤）
  const handleViewLogs = (template: AgentTemplate) => {
    setSessionTemplateId(template.id);
    setSessionSearch('');
    setSessionStatusFilter(undefined);
    setSessionDays(undefined);
    setActiveTab('history');
    loadSessions({ template_id: template.id });
  };

  // ====== Agent 评分 ======
  const handleOpenRating = async (template: AgentTemplate) => {
    setRatingTemplate(template);
    setRatingModalOpen(true);
    setRatingScore(0);
    setRatingComment('');
    setUserRating(null);
    try {
      const res = await agentApi.getTemplateRating(template.id);
      const data = res.data?.data || res.data || {};
      if (data.score !== null && data.score !== undefined) {
        setRatingScore(data.score);
        setRatingComment(data.comment || '');
        setUserRating({ score: data.score, comment: data.comment });
      }
    } catch {
      // 忽略错误，用户可能未评分过
    }
  };

  const handleSubmitRating = async () => {
    if (!ratingTemplate || ratingScore === 0) {
      message.warning('请选择评分');
      return;
    }
    setRatingSubmitting(true);
    try {
      await agentApi.rateTemplate(ratingTemplate.id, { score: ratingScore, comment: ratingComment || undefined });
      message.success('评分成功');
      setRatingModalOpen(false);
      reloadAll();
    } catch (e: any) {
      showErrorMessage(e, '评分失败');
    } finally {
      setRatingSubmitting(false);
    }
  };

  // ====== 执行 Agent（SSE 流式） ======
  const handleOpenExecute = (template: AgentTemplate) => {
    setSelectedTemplateForExec(template);
    execForm.resetFields();
    setExecResult('');
    setExecSteps([]);
    setExecuteModalOpen(true);
  };

  // ====== 成员权限管理（卡片"成员"按钮入口） ======
  const handleOpenMember = (template: AgentTemplate) => {
    setMemberTemplate(template);
    loadMembers(template.id);
    setMemberModalOpen(true);
  };

  const handleAddMember = async (userId: string, role: string) => {
    if (!memberTemplate) return;
    await agentApi.addMember(memberTemplate.id, { user_id: userId, role });
    loadMembers(memberTemplate.id);
  };

  const handleUpdateMemberRole = async (userId: string, role: string) => {
    if (!memberTemplate) return;
    await agentApi.updateMemberRole(memberTemplate.id, userId, { user_id: userId, role });
    loadMembers(memberTemplate.id);
  };

  const handleRemoveMember = async (userId: string) => {
    if (!memberTemplate) return;
    await agentApi.removeMember(memberTemplate.id, userId);
    loadMembers(memberTemplate.id);
  };

  // ====== 生成报告下载 ======
  const handleDownloadReport = async (sessionId: string) => {
    try {
      const res = await agentApi.downloadReport(sessionId);
      const blob = res.data as Blob;
      const disposition = String((res.headers as any)['content-disposition'] || '');
      let filename = 'report.docx';
      const md = disposition.match(/filename\*?=(?:UTF-8''|")([^";]+)/i);
      if (md && md[1]) filename = decodeURIComponent(md[1].replace(/"/g, ''));
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = filename;
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
      message.success('报告已开始下载');
    } catch (err: any) {
      showErrorMessage(err, '报告下载失败');
    }
  };

  // ====== 数据源管理 ======
  const openDsManager = () => {
    setDsEditing(null);
    dsForm.resetFields();
    loadDataSources();
    setDsManagerOpen(true);
  };

  const handleDsNew = () => {
    setDsEditing(null);
    dsForm.resetFields();
    dsForm.setFieldsValue({ source_type: 'postgres' });
    setDsFormTestResult('');
    setDsEditModalOpen(true);
  };

  const handleDsEdit = (ds: AgentDataSource) => {
    setDsEditing(ds);
    dsForm.resetFields();
    dsForm.setFieldsValue({
      name: ds.name,
      display_name: ds.display_name,
      description: ds.description,
      source_type: ds.source_type,
      config: JSON.stringify(ds.config || {}, null, 2),
    });
    setDsFormTestResult('');
    setDsEditModalOpen(true);
  };

  const handleDsSave = async () => {
    let values: any;
    try {
      values = await dsForm.validateFields();
    } catch { return; }
    setDsSaving(true);
    try {
      let config: Record<string, any> = {};
      try { config = JSON.parse(values.config || '{}'); }
      catch { message.error('config 必须是合法 JSON'); return; }
      const payload = {
        display_name: values.display_name,
        description: values.description,
        source_type: values.source_type,
        config,
        status: 'active',
      };
      if (dsEditing) {
        await agentApi.updateDataSource(dsEditing.id, payload);
      } else {
        await agentApi.createDataSource({ ...payload, name: values.name });
      }
      message.success(dsEditing ? '数据源已更新' : '数据源已创建');
      setDsEditModalOpen(false);
      setDsEditing(null);
      loadDataSources();
    } catch (e: any) {
      if (e?.errorFields) return;
      showErrorMessage(e, '保存数据源失败');
    } finally {
      setDsSaving(false);
    }
  };

  const handleDsDelete = (ds: AgentDataSource) => {
    Modal.confirm({
      title: '确认删除数据源',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除数据源「${ds.display_name}」吗？`,
      okText: '确认删除',
      okType: 'danger',
      onOk: async () => {
        try {
          await agentApi.deleteDataSource(ds.id);
          message.success('数据源已删除');
          loadDataSources();
        } catch (e: any) {
          showErrorMessage(e, '删除数据源失败');
        }
      },
    });
  };

  const openDsTest = (ds: AgentDataSource) => {
    setDsTestTarget(ds);
    setDsTestResult('');
    setDsTestModalOpen(true);
  };

  // ====== 数据源成员权限 ======
  const openDsMember = async (ds: AgentDataSource) => {
    setDsMemberTarget(ds);
    setDsMemberOpen(true);
    try {
      const res = await agentApi.listDataSourceMembers(ds.id);
      setDsMembers(res.data || []);
    } catch (e: any) {
      showErrorMessage(e, '加载数据源成员失败');
      setDsMembers([]);
    }
  };
  const reloadDsMembers = async () => {
    if (!dsMemberTarget) return;
    const res = await agentApi.listDataSourceMembers(dsMemberTarget.id);
    setDsMembers(res.data || []);
  };
  const handleDsAddMember = async (userId: string, role: string) => {
    if (!dsMemberTarget) return;
    await agentApi.addDataSourceMember(dsMemberTarget.id, { user_id: userId, role });
    await reloadDsMembers();
  };
  const handleDsUpdateMemberRole = async (userId: string, role: string) => {
    if (!dsMemberTarget) return;
    await agentApi.updateDataSourceMemberRole(dsMemberTarget.id, userId, { user_id: userId, role });
    await reloadDsMembers();
  };
  const handleDsRemoveMember = async (userId: string) => {
    if (!dsMemberTarget) return;
    await agentApi.removeDataSourceMember(dsMemberTarget.id, userId);
    await reloadDsMembers();
  };

  const runDsTest = async () => {
    if (!dsTestTarget) return;
    setDsTestLoading(true);
    setDsTestResult('');
    try {
      const res = await agentApi.testDataSource(dsTestTarget.id, { inject: {} });
      const data = res.data?.data || res.data || {};
      if (data.success) {
        setDsTestResult(
          `查询成功（${data.elapsed_ms}ms，${data.row_count} 行）\n列：${(data.columns || []).join(', ')}\n\n` +
          JSON.stringify(data.rows, null, 2)
        );
      } else {
        setDsTestResult(`查询失败：${data.error || '未知错误'}`);
      }
    } catch (e: any) {
      showErrorMessage(e, '试运行失败');
    } finally {
      setDsTestLoading(false);
    }
  };

  // 新增/编辑表单内「试运行」：用当前填写的 config 验证连通性（不落库）
  const runDsFormTest = async () => {
    let values: any;
    try {
      values = await dsForm.validateFields(['source_type', 'config']);
    } catch { return; }
    setDsFormTestLoading(true);
    setDsFormTestResult('');
    try {
      let config: Record<string, any> = {};
      try { config = JSON.parse(values.config || '{}'); }
      catch { setDsFormTestResult('config 不是合法 JSON'); return; }
      const res = await agentApi.testDataSourceConfig({ source_type: values.source_type, config });
      const data = res.data?.data || res.data || {};
      if (data.success) {
        setDsFormTestResult(
          `✓ 试运行成功（${data.elapsed_ms}ms，${data.row_count} 行）\n列：${(data.columns || []).join(', ')}\n` +
          JSON.stringify(data.rows, null, 2)
        );
      } else {
        setDsFormTestResult(`✗ 失败：${data.error || '未知错误'}`);
      }
    } catch (e: any) {
      showErrorMessage(e, '试运行失败');
    } finally {
      setDsFormTestLoading(false);
    }
  };

  // ====== docx 模板管理 ======
  const openTplManager = () => {
    loadDocxTemplates();
    setTplManagerOpen(true);
  };

  const handleUploadTpl = async () => {
    if (!uplTplName.trim() || !uplTplDisplay.trim()) {
      message.warning('请输入模板名称与显示名称');
      return;
    }
    if (!uplTplFile) {
      message.warning('请选择 .docx 模板文件');
      return;
    }
    setUplTplLoading(true);
    try {
      const fd = new FormData();
      fd.append('name', uplTplName);
      fd.append('display_name', uplTplDisplay);
      fd.append('description', uplTplDesc);
      fd.append('file', uplTplFile);
      await agentApi.uploadDocxTemplate(fd);
      message.success('模板已上传');
      setUplTplName('');
      setUplTplDisplay('');
      setUplTplDesc('');
      setUplTplFile(null);
      loadDocxTemplates();
    } catch (e: any) {
      showErrorMessage(e, '模板上传失败');
    } finally {
      setUplTplLoading(false);
    }
  };

  const handleDeleteTpl = (tpl: AgentDocxTemplate) => {
    Modal.confirm({
      title: '确认删除模板',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除 docx 模板「${tpl.display_name}」吗？`,
      okText: '确认删除',
      okType: 'danger',
      onOk: async () => {
        try {
          await agentApi.deleteDocxTemplate(tpl.id);
          message.success('模板已删除');
          loadDocxTemplates();
        } catch (e: any) {
          showErrorMessage(e, '删除模板失败');
        }
      },
    });
  };

  // ====== 新增自定义任务类型 ======
  const handleCreateTaskType = async () => {
    try {
      const values = await taskTypeForm.validateFields();
      await agentApi.createTaskType({ value: values.value, label: values.label, description: values.description });
      message.success('任务类型已创建');
      setTaskTypeModalOpen(false);
      loadTaskTypes();
    } catch (e: any) {
      if (e?.errorFields) return;
      showErrorMessage(e, '创建任务类型失败');
    }
  };

  // 按模板定位 Agent（会话记录/重新执行需要真实 Agent 配置）
  const findTemplateById = (id?: string): AgentTemplate | null => {
    if (!id) return null;
    return [...myTemplates, ...marketTemplates, ...allTemplates, ...favorites].find(t => t.id === id) || null;
  };

  // SSE 流式执行：以给定模板与 values（含 input_text 等）发起一次 Agent 执行
  const streamExecute = async (template: AgentTemplate, values: any): Promise<boolean> => {
    if (!template) return false;
    setExecuting(true);
    setExecResult('');
    setExecSteps([]);
    let errorMsg: string | null = null;
    const tid = template.id;
    const controller = new AbortController();
    // 若此前已有该模板的执行，先中断旧的
    const old = execAbortRef.current[tid];
    if (old) { try { old.abort(); } catch { /* ignore */ } }
    execAbortRef.current[tid] = controller;
    try {
      const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
      const url = agentApi.executeStreamUrl();
      const response = await fetch(url, {
        method: 'POST',
        signal: controller.signal,
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          agent_template_id: template.id,
          input_text: values.input_text,
          knowledge_item_ids: values.knowledge_item_ids || [],
          skill_ids: values.skill_ids || [],
        }),
      });
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        throw new Error((errData as any)?.detail || 'Agent 执行失败');
      }
      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      let currentEventType = '';
      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split('\n');
        buffer = lines.pop() || '';
        for (const line of lines) {
          if (line.startsWith('event: ')) {
            currentEventType = line.slice(7).trim();
            continue;
          }
          if (line.startsWith('data: ')) {
            const dataStr = line.slice(6);
            let data: any = null;
            try { data = JSON.parse(dataStr); } catch { /* ignore */ }
            if (data) {
              if (currentEventType === 'progress') {
                const idx = typeof data.step_index === 'number' ? data.step_index : 0;
                setExecSteps(prev => {
                  const next = [...prev];
                  for (let i = 0; i < idx; i++) {
                    if (!next[i]) next[i] = { step_index: i, step_name: '', status: 'success' };
                  }
                  next[idx] = {
                    step_index: idx,
                    step_name: data.step_name || `步骤 ${idx + 1}`,
                    status: data.status,
                    total_steps: data.total_steps,
                    message: data.message,
                    error: data.status === 'failed' ? data.message : undefined,
                  };
                  return next;
                });
              } else if (currentEventType === 'token') {
                if (data.token) setExecResult(prev => prev + data.token);
              } else if (currentEventType === 'done') {
                // 执行完成
              } else if (currentEventType === 'error') {
                errorMsg = data.error || data.message || '执行失败';
              } else {
                if (data.token) setExecResult(prev => prev + data.token);
              }
            }
            currentEventType = '';
            continue;
          }
          if (line.trim() === '') {
            currentEventType = '';
          }
        }
      }
      if (errorMsg) throw new Error(errorMsg);
      message.success('Agent 执行完成');
      loadSessions();
      loadStats();
      return true;
    } catch (err: any) {
      message.error(err.message || 'Agent 执行失败');
      return false;
    } finally {
      setExecuting(false);
    }
  };

  const handleRunAgent = async () => {
    if (!selectedTemplateForExec) return;
    let values: any;
    try {
      values = await execForm.validateFields();
    } catch (err: any) {
      if (err?.errorFields) return;
      return;
    }
    // 定时调度：真实提交到 Agent 配置（每天/每周/每月），不立即执行
    const scheduleType = values.schedule_type || 'none';
    if (scheduleType !== 'none') {
      try {
        const schedule = {
          type: scheduleType,
          time: values.schedule_time ? values.schedule_time.format('HH:mm') : '00:00',
          weekday: values.schedule_weekday ?? 0,
          day_of_month: values.schedule_day ?? 1,
          enabled: true,
        };
        await agentApi.updateTemplate(selectedTemplateForExec.id, { schedule });
        message.success('已设置定时调度');
        loadMyTemplates();
      } catch (e: any) {
        showErrorMessage(e, '设置定时调度失败');
      }
      setExecuteModalOpen(false);
      return;
    }
    // 立即执行
    await streamExecute(selectedTemplateForExec, values);
  };

  // ====== 会话详情 ======
  const handleViewSession = async (session: AgentSession) => {
    setSelectedSession(session);
    setSessionSteps([]);
    setSessionDetailOpen(true);
    setSessionDetailLoading(true);
    try {
      const res = await agentApi.getSessionSteps(session.id);
      setSessionSteps(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载会话详情失败');
    } finally {
      setSessionDetailLoading(false);
    }
  };

  // 重新执行：按当前 Agent 配置执行，只需确认弹窗做最后确认
  const handleRetrySession = (session: AgentSession) => {
    const tpl = findTemplateById(session.agent_template_id) ||
      ({ ...session, data_source_ids: [], docx_template_ids: [] } as unknown as AgentTemplate);
    setExecConfirmTemplate(tpl);
    setExecConfirmSchedule('none');
    setExecConfirmTime(dayjs('00:00', 'HH:mm'));
    setExecConfirmWeekday(0);
    setExecConfirmDay(1);
    setExecConfirmDefaultInput(session.input_text || '');
    setExecConfirmOpen(true);
  };

  // ====== 选择器选项 ======
  // Agent 可调用技能 = 我的技能 + 市场技能（去重），供手动步骤技能选择与自动编排可用技能
  const agentSkills = useMemo(() => {
    const seen = new Set<string>();
    const out: any[] = [];
    for (const s of [...mySkills, ...marketSkills]) {
      if (s && s.id && !seen.has(s.id)) { seen.add(s.id); out.push(s); }
    }
    return out;
  }, [mySkills, marketSkills]);
  const skillOptions = useMemo(
    () => agentSkills.map((s: any) => ({ value: s.id, label: s.display_name || s.skill_name || s.name })),
    [agentSkills]
  );
  const knowledgeOptions = useMemo(
    () => knowledgeItems.map((k: any) => ({ value: k.id, label: k.title || k.name })),
    [knowledgeItems]
  );
  const dataSourceOptions = useMemo(
    () => dataSources.map((d) => ({ value: d.id, label: `${d.display_name}（${d.source_type}）` })),
    [dataSources]
  );
  const docxTemplateOptions = useMemo(
    () => docxTemplates.map((t) => ({ value: t.id, label: t.display_name })),
    [docxTemplates]
  );
  const SOURCE_TYPE_LABELS: Record<string, string> = {
    postgres: '主库 PostgreSQL',
    http_api: '外部 HTTP API',
    mysql: '其他数据库(MySQL)',
    orm: '系统数据模型',
    oracle: 'Oracle',
    mongodb: 'MongoDB',
    elasticsearch: 'Elasticsearch',
    hdfs: 'HDFS',
  };
  // 各类型 config JSON 的占位提示 + 说明
  const SOURCE_CONFIG_HINTS: Record<string, { placeholder: string; hint: string }> = {
    postgres: {
      placeholder: '{"sql": "SELECT ... FROM ...", "params": {}, "max_rows": 500}',
      hint: '主库 PostgreSQL：仅允许只读 SELECT。params 支持 {{user.tenant_id}} 等运行时注入；未写 LIMIT 会自动补 500 上限。',
    },
    http_api: {
      placeholder: '{"url": "https://...", "method": "GET", "headers": {}, "auth_type": "none|bearer|basic", "auth_config": {}, "params": {}, "result_path": "", "timeout": 15}',
      hint: '外部 HTTP API：method 支持 GET/POST；auth_type=none/bearer/basic；result_path 用点号提取响应字段（如 data.items）。',
    },
    mysql: {
      placeholder: '{"dsn": "mysql+pymysql://user:pass@host:3306/db", "sql": "SELECT ...", "params": {}, "max_rows": 500, "timeout": 10}',
      hint: 'MySQL：dsn 用 mysql+pymysql 连接串；仅允许只读 SELECT。',
    },
    oracle: {
      placeholder: '{"dsn": "oracle+oracledb://user:pass@host:1521/?service_name=ORCLPDB1", "sql": "SELECT ...", "params": {}, "max_rows": 500, "timeout": 10}',
      hint: 'Oracle：dsn 用 oracle+oracledb 连接串；仅允许只读 SELECT。',
    },
    mongodb: {
      placeholder: '{"uri": "mongodb://localhost:27017", "db": "mydb", "collection": "mycoll", "filter": {}, "pipeline": [], "limit": 500, "timeout": 15}',
      hint: 'MongoDB：uri/db/collection 必填；filter 为 find 过滤，pipeline 为聚合管道（二选一）；返回文档列表。',
    },
    elasticsearch: {
      placeholder: '{"index": "my_index", "query": {"query": {"match_all": {}}}, "size": 20, "timeout": 15}',
      hint: 'Elasticsearch：index 必填；query 为 ES 检索体（默认 match_all）；返回 _source 文档。',
    },
    hdfs: {
      placeholder: '{"endpoint": "http://namenode:9870", "path": "/data/file.csv", "separator": ",", "timeout": 15}',
      hint: 'HDFS：经 WebHDFS REST 读取 path 文件内容，每行一条记录（separator 用于展示列分隔，默认逗号）。',
    },
    orm: {
      placeholder: '{"model": "KnowledgeItem", "query_spec": {"fields": [], "filters": {}, "order_by": "-created_at", "limit": 100}}',
      hint: '系统数据模型：model 取白名单（KnowledgeItem/QAPair/KnowledgeBase/AgentSession/ChatMessage）；按 query_spec 查询。',
    },
  };

  // ====== 执行步骤可视化（Steps） ======
  const execStepsItems = execSteps.map((s: any, idx: number) => {
    let status: 'wait' | 'process' | 'finish' | 'error' = 'wait';
    if (s.status === 'success') status = 'finish';
    else if (s.status === 'failed') status = 'error';
    else if (s.status === 'running') status = 'process';
    const item: any = {
      title: s.step_name || `步骤 ${idx + 1}`,
      status,
    };
    if (s.status === 'running') item.icon = <LoadingOutlined />;
    if (s.error) item.description = <Text type="danger" style={{ fontSize: 12 }}>{s.error}</Text>;
    return item;
  });

  // ====== 渲染辅助 ======

  // ==== 高保真整改：卡片可视化辅助函数 ====
  // 图标按任务类型配变体
  const agentIconVariant = (t: AgentTemplate) => {
    const tt = t.task_type || '';
    if (tt === 'data_report' || tt === 'report_generate' || tt === 'email_writer') return 'variant-gold';
    if (tt === 'compare_analysis' || tt === 'summary' || tt === 'extraction') return 'variant-teal';
    return 'variant-primary';
  };
  // 运行状态徽章（pulse 点）
  const agentStatusBadge = (t: AgentTemplate) => {
    if (t.is_paused) return <span className="agent-status paused"><span className="agent-status-dot" />已暂停</span>;
    if (t.latest_status === 'running') return <span className="agent-status running"><span className="agent-status-dot" />运行中</span>;
    return <span className="agent-status idle"><span className="agent-status-dot" />空闲</span>;
  };
  // 执行流程水平步骤预览
  const stepIconFor = (state: string) => {
    if (state === 'done') return <CheckCircleOutlined />;
    if (state === 'active') return <LoadingOutlined className="agent-step-loading" />;
    if (state === 'failed') return <CloseCircleOutlined />;
    return null; // pending：空心圆点，不打勾
  };

  const renderStepFlow = (t: AgentTemplate) => {
    const steps = (t.recent_steps && t.recent_steps.length > 0)
      ? t.recent_steps
      : ((t.plan_template?.steps as any[]) || []).map((s: any) => ({ step_name: s.step_name || '步骤', status: 'pending' }));
    if (steps.length === 0) return null;
    const doneCount = steps.filter(s => s.status === 'success' || s.status === 'completed').length;
    const failedCount = steps.filter(s => s.status === 'failed' || s.status === 'error').length;
    const inFlight = steps.some(s => s.status === 'running' || s.status === 'active');
    // 展示进度：done 数 + （正在执行则 +1 active）
    const progress = inFlight ? doneCount + 1 : doneCount;
    const statusFor = (s: any) => {
      if (s.status === 'success' || s.status === 'completed') return 'done';
      if (s.status === 'running' || s.status === 'active') return 'active';
      if (s.status === 'failed' || s.status === 'error') return 'failed';
      return 'pending';
    };
    let titleText: string;
    if (inFlight) {
      titleText = `进度 ${Math.min(progress, steps.length)}/${steps.length}`;
    } else if (doneCount === 0 && failedCount === 0) {
      titleText = `未开始 0/${steps.length}`;
    } else {
      titleText = failedCount > 0 && doneCount === 0
        ? `失败 ${Math.min(failedCount, steps.length)}/${steps.length}`
        : `已完成 ${Math.min(doneCount, steps.length)}/${steps.length}`;
    }
    return (
      <div>
        <div className="step-flow-title">
          <ExperimentOutlined /> 执行流程 · {titleText}
        </div>
        <div className="step-flow">
          {steps.map((s, idx) => (
            <React.Fragment key={idx}>
              <div className={`step-node ${statusFor(s)}`} title={s.step_name}>
                <div className="step-node-circle">{stepIconFor(statusFor(s))}</div>
                <div className="step-node-label">{s.step_name}</div>
              </div>
              {idx < steps.length - 1 && <span className="step-arrow">›</span>}
            </React.Fragment>
          ))}
        </div>
      </div>
    );
  };
  // 详情抽屉：纵向执行流程（对齐设计稿 vflow）
  // 中文总结"做了什么"：按工具类型 + 步骤实际内容生成一句描述
  const stepActionPhrase = (s: any, inputText?: string) => {
    const tt = s.tool_type || '';
    const name = (s.step_name || '').trim();
    const input = (inputText || '').trim();
    const out = (s.output_text || '').trim();
    switch (tt) {
      case 'data_source':
        return '从数据源拉取数据并执行查询' + (input ? `（${input.slice(0, 30)}）` : '');
      case 'rag_search':
        return '在知识库中检索相关条目并召回上下文' + (input ? `（基于「${input.slice(0, 24)}」）` : '');
      case 'prompt_skill':
        return input ? `调用技能执行「${input.slice(0, 24)}」` : '调用技能执行处理并输出结果';
      case 'docx_render':
        return '基于分析结果套用输出模板生成结构化报告';
      case 'function':
        return name ? `执行函数「${name}」` : '执行函数调用';
      default:
        return name ? name : '执行处理步骤';
    }
  };
  const drawStepDesc = (s: any) => {
    const parts: string[] = [stepActionPhrase(s)];
    if (typeof s.duration_ms === 'number') parts.push(`耗时 ${(s.duration_ms / 1000).toFixed(1)}s`);
    const stable = parts.join(' · ');
    const out = (s.output_text || '').trim();
    return { stable, out };
  };
  const DrawerStepFlow = ({ template, stepsOverride }: { template: AgentTemplate; stepsOverride?: any[] }) => {
    const steps = (stepsOverride && stepsOverride.length > 0)
      ? stepsOverride
      : (template.recent_steps && template.recent_steps.length > 0
        ? template.recent_steps
        : ((template.plan_template?.steps as any[]) || []).map((s: any) => ({ step_name: s.step_name || '步骤', status: 'pending' })));
    if (steps.length === 0) return <Text type="secondary" style={{ fontSize: 13 }}>暂无执行步骤记录</Text>;
    const sv = (s: any) => (s.status === 'success' || s.status === 'completed' ? 'done'
      : (s.status === 'running' || s.status === 'active' ? 'active'
        : (s.status === 'failed' || s.status === 'error' ? 'failed' : 'pending')));
    const labelMap: Record<string, string> = { done: '已完成', active: '进行中', pending: '待执行', failed: '失败' };
    return (
      <Spin spinning={detailStepsLoading}>
        <div className="agent-vflow">
          {steps.map((s, idx) => {
            const st = sv(s);
            const last = idx === steps.length - 1;
            const { stable, out } = drawStepDesc(s);
            return (
              <div className="agent-vflow-node" key={idx}>
                <div className="agent-vflow-node-left">
                  <div className={`agent-vflow-node-circle ${st}`}>{stepIconFor(st)}</div>
                  {!last && <div className="agent-vflow-line" />}
                </div>
                <div className="agent-vflow-node-content">
                  <div className="agent-vflow-step-title">
                    {s.step_name}
                    <span className={`agent-vflow-step-status ${st}`}> · {labelMap[st]}</span>
                  </div>
                  {stable && <div className="agent-vflow-step-desc">{stable}</div>}
                  {out && (
                    <div className="agent-vflow-step-output" title={out}>
                      <Text type="secondary" style={{ fontSize: 11 }}>{out}</Text>
                    </div>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </Spin>
    );
  };
  // 详情抽屉：调度配置（只读呈现，设计稿 schedule-config）
  const DrawerSchedule = ({ schedule }: { schedule?: AgentTemplate['schedule'] }) => {
    if (!schedule || schedule.type === undefined) {
      return (
        <>
          <div className="agent-sched-field">
            <span className="agent-sched-label">调度状态</span>
            <span className="agent-sched-value off">未设置 · 实时执行</span>
          </div>
        </>
      );
    }
    const t = schedule.type;
    const weekNames = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
    const cycleLabel = t === 'daily' ? `每天 ${schedule.time || '00:00'}`
      : t === 'weekly' ? `每周 ${weekNames[Number(schedule.weekday ?? 0)] || ''} ${schedule.time || '00:00'}`
      : t === 'monthly' ? `每月 ${schedule.day_of_month ?? 1} 日 ${schedule.time || '00:00'}`
      : '实时';
    return (
      <>
        <div className="agent-sched-field">
          <span className="agent-sched-label">执行周期</span>
          <span className="agent-sched-value">{cycleLabel}</span>
        </div>
        <div className="agent-sched-field">
          <span className="agent-sched-label">调度状态</span>
          <span className="agent-sched-value">{schedule.enabled === false ? '已关闭' : '已开启'}</span>
        </div>
        <div className="agent-sched-field">
          <span className="agent-sched-label">下次执行</span>
          <span className="agent-sched-value">{t === 'daily' ? '每日 ' + (schedule.time || '00:00') : '(按周期自动触发)'}</span>
        </div>
      </>
    );
  };
  // 数据源药丸（优先用后端下发的名称，缺省时用前端数据源列表兜底）
  const renderSourcePills = (t: AgentTemplate) => {
    let names = t.data_source_names || [];
    if (names.length === 0 && t.data_source_ids && t.data_source_ids.length > 0) {
      names = t.data_source_ids
        .map(id => dataSources.find(d => d.id === id)?.display_name || '')
        .filter(Boolean);
    }
    if (names.length === 0) {
      return <span className="source-pill empty">无数据源</span>;
    }
    return (
      <div className="source-pills">
        {names.map((n, i) => <span key={i} className="source-pill"><DatabaseOutlined /> {n}</span>)}
      </div>
    );
  };
  // 调度时间描述
  const scheduleLabel = (t: AgentTemplate) => {
    const sched = t.schedule || {};
    const type = sched.type;
    if (type === 'daily') return `每日 ${sched.time || '00:00'}`;
    if (type === 'weekly') {
      const wd = Number(sched.weekday ?? 0);
      const names = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
      return `${names[wd] || '周一'} ${sched.time || '00:00'}`;
    }
    if (type === 'monthly') return `每月 ${sched.day_of_month || '1'} 日 ${sched.time || '00:00'}`;
    return '实时';
  };
  // 会话记录表格状态徽章（对齐技能市场执行历史）
  const agentSessionStatusTag = (s: AgentSession) => {
    const st = s.status;
    if (st === 'completed') return <span className="history-status-tag success" style={{ margin: 0 }}><CheckCircleOutlined /> 成功</span>;
    if (st === 'failed') return <span className="history-status-tag failed" style={{ margin: 0 }}><StopOutlined /> 失败</span>;
    if (st === 'cancelled') return <span className="history-status-tag cancelled" style={{ margin: 0 }}><CloseCircleOutlined /> 已取消</span>;
    return <span className="history-status-tag running" style={{ margin: 0 }}><ThunderboltOutlined /> 运行中</span>;
  };
  // 会话记录 Tab 顶部统计卡
  const renderSessionStatCards = () => {
    const total = sessionStats.total ?? sessionStats.total_count ?? 0;
    const today = sessionStats.today_count ?? sessionStats.today ?? 0;
    const successRate = sessionStats.success_rate ?? 0;
    const avgMs = sessionStats.avg_duration_ms ?? 0;
    const cards = [
      { title: '总会话数', value: total, unit: '次', icon: <HistoryOutlined /> },
      { title: '今日会话', value: today, unit: '次', icon: <RocketOutlined /> },
      { title: '成功率', value: successRate.toFixed(1), unit: '%', icon: <CheckCircleOutlined /> },
      { title: '平均耗时', value: avgMs ? (avgMs / 1000).toFixed(1) : '-', unit: avgMs ? 's' : '', icon: <ThunderboltOutlined /> },
    ];
    return (
      <Row gutter={[16, 16]}>
        {cards.map((c, i) => (
          <Col xs={12} sm={6} key={i}>
            <div className="stat-card">
              <div className="stat-card-title">{c.icon} {c.title}</div>
              <div className="stat-card-value">{c.value}<span className="unit">{c.unit}</span></div>
            </div>
          </Col>
        ))}
      </Row>
    );
  };

  // 会话记录：成功/失败/运行中统计数量（供过滤 chips）
  const sessionCounts = useMemo(() => {
    const c = { success: 0, failed: 0, running: 0 };
    sessions.forEach(s => {
      if (s.status === 'completed') c.success++;
      else if (s.status === 'failed') c.failed++;
      else if (s.status === 'cancelled') { /* cancelled 归入失败灰显 */ }
      else c.running++;
    });
    return c;
  }, [sessions]);

  const renderStatsBlock = () => (
    <Row gutter={16}>
      <Col span={4}>
        <Card size="small"><Statistic title="市场Agent" value={statsData.marketCount} prefix={<ShopOutlined />} /></Card>
      </Col>
      <Col span={4}>
        <Card size="small"><Statistic title="我的Agent" value={statsData.myCount} prefix={<UserOutlined />} /></Card>
      </Col>
      <Col span={4}>
        <Card size="small"><Statistic title="模板总数" value={statsData.templateCount} prefix={<AppstoreOutlined />} /></Card>
      </Col>
      <Col span={4}>
        <Card size="small"><Statistic title="执行总数" value={statsData.execCount} prefix={<HistoryOutlined />} /></Card>
      </Col>
      <Col span={4}>
        <Card size="small"><Statistic title="成功执行" value={statsData.successCount} prefix={<CheckCircleOutlined />} valueStyle={{ color: '#52c41a' }} /></Card>
      </Col>
      <Col span={4}>
        <Card size="small"><Statistic title="成功率" value={statsData.execCount ? statsData.successRate.toFixed(1) : '0.0'} suffix="%" /></Card>
      </Col>
    </Row>
  );

  const renderAgentCard = (template: AgentTemplate, actions: React.ReactNode[], showStatus?: boolean) => (
    <Col key={template.id} xs={24} sm={12} lg={12} xl={8}>
      <div className="agent-card">
        <div className="agent-card-head">
          <div className="agent-card-head-left">
            <span className={`agent-icon ${agentIconVariant(template)}`}>{getIcon(template.icon)}</span>
            <div>
              <div className="agent-name-row">
                <Text strong ellipsis={{ tooltip: template.display_name }} className="agent-name">{template.display_name}</Text>
                <span className="agent-version">v{template.version}</span>
              </div>
              {showStatus ? (
                <div style={{ marginTop: 4, display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                  {agentStatusBadge(template)}
                  {template.status === 'published' && (
                    <span className="agent-status-list-tag"><CheckCircleOutlined /> 已上架</span>
                  )}
                </div>
              ) : (
                <div style={{ marginTop: 4 }}>
                  <Tag color={taskTypeColor(template.task_type)} style={{ borderRadius: 10, margin: 0 }}>
                    {taskTypeLabel(template.task_type) || '自由问答'}
                  </Tag>
                </div>
              )}
            </div>
          </div>
          <button
            className={`agent-bookmark${template.is_favorited ? ' active' : ''}`}
            title={template.is_favorited ? '取消收藏' : '收藏'}
            onClick={(e) => { e.stopPropagation(); handleToggleFavorite(template); }}
          >
            {template.is_favorited ? <StarFilled /> : <StarOutlined />}
          </button>
        </div>
        <Paragraph className="agent-desc" ellipsis={{ rows: 2 }}>
          {template.description || '暂无描述'}
        </Paragraph>
        {renderStepFlow(template)}
        {!showStatus && renderSourcePills(template)}
        <div className="agent-card-footer">
          <div className="agent-card-meta">
            <span className="meta-item" title="调度时间"><ClockCircleOutlined /> {scheduleLabel(template)}</span>
            <span className="meta-item" title="上次运行"><ThunderboltOutlined /> {template.last_run_at ? dayjs.utc(template.last_run_at).tz('Asia/Shanghai').format('MM-DD HH:mm') : '未运行'}</span>
            <span className="meta-item" title="运行次数"><AppstoreOutlined /> {template.run_count ?? 0} 次</span>
            {showStatus && (
              <span className="meta-item" title="成功率"><RocketOutlined /> <strong>{(template.success_rate ?? 0).toFixed(1)}%</strong></span>
            )}
          </div>
          <div className="agent-actions">
            <Space size="small" wrap>
              {actions}
            </Space>
          </div>
        </div>
      </div>
    </Col>
  );

  const renderTemplateCard = (template: AgentTemplate) => (
    <Col key={template.id} xs={24} sm={12} lg={12} xl={8}>
      <div className="skill-card">
        <div className="skill-card-head">
          <div className="skill-card-head-left">
            <span className="skill-card-icon cat-file">{getIcon(template.icon)}</span>
            {template.is_system && <span className="skill-cat-tag">系统</span>}
          </div>
          <span className="skill-cat-tag">{taskTypeLabel(template.task_type)}</span>
        </div>
        <div>
          <div className="skill-name-row">
            <Text strong ellipsis={{ tooltip: template.display_name }} className="skill-name">{template.display_name}</Text>
            <span className="skill-version">v{template.version}</span>
          </div>
          <Paragraph className="skill-desc" ellipsis={{ rows: 2 }}>
            {template.description || '暂无描述'}
          </Paragraph>
        </div>
        <div className="skill-card-footer">
          <div className="skill-card-meta" style={{ justifyContent: 'space-between' }}>
            <span className="skill-usage"><RocketOutlined /> {template.usage_count ?? 0}</span>
            {template.updated_at && (
              <span className="skill-usage">{dayjs(template.updated_at).format('YYYY-MM-DD')}</span>
            )}
          </div>
          <div className="skill-actions">
            <Space size="small" wrap>
              <Button size="small" type="primary" icon={<CopyOutlined />} onClick={() => handleUseTemplate(template)}>使用模板</Button>
              {!template.is_system && (
                <>
                  <Button size="small" icon={<EditOutlined />} onClick={() => handleOpenEditTemplate(template)}>编辑</Button>
                  <Button size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteTemplate(template)} />
                </>
              )}
            </Space>
          </div>
        </div>
      </div>
    </Col>
  );

  // 首次加载：全屏 Spin，避免渲染空壳闪烁
  if (initialLoading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', justifyContent: 'center', alignItems: 'center', height: '60vh', gap: 16 }}>
        <Spin size="large" />
        <Text type="secondary">加载 Agent 市场…</Text>
      </div>
    );
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Title level={4} style={{ marginBottom: 4 }}>
          <RobotOutlined style={{ marginRight: 8 }} />
          Agent 市场
        </Title>
        <Text type="secondary">
          Agent 支持多步骤编排，可在提示词中引用多个技能和知识条目协同执行
        </Text>
      </div>

      <div style={{ marginBottom: 16 }}>{renderStatsBlock()}</div>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: 'market',
            label: <span><ShopOutlined /> Agent 市场</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <Space>
                    <Select
                      allowClear
                      placeholder="任务类型筛选"
                      style={{ width: 160 }}
                      value={marketTaskType}
                      onChange={setMarketTaskType}
                      options={taskTypeOptions}
                    />
                    <Input
                      allowClear
                      placeholder="搜索 Agent 名称/标识/描述"
                      style={{ width: 260 }}
                      prefix={<SearchOutlined />}
                      value={marketKeyword}
                      onChange={(e) => setMarketKeyword(e.target.value)}
                    />
                  </Space>
                  <Select
                    value={marketSort}
                    onChange={setMarketSort}
                    style={{ width: 140 }}
                    options={[
                      { value: 'usage_desc', label: '使用次数排序' },
                      { value: 'created_desc', label: '更新时间排序' },
                      { value: 'name_asc', label: '名称排序' },
                    ]}
                  />
                </div>
                <Spin spinning={marketLoading}>
                  {filteredMarketTemplates.length === 0 && !marketLoading ? (
                    <Empty description={marketTemplates.length === 0 ? "暂无市场 Agent" : "没有匹配的 Agent"} />
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredMarketTemplates.map(t => renderAgentCard(t, [
                        <Button key="use" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenExecute(t)}>使用</Button>,
                        <Button key="config" size="small" icon={<EditOutlined />} onClick={() => handleOpenConfig(t)}>配置</Button>,
                        renderDetailButton(t),
                      ]))}
                    </Row>
                  )}
                </Spin>
              </div>
            ),
          },
          {
            key: 'my',
            label: <span><UserOutlined /> 我的 Agent</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <div className="filter-chips">
                    <span className={`filter-chip${myStatusFilter === 'all' ? ' active' : ''}`} onClick={() => setMyStatusFilter('all')}>全部<span className="chip-count">{myTemplates.length}</span></span>
                    <span className={`filter-chip${myStatusFilter === 'running' ? ' active' : ''}`} onClick={() => setMyStatusFilter('running')}>运行中<span className="chip-count">{myTemplates.filter(t => t.latest_status === 'running').length}</span></span>
                    <span className={`filter-chip${myStatusFilter === 'paused' ? ' active' : ''}`} onClick={() => setMyStatusFilter('paused')}>已暂停<span className="chip-count">{myTemplates.filter(t => t.is_paused).length}</span></span>
                    <span className={`filter-chip${myStatusFilter === 'error' ? ' active' : ''}`} onClick={() => setMyStatusFilter('error')}>错误<span className="chip-count">{myTemplates.filter(t => t.latest_status === 'error').length}</span></span>
                    <Input
                      allowClear
                      placeholder="搜索 Agent 名称/标识/描述"
                      style={{ width: 220 }}
                      prefix={<SearchOutlined />}
                      value={myKeyword}
                      onChange={(e) => setMyKeyword(e.target.value)}
                    />
                  </div>
                  <Space>
                    <Select
                      value={mySort}
                      onChange={setMySort}
                      style={{ width: 140 }}
                      options={[
                        { value: 'created_desc', label: '创建时间排序' },
                        { value: 'run_desc', label: '运行次数排序' },
                        { value: 'success_desc', label: '成功率排序' },
                      ]}
                    />
                    <Button icon={<DatabaseOutlined />} onClick={openDsManager}>数据源</Button>
                    <Button icon={<FileWordOutlined />} onClick={openTplManager}>docx模板</Button>
                    <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenCreateTemplate}>创建 Agent</Button>
                  </Space>
                </div>
                <Spin spinning={myLoading}>
                  {filteredMyTemplates.length === 0 && !myLoading ? (
                    <Empty description={myTemplates.length === 0 ? "还没有 Agent，点击右上角创建" : "没有匹配的 Agent"} />
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredMyTemplates.map(t => renderAgentCard(t, [
                        <Button
                          key="exec"
                          type="primary"
                          size="small"
                          icon={isAgentRunning(t) ? <StopOutlined /> : <PlayCircleOutlined />}
                          onClick={() => (isAgentRunning(t) ? handleStopAgent(t) : handleOpenExecConfirm(t))}
                        >
                          {isAgentRunning(t) ? '停止' : '执行'}
                        </Button>,
                        <Button key="config" size="small" icon={<EditOutlined />} onClick={() => handleOpenConfig(t)}>配置</Button>,
                        renderDetailButton(t),
                        <Button key="log" size="small" icon={<HistoryOutlined />} onClick={() => handleViewLogs(t)}>查看日志</Button>,
                      ], true))}
                    </Row>
                  )}
                </Spin>
              </div>
            ),
          },
          {
            key: 'favorites',
            label: <span><StarOutlined /> 我的收藏</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Text type="secondary">收藏的 Agent，可在市场或我的 Agent 中点击星标收藏</Text>
                  <Button onClick={loadFavorites} icon={<ReloadOutlined />}>刷新</Button>
                </div>
                <Spin spinning={favLoading}>
                  {favorites.length === 0 && !favLoading ? (
                    <Card style={{ textAlign: 'center', padding: '40px 0', borderRadius: 14 }}>
                      <Empty description="暂无收藏，在市场或我的 Agent 中点击星标收藏" />
                    </Card>
                  ) : (
                    <Row gutter={[24, 24]}>
                      {favorites.map(t => renderAgentCard(t, [
                        <Button key="unfav" size="small" icon={<StarOutlined />} onClick={() => handleToggleFavorite(t)}>取消收藏</Button>,
                        <Button key="config" size="small" icon={<EditOutlined />} onClick={() => handleOpenConfig(t)}>配置</Button>,
                        renderDetailButton(t),
                        <Button key="use-fav" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenExecConfirm(t)}>使用</Button>,
                      ]))}
                    </Row>
                  )}
                </Spin>
              </div>
            ),
          },
          {
            key: 'templates',
            label: <span><AppstoreOutlined /> Agent 模板</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Space>
                    <Select
                      allowClear
                      placeholder="任务类型筛选"
                      style={{ width: 160 }}
                      value={allTaskType}
                      onChange={setAllTaskType}
                      options={taskTypeOptions}
                    />
                    <Input
                      allowClear
                      placeholder="搜索模板名称/标识/描述"
                      style={{ width: 260 }}
                      prefix={<SearchOutlined />}
                      value={allKeyword}
                      onChange={(e) => setAllKeyword(e.target.value)}
                    />
                  </Space>
                  <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenCreateTemplate}>创建模板</Button>
                </div>
                <Spin spinning={templateLoading}>
                  {filteredAllTemplates.length === 0 && !templateLoading ? (
                    <Empty description={allTemplates.length === 0 ? "暂无模板" : "没有匹配的模板"} />
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredAllTemplates.map(t => renderTemplateCard(t))}
                    </Row>
                  )}
                </Spin>
              </div>
            ),
          },
          {
            key: 'history',
            label: <span><HistoryOutlined /> 会话记录</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16 }}>{renderSessionStatCards()}</div>

                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <Space>
                    <Input
                      allowClear
                      placeholder="搜索会话ID/Agent名称"
                      style={{ width: 200 }}
                      prefix={<SearchOutlined />}
                      value={sessionSearch}
                      onChange={(e) => setSessionSearch(e.target.value)}
                      onPressEnter={() => loadSessions({ keyword: sessionSearch, status: sessionStatusFilter, days: sessionDays, template_id: sessionTemplateId })}
                    />
                    <Select
                      allowClear
                      placeholder="状态筛选"
                      style={{ width: 120 }}
                      value={sessionStatusFilter}
                      onChange={setSessionStatusFilter}
                      options={[
                        { label: '成功', value: 'completed' },
                        { label: '失败', value: 'failed' },
                        { label: '运行中', value: 'running' },
                      ]}
                    />
                    <Select
                      allowClear
                      placeholder="时间范围"
                      style={{ width: 120 }}
                      value={sessionDays}
                      onChange={setSessionDays}
                      options={[
                        { label: '今天', value: 1 },
                        { label: '近7天', value: 7 },
                        { label: '近30天', value: 30 },
                      ]}
                    />
                    <Button
                      type="primary"
                      icon={<SearchOutlined />}
                      onClick={() => loadSessions({ keyword: sessionSearch, status: sessionStatusFilter, days: sessionDays, template_id: sessionTemplateId })}
                    >
                      搜索
                    </Button>
                  </Space>
                  <Space>
                    <Text type="secondary">最近 {sessions.length} 条 Agent 执行记录</Text>
                    <Button onClick={() => loadSessions({ keyword: sessionSearch, status: sessionStatusFilter, days: sessionDays, template_id: sessionTemplateId })} icon={<ReloadOutlined />}>刷新</Button>
                  </Space>
                </div>

                <div style={{ marginBottom: 16 }} className="filter-chips">
                  <span className={`filter-chip${!sessionStatusFilter ? ' active' : ''}`} onClick={() => { setSessionStatusFilter(undefined); }}>全部<span className="chip-count">{sessions.length}</span></span>
                  <span className={`filter-chip${sessionStatusFilter === 'completed' ? ' active' : ''}`} onClick={() => { setSessionStatusFilter('completed'); }}>成功<span className="chip-count">{sessionCounts.success}</span></span>
                  <span className={`filter-chip${sessionStatusFilter === 'failed' ? ' active' : ''}`} onClick={() => { setSessionStatusFilter('failed'); }}>失败<span className="chip-count">{sessionCounts.failed}</span></span>
                  <span className={`filter-chip${sessionStatusFilter === 'running' ? ' active' : ''}`} onClick={() => { setSessionStatusFilter('running'); }}>运行中<span className="chip-count">{sessionCounts.running}</span></span>
                </div>

                <Spin spinning={historyLoading}>
                  <Table
                    rowKey="id"
                    loading={historyLoading}
                    dataSource={sessions}
                    pagination={{ pageSize: 10, showSizeChanger: false, showTotal: (t) => `共 ${t} 条` }}
                    scroll={{ x: 900 }}
                    columns={[
                      {
                        title: '会话ID',
                        dataIndex: 'id',
                        width: 220,
                        render: (id: string) => <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-tertiary)' }} title={id}>{id.slice(0, 12)}…</span>,
                      },
                      {
                        title: 'Agent 名称',
                        dataIndex: 'name',
                        width: 180,
                        render: (v: string, r) => {
                          const tpl = findTemplateById(r.agent_template_id);
                          return <Text strong>{tpl?.display_name || r.name || '未命名 Agent'}</Text>;
                        },
                      },
                      {
                        title: '触发方式',
                        dataIndex: 'trigger',
                        width: 100,
                        render: (v: string) => <span className="agent-table-trigger">{v || '手动'}</span>,
                      },
                      {
                        title: '状态',
                        dataIndex: 'status',
                        width: 100,
                        render: (_: string, r) => agentSessionStatusTag(r),
                      },
                      {
                        title: '开始时间',
                        dataIndex: 'created_at',
                        width: 150,
                        render: (v: string) => dayjs.utc(v).tz('Asia/Shanghai').format('YYYY-MM-DD HH:mm'),
                      },
                      {
                        title: '耗时',
                        dataIndex: 'total_duration_ms',
                        width: 90,
                        render: (v: number) => (v ? `${(v / 1000).toFixed(1)}s` : '-'),
                      },
                      {
                        title: '操作',
                        key: 'action',
                        width: 180,
                        fixed: 'right',
                        render: (_: string, r: AgentSession) => (
                          <Space size="small" wrap>
                            <Button size="small" icon={<SearchOutlined />} onClick={() => handleViewSession(r)}>查看详情</Button>
                            <Button size="small" type="primary" icon={<ReloadOutlined />} onClick={() => handleRetrySession(r)}>重新执行</Button>
                          </Space>
                        ),
                      },
                    ]}
                  />
                </Spin>
              </div>
            ),
          },
        ]}
      />

      {/* 创建/编辑 Agent 模板 Modal */}
      <Modal
        title={editingTemplate ? '编辑 Agent' : '创建 Agent'}
        open={templateModalOpen}
        onCancel={() => { setTemplateModalOpen(false); setEditingTemplate(null); }}
        onOk={handleSaveTemplate}
        width={760}
        okText="保存"
        destroyOnClose
      >
        <Form form={templateForm} layout="vertical">
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="name"
                label="模板标识名"
                rules={[
                  { required: true, message: '请输入标识名' },
                  { pattern: /^[a-zA-Z][a-zA-Z0-9_]{0,99}$/, message: '英文字母开头，仅含英文/数字/下划线' },
                ]}
                extra="唯一标识，创建后不可修改"
              >
                <Input placeholder="如：doc_summary_agent" disabled={!!editingTemplate} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
                <Input placeholder="如：文档摘要 Agent" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="description" label="描述">
            <TextArea rows={2} placeholder="Agent 功能描述" />
          </Form.Item>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="icon" label="图标">
                <Select options={ICON_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="task_type" label="任务类型">
                <Select
                  options={taskTypeOptions}
                  placeholder="选择任务类型"
                  allowClear
                  dropdownRender={(menu) => (
                    <>
                      {menu}
                      <Divider style={{ margin: '8px 0' }} />
                      <Button
                        type="text"
                        block
                        icon={<PlusOutlined />}
                        onClick={() => { taskTypeForm.resetFields(); setTaskTypeModalOpen(true); }}
                      >
                        新增自定义类型
                      </Button>
                    </>
                  )}
                />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="visibility" label="可见性">
                <Select options={VISIBILITY_OPTIONS} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="max_steps" label="最大步数" rules={[{ required: true, message: '请输入最大步数' }]}>
                <InputNumber min={1} max={20} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="max_duration_ms" label="最大时长(ms)" rules={[{ required: true, message: '请输入最大时长' }]}>
                <InputNumber min={1000} max={600000} style={{ width: '100%' }} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="enable_rag" label="RAG 检索" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="enable_memory" label="短期记忆" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="data_source_ids" label="数据源" extra="用于 data_report 报告生成，可多选">
                <Select
                  mode="multiple"
                  placeholder="选择数据源（可选）"
                  options={dataSourceOptions}
                  optionFilterProp="label"
                  showSearch
                  notFoundContent={<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="先在「我的Agent」页配置数据源" />}
                />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="docx_template_ids" label="docx 模板" extra="用于 data_report 报告生成">
                <Select
                  mode="multiple"
                  placeholder="选择 docx 模板（可选）"
                  options={docxTemplateOptions}
                  optionFilterProp="label"
                  showSearch
                  notFoundContent={<Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="先在「我的Agent」页上传模板" />}
                />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="system_prompt" label="系统提示词">
            <TextArea rows={3} placeholder="Agent 的系统提示词..." />
          </Form.Item>
          <Divider>智能编排</Divider>
          {watchedTaskType === 'data_report' && (
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              style={{ marginBottom: 16 }}
              message="data_report（数据报告）使用内置的「数据源→docx 模板渲染」计划，无需编写步骤/自动编排，直接保存即可。"
            />
          )}
          <Form.Item label="需求描述">
            <TextArea
              rows={3}
              disabled={watchedTaskType === 'data_report'}
              placeholder={watchedTaskType === 'data_report'
                ? 'data_report 无需需求描述，保存后直接执行即可'
                : "描述您希望 Agent 完成的任务，例如：对A知识条目调用数据分析技能完成分析，再调用查询技能清洗数据，最后调用入库技能完成入库"}
              value={planRequirement}
              onChange={e => setPlanRequirement(e.target.value)}
            />
          </Form.Item>
          <Button
            type="primary"
            icon={<RobotOutlined />}
            loading={autoPlanning}
            disabled={watchedTaskType === 'data_report'}
            onClick={handleAutoPlan}
            style={{ marginBottom: 16 }}
          >
            自动编排步骤
          </Button>

          {generatedSteps.length > 0 && (
            <Card size="small" title="编排结果" style={{ marginBottom: 16 }}>
              {generatedSteps.map((step, idx) => (
                <div key={idx} style={{ marginBottom: 8, padding: '8px 0', borderBottom: idx < generatedSteps.length - 1 ? '1px solid #f0f0f0' : 'none' }}>
                  <Space>
                    <Tag color="blue">步骤{idx + 1}</Tag>
                    <Text strong>{step.step_name}</Text>
                    <Tag>{step.tool_type === 'rag_search' ? 'RAG检索' : step.tool_type === 'prompt_skill' ? '技能调用' : '函数'}</Tag>
                    {step.skill_id && <Tag color="purple">技能: {step.skill_name || step.skill_id}</Tag>}
                  </Space>
                  {step.description && <div style={{ marginTop: 4, color: '#666', fontSize: 12 }}>{step.description}</div>}
                </div>
              ))}
            </Card>
          )}

          {previewPrompt && (
            <Card size="small" title="拼装后的 Prompt 预览" style={{ marginBottom: 16 }}>
              <pre style={{ whiteSpace: 'pre-wrap', fontSize: 12, color: '#666', maxHeight: 200, overflow: 'auto' }}>
                {previewPrompt}
              </pre>
            </Card>
          )}

          <Collapse ghost>
            <Collapse.Panel header="手动添加步骤（高级）" key="manual">
              <Form.List name="orchestration_steps">
                {(fields, { add, remove }) => (
                  <>
                    {fields.map((field) => (
                      <div key={field.key} style={{ border: '1px solid #f0f0f0', borderRadius: 8, padding: 12, marginBottom: 8 }}>
                        <Row gutter={8}>
                          <Col span={12}>
                            <Form.Item
                              name={[field.name, 'step_name']}
                              label="步骤名称"
                              rules={[{ required: true, message: '请输入步骤名称' }]}
                            >
                              <Input placeholder="如：检索知识" />
                            </Form.Item>
                          </Col>
                          <Col span={12}>
                            <Form.Item name={[field.name, 'tool_type']} label="工具类型" rules={[{ required: true, message: '请选择工具类型' }]}>
                              <Select options={TOOL_TYPE_OPTIONS} />
                            </Form.Item>
                          </Col>
                        </Row>
                        <Form.Item shouldUpdate noStyle>
                          {() => {
                            const toolType = templateForm.getFieldValue(['orchestration_steps', field.name, 'tool_type']);
                            return toolType === 'prompt_skill' ? (
                              <Form.Item name={[field.name, 'skill_id']} label="技能名称">
                                <Select placeholder="选择技能" options={skillOptions} allowClear showSearch optionFilterProp="label" />
                              </Form.Item>
                            ) : null;
                          }}
                        </Form.Item>
                        <Form.Item name={[field.name, 'knowledge_item_ids']} label="知识条目">
                          <Select mode="multiple" placeholder="选择知识条目" options={knowledgeOptions} optionFilterProp="label" showSearch />
                        </Form.Item>
                        <Form.Item shouldUpdate noStyle>
                          {() => {
                            const steps = templateForm.getFieldValue('orchestration_steps') || [];
                            const prevOptions = steps
                              .slice(0, field.name)
                              .map((s: any, i: number) => ({ value: i, label: s?.step_name || `步骤 ${i + 1}` }));
                            return (
                              <Form.Item name={[field.name, 'depends_on']} label="依赖步骤">
                                <Select mode="multiple" placeholder="选择依赖的前置步骤" options={prevOptions} />
                              </Form.Item>
                            );
                          }}
                        </Form.Item>
                        {fields.length > 1 && (
                          <Button danger size="small" icon={<DeleteOutlined />} onClick={() => remove(field.name)}>删除步骤</Button>
                        )}
                      </div>
                    ))}
                    <Button
                      type="dashed"
                      icon={<PlusOutlined />}
                      onClick={() => add({ step_name: '', tool_type: 'rag_search', skill_id: undefined, knowledge_item_ids: [], depends_on: [] })}
                      block
                    >
                      添加步骤
                    </Button>
                  </>
                )}
              </Form.List>
            </Collapse.Panel>
          </Collapse>
        </Form>
      </Modal>

      {/* 成员权限管理 Modal（卡片"成员"按钮入口） */}
      <MemberPermissionModal
        open={memberModalOpen}
        title="成员权限"
        subtitle={memberTemplate ? `Agent「${memberTemplate.display_name}」` : undefined}
        members={members}
        onClose={() => { setMemberModalOpen(false); setMemberTemplate(null); }}
        onAdd={handleAddMember}
        onUpdateRole={handleUpdateMemberRole}
        onRemove={handleRemoveMember}
      />

      {/* 新增自定义任务类型 Modal */}
      <Modal
        title="新增自定义任务类型"
        open={taskTypeModalOpen}
        onCancel={() => setTaskTypeModalOpen(false)}
        onOk={handleCreateTaskType}
        okText="创建"
        destroyOnClose
      >
        <Form form={taskTypeForm} layout="vertical">
          <Form.Item name="value" label="类型标识" rules={[{ required: true, message: '请输入类型标识' }]}>
            <Input placeholder="如：data_analysis_custom" />
          </Form.Item>
          <Form.Item name="label" label="展示名称" rules={[{ required: true, message: '请输入展示名称' }]}>
            <Input placeholder="如：数据分析" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <TextArea rows={2} placeholder="可选描述" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 执行 Agent Modal */}
      <Modal
        title={`执行 Agent：${selectedTemplateForExec?.display_name || ''}`}
        open={executeModalOpen}
        onCancel={() => { if (!executing) setExecuteModalOpen(false); }}
        footer={null}
        width={720}
        destroyOnClose
      >
        {selectedTemplateForExec && (
          <Form form={execForm} layout="vertical">
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              message={<span>正在执行 Agent：<Text strong>{selectedTemplateForExec.display_name}</Text></span>}
              style={{ marginBottom: 16 }}
            />
            <Form.Item name="input_text" label="任务描述" rules={[{ required: true, message: '请输入任务描述' }]}>
              <TextArea rows={4} placeholder="描述你要 Agent 完成的任务..." disabled={executing} />
            </Form.Item>
            <Form.Item name="knowledge_item_ids" label="知识条目">
              <Select
                mode="multiple"
                showSearch
                placeholder="选择知识条目（可选）"
                options={knowledgeOptions}
                optionFilterProp="label"
                disabled={executing}
              />
            </Form.Item>
            <Form.Item name="skill_ids" label="技能">
              <Select
                mode="multiple"
                showSearch
                placeholder="选择技能（可选）"
                options={skillOptions}
                optionFilterProp="label"
                disabled={executing}
              />
            </Form.Item>
            <Form.Item label="定时调度">
              <Space direction="vertical" style={{ width: '100%' }}>
                <Form.Item name="schedule_type" noStyle initialValue="none">
                  <Radio.Group disabled={executing}>
                    <Radio.Button value="none">不调度</Radio.Button>
                    <Radio.Button value="daily">每天</Radio.Button>
                    <Radio.Button value="weekly">每周</Radio.Button>
                    <Radio.Button value="monthly">每月</Radio.Button>
                  </Radio.Group>
                </Form.Item>
                <Form.Item shouldUpdate noStyle>
                  {() => {
                    const st = execForm.getFieldValue('schedule_type') || 'none';
                    if (st === 'none') return null;
                    return (
                      <Space>
                        <Form.Item name="schedule_time" noStyle initialValue={dayjs('00:00', 'HH:mm')}>
                          <TimePicker format="HH:mm" placeholder="时间" disabled={executing} />
                        </Form.Item>
                        {st === 'weekly' && (
                          <Form.Item name="schedule_weekday" noStyle initialValue={0}>
                            <Select
                              style={{ width: 110 }}
                              options={[0, 1, 2, 3, 4, 5, 6].map(i => ({ value: i, label: `周${'一二三四五六日'[i]}` }))}
                              disabled={executing}
                            />
                          </Form.Item>
                        )}
                        {st === 'monthly' && (
                          <Form.Item name="schedule_day" noStyle initialValue={1}>
                            <InputNumber min={1} max={31} placeholder="几号" disabled={executing} />
                          </Form.Item>
                        )}
                      </Space>
                    );
                  }}
                </Form.Item>
                <Form.Item shouldUpdate noStyle>
                  {() => {
                    const st = execForm.getFieldValue('schedule_type') || 'none';
                    return st !== 'none'
                      ? <Tag color="blue" style={{ borderRadius: 10 }}>定时执行</Tag>
                      : <Tag style={{ borderRadius: 10 }}>立即执行</Tag>;
                  }}
                </Form.Item>
              </Space>
            </Form.Item>

            {execSteps.length > 0 && (
              <div style={{ marginBottom: 16 }}>
                <Divider orientation="left"><Text strong>执行步骤</Text></Divider>
                <Steps
                  size="small"
                  direction="vertical"
                  current={execSteps.length - 1}
                  items={execStepsItems}
                />
              </div>
            )}

            {execResult && (
              <div style={{ marginBottom: 16 }}>
                <Divider orientation="left"><Text strong>执行结果</Text></Divider>
                <Card size="small" style={{ maxHeight: 300, overflow: 'auto' }}>
                  <div style={{ whiteSpace: 'pre-wrap' }}>{execResult}</div>
                </Card>
              </div>
            )}

            {executing && !execResult && execSteps.length === 0 && (
              <div style={{ textAlign: 'center', padding: 24 }}>
                <Spin tip="Agent 正在执行..." />
              </div>
            )}

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8 }}>
              <Button onClick={() => setExecuteModalOpen(false)} disabled={executing}>关闭</Button>
              <Form.Item shouldUpdate noStyle>
                {() => {
                  const st = execForm.getFieldValue('schedule_type') || 'none';
                  return (
                    <Button type="primary" icon={<PlayCircleOutlined />} onClick={handleRunAgent} loading={executing}>
                      {st !== 'none' ? '定时执行' : '执行'}
                    </Button>
                  );
                }}
              </Form.Item>
            </div>
          </Form>
        )}
      </Modal>

      {/* ====== 配置抽屉：聚合详情/编辑/上架下架/删除/成员 ====== */}
      <Drawer
        title={configTemplate?.display_name ? `Agent 配置：${configTemplate.display_name}` : 'Agent 配置'}
        open={configOpen}
        onClose={() => setConfigOpen(false)}
        width={480}
        destroyOnClose
      >
        {configTemplate && (
          <>
            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginBottom: 16 }}>
              <Button size="small" icon={<SettingOutlined />} onClick={() => handleOpenEditTemplate(configTemplate)}>编辑</Button>
              {configTemplate.status === 'published' && (
                <Button size="small" icon={<StopOutlined />} onClick={() => handleUnpublishTemplate(configTemplate)}>下架</Button>
              )}
              {configTemplate.status !== 'published' && !configTemplate.is_system && (
                <Button size="small" type="primary" icon={<UploadOutlined />} onClick={() => handlePublishTemplate(configTemplate)}>上架</Button>
              )}
              {!configTemplate.is_system && (
                <>
                  <Button size="small" icon={<TeamOutlined />} onClick={() => handleOpenMember(configTemplate)}>成员</Button>
                  <Button size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteTemplate(configTemplate)}>删除</Button>
                </>
              )}
            </div>

            <Descriptions column={1} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label="任务类型">
                <Tag color={taskTypeColor(configTemplate.task_type)} style={{ borderRadius: 10 }}>{taskTypeLabel(configTemplate.task_type)}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="调度">
                <Tag color="blue" style={{ borderRadius: 10 }}>{scheduleLabel(configTemplate)}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="版本">v{configTemplate.version}</Descriptions.Item>
              <Descriptions.Item label="可见性">{configTemplate.visibility}</Descriptions.Item>
              <Descriptions.Item label="状态">
                <Tag color={AGENT_TEMPLATE_STATUS_COLORS[configTemplate.status] || 'default'} style={{ borderRadius: 10 }}>
                  {AGENT_TEMPLATE_STATUS_LABELS[configTemplate.status] || configTemplate.status}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="使用次数">{configTemplate.usage_count ?? 0}</Descriptions.Item>
            </Descriptions>

            <Divider orientation="left"><Text strong>数据源</Text></Divider>
            {configTemplate.data_source_ids && configTemplate.data_source_ids.length > 0 ? (
              <Space wrap style={{ marginBottom: 16 }}>
                {configTemplate.data_source_ids.map((dsId) => {
                  const ds = dataSources.find((d) => d.id === dsId);
                  return (
                    <Tag key={dsId} icon={<DatabaseOutlined />} style={{ borderRadius: 10 }}>
                      {ds?.display_name || ds?.name || dsId}
                    </Tag>
                  );
                })}
              </Space>
            ) : (
              <Text type="secondary" style={{ fontSize: 12 }}>未配置数据源</Text>
            )}

            <Divider orientation="left"><Text strong>参数配置</Text></Divider>
            <List
              size="small"
              dataSource={[
                { label: '启用 RAG 检索', value: configTemplate.enable_rag ? '是' : '否' },
                { label: '启用记忆', value: configTemplate.enable_memory ? '是' : '否' },
                { label: '最大步骤数', value: configTemplate.max_steps },
                { label: '最大耗时(ms)', value: configTemplate.max_duration_ms },
              ]}
              renderItem={(it) => (
                <List.Item style={{ padding: '6px 0' }}>
                  <Space style={{ justifyContent: 'space-between', width: '100%' }}>
                    <Text type="secondary">{it.label}</Text>
                    <Text>{String(it.value)}</Text>
                  </Space>
                </List.Item>
              )}
            />

            <Divider orientation="left"><Text strong>Docx 模板</Text></Divider>
            {configTemplate.docx_template_ids && configTemplate.docx_template_ids.length > 0 ? (
              <Space wrap>
                {configTemplate.docx_template_ids.map((tplId) => {
                  const tpl = docxTemplates.find((t) => t.id === tplId);
                  return (
                    <Tag key={tplId} icon={<FileWordOutlined />} style={{ borderRadius: 10 }}>
                      {tpl?.display_name || tpl?.name || tplId}
                    </Tag>
                  );
                })}
              </Space>
            ) : (
              <Text type="secondary" style={{ fontSize: 12 }}>未配置 Docx 模板</Text>
            )}
          </>
        )}
      </Drawer>

      {/* ====== 只读详情抽屉（v2 设计稿：执行流程 / 数据源配置 / 输出模板预览 / Docx上传 / 调度配置） ====== */}
      <Drawer
        title={detailTemplate?.display_name ? `Agent 详情：${detailTemplate.display_name}` : 'Agent 详情'}
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={480}
        destroyOnClose
      >
        {detailTemplate && <>
          {/* 执行流程（纵向 · 含做了什么+耗时） */}
          <section className="agent-drawer-section">
            <div className="agent-drawer-section-title"><ExperimentOutlined /> 执行流程</div>
            <DrawerStepFlow template={detailTemplate} stepsOverride={detailSteps} />
          </section>

          {/* 数据源配置 */}
          <section className="agent-drawer-section">
            <div className="agent-drawer-section-title"><DatabaseOutlined /> 数据源配置</div>
            {(detailTemplate.data_source_ids && detailTemplate.data_source_ids.length > 0) ? (
              detailTemplate.data_source_ids.map(dsId => {
                const ds = dataSources.find(d => d.id === dsId);
                if (!ds) return (
                  <div key={dsId} className="agent-ds-row">
                    <div className="agent-ds-icon"><DatabaseOutlined /></div>
                    <div className="agent-ds-body"><div className="agent-ds-name">{dsId}</div></div>
                  </div>
                );
                return (
                  <div key={dsId} className="agent-ds-row">
                    <div className="agent-ds-icon"><DatabaseOutlined /></div>
                    <div className="agent-ds-body">
                      <div className="agent-ds-name">{ds.display_name || ds.name}</div>
                      <div className="agent-ds-path">{ds.source_type} · {ds.description || '（无说明）'}</div>
                    </div>
                  </div>
                );
              })
            ) : (
              <Text type="secondary" style={{ fontSize: 13 }}>该 Agent 未绑定数据源</Text>
            )}
          </section>

          {/* 输出模板预览（真实解析文本） */}
          <section className="agent-drawer-section">
            <div className="agent-drawer-section-title"><FileWordOutlined /> 输出模板预览</div>
            <div className="agent-tpl-preview">
              <div className="agent-tpl-preview-head">
                <div className="agent-tpl-preview-name">
                  {detailTemplate.docx_template_ids && detailTemplate.docx_template_ids.length > 0
                    ? (docxTemplates.find(t => t.id === detailTemplate.docx_template_ids![0])?.display_name || '输出模板')
                    : '暂无输出模板'}
                </div>
                <Tag color="geekblue" style={{ borderRadius: 6 }}>DOCX</Tag>
              </div>
              <Spin spinning={detailPreviewLoading}>
                <div className="agent-tpl-preview-body">
                  {detailPreviewLoading ? (
                    <Text type="secondary" style={{ fontSize: 13 }}>加载模板内容…</Text>
                  ) : detailTemplate.docx_template_ids && detailTemplate.docx_template_ids.length > 0 ? (
                    detailPreview
                      ? <pre className="agent-tpl-preview-text" title={detailPreview}>{detailPreview}</pre>
                      : (detailPreviewError
                        ? <Text type="secondary" style={{ fontSize: 13 }}>模板内容加载失败</Text>
                        : <Text type="secondary" style={{ fontSize: 13 }}>模板内容为空</Text>)
                  ) : (
                    <Text type="secondary" style={{ fontSize: 13 }}>未配置输出模板，无法预览</Text>
                  )}
                </div>
              </Spin>
            </div>
          </section>

          {/* Docx 模板 + 上传 */}
          <section className="agent-drawer-section">
            <div className="agent-drawer-section-title"><FileWordOutlined /> Docx 模板</div>
            {docxTemplates.length > 0 ? (
              <div>
                {docxTemplates.map(tpl => {
                  const selected = detailTemplate.docx_template_ids?.includes(tpl.id);
                  return (
                    <div key={tpl.id} className="agent-ds-row">
                      <div className="agent-ds-icon"><FileWordOutlined /></div>
                      <div className="agent-ds-body">
                        <div className="agent-ds-name">{tpl.display_name || tpl.name}</div>
                        <div className="agent-ds-path">v{tpl.version}{selected ? ' · 已选用' : ''}</div>
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <Text type="secondary" style={{ fontSize: 13 }}>未上传 Docx 模板</Text>
            )}
            <Button icon={<UploadOutlined />} style={{ marginTop: 12 }} onClick={openTplManager}>上传新模板</Button>
          </section>

          {/* 调度配置 */}
          <section className="agent-drawer-section">
            <div className="agent-drawer-section-title"><ClockCircleOutlined /> 调度配置</div>
            <DrawerSchedule schedule={detailTemplate.schedule} />
          </section>
        </>}
      </Drawer>

      {/* ====== 执行前确认 Modal：展示当前配置详情，最后确认后直接执行 ====== */}
      <Modal
        title={execConfirmTemplate?.display_name ? `确认执行：${execConfirmTemplate.display_name}` : '确认执行'}
        open={execConfirmOpen}
        onCancel={() => setExecConfirmOpen(false)}
        width={520}
        destroyOnClose
        footer={[
          <Button key="cancel" onClick={() => setExecConfirmOpen(false)}>取消</Button>,
          <Button key="confirm" type="primary" icon={<PlayCircleOutlined />} onClick={handleConfirmExecute}>确认执行</Button>,
        ]}
      >
        {execConfirmTemplate && (
          <>
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              message="请确认以下配置，确认后将按当前 Agent 配置执行"
              style={{ marginBottom: 16 }}
            />
            <Descriptions column={1} size="small" bordered style={{ marginBottom: 16 }}>
              <Descriptions.Item label="名称">
                <Text strong>{execConfirmTemplate.display_name}</Text>
              </Descriptions.Item>
              <Descriptions.Item label="任务类型">
                <Tag color={taskTypeColor(execConfirmTemplate.task_type)} style={{ borderRadius: 10 }}>{taskTypeLabel(execConfirmTemplate.task_type)}</Tag>
              </Descriptions.Item>
              <Descriptions.Item label="数据源">
                {execConfirmTemplate.data_source_ids && execConfirmTemplate.data_source_ids.length > 0 ? (
                  <Space wrap size={[4, 4]}>
                    {execConfirmTemplate.data_source_ids.map((dsId) => {
                      const ds = dataSources.find((d) => d.id === dsId);
                      return <Tag key={dsId} icon={<DatabaseOutlined />} style={{ borderRadius: 10 }}>{ds?.display_name || ds?.name || dsId}</Tag>;
                    })}
                  </Space>
                ) : (
                  <Text type="secondary">未配置数据源</Text>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="Docx 模板">
                {execConfirmTemplate.docx_template_ids && execConfirmTemplate.docx_template_ids.length > 0 ? (
                  <Space wrap size={[4, 4]}>
                    {execConfirmTemplate.docx_template_ids.map((tplId) => {
                      const tpl = docxTemplates.find((t) => t.id === tplId);
                      return <Tag key={tplId} icon={<FileWordOutlined />} style={{ borderRadius: 10 }}>{tpl?.display_name || tpl?.name || tplId}</Tag>;
                    })}
                  </Space>
                ) : (
                  <Text type="secondary">未配置 Docx 模板</Text>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="参数">
                <Text>RAG {execConfirmTemplate.enable_rag ? '开' : '关'} · 记忆 {execConfirmTemplate.enable_memory ? '开' : '关'} · 最大 {execConfirmTemplate.max_steps} 步</Text>
              </Descriptions.Item>
            </Descriptions>

            <Divider orientation="left"><Text strong>定时调度</Text></Divider>
            <Form layout="vertical">
              <Form.Item label="执行方式">
                <Radio.Group value={execConfirmSchedule} onChange={(e) => setExecConfirmSchedule(e.target.value)}>
                  <Radio.Button value="none">立即执行</Radio.Button>
                  <Radio.Button value="daily">每天</Radio.Button>
                  <Radio.Button value="weekly">每周</Radio.Button>
                  <Radio.Button value="monthly">每月</Radio.Button>
                </Radio.Group>
              </Form.Item>
              {execConfirmSchedule !== 'none' && (
                <Form.Item label="调度时间">
                  <Space wrap>
                    <TimePicker
                      format="HH:mm"
                      value={execConfirmTime}
                      onChange={(t) => setExecConfirmTime(t)}
                      placeholder="时间"
                    />
                    {execConfirmSchedule === 'weekly' && (
                      <Select
                        style={{ width: 110 }}
                        value={execConfirmWeekday}
                        onChange={setExecConfirmWeekday}
                        options={[0, 1, 2, 3, 4, 5, 6].map(i => ({ value: i, label: `周${'一二三四五六日'[i]}` }))}
                      />
                    )}
                    {execConfirmSchedule === 'monthly' && (
                      <InputNumber min={1} max={31} value={execConfirmDay} onChange={(v) => setExecConfirmDay(v || 1)} placeholder="几号" />
                    )}
                  </Space>
                </Form.Item>
              )}
              <Text type="secondary" style={{ fontSize: 12 }}>
                选择「立即执行」将按当前配置直接执行；选择定时调度将保存到 Agent 配置，不会立即执行。
              </Text>
            </Form>
          </>
        )}
      </Modal>

      {/* ====== 会话详情 Modal ====== */}
      <Modal
        title={`执行详情：${selectedSession?.name || ''}`}
        open={sessionDetailOpen}
        onCancel={() => setSessionDetailOpen(false)}
        footer={null}
        width={720}
        destroyOnClose
      >
        {selectedSession && (
          <Spin spinning={sessionDetailLoading}>
            <Row gutter={[16, 8]} style={{ marginBottom: 16 }}>
              <Col span={8}>
                <Text type="secondary">状态：</Text>
                <Tag color={AGENT_STATUS_COLORS[selectedSession.status] || 'default'} style={{ borderRadius: 10 }}>
                  {AGENT_STATUS_LABELS[selectedSession.status] || selectedSession.status}
                </Tag>
              </Col>
              <Col span={8}>
                <Text type="secondary">任务类型：</Text>
                <Tag color={taskTypeColor(selectedSession.task_type)} style={{ borderRadius: 10 }}>{taskTypeLabel(selectedSession.task_type)}</Tag>
              </Col>
              <Col span={8}>
                <Text type="secondary">耗时：</Text>
                <Text>{selectedSession.total_duration_ms ? `${(selectedSession.total_duration_ms / 1000).toFixed(1)}s` : '-'}</Text>
              </Col>
            </Row>
            {selectedSession.input_text && (
              <div style={{ marginBottom: 16 }}>
                <Text type="secondary">输入：</Text>
                <Paragraph style={{ marginTop: 4, background: '#f5f5f5', padding: 8, borderRadius: 4, marginBottom: 0 }}>
                  {selectedSession.input_text}
                </Paragraph>
              </div>
            )}
            {selectedSession.report_artifact_id && (
              <div style={{ marginBottom: 16, textAlign: 'right' }}>
                <Button type="primary" icon={<DownloadOutlined />} onClick={() => handleDownloadReport(selectedSession.id)}>
                  下载 docx 报告
                </Button>
              </div>
            )}
            {selectedSession.final_output && (
              <div style={{ marginBottom: 16 }}>
                <Text type="secondary">最终输出：</Text>
                <Paragraph style={{ marginTop: 4, background: '#f5f5f5', padding: 8, borderRadius: 4, maxHeight: 200, overflow: 'auto', marginBottom: 0 }}>
                  {selectedSession.final_output}
                </Paragraph>
              </div>
            )}
            <Divider>执行步骤</Divider>
            {sessionSteps.length > 0 ? (
              <Timeline
                items={sessionSteps.map(step => {
                  let color = 'gray';
                  let dot: React.ReactNode = undefined;
                  if (step.status === 'success') { color = 'green'; dot = <CheckCircleOutlined />; }
                  else if (step.status === 'failed') { color = 'red'; dot = <CloseCircleOutlined />; }
                  else if (step.status === 'running') { color = 'blue'; dot = <LoadingOutlined />; }
                  return {
                    color,
                    dot,
                    children: (
                      <div>
                        <Space>
                          <Text strong>{step.step_name || `步骤 ${(step.step_index ?? 0) + 1}`}</Text>
                          <Tag style={{ borderRadius: 10 }}>{AGENT_TOOL_TYPE_LABELS[step.tool_type || ''] || step.tool_type || '-'}</Tag>
                        </Space>
                        <div style={{ fontSize: 12, color: '#999' }}>
                          耗时 {step.duration_ms ? `${(step.duration_ms / 1000).toFixed(1)}s` : '-'}
                        </div>
                        {step.output_text && (
                          <Paragraph ellipsis={{ rows: 2 }} style={{ fontSize: 12, marginTop: 4, marginBottom: 0 }}>
                            输出摘要：{step.output_text}
                          </Paragraph>
                        )}
                        {step.error_message && (
                          <div style={{ fontSize: 12 }}><Text type="danger">{step.error_message}</Text></div>
                        )}
                      </div>
                    ),
                  };
                })}
              />
            ) : (
              <Empty description="无步骤记录" />
            )}
          </Spin>
        )}
      </Modal>

      {/* 评分 Modal */}
      <Modal
        title={`评分：${ratingTemplate?.display_name || ''}`}
        open={ratingModalOpen}
        onCancel={() => setRatingModalOpen(false)}
        onOk={handleSubmitRating}
        confirmLoading={ratingSubmitting}
        okText="提交评分"
        width={480}
        destroyOnClose
      >
        <div style={{ textAlign: 'center', padding: '20px 0' }}>
          <div style={{ marginBottom: 16 }}>
            <Text type="secondary">当前评分：{(ratingTemplate?.rating_avg ?? 0).toFixed(1)} ({ratingTemplate?.rating_count ?? 0} 人评分)</Text>
          </div>
          {userRating && (
            <div style={{ marginBottom: 12 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>您已评过 {userRating.score} 分，可修改评分</Text>
            </div>
          )}
          <Rate
            value={ratingScore}
            onChange={setRatingScore}
            style={{ fontSize: 32 }}
          />
          <div style={{ marginTop: 16, textAlign: 'left' }}>
            <TextArea
              rows={3}
              placeholder="写下您的评论（可选）"
              value={ratingComment}
              onChange={e => setRatingComment(e.target.value)}
              maxLength={500}
              showCount
            />
          </div>
        </div>
      </Modal>

      {/* 数据源管理 Modal */}
      <Modal
        title="数据源管理"
        open={dsManagerOpen}
        onCancel={() => setDsManagerOpen(false)}
        width={900}
        footer={null}
        destroyOnClose
      >
        <Alert
          className="alert-soft"
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="数据源用于 Agent 的 data_report 报告生成：拉取数据库/API 数据后按 docx 模板出报告。"
        />
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <Text type="secondary">已配置数据源：{dataSources.length}</Text>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={handleDsNew}
          >
            新增数据源
          </Button>
        </div>
        <Table
          size="small"
          rowKey="id"
          dataSource={dataSources}
          pagination={{ pageSize: 6, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/6)}/${Math.ceil(total/6)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          columns={[
            { title: '名称', key: 'name', render: (_, r) => <Text strong>{r.display_name}</Text> },
            { title: '标识', dataIndex: 'name' },
            { title: '类型', dataIndex: 'source_type', width: 150,
              render: (v) => <Tag color={SOURCE_TYPE_COLOR[v] || 'default'} style={{ borderRadius: 10 }}>{SOURCE_TYPE_LABELS[v] || v}</Tag> },
            { title: '说明', dataIndex: 'description', ellipsis: true },
            { title: '操作', key: 'actions', width: 280,
              render: (_, r) => (
                <Space size={0}>
                  <Button size="small" type="link" onClick={() => handleDsEdit(r)}>编辑</Button>
                  <Button size="small" type="link" onClick={() => openDsTest(r)}>试运行</Button>
                  <Button size="small" type="link" icon={<TeamOutlined />} onClick={() => openDsMember(r)}>成员</Button>
                  <Button size="small" type="link" danger onClick={() => handleDsDelete(r)}>删除</Button>
                </Space>
              ) },
          ]}
        />
      </Modal>

      {/* 数据源成员权限 Modal */}
      <MemberPermissionModal
        open={dsMemberOpen}
        title="数据源成员"
        subtitle={dsMemberTarget ? `数据源「${dsMemberTarget.display_name}」：配置成员后仅成员可访问并调用` : undefined}
        members={dsMembers}
        roleOptions={[{ value: 'read', label: '只读' }, { value: 'execute', label: '执行' }]}
        onClose={() => setDsMemberOpen(false)}
        onAdd={handleDsAddMember}
        onUpdateRole={handleDsUpdateMemberRole}
        onRemove={handleDsRemoveMember}
      />

      {/* 数据源编辑/新增 Modal */}
      <Modal
        title={dsEditing ? '编辑数据源' : '新增数据源'}
        open={dsEditModalOpen}
        onCancel={() => { setDsEditModalOpen(false); setDsEditing(null); }}
        width={600}
        footer={[
          <Button key="test" icon={<PlayCircleOutlined />} loading={dsFormTestLoading} onClick={runDsFormTest}>
            试运行
          </Button>,
          <Button key="cancel" onClick={() => { setDsEditModalOpen(false); setDsEditing(null); }}>
            取消
          </Button>,
          <Button key="ok" type="primary" loading={dsSaving} onClick={handleDsSave}>
            保存
          </Button>,
        ]}
      >
        <Alert
          type="warning"
          showIcon
          style={{ marginBottom: 16 }}
          message="postgres/mysql 仅允许只读 SELECT；外部 API 请确认目标主机安全。config 为合法的 JSON 字符串。"
        />
        {dsFormTestResult && (
          <Alert
            type={dsFormTestResult.startsWith('✓') ? 'success' : 'error'}
            showIcon
            style={{ marginBottom: 16 }}
            message={<pre style={{ margin: 0, whiteSpace: 'pre-wrap', fontSize: 12 }}>{dsFormTestResult}</pre>}
          />
        )}
        <Form form={dsForm} layout="vertical" initialValues={{ source_type: 'postgres' }}>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="name" label="标识名" rules={[{ required: true, message: '请输入标识名' }]}>
                <Input placeholder="如：fault_stats_source" disabled={!!dsEditing} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
                <Input placeholder="如：设备故障统计" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            name="source_type"
            label="类型"
            rules={[{ required: true }]}
            extra="切换类型会更新下方 config 的格式提示"
          >
            <Select
              onChange={() => setDsFormTestResult('')}
              options={[
                { value: 'postgres', label: '主库 PostgreSQL（只读 SQL）' },
                { value: 'http_api', label: '外部 HTTP API' },
                { value: 'mysql', label: '其他数据库(MySQL)' },
                { value: 'oracle', label: 'Oracle' },
                { value: 'mongodb', label: 'MongoDB' },
                { value: 'elasticsearch', label: 'Elasticsearch' },
                { value: 'hdfs', label: 'HDFS' },
                { value: 'orm', label: '系统数据模型（白名单）' },
              ]}
            />
          </Form.Item>
          <Form.Item name="description" label="说明">
            <Input placeholder="可选" />
          </Form.Item>
          <Form.Item shouldUpdate noStyle>
            {() => {
              const st = dsForm.getFieldValue('source_type') || 'postgres';
              const cfgHint = SOURCE_CONFIG_HINTS[st] || SOURCE_CONFIG_HINTS.postgres;
              return (
                <>
                  <Alert type="info" showIcon style={{ marginBottom: 8 }} message={<span style={{ fontSize: 12 }}>{cfgHint.hint}</span>} />
                  <Form.Item
                    name="config"
                    label="config（JSON）"
                    rules={[{ required: true, message: '请输入 config JSON' }]}
                  >
                    <TextArea rows={6} placeholder={cfgHint.placeholder} className="code-textarea" />
                  </Form.Item>
                </>
              );
            }}
          </Form.Item>
        </Form>
      </Modal>

      {/* 数据源试运行 Modal */}
      <Modal
        title={`试运行数据源：${dsTestTarget?.display_name || ''}`}
        open={dsTestModalOpen}
        onCancel={() => setDsTestModalOpen(false)}
        footer={
          <Space>
            <Button onClick={() => setDsTestModalOpen(false)}>关闭</Button>
            <Button type="primary" icon={<PlayCircleOutlined />} onClick={runDsTest} loading={dsTestLoading}>
              运行
            </Button>
          </Space>
        }
        width={680}
      >
        {dsTestResult && (
          <pre style={{ whiteSpace: 'pre-wrap', background: '#f5f5f5', padding: 12, borderRadius: 4, maxHeight: 400, overflow: 'auto', fontSize: 12 }}>
            {dsTestResult}
          </pre>
        )}
        {!dsTestResult && (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="点击「运行」测试数据源连通性" />
        )}
      </Modal>

      {/* docx 模板管理 Modal */}
      <Modal
        title="docx 报告模板管理"
        open={tplManagerOpen}
        onCancel={() => setTplManagerOpen(false)}
        width={880}
        footer={null}
        destroyOnClose
      >
        <Alert
          className="alert-soft"
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="上传 docx 模板（含 docxtpl 占位符），Agent 拉取数据后按模板渲染生成报告。支持 {{title}}、{%p for %}/{%tr for %} 循环、{{chart_xxx}} 图表。"
        />
        <Card size="small" title="上传模板" style={{ marginBottom: 16 }}>
          <Row gutter={12} align="middle">
            <Col span={4}><Input value={uplTplName} onChange={e => setUplTplName(e.target.value)} placeholder="模板标识名" /></Col>
            <Col span={4}><Input value={uplTplDisplay} onChange={e => setUplTplDisplay(e.target.value)} placeholder="显示名称" /></Col>
            <Col span={6}><Input value={uplTplDesc} onChange={e => setUplTplDesc(e.target.value)} placeholder="说明（可选）" /></Col>
            <Col span={6}>
              <Upload
                accept=".docx"
                maxCount={1}
                beforeUpload={(file) => { setUplTplFile(file); return false; }}
                onRemove={() => setUplTplFile(null)}
              >
                <Button icon={<UploadOutlined />}>选择 .docx</Button>
              </Upload>
            </Col>
            <Col span={4}>
              <Button type="primary" icon={<CloudServerOutlined />} loading={uplTplLoading} onClick={handleUploadTpl}>上传</Button>
            </Col>
          </Row>
        </Card>
        <Table
          size="small"
          rowKey="id"
          dataSource={docxTemplates}
          pagination={{ pageSize: 6, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/6)}/${Math.ceil(total/6)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          columns={[
            { title: '名称', key: 'name', render: (_, r) => <Text strong>{r.display_name}</Text> },
            { title: '标识', dataIndex: 'name' },
            { title: '版本', dataIndex: 'version', width: 80 },
            { title: '说明', dataIndex: 'description', ellipsis: true },
            { title: '操作', key: 'actions', width: 120,
              render: (_, r) => (
                <Button size="small" type="link" danger onClick={() => handleDeleteTpl(r)}>删除</Button>
              ) },
          ]}
        />
      </Modal>

      {/* Agent 卡片精致样式：hover 上浮 + 图标渐变背景 */}
      <style jsx global>{`
        .agent-card {
          border: 1px solid #eef0f4 !important;
          box-shadow: 0 1px 3px rgba(0, 0, 0, 0.04);
        }
        .agent-card:hover {
          transform: translateY(-4px);
          box-shadow: 0 12px 28px rgba(22, 119, 255, 0.12), 0 4px 8px rgba(0, 0, 0, 0.06) !important;
          border-color: #d6e4ff !important;
        }
        .agent-card-icon {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          width: 30px;
          height: 30px;
          border-radius: 10px;
          background: linear-gradient(135deg, #e8f0ff 0%, #f0e8ff 100%);
          color: #1677ff;
          font-size: 15px;
        }
      `}</style>
    </div>
  );
}
