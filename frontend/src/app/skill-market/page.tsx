'use client';
import React, { useState, useEffect, useMemo, useCallback } from 'react';
import {
  Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message,
  Tabs, Tooltip, Statistic, Row, Col, Empty, Spin, Pagination, Skeleton,
  Switch, Collapse, Typography, Divider, Alert, Rate, Checkbox, Drawer, Descriptions,
} from 'antd';
import {
  PlusOutlined, SearchOutlined, DeleteOutlined, EditOutlined,
  ThunderboltOutlined, ShopOutlined, UserOutlined, AppstoreOutlined,
  HistoryOutlined, PlayCircleOutlined, StarOutlined, StarFilled,
  ExclamationCircleOutlined, CheckCircleOutlined, StopOutlined,
  FileTextOutlined, BarChartOutlined, ExperimentOutlined,
  TranslationOutlined, ToolOutlined, RocketOutlined, ReloadOutlined,
  HeartOutlined, HeartFilled, SettingOutlined, DownloadOutlined,
  TeamOutlined, CloudUploadOutlined, CloudDownloadOutlined,
  ArrowUpOutlined, ArrowDownOutlined, FolderViewOutlined, FormOutlined,
  DatabaseOutlined,
} from '@ant-design/icons';
import { skillApi, knowledgeApi, agentApi } from '@/services/api';
import {
  SkillTemplate, Skill, SkillExecution, SkillCategory, SkillDraft,
  SKILL_CATEGORY_LABELS, SKILL_CATEGORY_COLORS,
  SKILL_VISIBILITY_LABELS, SKILL_STATUS_LABELS,
} from '@/types';
import SkillPromptEditor from '@/components/skill/SkillPromptEditor';
import RatingStars from '@/components/RatingStars';
import SkillPromptEditorField from '@/components/skill/SkillPromptEditorField';
import CategorySelect from '@/components/skill/CategorySelect';
import { showErrorMessage } from '@/utils/errorMessage';
import EmptyGuide from '@/components/common/EmptyGuide';
import MemberPermissionModal, { MemberItem } from '@/components/common/MemberPermissionModal';
import DataSourceManagerModal from '@/components/agent/DataSourceManagerModal';
import dayjs from 'dayjs';

const { TextArea } = Input;
const { Text, Paragraph, Title } = Typography;

// 后端图标字符串 → antd 组件
const ICON_MAP: Record<string, React.ReactNode> = {
  ToolOutlined: <ToolOutlined />,
  FileTextOutlined: <FileTextOutlined />,
  SearchOutlined: <SearchOutlined />,
  BarChartOutlined: <BarChartOutlined />,
  ExperimentOutlined: <ExperimentOutlined />,
  TranslationOutlined: <TranslationOutlined />,
};

function getIcon(name: string): React.ReactNode {
  return ICON_MAP[name] || <ToolOutlined />;
}

// 分类 → 设计稿分类图标色板 tone（cat-text/data/api/file）
function catTone(category: string): string {
  switch (category) {
    case 'document_processing':
    case 'knowledge_qa':
      return 'cat-text';
    case 'data_analysis':
      return 'cat-data';
    case 'workflow_guide':
      return 'cat-data';
    case 'translation':
      return 'cat-api';
    default:
      return 'cat-file';
  }
}

// KB 绑定策略映射
const KB_STRATEGY_LABELS: Record<string, string> = {
  optional: '可选',
  required: '必选',
  disabled: '禁用',
};

export default function SkillMarketPage() {
  const [activeTab, setActiveTab] = useState('market');
  // 数据源管理弹窗（复用 agent 数据源管理）
  const [dsManagerOpen, setDsManagerOpen] = useState(false);
  // 数据
  const [marketSkills, setMarketSkills] = useState<Skill[]>([]);
  const [mySkills, setMySkills] = useState<Skill[]>([]);
  const [templates, setTemplates] = useState<SkillTemplate[]>([]);
  const [executions, setExecutions] = useState<SkillExecution[]>([]);
  const [categories, setCategories] = useState<SkillCategory[]>([]);
  const [knowledgeBases, setKnowledgeBases] = useState<Array<{ id: string; name: string }>>([]);
  // 可选绑定的 Agent 数据源（技能配置）
  const [dataSources, setDataSources] = useState<any[]>([]);
  // 加载状态
  const [marketLoading, setMarketLoading] = useState(false);
  const [myLoading, setMyLoading] = useState(false);
  const [templateLoading, setTemplateLoading] = useState(false);
  const [execLoading, setExecLoading] = useState(false);
  // 执行历史筛选
  const [execStatus, setExecStatus] = useState<string | undefined>();
  const [execSkillName, setExecSkillName] = useState('');
  const [selectedExecId, setSelectedExecId] = useState<string | null>(null);
  // 首次加载：所有数据并行加载完成前显示全屏 Spin，避免渲染空壳闪烁
  const [initialLoading, setInitialLoading] = useState(true);
  // 筛选
  const [marketCategory, setMarketCategory] = useState<string | undefined>();
  const [marketKeyword, setMarketKeyword] = useState('');
  const [marketOrderBy, setMarketOrderBy] = useState<string>('usage');
  const [marketOrderDir, setMarketOrderDir] = useState<string>('desc');
  const [marketPage, setMarketPage] = useState(1);
  const [marketPageSize, setMarketPageSize] = useState(12);
  const [marketTotal, setMarketTotal] = useState(0);
  const [templateCategory, setTemplateCategory] = useState<string | undefined>();
  const [templateKeyword, setTemplateKeyword] = useState('');
  const [myCategory, setMyCategory] = useState<string | undefined>();
  const [myKeyword, setMyKeyword] = useState('');
  // 弹窗
  const [createSkillModalOpen, setCreateSkillModalOpen] = useState(false);
  const [createFromTemplateOpen, setCreateFromTemplateOpen] = useState(false);
  const [editSkillModalOpen, setEditSkillModalOpen] = useState(false);
  const [templateModalOpen, setTemplateModalOpen] = useState(false);
  const [executeModalOpen, setExecuteModalOpen] = useState(false);
  const [editingSkill, setEditingSkill] = useState<Skill | null>(null);
  const [editingTemplate, setEditingTemplate] = useState<SkillTemplate | null>(null);
  const [selectedSkillForExec, setSelectedSkillForExec] = useState<Skill | null>(null);
  const [selectedTemplate, setSelectedTemplate] = useState<SkillTemplate | null>(null);
  // 执行历史「重新执行」确认弹窗（无需输入，按技能配置直接执行）
  const [execConfirmSkill, setExecConfirmSkill] = useState<Skill | null>(null);
  const [execConfirmOpen, setExecConfirmOpen] = useState(false);
  const [execConfirmDefaultInput, setExecConfirmDefaultInput] = useState('');
  // 表单
  const [skillForm] = Form.useForm();
  const [templateForm] = Form.useForm();
  const [execForm] = Form.useForm();
  const [executing, setExecuting] = useState(false);
  const [execResult, setExecResult] = useState<string | null>(null);
  // 评分弹框
  const [ratingModalOpen, setRatingModalOpen] = useState(false);
  const [ratingSkill, setRatingSkill] = useState<Skill | null>(null);
  const [ratingScore, setRatingScore] = useState(0);
  const [ratingComment, setRatingComment] = useState('');
  const [ratingSubmitting, setRatingSubmitting] = useState(false);
  const [userRating, setUserRating] = useState<{ score: number; comment: string | null } | null>(null);
  // 成员权限管理
  const [memberModalOpen, setMemberModalOpen] = useState(false);
  const [memberSkill, setMemberSkill] = useState<Skill | null>(null);
  const [skillMembers, setSkillMembers] = useState<MemberItem[]>([]);
  // 收藏
  const [favorites, setFavorites] = useState<Skill[]>([]);
  const [favLoading, setFavLoading] = useState(false);
  const [favoriteIds, setFavoriteIds] = useState<Set<string>>(new Set());
  // 批量操作
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  // 技能配置抽屉（收敛版本/成员/上下架/编辑/删除）
  const [configSkill, setConfigSkill] = useState<Skill | null>(null);
  const [configDrawerOpen, setConfigDrawerOpen] = useState(false);
  // 版本历史
  const [versionModalOpen, setVersionModalOpen] = useState(false);
  const [versionSkill, setVersionSkill] = useState<Skill | null>(null);
  const [versions, setVersions] = useState<any[]>([]);
  const [versionLoading, setVersionLoading] = useState(false);
  const [currentVersion, setCurrentVersion] = useState<number>(0);
  // AI 生成技能
  const [aiGenModalOpen, setAiGenModalOpen] = useState(false);
  const [aiGenRequirement, setAiGenRequirement] = useState('');
  const [aiGenKbIds, setAiGenKbIds] = useState<string[]>([]);
  const [aiGenerating, setAiGenerating] = useState(false);
  const [aiDraft, setAiDraft] = useState<SkillDraft | null>(null);
  const [aiFallback, setAiFallback] = useState(false);
  const [aiDraftKey, setAiDraftKey] = useState(0);

  const loadSkillMembers = useCallback(async (skillId: string) => {
    try {
      const res = await skillApi.listMembers(skillId);
      setSkillMembers(res.data || []);
    } catch {
      setSkillMembers([]);
    }
  }, []);

  const handleAddSkillMember = async (userId: string, role: string) => {
    if (!memberSkill) return;
    await skillApi.addMember(memberSkill.id, { user_id: userId, role });
    loadSkillMembers(memberSkill.id);
  };

  const handleUpdateSkillMemberRole = async (userId: string, role: string) => {
    if (!memberSkill) return;
    await skillApi.updateMemberRole(memberSkill.id, userId, { user_id: userId, role });
    loadSkillMembers(memberSkill.id);
  };

  const handleRemoveSkillMember = async (userId: string) => {
    if (!memberSkill) return;
    await skillApi.removeMember(memberSkill.id, userId);
    loadSkillMembers(memberSkill.id);
  };

  useEffect(() => {
    // 首次加载：并行请求所有数据，全部完成后关闭全屏加载动画
    Promise.allSettled([
      loadCategories(),
      loadKnowledgeBases(),
      loadDataSourcesForSkill(),
      loadFavorites(),
      loadMarketSkills(),
      loadMySkills(),
      loadTemplates(),
      loadExecutions(),
    ]).finally(() => setInitialLoading(false));
  }, []);

  const loadCategories = async () => {
    try {
      const res = await skillApi.listCategories();
      setCategories(res.data || []);
    } catch {}
  };

  const loadKnowledgeBases = async () => {
    try {
      const res = await knowledgeApi.listBases();
      setKnowledgeBases((res.data.data.items || []).map((kb: any) => ({ id: kb.id, name: kb.name })));
    } catch {}
  };

  const loadDataSourcesForSkill = async () => {
    try {
      const res = await agentApi.listDataSources();
      setDataSources(res.data || []);
    } catch { setDataSources([]); }
  };

  const dataSourceOptions = useMemo(
    () => dataSources.map((d: any) => ({ value: d.id, label: `${d.display_name}（${d.source_type}）` })),
    [dataSources]
  );

  const loadMarketSkills = async () => {
    setMarketLoading(true);
    try {
      const res = await skillApi.listMarketSkills({
        category: marketCategory,
        keyword: marketKeyword || undefined,
        order_by: marketOrderBy,
        order_dir: marketOrderDir,
        page: marketPage,
        page_size: marketPageSize,
      });
      const resData = res.data;
      // 兼容新旧响应格式：ApiResponse 包裹格式 {success, data: {items, total}} 或直接数组
      if (Array.isArray(resData)) {
        setMarketSkills(resData);
        setMarketTotal(resData.length);
      } else if (resData.data && resData.data.items) {
        setMarketSkills(resData.data.items || []);
        setMarketTotal(resData.data.total || 0);
      } else {
        setMarketSkills(resData.items || []);
        setMarketTotal(resData.total || 0);
      }
    } catch (err: any) {
      showErrorMessage(err, '加载市场技能失败');
    } finally {
      setMarketLoading(false);
    }
  };

  const loadMySkills = async () => {
    setMyLoading(true);
    try {
      const res = await skillApi.listMySkills();
      setMySkills(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载我的技能失败');
    } finally {
      setMyLoading(false);
    }
  };

  const loadTemplates = async () => {
    setTemplateLoading(true);
    try {
      const res = await skillApi.listTemplates({ category: templateCategory });
      setTemplates(res.data || []);
    } catch (err: any) {
      showErrorMessage(err, '加载模板失败');
    } finally {
      setTemplateLoading(false);
    }
  };

  const loadExecutions = async () => {
    setExecLoading(true);
    try {
      const params: any = { limit: 100, offset: 0 };
      if (execStatus) params.status = execStatus;
      const res = await skillApi.listMyExecutions(params);
      let data = res.data || [];
      // 客户端按技能名称筛选
      if (execSkillName) {
        const kw = execSkillName.toLowerCase();
        data = data.filter((e: SkillExecution) => {
          // 尝试从技能名称匹配（如果后端返回了 skill_name）
          const sn = (e as any).skill_name || '';
          return sn.toLowerCase().includes(kw);
        });
      }
      setExecutions(data);
      // 默认选中第一条，保证右侧详情有内容
      setSelectedExecId(prev => (data.length ? (data.some((d: SkillExecution) => d.id === prev) ? prev : data[0].id) : null));
    } catch (err: any) {
      showErrorMessage(err, '加载执行历史失败');
    } finally {
      setExecLoading(false);
    }
  };

  const loadFavorites = async () => {
    setFavLoading(true);
    try {
      const res = await skillApi.listFavorites();
      const items = res.data.data?.items || [];
      setFavorites(items);
      setFavoriteIds(new Set(items.map((s: Skill) => s.id)));
    } catch {} finally {
      setFavLoading(false);
    }
  };

  const handleToggleFavorite = async (skillId: string) => {
    try {
      const res = await skillApi.toggleFavorite(skillId);
      const favorited = res.data.data?.favorited;
      setFavoriteIds(prev => {
        const next = new Set(prev);
        if (favorited) next.add(skillId);
        else next.delete(skillId);
        return next;
      });
      message.success(favorited ? '已收藏' : '已取消收藏');
      if (activeTab === 'favorites') loadFavorites();
    } catch {}
  };

  // 打开技能配置抽屉（含版本/成员/上下架/编辑/删除）
  const handleOpenSkillConfig = (skill: Skill) => {
    setConfigSkill(skill);
    setConfigDrawerOpen(true);
  };

  // 收藏页「安装」：把市场技能克隆到我的技能
  const handleInstallSkill = async (skill: Skill) => {
    try {
      const res = await skillApi.installSkill(skill.id);
      message.success(res.data?.message || '安装成功');
      await Promise.all([loadMySkills(), loadFavorites()]);
    } catch (e: any) {
      showErrorMessage(e, '安装失败');
    }
  };

  const handleBatchAction = async (action: string) => {
    if (selectedIds.size === 0) {
      message.warning('请先选择技能');
      return;
    }
    const actionLabel = action === 'publish' ? '上架' : action === 'unpublish' ? '下架' : '删除';
    Modal.confirm({
      title: `确认${actionLabel}`,
      content: `确定要${actionLabel}选中的 ${selectedIds.size} 个技能吗？`,
      okText: '确认',
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillApi.batchOperation({ skill_ids: Array.from(selectedIds), action });
          message.success(`已${actionLabel} ${selectedIds.size} 个技能`);
          setSelectedIds(new Set());
          loadMySkills();
        } catch {}
      },
    });
  };

  const handleSelectAll = (checked: boolean) => {
    if (checked) {
      setSelectedIds(new Set(filteredMySkills.map(s => s.id)));
    } else {
      setSelectedIds(new Set());
    }
  };

  const handleSelectOne = (id: string, checked: boolean) => {
    setSelectedIds(prev => {
      const next = new Set(prev);
      if (checked) next.add(id);
      else next.delete(id);
      return next;
    });
  };

  // ====== 版本历史 ======
  // 打开成员权限弹窗
  const handleOpenMemberPermission = (skill: Skill) => {
    setMemberSkill(skill);
    setMemberModalOpen(true);
    loadSkillMembers(skill.id);
  };

  const handleOpenVersions = async (skill: Skill) => {
    setVersionSkill(skill);
    setVersionModalOpen(true);
    setVersionLoading(true);
    try {
      const res = await skillApi.listVersions(skill.id);
      const data = res.data?.data || res.data || {};
      setVersions(data.items || []);
      setCurrentVersion(data.current_version || 0);
    } catch (err: any) {
      showErrorMessage(err, '加载版本历史失败');
    } finally {
      setVersionLoading(false);
    }
  };

  const handleRollbackVersion = async (versionId: string) => {
    if (!versionSkill) return;
    Modal.confirm({
      title: '确认回滚',
      content: '回滚将创建当前版本快照，并将技能配置恢复到所选版本。确定继续？',
      okText: '确认回滚',
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillApi.rollbackVersion(versionSkill.id, { target_version_id: versionId });
          message.success('版本回滚成功');
          handleOpenVersions(versionSkill);
          loadMySkills();
        } catch (err: any) {
          showErrorMessage(err, '版本回滚失败');
        }
      },
    });
  };

  useEffect(() => {
    loadMarketSkills();
  }, [marketCategory, marketKeyword, marketOrderBy, marketOrderDir, marketPage, marketPageSize]);

  useEffect(() => {
    loadTemplates();
  }, [templateCategory]);

  useEffect(() => {
    loadExecutions();
  }, [execStatus]);

  // ====== 创建/编辑技能 ======
  const handleOpenCreateSkill = () => {
    skillForm.resetFields();
    skillForm.setFieldsValue({
      category: 'other',
      enable_rag: true,
      enable_attachment: true,
      visibility: 'private',
      output_format: 'markdown',
      kb_ids: [],
      data_source_ids: [],
      parameter_schema: {},
      llm_config: {},
      prompt_template: '你是企业知识库助手，请根据以下输入完成任务：\n\n用户输入：{{ input_text }}\n\n{{ rag_context }}\n\n请按需求输出结果：',
      prompt_config: {},
    });
    setEditingSkill(null);
    setCreateSkillModalOpen(true);
  };

  // ====== AI 生成技能 ======
  const handleOpenAIGen = () => {
    setAiGenRequirement('');
    setAiGenKbIds([]);
    setAiDraft(null);
    setAiFallback(false);
    setAiGenModalOpen(true);
  };

  const handleAIGenerate = async () => {
    if (!aiGenRequirement.trim() || aiGenRequirement.trim().length < 2) {
      message.warning('请输入业务需求描述（至少 2 个字符）');
      return;
    }
    setAiGenerating(true);
    setAiDraft(null);
    setAiFallback(false);
    try {
      const res = await skillApi.generateSkill({
        requirement: aiGenRequirement.trim(),
        kb_ids: aiGenKbIds,
      });
      // 响应为 SkillGenerateResponse：{ skill, fallback, message }
      const data = res.data;
      setAiDraft(data?.skill || null);
      setAiFallback(!!data?.fallback);
      if (data?.fallback && data?.message) {
        message.warning(data.message);
      }
    } catch (err: any) {
      showErrorMessage(err, '技能生成失败');
    } finally {
      setAiGenerating(false);
    }
  };

  const handleAIApply = () => {
    if (!aiDraft) return;
    // 用生成草稿预填「创建技能」表单（不 resetFields，避免清空草稿）
    skillForm.setFieldsValue({
      skill_name: aiDraft.skill_name,
      display_name: aiDraft.display_name,
      description: aiDraft.description || '',
      icon: aiDraft.icon,
      category: aiDraft.category,
      prompt_template: aiDraft.prompt_template || '',
      prompt_config: aiDraft.prompt_config || {},
      parameter_schema: aiDraft.parameter_schema || {},
      kb_ids: aiDraft.kb_ids || [],
      enable_rag: aiDraft.enable_rag,
      enable_attachment: aiDraft.enable_attachment,
      llm_config: aiDraft.llm_config || {},
      output_format: aiDraft.output_format || 'markdown',
      visibility: 'private',
    });
    setAiGenModalOpen(false);
    setEditingSkill(null);
    setAiDraftKey(Date.now());
    setCreateSkillModalOpen(true);
    message.success('已根据需求生成技能草稿，请核对后保存');
  };

  const handleOpenEditSkill = (skill: Skill) => {
    setEditingSkill(skill);
    skillForm.setFieldsValue({
      skill_name: skill.skill_name,
      display_name: skill.display_name,
      description: skill.description,
      category: skill.category,
      icon: skill.icon,
      prompt_template: skill.prompt_template,
      prompt_config: skill.prompt_config || {},
      kb_ids: skill.kb_ids,
      data_source_ids: (skill as any).data_source_ids || [],
      enable_rag: skill.enable_rag,
      enable_attachment: skill.enable_attachment,
      visibility: skill.visibility,
      output_format: skill.output_format,
    });
    setEditSkillModalOpen(true);
  };

  const handleSaveSkill = async (isEdit: boolean) => {
    try {
      await skillForm.validateFields();
      // prompt_template 和 prompt_config 不是注册的 Form.Item 字段（外层 Form.Item 无 name），
      // validateFields() 可能不返回它们，必须用 getFieldsValue(true) 获取全部值
      const values = skillForm.getFieldsValue(true);
      // 确保 prompt_config 和 prompt_template 有值
      if (!values.prompt_template && !(values.prompt_config?.role || values.prompt_config?.task)) {
        message.error('请填写 Prompt 配置（简单模式的角色/任务，或切换到专业模式编辑模板）');
        return;
      }
      if (isEdit && editingSkill) {
        await skillApi.updateSkill(editingSkill.id, values);
        message.success('技能更新成功');
        setEditSkillModalOpen(false);
      } else {
        await skillApi.createSkill(values);
        message.success('技能创建成功');
        setCreateSkillModalOpen(false);
      }
      loadMySkills();
      loadMarketSkills();
    } catch (err: any) {
      console.error('保存技能失败:', err);
      // 表单校验错误：err.errorFields 存在
      if (err.errorFields) {
        const firstError = err.errorFields[0]?.errors?.[0] || '表单填写有误';
        message.error(firstError);
        return;
      }
      // HTTP 错误：提取 detail（FastAPI 可能返回字符串或数组）
      const detail = err.response?.data?.detail;
      if (typeof detail === 'string') {
        message.error(detail);
      } else if (Array.isArray(detail) && detail.length > 0) {
        // FastAPI 422 校验错误，detail 是数组 [{msg: ...}, ...]
        const firstMsg = detail[0]?.msg || '请求参数校验失败';
        message.error(firstMsg);
      } else if (err.message) {
        message.error(`保存失败：${err.message}`);
      } else {
        message.error('保存技能失败，请检查网络或联系管理员');
      }
    }
  };

  const handleDeleteSkill = (skill: Skill) => {
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除技能 "/${skill.skill_name}" 吗？此操作不可恢复。`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillApi.deleteSkill(skill.id);
          message.success('删除成功');
          loadMySkills();
          loadMarketSkills();
        } catch (err: any) {
          showErrorMessage(err, '删除失败');
        }
      },
    });
  };

  const handlePublishSkill = async (skill: Skill) => {
    try {
      await skillApi.publishSkill(skill.id);
      message.success('技能已上架到市场');
      loadMySkills();
      loadMarketSkills();
    } catch (err: any) {
      showErrorMessage(err, '上架失败');
    }
  };

  const handleUnpublishSkill = async (skill: Skill) => {
    try {
      await skillApi.unpublishSkill(skill.id);
      message.success('技能已下架');
      loadMySkills();
      loadMarketSkills();
    } catch (err: any) {
      showErrorMessage(err, '下架失败');
    }
  };

  // ====== 从模板创建 ======
  const handleOpenCreateFromTemplate = (template: SkillTemplate) => {
    setSelectedTemplate(template);
    skillForm.setFieldsValue({
      skill_name: template.name,
      kb_ids: [],
      visibility: 'private',
      prompt_template: template.prompt_template,
      prompt_config: template.prompt_config || {},
    });
    setCreateFromTemplateOpen(true);
  };

  const handleCreateFromTemplate = async () => {
    if (!selectedTemplate) return;
    try {
      await skillForm.validateFields();
      const values = skillForm.getFieldsValue(true);
      await skillApi.createSkillFromTemplate(selectedTemplate.id, {
        skill_name: values.skill_name,
        kb_ids: values.kb_ids || [],
        prompt_template: values.prompt_template,
        prompt_config: values.prompt_config || {},
        visibility: values.visibility,
      });
      message.success('从模板创建技能成功');
      setCreateFromTemplateOpen(false);
      loadMySkills();
      setActiveTab('my');
    } catch (err: any) {
      console.error('从模板创建技能失败:', err);
      const detail = err.response?.data?.detail;
      if (typeof detail === 'string') {
        message.error(detail);
      } else if (Array.isArray(detail) && detail.length > 0) {
        message.error(detail[0]?.msg || '请求参数校验失败');
      } else if (err.errorFields) {
        message.error(err.errorFields[0]?.errors?.[0] || '表单填写有误');
      } else if (err.message) {
        message.error(`创建失败：${err.message}`);
      } else {
        message.error('从模板创建技能失败');
      }
    }
  };

  // ====== 模板管理 ======
  const handleOpenCreateTemplate = () => {
    templateForm.resetFields();
    templateForm.setFieldsValue({
      category: 'other',
      icon: 'ToolOutlined',
      kb_binding_strategy: 'optional',
      enable_rag: true,
      enable_attachment: true,
      output_format: 'markdown',
      parameter_schema: '{}',
      llm_config: '{}',
      prompt_template: '你是企业知识库助手，请根据以下输入完成任务：\n\n用户输入：{{ input_text }}\n\n{{ rag_context }}\n\n请按需求输出结果：',
      prompt_config: {},
    });
    setEditingTemplate(null);
    setTemplateModalOpen(true);
  };

  const handleOpenEditTemplate = (template: SkillTemplate) => {
    setEditingTemplate(template);
    templateForm.setFieldsValue({
      ...template,
      parameter_schema: JSON.stringify(template.parameter_schema || {}, null, 2),
      llm_config: JSON.stringify(template.llm_config || {}, null, 2),
    });
    setTemplateModalOpen(true);
  };

  const handleSaveTemplate = async () => {
    try {
      await templateForm.validateFields();
      const values = templateForm.getFieldsValue(true);
      // 解析 JSON 字段（TextArea 输入为字符串，后端需要 dict）
      const payload = { ...values };
      if (typeof payload.parameter_schema === 'string') {
        try { payload.parameter_schema = payload.parameter_schema.trim() ? JSON.parse(payload.parameter_schema) : {}; }
        catch { message.error('parameter_schema 不是合法 JSON'); return; }
      }
      if (typeof payload.llm_config === 'string') {
        try { payload.llm_config = payload.llm_config.trim() ? JSON.parse(payload.llm_config) : {}; }
        catch { message.error('llm_config 不是合法 JSON'); return; }
      }
      if (editingTemplate) {
        await skillApi.updateTemplate(editingTemplate.id, payload);
        message.success('模板更新成功');
      } else {
        await skillApi.createTemplate(payload);
        message.success('模板创建成功');
      }
      setTemplateModalOpen(false);
      loadTemplates();
    } catch (err: any) {
      console.error('保存模板失败:', err);
      const detail = err.response?.data?.detail;
      if (typeof detail === 'string') {
        message.error(detail);
      } else if (Array.isArray(detail) && detail.length > 0) {
        message.error(detail[0]?.msg || '请求参数校验失败');
      } else if (err.errorFields) {
        message.error(err.errorFields[0]?.errors?.[0] || '表单填写有误');
      } else if (err.message) {
        message.error(`保存失败：${err.message}`);
      } else {
        message.error('保存模板失败');
      }
    }
  };

  const handleDeleteTemplate = (template: SkillTemplate) => {
    if (template.is_system) {
      message.warning('系统模板不可删除');
      return;
    }
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除模板"${template.display_name}"吗？`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await skillApi.deleteTemplate(template.id);
          message.success('删除成功');
          loadTemplates();
        } catch (err: any) {
          showErrorMessage(err, '删除失败');
        }
      },
    });
  };

  // ====== 执行技能 ======
  const handleOpenExecute = (skill: Skill) => {
    setSelectedSkillForExec(skill);
    execForm.resetFields();
    setExecResult(null);
    setExecuteModalOpen(true);
  };

  const handleOpenRating = async (skill: Skill) => {
    setRatingSkill(skill);
    setRatingModalOpen(true);
    setRatingScore(0);
    setRatingComment('');
    setUserRating(null);
    try {
      const res = await skillApi.getSkillRating(skill.id);
      if (res.data.user_score !== null) {
        setRatingScore(res.data.user_score);
        setRatingComment(res.data.user_comment || '');
        setUserRating({ score: res.data.user_score, comment: res.data.user_comment });
      }
    } catch (e) {
      // 忽略错误，用户可能未评分过
    }
  };

  const handleSubmitRating = async () => {
    if (!ratingSkill || ratingScore === 0) {
      message.warning('请选择评分');
      return;
    }
    setRatingSubmitting(true);
    try {
      await skillApi.rateSkill(ratingSkill.id, { score: ratingScore, comment: ratingComment || undefined });
      message.success('评分成功');
      setRatingModalOpen(false);
      // 刷新技能列表以更新评分显示
      loadMarketSkills();
      loadMySkills();
    } catch (e) {
      showErrorMessage(e);
    } finally {
      setRatingSubmitting(false);
    }
  };

  const handleExecuteSkill = async () => {
    if (!selectedSkillForExec) return;
    try {
      const values = await execForm.validateFields();
      setExecuting(true);
      setExecResult(null);
      const res = await skillApi.executeSkill(selectedSkillForExec.id, {
        input_text: values.input_text,
        input_params: {},
      });
      setExecResult(res.data?.data?.output_text || res.data?.message || '执行完成');
      message.success('技能执行完成');
      loadExecutions();
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      const errText = typeof detail === 'string'
        ? detail
        : Array.isArray(detail) && detail[0]?.msg
          ? detail[0].msg
          : err.message || '执行失败';
      setExecResult(`执行失败：${errText}`);
      showErrorMessage(err, '执行失败');
    } finally {
      setExecuting(false);
    }
  };

  // ====== 执行历史「重新执行」确认弹窗（无需输入） ======
  const handleOpenSkillExecConfirm = (skill: Skill, defaultInput?: string) => {
    setExecConfirmSkill(skill);
    setExecConfirmDefaultInput(defaultInput || '');
    setExecConfirmOpen(true);
  };

  // 确认后按技能当前配置直接执行
  const handleConfirmSkillExecute = async () => {
    const skill = execConfirmSkill;
    if (!skill) return;
    setExecConfirmOpen(false);
    setExecuting(true);
    try {
      await skillApi.executeSkill(skill.id, {
        input_text: execConfirmDefaultInput || '',
        input_params: {},
      });
      message.success('技能执行完成');
      loadExecutions();
    } catch (err: any) {
      showErrorMessage(err, '执行失败');
    } finally {
      setExecuting(false);
    }
  };

  // ====== 渲染辅助 ======
  // 卡片按设计稿统一：图标+心形收藏 / 名称+版本号 / 描述 / 分类+评分条+使用量 / 操作区
  const renderSkillCard = (skill: Skill, actions: React.ReactNode[], opts?: { checkbox?: React.ReactNode; status?: React.ReactNode; extra?: React.ReactNode }) => (
    <Col key={skill.id} xs={24} sm={12} lg={12} xl={8}>
      <div className="skill-card">
        {/* 头部：图标（分类色板）+ 状态 + 收藏心形 */}
        <div className="skill-card-head">
          <div className="skill-card-head-left">
            {opts?.checkbox}
            <span className={`skill-card-icon ${catTone(skill.category)}`}>{getIcon(skill.icon)}</span>
            {opts?.status}
          </div>
          <Tooltip title={favoriteIds.has(skill.id) ? '取消收藏' : '收藏'}>
            <button
              type="button"
              aria-label="收藏"
              className={favoriteIds.has(skill.id) ? 'skill-bookmark active' : 'skill-bookmark'}
              onClick={() => handleToggleFavorite(skill.id)}
            >
              {favoriteIds.has(skill.id) ? <HeartFilled /> : <HeartOutlined />}
            </button>
          </Tooltip>
        </div>
        {/* 名称行：名称 + 等宽版本号 */}
        <div>
          <div className="skill-name-row">
            <Text strong ellipsis={{ tooltip: skill.display_name }} className="skill-name">{skill.display_name}</Text>
            <span className="skill-version">v{skill.version}</span>
          </div>
          <Paragraph className="skill-desc" ellipsis={{ rows: 2 }}>
            {skill.description || '暂无描述'}
          </Paragraph>
        </div>
        {/* footer：meta + 操作 */}
        <div className="skill-card-footer">
          <div className="skill-card-meta">
            <span className="skill-cat-tag">{SKILL_CATEGORY_LABELS[skill.category] || skill.category}</span>
            <span className="rating rating-click" onClick={() => handleOpenRating(skill)} title="点击评分">
              <RatingStars value={skill.rating_avg} />
              <span className="rating-value">{skill.rating_avg.toFixed(1)}</span>
            </span>
            <span className="skill-usage"><RocketOutlined /> {skill.usage_count}</span>
          </div>
          <div className="skill-actions">
            <Space size="small" wrap>{actions}</Space>
            {opts?.extra}
          </div>
        </div>
      </div>
    </Col>
  );

  const renderTemplateCard = (template: SkillTemplate) => (
    <Col key={template.id} xs={24} sm={12} lg={12} xl={8}>
      <div className="skill-card">
        {/* 头部：分类色板图标 + 分类/系统标签 */}
        <div className="skill-card-head">
          <span className={`skill-card-icon ${catTone(template.category)}`}>{getIcon(template.icon)}</span>
          <div className="skill-card-head-left">
            {template.is_system && <span className="skill-cat-tag">系统</span>}
            <span className="skill-cat-tag">{SKILL_CATEGORY_LABELS[template.category] || template.category}</span>
          </div>
        </div>
        {/* 名称行：名称 + 等宽版本号 */}
        <div>
          <div className="skill-name-row">
            <Text strong ellipsis={{ tooltip: template.display_name }} className="skill-name">{template.display_name}</Text>
            <span className="skill-version">v{template.version}</span>
          </div>
          <Paragraph className="skill-desc" ellipsis={{ rows: 2 }}>
            {template.description || '暂无描述'}
          </Paragraph>
        </div>
        {/* footer：下载量 + 操作 */}
        <div className="skill-card-footer">
          <div className="skill-card-meta">
            <span className="skill-usage"><CloudDownloadOutlined /> {template.usage_count}</span>
            <span className="skill-cat-tag" style={{ marginLeft: 'auto' }}>KB: {KB_STRATEGY_LABELS[template.kb_binding_strategy] || template.kb_binding_strategy}</span>
          </div>
          <div className="skill-actions">
            <Space size="small" wrap>
              <Button type="primary" size="small" icon={<PlusOutlined />} onClick={() => handleOpenCreateFromTemplate(template)}>使用模板创建</Button>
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

  // ====== 执行历史：技能名映射 + 状态标签 + 详情弹窗 helper ======
  const skillNameMap = useMemo(() => {
    const map: Record<string, string> = {};
    for (const s of marketSkills) map[s.id] = s.display_name || s.skill_name;
    for (const s of mySkills) map[s.id] = s.display_name || s.skill_name;
    for (const t of templates) map[t.id] = t.display_name;
    return map;
  }, [marketSkills, mySkills, templates]);

  const getExecSkillName = (e: SkillExecution) =>
    (e as any).skill_name
      ? String((e as any).skill_name)
      : (skillNameMap[e.skill_id] || `技能 ${e.skill_id.slice(0, 8)}`);

  const execStatusTag = (status: string) => {
    if (status === 'success') return <span className="history-status-tag success" style={{ margin: 0 }}><CheckCircleOutlined /> 成功</span>;
    if (status === 'failed') return <span className="history-status-tag failed" style={{ margin: 0 }}><StopOutlined /> 失败</span>;
    return <span className="history-status-tag running" style={{ margin: 0 }}><ThunderboltOutlined /> 运行中</span>;
  };

  const openExecDetail = (e: SkillExecution) => {
    Modal.info({
      title: '执行详情',
      width: 720,
      content: (
        <div>
          <Paragraph><Text strong>技能：</Text>{getExecSkillName(e)}</Paragraph>
          <Paragraph><Text strong>输入：</Text>{e.input_text || '-'}</Paragraph>
          <Paragraph><Text strong>状态：</Text>{execStatusTag(e.status)}</Paragraph>
          {e.error_message && <Paragraph type="danger"><Text strong>错误：</Text>{e.error_message}</Paragraph>}
          {e.output_text && (
            <>
              <Text strong>输出：</Text>
              <pre style={{ background: 'var(--bg-subtle, #f5f4f1)', padding: 12, borderRadius: 4, maxHeight: 400, overflow: 'auto', fontSize: 12, whiteSpace: 'pre-wrap', color: 'var(--text-primary, #1a1a2e)' }}>
                {e.output_text}
              </pre>
            </>
          )}
        </div>
      ),
    });
  };

  // ====== 统计 ======
  const stats = useMemo(() => ({
    marketCount: marketTotal,
    myCount: mySkills.length,
    templateCount: templates.length,
    execCount: executions.length,
    successCount: executions.filter(e => e.status === 'success').length,
  }), [marketTotal, mySkills, templates, executions]);

  // ====== 我的技能 / 模板 客户端筛选（模糊搜索 + 分类） ======
  const filteredMySkills = useMemo(() => {
    let list = mySkills;
    if (myCategory) list = list.filter(s => s.category === myCategory);
    if (myKeyword.trim()) {
      const kw = myKeyword.trim().toLowerCase();
      list = list.filter(s =>
        (s.display_name || '').toLowerCase().includes(kw) ||
        (s.skill_name || '').toLowerCase().includes(kw) ||
        (s.description || '').toLowerCase().includes(kw)
      );
    }
    return list;
  }, [mySkills, myCategory, myKeyword]);

  // ====== 技能市场：左栏分类计数（基于已加载市场数据聚合） ======
  const marketCategoryCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const s of marketSkills) {
      const c = s.category || 'other';
      counts[c] = (counts[c] || 0) + 1;
    }
    return counts;
  }, [marketSkills]);

  const filteredTemplates = useMemo(() => {
    let list = templates;
    if (templateCategory) list = list.filter(t => t.category === templateCategory);
    if (templateKeyword.trim()) {
      const kw = templateKeyword.trim().toLowerCase();
      list = list.filter(t =>
        (t.display_name || '').toLowerCase().includes(kw) ||
        (t.name || '').toLowerCase().includes(kw) ||
        (t.description || '').toLowerCase().includes(kw)
      );
    }
    return list;
  }, [templates, templateCategory, templateKeyword]);

  // 首次加载：Skeleton 卡片占位，避免渲染空壳页面造成闪烁
  if (initialLoading) {
    return (
      <div style={{ padding: 24 }}>
        <div style={{ marginBottom: 16 }}>
          <Skeleton.Input active style={{ width: 200, height: 28 }} />
          <div style={{ marginTop: 8 }}>
            <Skeleton.Input active style={{ width: 400, height: 20 }} />
          </div>
        </div>
        <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
          {Array.from({ length: 6 }).map((_, i) => (
            <Col key={i} span={4}>
              <Card size="small"><Skeleton active paragraph={{ rows: 1 }} /></Card>
            </Col>
          ))}
        </Row>
        <Row gutter={[24, 24]}>
          {Array.from({ length: 6 }).map((_, i) => (
            <Col key={i} xs={24} sm={12} lg={12} xl={8}>
              <Card style={{ borderRadius: 14 }}>
                <Skeleton active paragraph={{ rows: 3 }} />
              </Card>
            </Col>
          ))}
        </Row>
      </div>
    );
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Title level={4} style={{ marginBottom: 4 }}>
          <AppstoreOutlined /> 技能市场
        </Title>
        <Text type="secondary">
          在智能对话中输入 <Text code>/技能名 任务内容</Text> 即可调用技能。可从模板快速创建，或自定义专属技能。
        </Text>
      </div>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={4}>
          <Card size="small"><Statistic title="市场技能" value={stats.marketCount} prefix={<ShopOutlined />} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="我的技能" value={stats.myCount} prefix={<UserOutlined />} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="技能模板" value={stats.templateCount} prefix={<AppstoreOutlined />} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="执行总数" value={stats.execCount} prefix={<HistoryOutlined />} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="成功执行" value={stats.successCount} prefix={<CheckCircleOutlined />} valueStyle={{ color: '#52c41a' }} /></Card>
        </Col>
        <Col span={4}>
          <Card size="small"><Statistic title="成功率" value={stats.execCount ? ((stats.successCount / stats.execCount) * 100).toFixed(1) : '0.0'} suffix="%" /></Card>
        </Col>
      </Row>

      <Tabs
        activeKey={activeTab}
        onChange={setActiveTab}
        items={[
          {
            key: 'market',
            label: <span><ShopOutlined /> 技能市场</span>,
            children: (
              <div style={{ display: 'flex', gap: 24 }}>
                {/* 左栏：分类 + 热门标签 */}
                <aside style={{ width: 180, flexShrink: 0 }}>
                  <div style={{
                    fontSize: 12, fontWeight: 600, color: 'var(--text-tertiary, #8A8A98)',
                    letterSpacing: 1, textTransform: 'uppercase', padding: '0 12px', marginBottom: 8,
                  }}>
                    分类
                  </div>
                  <ul style={{ listStyle: 'none', margin: 0, padding: 0 }}>
                    {([{ value: undefined as string | undefined, label: '全部', icon: <AppstoreOutlined /> }] as Array<{ value?: string; label: string; icon: React.ReactNode }>)
                      .concat(categories.map(c => ({ value: c.value, label: c.label, icon: getIcon(c.value) })))
                      .map(item => {
                        const active = marketCategory === item.value;
                        return (
                          <li
                            key={item.value || '__all__'}
                            onClick={() => { setMarketCategory(item.value); setMarketPage(1); }}
                            style={{
                              display: 'flex', alignItems: 'center', gap: 8,
                              padding: '6px 12px', marginBottom: 2, borderRadius: 8,
                              cursor: 'pointer', fontSize: 14, fontWeight: 500,
                              color: active ? '#fff' : 'var(--text-secondary, #555a66)',
                              background: active ? 'var(--accent-primary, #2D3B5E)' : 'transparent',
                            }}
                          >
                            <span style={{ fontSize: 15, display: 'inline-flex' }}>{item.icon}</span>
                            <span style={{ flex: 1, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                              {item.label}
                            </span>
                            <span style={{
                              fontSize: 12, fontVariantNumeric: 'tabular-nums',
                              color: active ? 'rgba(255,255,255,0.7)' : 'var(--text-tertiary, #8A8A98)',
                            }}>
                              {item.value ? (marketCategoryCounts[item.value] ?? 0) : marketTotal}
                            </span>
                          </li>
                        );
                      })}
                  </ul>
                </aside>

                {/* 主区：工具条 + 网格 */}
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <Space>
                      <Input
                        allowClear
                        placeholder="搜索技能名/描述"
                        style={{ width: 240 }}
                        prefix={<SearchOutlined />}
                        value={marketKeyword}
                        onChange={(e) => { setMarketKeyword(e.target.value); setMarketPage(1); }}
                      />
                      <Select
                        style={{ width: 140 }}
                        value={`${marketOrderBy}_${marketOrderDir}`}
                        onChange={(v) => {
                          const [by, dir] = v.split('_');
                          setMarketOrderBy(by);
                          setMarketOrderDir(dir);
                          setMarketPage(1);
                        }}
                        options={[
                          { value: 'usage_desc', label: '使用最多' },
                          { value: 'rating_desc', label: '评分最高' },
                          { value: 'created_desc', label: '最新发布' },
                          { value: 'name_asc', label: '名称 A-Z' },
                        ]}
                      />
                    </Space>
                    <span style={{ fontSize: 13, color: 'var(--text-tertiary, #8A8A98)' }}>
                      共 <strong style={{ color: 'var(--text-primary, #1A1A2E)' }}>{marketTotal}</strong> 个技能
                    </span>
                  </div>
                  <Spin spinning={marketLoading}>
                    {marketSkills.length === 0 && !marketLoading ? (
                      <EmptyGuide type="skill" onCreate={() => { setActiveTab('my'); setTimeout(handleOpenCreateSkill, 0); }} onExplore={() => setActiveTab('templates')} />
                    ) : (
                      <>
                        <Row gutter={[24, 24]}>
                          {marketSkills.map(skill => renderSkillCard(skill, [
                            <Button key="use" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenSkillExecConfirm(skill)}>使用</Button>,
                            <Button key="detail" size="small" onClick={() => handleOpenSkillConfig(skill)}>详情</Button>,
                          ]))}
                        </Row>
                        {marketTotal > marketPageSize && (
                          <div style={{ textAlign: 'center', marginTop: 24 }}>
                            <Pagination
                              current={marketPage}
                              pageSize={marketPageSize}
                              total={marketTotal}
                              showSizeChanger
                              pageSizeOptions={['12', '24', '48']}
                              onChange={(p, ps) => { setMarketPage(p); setMarketPageSize(ps); }}
                              showTotal={(t) => `共 ${t} 个技能`}
                            />
                          </div>
                        )}
                      </>
                    )}
                  </Spin>
                </div>
              </div>
            ),
          },
          {
            key: 'my',
            label: <span><UserOutlined /> 我的技能</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Space>
                    <Select
                      allowClear
                      placeholder="分类筛选"
                      style={{ width: 160 }}
                      value={myCategory}
                      onChange={setMyCategory}
                      options={categories.map(c => ({ value: c.value, label: c.label }))}
                    />
                    <Input
                      allowClear
                      placeholder="搜索技能名/调用名/描述"
                      style={{ width: 260 }}
                      prefix={<SearchOutlined />}
                      value={myKeyword}
                      onChange={(e) => setMyKeyword(e.target.value)}
                    />
                    <Checkbox
                      checked={filteredMySkills.length > 0 && selectedIds.size === filteredMySkills.length}
                      indeterminate={selectedIds.size > 0 && selectedIds.size < filteredMySkills.length}
                      onChange={(e) => handleSelectAll(e.target.checked)}
                    >
                      全选
                    </Checkbox>
                  </Space>
                  <Space>
                    <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenCreateSkill}>创建技能</Button>
                    <Button icon={<ThunderboltOutlined />} onClick={handleOpenAIGen}>AI 生成</Button>
                    <Button icon={<DatabaseOutlined />} onClick={() => setDsManagerOpen(true)}>数据源</Button>
                  </Space>
                </div>
                {selectedIds.size > 0 && (
                  <div style={{
                    marginBottom: 16, padding: '10px 16px',
                    background: '#e6f4ff', borderRadius: 10,
                    display: 'flex', alignItems: 'center', justifyContent: 'space-between',
                    border: '1px solid #91caff',
                  }}>
                    <span style={{ color: '#1677ff', fontWeight: 500 }}>
                      已选择 {selectedIds.size} 个技能
                      <Button type="link" size="small" onClick={() => setSelectedIds(new Set())}>取消选择</Button>
                    </span>
                    <Space>
                      <Button size="small" icon={<RocketOutlined />} onClick={() => handleBatchAction('publish')}>上架</Button>
                      <Button size="small" icon={<StopOutlined />} onClick={() => handleBatchAction('unpublish')}>下架</Button>
                      <Button size="small" danger icon={<DeleteOutlined />} onClick={() => handleBatchAction('delete')}>删除</Button>
                    </Space>
                  </div>
                )}
                <Spin spinning={myLoading}>
                  {filteredMySkills.length === 0 && !myLoading ? (
                    mySkills.length === 0 ? (
                      <EmptyGuide type="skill" onCreate={() => { setActiveTab('my'); setTimeout(handleOpenCreateSkill, 0); }} onExplore={() => setActiveTab('templates')} />
                    ) : (
                      <Card style={{ textAlign: 'center', padding: '40px 0', borderRadius: 14 }}>
                        <Empty description="没有匹配的技能，尝试调整筛选条件" />
                      </Card>
                    )
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredMySkills.map(skill => renderSkillCard(skill, [
                        <Button key="use" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenSkillExecConfirm(skill)}>使用</Button>,
                        <Button key="config" size="small" icon={<SettingOutlined />} onClick={() => handleOpenSkillConfig(skill)}>配置</Button>,
                        <Button key="uninstall" size="small" type="link" danger onClick={() => handleDeleteSkill(skill)}>卸载</Button>,
                      ], {
                        checkbox: <Checkbox checked={selectedIds.has(skill.id)} onChange={(e) => handleSelectOne(skill.id, e.target.checked)} />,
                        status: skill.status === 'published'
                          ? <Tag color="green" style={{ borderRadius: 10, marginRight: 0 }}>已上架</Tag>
                          : <Tag style={{ borderRadius: 10, marginRight: 0 }}>未上架</Tag>,
                      }))}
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
                <Spin spinning={favLoading}>
                  {favorites.length === 0 && !favLoading ? (
                    <Card style={{ textAlign: 'center', padding: '40px 0', borderRadius: 14 }}>
                      <Empty description="暂无收藏，在技能市场或我的技能中点击心形图标收藏" />
                    </Card>
                  ) : (
                    <Row gutter={[24, 24]}>
                      {favorites.map(skill => renderSkillCard(skill, [
                        <Button key="unfav" size="small" icon={<HeartOutlined />} onClick={() => handleToggleFavorite(skill.id)}>取消收藏</Button>,
                        <Button key="use-fav" type="primary" size="small" icon={<PlayCircleOutlined />} onClick={() => handleOpenSkillExecConfirm(skill)}>使用</Button>,
                      ]))}
                    </Row>
                  )}
                </Spin>
              </div>
            ),
          },
          {
            key: 'templates',
            label: <span><AppstoreOutlined /> 技能模板</span>,
            children: (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <Space>
                    <Select
                      allowClear
                      placeholder="分类筛选"
                      style={{ width: 160 }}
                      value={templateCategory}
                      onChange={setTemplateCategory}
                      options={categories.map(c => ({ value: c.value, label: c.label }))}
                    />
                    <Input
                      allowClear
                      placeholder="搜索模板名/描述"
                      style={{ width: 260 }}
                      prefix={<SearchOutlined />}
                      value={templateKeyword}
                      onChange={(e) => setTemplateKeyword(e.target.value)}
                    />
                  </Space>
                  <Button type="primary" icon={<PlusOutlined />} onClick={handleOpenCreateTemplate}>创建模板</Button>
                </div>
                <Spin spinning={templateLoading}>
                  {filteredTemplates.length === 0 && !templateLoading ? (
                    templates.length === 0 ? (
                      <EmptyGuide type="skill" title="还没有 Agent，点击右上角创建" onCreate={() => { setActiveTab('my'); setTimeout(handleOpenCreateSkill, 0); }} onExplore={() => setActiveTab('templates')} description="点击右上角「创建技能」创建您的专属技能，或从模板快速开始" />
                    ) : (
                      <Card style={{ textAlign: 'center', padding: '40px 0', borderRadius: 14 }}>
                        <Empty description="没有匹配的模板，尝试调整筛选条件" />
                      </Card>
                    )
                  ) : (
                    <Row gutter={[24, 24]}>
                      {filteredTemplates.map(t => renderTemplateCard(t))}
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
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                  <Space>
                    <Input
                      allowClear
                      placeholder="搜索技能名称"
                      style={{ width: 200 }}
                      prefix={<SearchOutlined />}
                      value={execSkillName}
                      onChange={(e) => setExecSkillName(e.target.value)}
                      onPressEnter={loadExecutions}
                    />
                    <Select
                      allowClear
                      placeholder="状态筛选"
                      style={{ width: 120 }}
                      value={execStatus}
                      onChange={(v) => { setExecStatus(v); }}
                      options={[
                        { label: '成功', value: 'success' },
                        { label: '失败', value: 'failed' },
                        { label: '运行中', value: 'running' },
                      ]}
                    />
                    <Button onClick={loadExecutions}>搜索</Button>
                  </Space>
                  <Space>
                    <Text type="secondary">最近 {executions.length} 条技能执行记录</Text>
                    <Button onClick={loadExecutions} icon={<ReloadOutlined />}>刷新</Button>
                  </Space>
                </div>

                <div className="history-layout">
                  {/* 左侧时间轴（30%） */}
                  <aside className="history-timeline">
                    {execLoading ? (
                      <div style={{ padding: 24 }}><Spin /></div>
                    ) : executions.length === 0 ? (
                      <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无执行记录" style={{ padding: 24 }} />
                    ) : (
                      executions.map(e => {
                        const active = selectedExecId === e.id;
                        return (
                          <div
                            key={e.id}
                            className={`history-node${active ? ' active' : ''}`}
                            onClick={() => setSelectedExecId(e.id)}
                          >
                            <span className="history-node-dot" />
                            <div className="history-node-time">{dayjs(e.created_at).format('MM-DD HH:mm')}</div>
                            <div className="history-node-skill">{getExecSkillName(e)}</div>
                            <div>{execStatusTag(e.status)}</div>
                          </div>
                        );
                      })
                    )}
                  </aside>

                  {/* 右侧执行详情（70%） */}
                  <div className="history-detail">
                    {(() => {
                      const e = executions.find(x => x.id === selectedExecId) || executions[0];
                      if (!e) return <Empty description="选择左侧记录查看详情" style={{ padding: 48 }} />;
                      return (
                        <div className="history-detail-card">
                          <div className="skill-name-row">
                            <span className="skill-name">{getExecSkillName(e)}</span>
                            <span className="skill-version">{dayjs(e.created_at).format('YYYY-MM-DD HH:mm')}</span>
                          </div>
                          <div className="history-status-row">{execStatusTag(e.status)}</div>

                          <div className="history-section">
                            <div className="history-section-title">输入摘要</div>
                            <div className="history-input-box">
                              <FileTextOutlined />
                              <span style={{ wordBreak: 'break-all' }}>{e.input_text || '无输入'}</span>
                            </div>
                          </div>

                          <div className="history-section">
                            <div className="history-section-title">输出预览</div>
                            <div className="history-output-box">
                              {e.output_text || (e.status === 'failed' ? (e.error_message || '执行失败，无输出') : '暂无输出')}
                            </div>
                          </div>

                          <div className="history-footer">
                            <div className="history-footer-meta">
                              <span className="meta-item"><ThunderboltOutlined /> 耗时 {e.duration_ms ? `${e.duration_ms}ms` : '-'}</span>
                              <span className="meta-item"><BarChartOutlined /> {e.llm_tokens_used || 0} Tokens</span>
                              <span className="meta-item"><TeamOutlined /> 技能 {e.skill_id.slice(0, 8)}</span>
                            </div>
                            <div className="history-footer-actions">
                              <Button size="small" onClick={() => openExecDetail(e)}>查看详情</Button>
                              <Button size="small" type="primary" icon={<PlayCircleOutlined />} onClick={() => {
                                const skill = [...marketSkills, ...mySkills].find(s => s.id === e.skill_id);
                                if (skill) handleOpenSkillExecConfirm(skill, e.input_text);
                                else message.warning('未找到对应技能，无法重新执行');
                              }}>重新执行</Button>
                            </div>
                          </div>
                        </div>
                      );
                    })()}
                  </div>
                </div>
              </div>
            ),
          },
        ]}
      />

      {/* AI 生成技能 Modal */}
      <Modal
        title={<span><ThunderboltOutlined /> AI 生成技能</span>}
        open={aiGenModalOpen}
        onCancel={() => setAiGenModalOpen(false)}
        footer={null}
        width={720}
        destroyOnClose
      >
        <Alert
          className="alert-soft"
          type="info"
          showIcon
          message="输入一段业务需求描述，AI 将自动生成可执行的工作流技能草稿（含执行步骤、输入参数、输出规范等），确认后可继续编辑完善。"
          style={{ marginBottom: 16 }}
        />
        <Form layout="vertical">
          <Form.Item label="业务需求描述" required>
            <TextArea
              rows={4}
              value={aiGenRequirement}
              onChange={e => setAiGenRequirement(e.target.value)}
              placeholder="例如：把设备维护工单整理成结构化报告，需包含故障类型、处理时长、负责人，输出为表格，并给出维修建议"
              maxLength={2000}
              showCount
            />
          </Form.Item>
          <Form.Item label="候选绑定知识库（可选，供 AI 感知）">
            <Select
              mode="multiple"
              placeholder="选择知识库（可选）"
              value={aiGenKbIds}
              onChange={setAiGenKbIds}
              options={knowledgeBases.map(kb => ({ value: kb.id, label: kb.name }))}
              optionFilterProp="label"
            />
          </Form.Item>
          <Button
            type="primary"
            icon={<ThunderboltOutlined />}
            onClick={handleAIGenerate}
            loading={aiGenerating}
          >
            生成技能
          </Button>
        </Form>

        {aiFallback && (
          <Alert
            type="warning"
            showIcon
            message="基于当前需求生成的技能质量可能有限，建议进入编辑后人工完善再保存。"
            style={{ marginTop: 16 }}
          />
        )}

        {aiDraft && (
          <Card size="small" style={{ marginTop: 16, borderRadius: 12 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: 8 }}>
              <Space wrap>
                <Text strong style={{ fontSize: 15 }}>{aiDraft.display_name}</Text>
                <Text code style={{ fontSize: 12 }}>/{aiDraft.skill_name}</Text>
                <Tag color={SKILL_CATEGORY_COLORS[aiDraft.category] || 'default'} style={{ borderRadius: 10, margin: 0 }}>
                  {SKILL_CATEGORY_LABELS[aiDraft.category] || aiDraft.category}
                </Tag>
              </Space>
            </div>
            <div className="info-panel" style={{ marginBottom: 8, fontSize: 12, whiteSpace: 'pre-wrap' }}>
              {aiDraft.description || '暂无描述'}
            </div>
            <div style={{ fontSize: 12, marginBottom: 8 }}>
              <Text strong>任务：</Text>
              <Text>{aiDraft.prompt_config?.task || '-'}</Text>
            </div>
            {!!aiDraft.prompt_config?.execution_steps?.length && (
              <Collapse
                size="small"
                style={{ marginBottom: 8 }}
                items={[{
                  key: 'steps',
                  label: <Text style={{ fontSize: 12 }}>执行步骤（{aiDraft.prompt_config.execution_steps.length}）</Text>,
                  children: (
                    <ol style={{ margin: 0, paddingLeft: 18 }}>
                      {aiDraft.prompt_config.execution_steps.map((s, i) => (
                        <li key={i} style={{ fontSize: 12, marginBottom: 4 }}>
                          {s.name}
                          {s.action && <Text type="secondary"> — {s.action}</Text>}
                        </li>
                      ))}
                    </ol>
                  ),
                }]}
              />
            )}
            <div style={{ fontSize: 12, marginBottom: 8 }}>
              <Text strong>输出格式：</Text>
              <Text>{aiDraft.output_format || 'markdown'}</Text>
              {!!aiDraft.prompt_config?.output_spec?.required_fields?.length && (
                <>
                  <span style={{ margin: '0 8px' }}>|</span>
                  <Text strong>必含字段：</Text>
                  <Text>{aiDraft.prompt_config.output_spec.required_fields.join('、')}</Text>
                </>
              )}
            </div>
            <Space>
              <Button type="primary" icon={<EditOutlined />} onClick={handleAIApply}>确认并编辑</Button>
              <Button icon={<ReloadOutlined />} onClick={handleAIGenerate} loading={aiGenerating}>重新生成</Button>
            </Space>
          </Card>
        )}
      </Modal>

      {/* 创建/编辑技能 Modal */}
      <Modal
        title={editingSkill ? '编辑技能' : '创建技能'}
        open={createSkillModalOpen || editSkillModalOpen}
        onCancel={() => { setCreateSkillModalOpen(false); setEditSkillModalOpen(false); setEditingSkill(null); }}
        onOk={() => handleSaveSkill(!!editingSkill)}
        width={720}
        destroyOnClose
      >
        <Form form={skillForm} layout="vertical">
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item
                name="skill_name"
                label="技能调用名"
                rules={[
                  { required: true, message: '请输入调用名' },
                  { pattern: /^[a-zA-Z\u4e00-\u9fa5][a-zA-Z0-9\u4e00-\u9fa5_]{0,49}$/, message: '中英文字母开头，仅含中英文/数字/下划线，1-50字符' },
                ]}
                tooltip="对话中使用 /技能调用名 调用，如 /doc_summary"
              >
                <Input placeholder="如：doc_summary" disabled={!!editingSkill} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
                <Input placeholder="如：文档摘要" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="description" label="描述">
            <TextArea rows={2} placeholder="技能功能描述" />
          </Form.Item>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="category" label="分类" rules={[{ required: true }]}>
                <CategorySelect options={categories.map(c => ({ value: c.value, label: c.label }))} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="visibility" label="可见性" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'private', label: '私有（仅自己）' },
                  { value: 'shared', label: '共享（同租户）' },
                  { value: 'marketplace', label: '市场（全平台）' },
                ]} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="output_format" label="输出格式">
                <Select options={[
                  { value: 'markdown', label: 'Markdown' },
                  { value: 'text', label: '纯文本' },
                  { value: 'json', label: 'JSON' },
                ]} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="kb_ids" label="绑定知识库" tooltip="技能执行时会从绑定的知识库检索相关内容作为上下文">
            <Select
              mode="multiple"
              placeholder="选择知识库（可选）"
              options={knowledgeBases.map(kb => ({ value: kb.id, label: kb.name }))}
              optionFilterProp="label"
            />
          </Form.Item>
          <Form.Item name="data_source_ids" label="绑定数据源" tooltip="技能执行时可访问的 Agent 数据源（白名单成员制；配置后仅成员可调用）">
            <Select
              mode="multiple"
              placeholder="选择数据源（可选）"
              options={dataSourceOptions}
              optionFilterProp="label"
              notFoundContent={null}
            />
          </Form.Item>
          <Row gutter={16}>
            <Col span={12}>
              <Form.Item name="enable_rag" label="启用 RAG 检索" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="enable_attachment" label="支持附件" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            label="Prompt 配置"
            tooltip="简单模式：填表自动生成规范 prompt；专业模式：自由编辑 Jinja2 模板"
            required
          >
            <SkillPromptEditorField form={skillForm} key={editingSkill ? `edit-${editingSkill.id}` : aiDraftKey ? `ai-draft-${aiDraftKey}` : 'create'} />
          </Form.Item>
        </Form>
      </Modal>

      {/* 从模板创建技能 Modal */}
      <Modal
        title={`从模板创建：${selectedTemplate?.display_name || ''}`}
        open={createFromTemplateOpen}
        onCancel={() => { setCreateFromTemplateOpen(false); setSelectedTemplate(null); }}
        onOk={handleCreateFromTemplate}
        width={720}
        destroyOnClose
      >
        {selectedTemplate && (
          <>
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              message={selectedTemplate.description || '该模板可快速生成一个技能实例'}
              style={{ marginBottom: 16 }}
            />
            <Form form={skillForm} layout="vertical">
              <Form.Item
                name="skill_name"
                label="技能调用名"
                rules={[
                  { required: true, message: '请输入调用名' },
                  { pattern: /^[a-zA-Z\u4e00-\u9fa5][a-zA-Z0-9\u4e00-\u9fa5_]{0,49}$/, message: '中英文字母开头，仅含中英文/数字/下划线' },
                ]}
                tooltip="对话中使用 /技能调用名 调用"
              >
                <Input placeholder="如：doc_summary" />
              </Form.Item>
              <Form.Item name="kb_ids" label="绑定知识库" tooltip={selectedTemplate.kb_binding_strategy === 'required' ? '该模板必选知识库' : '可选'}>
                <Select
                  mode="multiple"
                  placeholder={selectedTemplate.kb_binding_strategy === 'required' ? '必选至少一个知识库' : '选择知识库（可选）'}
                  options={knowledgeBases.map(kb => ({ value: kb.id, label: kb.name }))}
                  optionFilterProp="label"
                />
              </Form.Item>
              <Form.Item name="visibility" label="可见性" rules={[{ required: true }]}>
                <Select options={[
                  { value: 'private', label: '私有（仅自己）' },
                  { value: 'shared', label: '共享（同租户）' },
                  { value: 'marketplace', label: '市场（全平台）' },
                ]} />
              </Form.Item>
              <Form.Item
                label="Prompt 模板（可覆盖模板默认值）"
                tooltip="默认使用模板 prompt，可按需修改"
                required
              >
                <SkillPromptEditorField form={skillForm} key={selectedTemplate ? `tpl-${selectedTemplate.id}` : 'tpl'} />
              </Form.Item>
            </Form>
          </>
        )}
      </Modal>

      {/* 模板创建/编辑 Modal */}
      <Modal
        title={editingTemplate ? '编辑模板' : '创建模板'}
        open={templateModalOpen}
        onCancel={() => { setTemplateModalOpen(false); setEditingTemplate(null); }}
        onOk={handleSaveTemplate}
        width={720}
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
                tooltip="模板唯一英文标识"
              >
                <Input placeholder="如：doc_summary" disabled={!!editingTemplate} />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="display_name" label="显示名称" rules={[{ required: true, message: '请输入显示名称' }]}>
                <Input placeholder="如：文档摘要" />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="description" label="描述">
            <TextArea rows={2} />
          </Form.Item>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="category" label="分类" rules={[{ required: true }]}>
                <CategorySelect options={categories.map(c => ({ value: c.value, label: c.label }))} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="icon" label="图标">
                <Select options={Object.keys(ICON_MAP).map(k => ({ value: k, label: k }))} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="kb_binding_strategy" label="KB 绑定策略">
                <Select options={[
                  { value: 'optional', label: '可选' },
                  { value: 'required', label: '必选' },
                  { value: 'disabled', label: '禁用' },
                ]} />
              </Form.Item>
            </Col>
          </Row>
          <Row gutter={16}>
            <Col span={8}>
              <Form.Item name="enable_rag" label="启用 RAG" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="enable_attachment" label="支持附件" valuePropName="checked">
                <Switch />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="output_format" label="输出格式">
                <Select options={[
                  { value: 'markdown', label: 'Markdown' },
                  { value: 'text', label: '纯文本' },
                  { value: 'json', label: 'JSON' },
                ]} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item
            label="Prompt 配置"
            tooltip="简单模式：填表自动生成规范 prompt；专业模式：自由编辑 Jinja2 模板"
            required
          >
            <SkillPromptEditorField form={templateForm} key={editingTemplate ? `edit-tpl-${editingTemplate.id}` : 'create-tpl'} />
          </Form.Item>
          <Collapse
            size="small"
            items={[{
              key: 'adv',
              label: '高级配置（parameter_schema / llm_config）',
              children: (
                <>
                  <Form.Item name="parameter_schema" label="参数 Schema (JSON)">
                    <TextArea rows={3} placeholder='{}' />
                  </Form.Item>
                  <Form.Item name="llm_config" label="LLM 配置 (JSON)">
                    <TextArea rows={3} placeholder='{}' />
                  </Form.Item>
                </>
              ),
            }]}
          />
        </Form>
      </Modal>

      {/* 执行历史「重新执行」确认 Modal：按技能配置做最后确认 */}
      <Modal
        title={execConfirmSkill?.display_name ? `确认执行：${execConfirmSkill.display_name}` : '确认执行'}
        open={execConfirmOpen}
        onCancel={() => setExecConfirmOpen(false)}
        width={460}
        destroyOnClose
        footer={[
          <Button key="cancel" onClick={() => setExecConfirmOpen(false)}>取消</Button>,
          <Button key="confirm" type="primary" icon={<PlayCircleOutlined />} onClick={handleConfirmSkillExecute}>确认执行</Button>,
        ]}
      >
        {execConfirmSkill && (
          <>
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              message="将按该技能的当前配置直接执行，无需再填写输入"
              style={{ marginBottom: 16 }}
            />
            <Descriptions column={1} size="small" bordered>
              <Descriptions.Item label="技能名称">
                <Text strong>{execConfirmSkill.display_name}</Text>
              </Descriptions.Item>
              {execConfirmSkill.description && (
                <Descriptions.Item label="描述">{execConfirmSkill.description}</Descriptions.Item>
              )}
            </Descriptions>
          </>
        )}
      </Modal>

      {/* 执行技能 Modal */}
      <Modal
        title={`执行技能：${selectedSkillForExec?.display_name || ''}`}
        open={executeModalOpen}
        onCancel={() => setExecuteModalOpen(false)}
        footer={null}
        width={720}
        destroyOnClose
      >
        {selectedSkillForExec && (
          <div>
            <Alert
              className="alert-soft"
              type="info"
              showIcon
              message={
                <span>
                  在智能对话中输入 <Text code>/{selectedSkillForExec.skill_name} 任务内容</Text> 也可触发该技能
                </span>
              }
              style={{ marginBottom: 16 }}
            />
            <Form form={execForm} layout="vertical">
              <Form.Item
                name="input_text"
                label="输入内容"
                rules={[{ required: true, message: '请输入内容' }]}
              >
                <TextArea rows={4} placeholder="输入技能需要的文本内容" />
              </Form.Item>
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                onClick={handleExecuteSkill}
                loading={executing}
              >
                执行
              </Button>
            </Form>
            {execResult && (
              <div style={{ marginTop: 16 }}>
                <Divider orientation="left"><Text strong>执行结果</Text></Divider>
                <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, maxHeight: 400, overflow: 'auto', fontSize: 12, whiteSpace: 'pre-wrap' }}>
                  {execResult}
                </pre>
              </div>
            )}
          </div>
        )}
      </Modal>

      {/* 技能配置 Drawer（收敛 编辑/版本/成员/上下架/删除） */}
      <Drawer
        title="技能配置"
        placement="right"
        width={460}
        open={configDrawerOpen}
        onClose={() => setConfigDrawerOpen(false)}
      >
        {configSkill && (
          <div>
            {/* 头部信息 */}
            <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 16 }}>
              <span className="skill-card-icon" style={{ fontSize: 28 }}>{getIcon(configSkill.icon)}</span>
              <div style={{ flex: 1, minWidth: 0 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <Text strong style={{ fontSize: 16 }} ellipsis>{ configSkill.display_name }</Text>
                  <Text code style={{ fontSize: 12, color: 'var(--text-secondary, #666)' }}>v{configSkill.version}</Text>
                </div>
                <Text type="secondary" style={{ fontSize: 12 }}>/ {configSkill.skill_name}</Text>
              </div>
              {configSkill.status === 'published'
                ? <Tag color="green" style={{ borderRadius: 10, margin: 0 }}>已上架</Tag>
                : <Tag style={{ borderRadius: 10, margin: 0 }}>未上架</Tag>}
            </div>

            {/* 基础信息 */}
            <Card size="small" style={{ borderRadius: 12, marginBottom: 16 }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8, fontSize: 13 }}>
                <Text type="secondary">分类</Text>
                <Tag color={SKILL_CATEGORY_COLORS[configSkill.category] || 'default'} style={{ borderRadius: 10, marginRight: 0 }}>
                  {SKILL_CATEGORY_LABELS[configSkill.category] || configSkill.category}
                </Tag>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 8, fontSize: 13 }}>
                <Text type="secondary">评分</Text>
                <Space size={4}>
                  <RatingStars value={configSkill.rating_avg} />
                  <Text type="secondary" style={{ fontSize: 12 }}>{configSkill.rating_avg.toFixed(1)}</Text>
                </Space>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 13 }}>
                <Text type="secondary">使用次数</Text>
                <Text style={{ fontSize: 13 }}><RocketOutlined /> {configSkill.usage_count}</Text>
              </div>
            </Card>

            {/* 描述 */}
            <div style={{ marginBottom: 16 }}>
              <Text type="secondary" style={{ fontSize: 13 }}>描述</Text>
              <div className="info-panel" style={{ fontSize: 13, marginTop: 4, whiteSpace: 'pre-wrap' }}>
                {configSkill.description || '暂无描述'}
              </div>
            </div>

            <Divider style={{ margin: '12px 0' }} />

            {/* 配置操作 */}
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10 }}>
              <Button icon={<FormOutlined />} onClick={() => { handleOpenEditSkill(configSkill); setConfigDrawerOpen(false); }}>
                编辑配置
              </Button>
              <Button icon={<FolderViewOutlined />} onClick={() => handleOpenVersions(configSkill)}>
                版本历史
              </Button>
              <Button icon={<TeamOutlined />} onClick={() => handleOpenMemberPermission(configSkill)}>
                成员权限
              </Button>
              {configSkill.status === 'published' ? (
                <Button icon={<ArrowDownOutlined />} onClick={() => handleUnpublishSkill(configSkill)}>
                  下架
                </Button>
              ) : (
                <Button icon={<ArrowUpOutlined />} onClick={() => handlePublishSkill(configSkill)}>
                  上架
                </Button>
              )}
              <Button icon={<PlayCircleOutlined />} type="primary" onClick={() => { handleOpenExecute(configSkill); setConfigDrawerOpen(false); }}>
                执行
              </Button>
              <Button danger icon={<DeleteOutlined />} onClick={() => { setConfigDrawerOpen(false); handleDeleteSkill(configSkill); }}>
                删除
              </Button>
            </div>
          </div>
        )}
      </Drawer>

      {/* 成员权限 Modal（技能卡片"成员"按钮入口） */}
      <MemberPermissionModal
        open={memberModalOpen}
        title="成员权限"
        subtitle={memberSkill ? `技能「${memberSkill.display_name}」` : undefined}
        members={skillMembers}
        onClose={() => { setMemberModalOpen(false); setMemberSkill(null); }}
        onAdd={handleAddSkillMember}
        onUpdateRole={handleUpdateSkillMemberRole}
        onRemove={handleRemoveSkillMember}
      />

      {/* 评分 Modal */}
      <Modal
        title={`评分：${ratingSkill?.display_name || ''}`}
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
            <Text type="secondary">当前评分：{ratingSkill?.rating_avg.toFixed(1)} ({ratingSkill?.rating_count} 人评分)</Text>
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

      {/* 版本历史 Modal */}
      <Modal
        title={versionSkill ? `版本历史：${versionSkill.display_name}` : '版本历史'}
        open={versionModalOpen}
        onCancel={() => { setVersionModalOpen(false); setVersionSkill(null); }}
        footer={null}
        width={700}
        destroyOnClose
      >
        <Spin spinning={versionLoading}>
          {versions.length === 0 && !versionLoading ? (
            <Empty description="暂无版本历史记录，编辑技能后会自动创建版本快照" />
          ) : (
            <Table
              dataSource={versions}
              rowKey="id"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
              columns={[
                {
                  title: '版本',
                  dataIndex: 'version',
                  key: 'version',
                  width: 60,
                  render: (v: number) => (
                    <Tag color={v === currentVersion ? 'blue' : 'default'}>
                      v{v}{v === currentVersion ? ' (当前)' : ''}
                    </Tag>
                  ),
                },
                {
                  title: '修改人',
                  dataIndex: 'changed_by_name',
                  key: 'changed_by_name',
                  width: 100,
                  render: (v: string) => v || '-',
                },
                {
                  title: '变更原因',
                  dataIndex: 'change_reason',
                  key: 'change_reason',
                  ellipsis: true,
                  render: (v: string) => v || '-',
                },
                {
                  title: '时间',
                  dataIndex: 'created_at',
                  key: 'created_at',
                  width: 170,
                  render: (v: string) => v ? dayjs(v).format('YYYY-MM-DD HH:mm:ss') : '-',
                },
                {
                  title: '操作',
                  key: 'actions',
                  width: 80,
                  render: (_: any, record: any) => (
                    record.version !== currentVersion ? (
                      <Button
                        type="link"
                        size="small"
                        onClick={() => handleRollbackVersion(record.id)}
                      >
                        回滚
                      </Button>
                    ) : (
                      <Text type="secondary" style={{ fontSize: 12 }}>当前</Text>
                    )
                  ),
                },
              ]}
            />
          )}
        </Spin>
      </Modal>

      {/* 数据源管理（复用 agent 数据源管理，含成员权限） */}
      <DataSourceManagerModal open={dsManagerOpen} onClose={() => setDsManagerOpen(false)} />
    </div>
  );
}
