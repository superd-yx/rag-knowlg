'use client';
import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message,
  Tabs, Tooltip, Statistic, Row, Col, Empty, Spin, Switch, Typography,
  Divider, Timeline, Steps, DatePicker, TimePicker, InputNumber, Alert,
  Collapse, Rate, Radio, Upload,
} from 'antd';
import {
  PlusOutlined, RobotOutlined, DeleteOutlined, EditOutlined,
  ShopOutlined, UserOutlined, AppstoreOutlined, HistoryOutlined,
  PlayCircleOutlined, CheckCircleOutlined, StopOutlined,
  FileTextOutlined, ExperimentOutlined, ToolOutlined, BarChartOutlined,
  LoadingOutlined, CloseCircleOutlined, ExclamationCircleOutlined,
  RocketOutlined, CopyOutlined, SearchOutlined, StarFilled,
  DatabaseOutlined, FileWordOutlined, UploadOutlined, DownloadOutlined,
  CloudServerOutlined, ApiOutlined, TableOutlined,
} from '@ant-design/icons';
import { agentApi, skillApi, knowledgeApi } from '@/services/api';
import {
  AgentTemplate, AgentSession, AgentStep, AgentDataSource, AgentDocxTemplate,
  AGENT_STATUS_LABELS, AGENT_STATUS_COLORS,
  AGENT_TEMPLATE_STATUS_LABELS, AGENT_TEMPLATE_STATUS_COLORS,
  AGENT_TASK_TYPE_LABELS, AGENT_TOOL_TYPE_LABELS,
} from '@/types';
import { showErrorMessage } from '@/utils/errorMessage';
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

  const loadSessions = useCallback(async () => {
    setHistoryLoading(true);
    try {
      const res = await agentApi.listSessions({ limit: 50 });
      setSessions(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载执行历史失败');
    } finally {
      setHistoryLoading(false);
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
    ]).finally(() => setInitialLoading(false));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const reloadAll = useCallback(() => {
    loadStats();
    loadMarketTemplates();
    loadMyTemplates();
    loadAllTemplates();
    loadSessions();
  }, [loadStats, loadMarketTemplates, loadMyTemplates, loadAllTemplates, loadSessions]);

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
    return list;
  }, [marketTemplates, marketTaskType, marketKeyword]);

  const filteredMyTemplates = useMemo(() => {
    let list = myTemplates;
    if (myTaskType) list = list.filter(t => t.task_type === myTaskType);
    if (myKeyword.trim()) {
      const kw = myKeyword.trim().toLowerCase();
      list = list.filter(t =>
        (t.display_name || '').toLowerCase().includes(kw) ||
        (t.name || '').toLowerCase().includes(kw) ||
        (t.description || '').toLowerCase().includes(kw)
      );
    }
    return list;
  }, [myTemplates, myTaskType, myKeyword]);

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
    setExecuting(true);
    setExecResult('');
    setExecSteps([]);
    let errorMsg: string | null = null;
    try {
      const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
      const url = agentApi.executeStreamUrl();
      const response = await fetch(url, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          ...(token ? { Authorization: `Bearer ${token}` } : {}),
        },
        body: JSON.stringify({
          agent_template_id: selectedTemplateForExec.id,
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
                  // 前置未上报的步骤标记为成功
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
                // 兼容无 event 的 token 数据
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
    } catch (err: any) {
      message.error(err.message || 'Agent 执行失败');
    } finally {
      setExecuting(false);
    }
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
      <Card
        size="small"
        hoverable
        className="agent-card"
        style={{ height: '100%', borderRadius: 14, overflow: 'hidden', transition: 'all 0.3s cubic-bezier(0.4, 0, 0.2, 1)' }}
        styles={{ body: { padding: 18, display: 'flex', flexDirection: 'column', height: '100%' } }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 10 }}>
          <Space>
            <span className="agent-card-icon">{getIcon(template.icon)}</span>
            <Text strong style={{ fontSize: 15 }}>{template.display_name}</Text>
          </Space>
          <Tag style={{ borderRadius: 10, marginRight: 0 }}>{taskTypeLabel(template.task_type)}</Tag>
        </div>
        {showStatus && (
          <div style={{ marginBottom: 8 }}>
            <Tag color={AGENT_TEMPLATE_STATUS_COLORS[template.status] || 'default'} style={{ borderRadius: 10 }}>
              {AGENT_TEMPLATE_STATUS_LABELS[template.status] || template.status}
            </Tag>
          </div>
        )}
        <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ fontSize: 12, flex: 1, marginBottom: 10, minHeight: 36 }}>
          {template.description || '暂无描述'}
        </Paragraph>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, fontSize: 12, color: '#999' }}>
          <Space size="small">
            <Tooltip title="使用次数">
              <span><RocketOutlined /> {template.usage_count ?? 0}</span>
            </Tooltip>
            <Tooltip title="点击评分">
              <span style={{ cursor: 'pointer', color: '#faad14' }} onClick={() => handleOpenRating(template)}>
                <StarFilled /> {(template.rating_avg ?? 0).toFixed(1)} ({template.rating_count ?? 0})
              </span>
            </Tooltip>
          </Space>
          <Text type="secondary" style={{ fontSize: 11 }}>
            {template.updated_at ? dayjs(template.updated_at).format('YYYY-MM-DD') : '-'}
          </Text>
        </div>
        <Space size="small" wrap>
          {actions}
        </Space>
      </Card>
    </Col>
  );

  const renderTemplateCard = (template: AgentTemplate) => (
    <Col key={template.id} xs={24} sm={12} lg={12} xl={8}>
      <Card
        size="small"
        hoverable
        className="agent-card"
        style={{ height: '100%', borderRadius: 14, overflow: 'hidden', transition: 'all 0.3s cubic-bezier(0.4, 0, 0.2, 1)' }}
        styles={{ body: { padding: 18, display: 'flex', flexDirection: 'column', height: '100%' } }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 10 }}>
          <Space>
            <span className="agent-card-icon">{getIcon(template.icon)}</span>
            <Text strong style={{ fontSize: 15 }}>{template.display_name}</Text>
          </Space>
          <Space size="small">
            {template.is_system && <Tag color="gold" style={{ borderRadius: 10 }}>系统</Tag>}
            <Tag style={{ borderRadius: 10, marginRight: 0 }}>v{template.version}</Tag>
          </Space>
        </div>
        <Paragraph type="secondary" ellipsis={{ rows: 2 }} style={{ fontSize: 12, flex: 1, marginBottom: 10, minHeight: 36 }}>
          {template.description || '暂无描述'}
        </Paragraph>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10, fontSize: 12, color: '#999' }}>
          <Tag style={{ borderRadius: 10 }}>{taskTypeLabel(template.task_type)}</Tag>
          <Tooltip title="使用次数">
            <span><RocketOutlined /> {template.usage_count ?? 0}</span>
          </Tooltip>
        </div>
        <Space size="small" wrap>
          <Button size="small" type="primary" icon={<CopyOutlined />} onClick={() => handleUseTemplate(template)}>使用模板</Button>
          {!template.is_system && (
            <>
              <Button size="small" icon={<EditOutlined />} onClick={() => handleOpenEditTemplate(template)}>编辑</Button>
              <Button size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteTemplate(template)} />
            </>
          )}
        </Space>
      </Card>
    </Col>
  );

  // ====== 会话表格列 ======
  const sessionColumns = [
    { title: 'Agent 名称', dataIndex: 'name', key: 'name', width: 180,
      render: (v: string) => <Text strong style={{ fontSize: 13 }}>{v || '-'}</Text> },
    { title: '输入', dataIndex: 'input_text', key: 'input_text', ellipsis: true,
      render: (v: string) => v ? <Text style={{ fontSize: 12 }}>{v.slice(0, 80)}{v.length > 80 ? '...' : ''}</Text> : '-' },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (v: string) => <Tag color={AGENT_STATUS_COLORS[v] || 'default'} style={{ borderRadius: 10 }}>{AGENT_STATUS_LABELS[v] || v}</Tag> },
    { title: '任务类型', dataIndex: 'task_type', key: 'task_type', width: 110,
      render: (v: string) => <Tag style={{ borderRadius: 10 }}>{taskTypeLabel(v)}</Tag> },
    { title: '步数', key: 'steps', width: 70,
      render: (_: any, r: AgentSession) => r.tool_call_count ?? 0 },
    { title: '耗时', dataIndex: 'total_duration_ms', key: 'duration', width: 90,
      render: (v: number) => v ? `${(v / 1000).toFixed(1)}s` : '-' },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 120,
      render: (v: string) => v ? dayjs.utc(v).tz('Asia/Shanghai').format('MM-DD HH:mm') : '-' },
    { title: '操作', key: 'actions', width: 150,
      render: (_: any, record: AgentSession) => (
        <Space size={0}>
          <Button size="small" type="link" onClick={() => handleViewSession(record)}>查看详情</Button>
          {record.report_artifact_id && (
            <Button size="small" type="link" icon={<DownloadOutlined />} onClick={() => handleDownloadReport(record.id)}>下载报告</Button>
          )}
        </Space>
      ) },
  ];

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
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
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
                </div>
                <Spin spinning={marketLoading}>
                  {filteredMarketTemplates.length === 0 && !marketLoading ? (
                    <Empty description={marketTemplates.length === 0 ? "暂无市场 Agent" : "没有匹配的 Agent"} />
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredMarketTemplates.map(t => renderAgentCard(t, [
                        <Button key="exec" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenExecute(t)}>执行</Button>,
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
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Space>
                    <Select
                      allowClear
                      placeholder="任务类型筛选"
                      style={{ width: 160 }}
                      value={myTaskType}
                      onChange={setMyTaskType}
                      options={taskTypeOptions}
                    />
                    <Input
                      allowClear
                      placeholder="搜索 Agent 名称/标识/描述"
                      style={{ width: 260 }}
                      prefix={<SearchOutlined />}
                      value={myKeyword}
                      onChange={(e) => setMyKeyword(e.target.value)}
                    />
                  </Space>
                  <Space>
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
                        <Button key="exec" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenExecute(t)}>执行</Button>,
                        !t.is_system && <Button key="edit" size="small" icon={<EditOutlined />} onClick={() => handleOpenEditTemplate(t)}>编辑</Button>,
                        !t.is_system && <Button key="member" size="small" icon={<UserOutlined />} onClick={() => handleOpenMember(t)}>成员</Button>,
                        !t.is_system && (t.status === 'published'
                          ? <Button key="unpub" size="small" icon={<StopOutlined />} onClick={() => handleUnpublishTemplate(t)}>下架</Button>
                          : <Button key="pub" size="small" icon={<RocketOutlined />} onClick={() => handlePublishTemplate(t)}>上架</Button>),
                        !t.is_system && <Button key="del" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteTemplate(t)}>删除</Button>,
                      ], true))}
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
            label: <span><HistoryOutlined /> 执行历史</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Text type="secondary">最近 50 条 Agent 执行记录</Text>
                  <Button onClick={loadSessions}>刷新</Button>
                </div>
                <Table
                  columns={sessionColumns}
                  dataSource={sessions}
                  rowKey="id"
                  loading={historyLoading}
                  size="small"
                  pagination={{ pageSize: 20, showSizeChanger: false }}
                />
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

      {/* 会话详情 Modal */}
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
                <Tag style={{ borderRadius: 10 }}>{taskTypeLabel(selectedSession.task_type)}</Tag>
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
          pagination={{ pageSize: 6, showSizeChanger: false }}
          columns={[
            { title: '名称', key: 'name', render: (_, r) => <Text strong>{r.display_name}</Text> },
            { title: '标识', dataIndex: 'name' },
            { title: '类型', dataIndex: 'source_type', width: 150,
              render: (v) => <Tag style={{ borderRadius: 10 }}>{SOURCE_TYPE_LABELS[v] || v}</Tag> },
            { title: '说明', dataIndex: 'description', ellipsis: true },
            { title: '操作', key: 'actions', width: 220,
              render: (_, r) => (
                <Space size={0}>
                  <Button size="small" type="link" onClick={() => handleDsEdit(r)}>编辑</Button>
                  <Button size="small" type="link" onClick={() => openDsTest(r)}>试运行</Button>
                  <Button size="small" type="link" danger onClick={() => handleDsDelete(r)}>删除</Button>
                </Space>
              ) },
          ]}
        />
      </Modal>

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
          pagination={{ pageSize: 6, showSizeChanger: false }}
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
