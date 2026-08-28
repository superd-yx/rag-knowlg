'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Table, Tag, Button, Modal, message, Space, Input, Select,
  Drawer, Form, Switch, Tooltip, Upload, Alert, Popconfirm, Typography, Dropdown,
} from 'antd';
import {
  ReloadOutlined, PlusOutlined, EditOutlined, DeleteOutlined, DownloadOutlined,
  UploadOutlined, PlayCircleOutlined, ExclamationCircleOutlined, SearchOutlined,
  ExportOutlined, FolderOutlined, SettingOutlined, HistoryOutlined, RocketOutlined,
  DownOutlined, FolderAddOutlined, SnippetsOutlined,
} from '@ant-design/icons';
import { opsApi, API_BASE } from '@/services/api';
import { fmtTime } from '@/lib/time';

const { TextArea } = Input;
const { Text } = Typography;

// 类型/模块/优先级/状态 选项（与后端 _VALID_CASE_* 保持一致）
const TYPE_OPTIONS = [
  { value: 'functional', label: '功能测试' },
  { value: 'integration', label: '集成测试' },
  { value: 'performance', label: '性能测试' },
  { value: 'security', label: '安全测试' },
  { value: 'smoke', label: '冒烟测试' },
];
const MODULE_OPTIONS = [
  { value: 'chat', label: '对话' },
  { value: 'knowledge', label: '知识库' },
  { value: 'approval', label: '审批' },
  { value: 'rag', label: 'RAG' },
  { value: 'audit', label: '审计' },
  { value: 'ops', label: '运维' },
  { value: 'auth', label: '认证' },
  { value: 'general', label: '通用' },
];
const PRIORITY_OPTIONS = [
  { value: 'P0', label: 'P0' },
  { value: 'P1', label: 'P1' },
  { value: 'P2', label: 'P2' },
  { value: 'P3', label: 'P3' },
];
const STATUS_OPTIONS = [
  { value: 'active', label: '启用' },
  { value: 'disabled', label: '禁用' },
];

const TYPE_LABEL: Record<string, { text: string; color: string }> = {
  functional: { text: '功能测试', color: 'blue' },
  integration: { text: '集成测试', color: 'cyan' },
  performance: { text: '性能测试', color: 'purple' },
  security: { text: '安全测试', color: 'magenta' },
  smoke: { text: '冒烟测试', color: 'gold' },
};
const PRIORITY_COLOR: Record<string, string> = {
  P0: 'red', P1: 'orange', P2: 'blue', P3: 'default',
};

/** 将 cron 表达式解析为可读调度文案（如 "0 2 * * *" → "每日 02:00"） */
function parseCronText(cron: string): string {
  try {
    const parts = cron.trim().split(/\s+/);
    if (parts.length < 5) return cron;
    const [min, hour, dom, , dow] = parts;
    const hh = hour === '*' ? '--' : hour.padStart(2, '0');
    const mm = min === '*' ? '--' : min.padStart(2, '0');
    const dayText = dow !== '*'
      ? `每周${['日', '一', '二', '三', '四', '五', '六'][Number(dow)] ?? dow}`
      : (dom !== '*' ? `每月 ${dom} 日` : '每日');
    return `${dayText} ${hh}:${mm}`;
  } catch {
    return cron;
  }
}

interface TestCase {
  id: string;
  name: string;
  description?: string;
  type: string;
  module: string;
  priority: string;
  preconditions?: string;
  steps: any[];
  expected_result?: string;
  tags: string[];
  script_path?: string;
  auto: boolean;
  status: string;
  created_by?: string;
  created_at?: string;
  updated_at?: string;
}

interface FilterParams {
  type?: string;
  module?: string;
  priority?: string;
  status?: string;
  keyword?: string;
  tag?: string;
}

interface TestSuite {
  id: string;
  name: string;
  module?: string; // 关联模块（用于筛选）
  case_ids?: string[]; // 显式圈定用例（后端存储）
  status?: string;
}

interface BaseLine {
  id: string;
  name: string;
  suiteId?: string; // 关联测试套件
  suiteName?: string;
  case_ids?: string[]; // 显式圈定用例
  status?: string;
}

export default function TestCaseTab() {
  const [cases, setCases] = useState<TestCase[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);

  // 统计
  const [stats, setStats] = useState<{
    total: number; auto: number; active: number;
    byType: Record<string, number>;
    byModule: Record<string, number>;
    suiteCount: number; passed: number; failed: number; skipped: number;
  }>({ total: 0, auto: 0, active: 0, byType: {}, byModule: {}, suiteCount: 0, passed: 0, failed: 0, skipped: 0 });

  // 筛选
  const [filters, setFilters] = useState<FilterParams>({});

  // 编辑/新建 Drawer
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [editingCase, setEditingCase] = useState<TestCase | null>(null);
  const [form] = Form.useForm();
  const [saving, setSaving] = useState(false);

  // 步骤编辑（数组）
  const [steps, setSteps] = useState<string[]>(['']);
  const [tags, setTags] = useState<string[]>([]);

  // 导入 Modal
  const [importOpen, setImportOpen] = useState(false);
  const [importOverwrite, setImportOverwrite] = useState(false);
  const [importJsonText, setImportJsonText] = useState('');
  const [importing, setImporting] = useState(false);

  // 执行中
  const [executing, setExecuting] = useState(false);

  // ===== C 批：版本基线批量执行 =====
  const [scheduleText, setScheduleText] = useState('');
  const [lastRunRate, setLastRunRate] = useState<number | null>(null);
  const [lastRunTime, setLastRunTime] = useState('');
  const [baselineExecuting, setBaselineExecuting] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [baselineRuns, setBaselineRuns] = useState<any[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  // 测试套件 / 版本基线（后端存储，多基线各自独立，互不继承历史）
  const [suites, setSuites] = useState<TestSuite[]>([]);
  const [baselines, setBaselines] = useState<BaseLine[]>([]);
  const [selectedBaselineId, setSelectedBaselineId] = useState<string | null>(null);
  const [suiteModalOpen, setSuiteModalOpen] = useState(false);
  const [baselineModalOpen, setBaselineModalOpen] = useState(false);
  const [suiteForm] = Form.useForm();
  const [baselineForm] = Form.useForm();
  // 新建基线时圈定的用例（高级配置：套件 或 具体用例）
  const [baselineCaseIds, setBaselineCaseIds] = useState<string[]>([]);

  // ===== 配置脚本（批量给自动化用例设置脚本路径） =====
  const [scriptModalOpen, setScriptModalOpen] = useState(false);
  const [scriptLoading, setScriptLoading] = useState(false);
  const [scriptSaving, setScriptSaving] = useState(false);
  const [scriptCases, setScriptCases] = useState<TestCase[]>([]);
  const [scriptPaths, setScriptPaths] = useState<Record<string, string>>({});

  const selectedBaseline = baselines.find((x) => x.id === selectedBaselineId) || null;
  const baselineName = selectedBaseline?.name || '未配置基线';
  const baselineSuiteName = selectedBaseline?.suiteId
    ? selectedBaseline.suiteName || '自定义套件'
    : (selectedBaseline?.case_ids?.length ? '指定用例' : '全部用例');

  // 加载套件 + 基线（后端），默认选中第一条基线
  const fetchSuitesAndBaselines = useCallback(async () => {
    try {
      const [suiteRes, baseRes] = await Promise.all([opsApi.getTestSuites(), opsApi.getTestBaselines()]);
      setSuites(suiteRes.data?.data?.items || []);
      const bls: BaseLine[] = (baseRes.data?.data?.items || []).map((b: any) => ({
        id: b.id, name: b.name, suiteId: b.suite_id, suiteName: b.suite_name,
        case_ids: b.case_ids || [], status: b.status,
      }));
      setBaselines(bls);
      setSelectedBaselineId((cur) => (cur && bls.some((x) => x.id === cur)) ? cur : (bls[0]?.id || null));
    } catch { /* 后端未就绪时保持空列表 */ }
  }, []);

  useEffect(() => { fetchSuitesAndBaselines(); }, [fetchSuitesAndBaselines]);

  // 新建测试套件
  const handleCreateSuite = async () => {
    try {
      const v = await suiteForm.validateFields();
      const res = await opsApi.createTestSuite({ name: v.name, module: v.module || undefined, case_ids: [] });
      const row = res.data?.data;
      setSuites((prev) => [{ id: row.id, name: row.name, module: row.module, case_ids: row.case_ids }, ...prev]);
      message.success(`测试套件「${row.name}」已创建`);
      setSuiteModalOpen(false);
      suiteForm.resetFields();
    } catch (e: any) {
      message.error(e.response?.data?.detail || '创建套件失败');
    }
  };

  // 新建版本基线（独立空基线，可配置套件/用例）
  const handleCreateBaseline = async () => {
    try {
      const v = await baselineForm.validateFields();
      const payload: any = { name: v.name, description: v.description };
      if (v.mode !== 'cases') {
        if (v.suiteId) payload.suite_id = v.suiteId;
      } else {
        payload.case_ids = baselineCaseIds;
      }
      const res = await opsApi.createTestBaseline(payload);
      const b = res.data?.data;
      setBaselines((prev) => [{
        id: b.id, name: b.name, suiteId: b.suite_id, suiteName: b.suite_name, case_ids: b.case_ids || [],
      }, ...prev]);
      setSelectedBaselineId(b.id);
      message.success(`版本基线「${b.name}」已创建（空基线，无历史执行记录）`);
      setBaselineModalOpen(false);
      baselineForm.resetFields();
      setBaselineCaseIds([]);
    } catch (e: any) {
      message.error(e.response?.data?.detail || '创建基线失败');
    }
  };

  // 切换当前基线
  const handleSwitchBaseline = (id: string) => {
    setSelectedBaselineId(id);
  };

  // 删除基线
  const handleDeleteBaseline = async (bl: BaseLine) => {
    try {
      await opsApi.deleteTestBaseline(bl.id);
      message.success(`基线「${bl.name}」已删除`);
      await fetchSuitesAndBaselines();
    } catch (e: any) {
      message.error(e.response?.data?.detail || '删除基线失败');
    }
  };

  /** 拉取测试配置（执行模式）+ 当前基线最近运行（上次执行成功率）填充基线卡 */
  const fetchBaseline = useCallback(async () => {
    try {
      const [cfgRes] = await Promise.all([opsApi.getTestConfig()]);
      const cfg = cfgRes.data?.data || {};
      const sched = cfg.schedule || {};
      const cron: string = sched.cron || '0 2 * * *';
      setScheduleText(sched.enabled === false ? '未启用定时执行' : parseCronText(cron));
      if (!selectedBaselineId) {
        setLastRunRate(null);
        setLastRunTime('');
        return;
      }
      const runsRes = await opsApi.getTestBaselineRuns(selectedBaselineId, { page_size: 5 });
      const runs = runsRes.data?.data?.items || [];
      const last = runs[0];
      if (last) {
        setLastRunRate(last.total ? +(((last.passed || 0) / last.total) * 100).toFixed(1) : 0);
        setLastRunTime(last.started_at || '');
      } else {
        setLastRunRate(null);
        setLastRunTime('');
      }
    } catch {
      // 配置/运行数据缺失时保持占位
    }
  }, [selectedBaselineId]);

  useEffect(() => { fetchBaseline(); }, [fetchBaseline]);

  /** 版本基线批量执行（后端解析该基线范围并记录 baseline_id 归属，历史按基线隔离） */
  const handleBaselineExecute = () => {
    if (!selectedBaseline) {
      message.warning('请先选择要执行的版本基线');
      return;
    }
    Modal.confirm({
      title: `版本基线 ${baselineName} 批量执行`,
      icon: <ExclamationCircleOutlined />,
      content: `将对基线「${baselineName}」（${baselineSuiteName}）范围内的自动化启用用例执行批量测试。执行记录将归属该基线，与其他基线互不影响。确定继续？`,
      okText: '开始执行',
      cancelText: '取消',
      onOk: async () => {
        try {
          setBaselineExecuting(true);
          const execRes = await opsApi.executeTestBaseline(selectedBaseline.id);
          const data = execRes.data.data;
          message.success(`基线「${baselineName}」批量执行已触发：${data.scripts_to_run} 个脚本运行，${data.skipped_cases} 个跳过`);
          fetchBaseline();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '基线批量执行失败');
        } finally {
          setBaselineExecuting(false);
        }
      },
    });
  };

  /** 查看基线执行历史（仅该基线自身记录；新基线为空） */
  const handleBaselineHistory = async () => {
    if (!selectedBaseline) {
      message.warning('请先选择要查看的版本基线');
      return;
    }
    setHistoryOpen(true);
    setHistoryLoading(true);
    setBaselineRuns([]);
    try {
      const res = await opsApi.getTestBaselineRuns(selectedBaseline.id, { page_size: 10 });
      setBaselineRuns(res.data?.data?.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载执行历史失败');
    } finally {
      setHistoryLoading(false);
    }
  };

  /** 打开配置脚本：加载全部自动化启用用例，允许批量修改脚本路径 */
  const openScriptModal = async () => {
    setScriptModalOpen(true);
    setScriptLoading(true);
    try {
      const res = await opsApi.getTestCases({ page: 1, page_size: 200 });
      const items: TestCase[] = (res.data.data.items || []).filter((c: any) => c.auto && c.status === 'active');
      setScriptCases(items);
      const paths: Record<string, string> = {};
      items.forEach((c) => { if (c.script_path) paths[c.id] = c.script_path; });
      setScriptPaths(paths);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载用例失败');
    } finally {
      setScriptLoading(false);
    }
  };

  /** 保存配置脚本：批量更新脚本路径 */
  const handleSaveScripts = async () => {
    setScriptSaving(true);
    const changed: { id: string; script_path: string }[] = [];
    scriptCases.forEach((c) => {
      const v = (scriptPaths[c.id] || '').trim();
      if (v !== (c.script_path || '').trim()) changed.push({ id: c.id, script_path: v });
    });
    if (changed.length === 0) {
      message.info('没有需要保存的变更');
      setScriptSaving(false);
      return;
    }
    try {
      for (const c of changed) {
        await opsApi.updateTestCase(c.id, { script_path: c.script_path || null });
      }
      message.success(`已保存 ${changed.length} 个用例的脚本配置`);
      setScriptModalOpen(false);
      fetchCases();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存脚本配置失败');
    } finally {
      setScriptSaving(false);
    }
  };

  const fetchCases = async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: pageSize, ...filters };
      // 清掉空字符串
      Object.keys(params).forEach((k) => (params[k] === '' || params[k] == null) && delete params[k]);
      const res = await opsApi.getTestCases(params);
      const data = res.data.data;
      setCases(data.items || []);
      setTotal(data.total || 0);
      // 统计（基于全量，使用 page_size=1 + 单独查询不合适；这里简化：每次拉前 200 条做统计）
      const statRes = await opsApi.getTestCases({ page: 1, page_size: 200 });
      const items: TestCase[] = statRes.data.data.items || [];
      const byType: Record<string, number> = {};
      const byModule: Record<string, number> = {};
      let passed = 0;
      let failed = 0;
      let skipped = 0;
      items.forEach((it) => {
        byType[it.type] = (byType[it.type] || 0) + 1;
        if (it.module) byModule[it.module] = (byModule[it.module] || 0) + 1;
        const s = (it.status || '').toLowerCase();
        if (['pass', 'passed', 'success'].includes(s)) passed += 1;
        else if (['fail', 'failed', 'error'].includes(s)) failed += 1;
        else if (['skip', 'skipped'].includes(s)) skipped += 1;
      });
      setStats({
        total: statRes.data.data.total || items.length,
        auto: items.filter((it) => it.auto).length,
        active: items.filter((it) => it.status === 'active').length,
        byType,
        byModule,
        suiteCount: Object.keys(byModule).length || Object.keys(byType).length,
        passed,
        failed,
        skipped,
      });
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchCases();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [page, pageSize, filters]);

  // ========== 编辑/新建 ==========
  const openCreate = () => {
    setEditingCase(null);
    form.resetFields();
    form.setFieldsValue({
      type: 'functional', module: 'general', priority: 'P1',
      auto: false, status: 'active', steps: [''], tags: [],
    });
    setSteps(['']);
    setTags([]);
    setDrawerOpen(true);
  };

  const openEdit = (tc: TestCase) => {
    setEditingCase(tc);
    form.setFieldsValue({
      name: tc.name,
      description: tc.description,
      type: tc.type,
      module: tc.module,
      priority: tc.priority,
      preconditions: tc.preconditions,
      expected_result: tc.expected_result,
      script_path: tc.script_path,
      auto: tc.auto,
      status: tc.status,
    });
    setSteps(tc.steps && tc.steps.length ? tc.steps : ['']);
    setTags(tc.tags || []);
    setDrawerOpen(true);
  };

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      // 清理 steps（去空）
      const cleanSteps = (steps || []).filter((s) => s && s.trim());
      const payload = {
        ...values,
        steps: cleanSteps,
        tags: tags || [],
      };
      setSaving(true);
      if (editingCase) {
        await opsApi.updateTestCase(editingCase.id, payload);
        message.success('测试用例已更新');
      } else {
        await opsApi.createTestCase(payload);
        message.success('测试用例已创建');
      }
      setDrawerOpen(false);
      fetchCases();
    } catch (err: any) {
      if (err.response) {
        message.error(err.response?.data?.detail || '保存失败');
      }
    } finally {
      setSaving(false);
    }
  };

  // ========== 删除 ==========
  const handleDelete = async (id: string) => {
    try {
      await opsApi.deleteTestCase(id);
      message.success('已删除');
      fetchCases();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '删除失败');
    }
  };

  const handleBatchDelete = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要删除的用例');
      return;
    }
    Modal.confirm({
      title: '批量删除确认',
      icon: <ExclamationCircleOutlined />,
      content: `确定删除选中的 ${selectedRowKeys.length} 条测试用例？此操作不可撤销。`,
      okType: 'danger',
      onOk: async () => {
        try {
          await opsApi.batchDeleteTestCases(selectedRowKeys.map((k) => String(k)));
          message.success('批量删除完成');
          setSelectedRowKeys([]);
          fetchCases();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '批量删除失败');
        }
      },
    });
  };

  // ========== 执行 ==========
  const handleExecuteSingle = async (tc: TestCase) => {
    if (!tc.auto || !tc.script_path) {
      message.warning('该用例无脚本或非自动化用例，无法执行');
      return;
    }
    try {
      setExecuting(true);
      const res = await opsApi.executeSingleTestCase(tc.id);
      const data = res.data.data;
      message.success(`已触发执行，test_run_id=${data.test_run_id}（${data.scripts_to_run} 脚本 / ${data.skipped_cases} 跳过）`);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '执行失败');
    } finally {
      setExecuting(false);
    }
  };

  const handleBatchExecute = async () => {
    if (selectedRowKeys.length === 0) {
      message.warning('请先选择要执行的用例');
      return;
    }
    try {
      setExecuting(true);
      const res = await opsApi.batchExecuteTestCases(selectedRowKeys.map((k) => String(k)));
      const data = res.data.data;
      message.success(`已触发批量执行：${data.scripts_to_run} 个脚本将运行，${data.skipped_cases} 个跳过（test_run_id=${data.test_run_id}）`);
      setSelectedRowKeys([]);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '批量执行失败');
    } finally {
      setExecuting(false);
    }
  };

  // ========== 导入/导出 ==========
  const handleExport = async (format: 'json' | 'csv') => {
    try {
      const params: any = { ...filters };
      Object.keys(params).forEach((k) => (params[k] === '' || params[k] == null) && delete params[k]);
      const response = await opsApi.exportTestCases(params, format);
      // response 是 axios response 对象，response.data 才是 Blob（因 responseType: 'blob'）
      const blobData = (response as any).data;
      const url = window.URL.createObjectURL(blobData);
      const link = document.createElement('a');
      link.href = url;
      link.download = format === 'csv' ? 'test_cases.csv' : 'test_cases.json';
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      window.URL.revokeObjectURL(url);
      message.success(`已导出 ${format.toUpperCase()} 文件`);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '导出失败');
    }
  };

  const handleImportFile = (file: File) => {
    const reader = new FileReader();
    reader.onload = (e) => {
      setImportJsonText(String(e.target?.result || ''));
    };
    reader.readAsText(file);
    return false; // 阻止自动上传
  };

  const handleImportSubmit = async () => {
    let parsed: any;
    try {
      parsed = JSON.parse(importJsonText);
    } catch (e: any) {
      message.error('JSON 解析失败：' + e.message);
      return;
    }
    // 兼容三种格式：裸数组、{items:[...]}、{data:{items:[...]}}
    let cases: any[] = [];
    if (Array.isArray(parsed)) {
      cases = parsed;
    } else if (parsed && Array.isArray(parsed.items)) {
      cases = parsed.items;
    } else if (parsed && parsed.data && Array.isArray(parsed.data.items)) {
      cases = parsed.data.items;
    } else {
      message.error('JSON 格式不支持：应为数组、{items:[...]} 或 {data:{items:[...]}}');
      return;
    }
    if (cases.length === 0) {
      message.warning('没有可导入的用例');
      return;
    }
    try {
      setImporting(true);
      const res = await opsApi.importTestCases(cases, importOverwrite);
      const data = res.data.data;
      message.success(`导入完成：新增 ${data.created} / 更新 ${data.updated} / 跳过 ${data.skipped} / 错误 ${data.errors?.length || 0}`);
      if (data.errors?.length) {
        Modal.info({
          title: '导入错误明细',
          width: 600,
          content: (
            <div style={{ maxHeight: 400, overflow: 'auto' }}>
              {data.errors.map((e: string, i: number) => (
                <div key={i} style={{ padding: '4px 0', borderBottom: '1px solid #f0f0f0' }}>{e}</div>
              ))}
            </div>
          ),
        });
      }
      setImportOpen(false);
      setImportJsonText('');
      setImportOverwrite(false);
      fetchCases();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '导入失败');
    } finally {
      setImporting(false);
    }
  };

  // ========== 表格列 ==========
  const columns = [
    {
      title: '名称', dataIndex: 'name', key: 'name', width: 280, ellipsis: true,
      render: (v: string, r: TestCase) => (
        <Tooltip title={r.description || ''}>
          <span style={{ fontWeight: 500 }}>{v}</span>
        </Tooltip>
      ),
    },
    {
      title: '类型', dataIndex: 'type', key: 'type', width: 100,
      render: (t: string) => {
        const info = TYPE_LABEL[t] || { text: t, color: 'default' };
        return <Tag color={info.color}>{info.text}</Tag>;
      },
    },
    {
      title: '模块', dataIndex: 'module', key: 'module', width: 90,
      render: (m: string) => {
        const opt = MODULE_OPTIONS.find((o) => o.value === m);
        return opt?.label || m;
      },
    },
    {
      title: '优先级', dataIndex: 'priority', key: 'priority', width: 80,
      render: (p: string) => <Tag color={PRIORITY_COLOR[p] || 'default'}>{p}</Tag>,
    },
    {
      title: '自动化', dataIndex: 'auto', key: 'auto', width: 80,
      render: (a: boolean) => a ? <Tag color="#2D6A4F">是</Tag> : <Tag>否</Tag>,
    },
    {
      title: '状态', dataIndex: 'status', key: 'status', width: 80,
      render: (s: string) => <Tag color={s === 'active' ? 'green' : 'default'}>{s === 'active' ? '启用' : '禁用'}</Tag>,
    },
    {
      title: '标签', dataIndex: 'tags', key: 'tags', width: 160, ellipsis: true,
      render: (tags: string[]) => (tags || []).map((t) => <Tag key={t} style={{ marginBottom: 2 }}>{t}</Tag>),
    },
    {
      title: '脚本路径', dataIndex: 'script_path', key: 'script_path', width: 220, ellipsis: true,
      render: (s: string) => s ? <Tooltip title={s}><code style={{ fontSize: 12 }}>{s}</code></Tooltip> : <Text type="secondary">-</Text>,
    },
    {
      title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 150,
      render: (t: string) => t ? fmtTime(t) : '-',
    },
    {
      title: '操作', key: 'actions', width: 200, fixed: 'right' as const,
      render: (_: any, r: TestCase) => (
        <Space size="small">
          <Button size="small" icon={<EditOutlined />} onClick={() => openEdit(r)}>编辑</Button>
          <Button
            size="small"
            type="primary"
            ghost
            icon={<PlayCircleOutlined />}
            disabled={!r.auto || !r.script_path}
            onClick={() => handleExecuteSingle(r)}
            loading={executing}
          >执行</Button>
          <Popconfirm
            title="确定删除此测试用例？"
            onConfirm={() => handleDelete(r.id)}
            okText="删除"
            cancelText="取消"
          >
            <Button size="small" danger icon={<DeleteOutlined />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  // 测试套件树（按模块分组）
  const suiteList = Object.entries(stats.byModule)
    .map(([value, count]) => ({
      value,
      label: MODULE_OPTIONS.find((o) => o.value === value)?.label || value,
      count,
    }))
    .sort((a, b) => b.count - a.count);

  return (
    <>
      {/* 顶部统计（对齐设计稿 .stat-row） */}
      <div className="stat-row" style={{ marginBottom: 16 }}>
        <div className="stat-card-block">
          <div className="stat-block-label">测试套件</div>
          <div className="stat-block-value">{stats.suiteCount}</div>
          <div className="stat-block-sub">按模块/类型分组</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot ok sm" />通过</div>
          <div className="stat-block-value" style={{ color: 'var(--status-success)' }}>{stats.passed}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot error sm" />失败</div>
          <div className="stat-block-value" style={{ color: 'var(--status-error)' }}>{stats.failed}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot warn sm" />跳过</div>
          <div className="stat-block-value" style={{ color: 'var(--status-warning)' }}>{stats.skipped}</div>
        </div>
      </div>

      <Card title="测试用例管理" size="small">
        {/* 顶部工具栏（对齐设计稿 .panel-toolbar） */}
        <div className="panel-toolbar">
          <div className="panel-toolbar-left">
            <Button icon={<ReloadOutlined />} onClick={fetchCases} loading={loading}>刷新</Button>
            <Button icon={<PlusOutlined />} type="primary" onClick={openCreate}>新建用例</Button>
            <Button icon={<UploadOutlined />} onClick={() => setImportOpen(true)}>导入</Button>
            <Dropdown
              trigger={['click']}
              menu={{
                items: [
                  { key: 'json', icon: <DownloadOutlined />, label: '导出 JSON', onClick: () => handleExport('json') },
                  { key: 'csv', icon: <ExportOutlined />, label: '导出 CSV', onClick: () => handleExport('csv') },
                ],
              }}
            >
              <Button icon={<DownloadOutlined />}>导出 <DownOutlined /></Button>
            </Dropdown>
            <button className="btn-ghost" onClick={openScriptModal}>
              <SettingOutlined /> 配置脚本
            </button>
            <Dropdown
              trigger={['click']}
              menu={{
                items: [
                  ...baselines.map((bl) => ({
                    key: bl.id,
                    label: (
                      <span style={{ display: 'inline-flex', alignItems: 'center', justifyContent: 'space-between', minWidth: 160 }}>
                        <span>{bl.name}</span>
                        <Popconfirm
                          title={`删除基线「${bl.name}」？执行历史不受影响，但无法再按该基线查看`}
                          onConfirm={(e?: any) => { e?.stopPropagation(); handleDeleteBaseline(bl); }}
                          onCancel={(e?: any) => e?.stopPropagation()}
                          okText="删除"
                          cancelText="取消"
                        >
                          <Button
                            type="text" danger size="small"
                            icon={<DeleteOutlined />}
                            onClick={(e) => e.stopPropagation()}
                          />
                        </Popconfirm>
                      </span>
                    ),
                  })),
                  { type: 'divider' as const },
                  { key: '__create__', icon: <SnippetsOutlined />, label: '新建基线', onClick: () => setBaselineModalOpen(true) },
                ],
                onClick: ({ key, domEvent }: any) => {
                  if (key !== '__create__') { domEvent.stopPropagation(); handleSwitchBaseline(key); }
                },
              }}
            >
              <Button icon={<SnippetsOutlined />}>
                {baselines.length ? `基线 ${baselineName}` : '基线'} <DownOutlined />
              </Button>
            </Dropdown>
          </div>
          <div className="panel-toolbar-right">
            <div className="search-inline">
              <SearchOutlined />
              <input
                placeholder="搜索用例名称/描述"
                value={filters.keyword || ''}
                onChange={(e) => setFilters({ ...filters, keyword: e.target.value || undefined })}
              />
            </div>
          </div>
        </div>

        {/* 版本基线批量执行卡（C 批，对齐 ops.html .baseline-card） */}
        <div className="baseline-card">
          <div className="baseline-meta">
            <div className="baseline-title">
              <RocketOutlined style={{ color: 'var(--accent-primary, #2d3b5e)', marginRight: 6 }} />
              当前基线 {baselineName}
            </div>
            <div className="baseline-sub">
              套件 {baselineSuiteName}{' · '}
              {selectedBaseline?.case_ids?.length
                ? `圈定 ${selectedBaseline.case_ids.length} 个用例`
                : selectedBaseline?.suiteId
                  ? '按套件范围执行'
                  : '未配置执行范围（需先配置套件或用例）'}
              {lastRunRate != null && (
                <span> · 上次执行成功率 <span style={{ color: lastRunRate >= 90 ? 'var(--status-success, #2d6a4f)' : lastRunRate >= 70 ? 'var(--status-warning, #b7791f)' : 'var(--status-error, #b91c1c)', fontWeight: 600 }}>{lastRunRate}%</span></span>
              )}
              {lastRunTime && <span> · {new Date(lastRunTime).toLocaleString('zh-CN', { hour12: false })}</span>}
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
            <div className="baseline-meta">
              <div className="baseline-title" style={{ fontSize: 13 }}>执行模式</div>
              <div className="baseline-sub">{scheduleText || '每日 02:00'}</div>
            </div>
            <Space>
              <Button
                type="primary"
                icon={<PlayCircleOutlined />}
                loading={baselineExecuting}
                onClick={handleBaselineExecute}
              >批量执行</Button>
              <Button
                icon={<HistoryOutlined />}
                onClick={handleBaselineHistory}
              >查看历史</Button>
            </Space>
          </div>
        </div>

        {/* 双栏布局：左 套件树 / 右 用例列表（对齐设计稿 .test-layout） */}
        <div className="test-layout">
          {/* 左侧：测试套件树 */}
          <div className="test-tree-card">
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <span style={{ fontSize: 13, fontWeight: 600 }}>测试套件</span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 8 }}>
                <span className="tag-pill default">{suites.length + suiteList.length} 组</span>
                <Button size="small" type="link" icon={<FolderAddOutlined />} onClick={() => setSuiteModalOpen(true)}>
                  新建套件
                </Button>
              </span>
            </div>
            <div className="suite-tree">
              {/* 自定义套件（后端存储，可新建） */}
              {suites.map((cs) => (
                <div
                  key={cs.id}
                  className={`suite-tree-node${filters.module === cs.module ? ' active' : ''}`}
                  onClick={() => setFilters({ ...filters, module: filters.module === cs.module ? undefined : cs.module })}
                  title={cs.name}
                >
                  <SnippetsOutlined style={{ color: 'var(--accent-primary, #2d3b5e)' }} />
                  <span>{cs.name}</span>
                </div>
              ))}
              {suites.length > 0 && (
                <div style={{ fontSize: 11, color: 'var(--text-tertiary, #8e8e9e)', padding: '4px 4px', marginTop: 2 }}>自定义套件</div>
              )}
              {/* 模块分组套件 */}
              {suiteList.map((s) => (
                <div
                  key={s.value}
                  className={`suite-tree-node${filters.module === s.value ? ' active' : ''}`}
                  onClick={() => setFilters({ ...filters, module: filters.module === s.value ? undefined : s.value })}
                >
                  <FolderOutlined style={{ color: 'var(--status-info, #2d4a7e)' }} />
                  <span>{s.label}</span>
                  <span className="suite-tree-count">{s.count}</span>
                </div>
              ))}
              {suites.length === 0 && suiteList.length === 0 && (
                <div style={{ fontSize: 12, color: 'var(--text-tertiary, #8e8e9e)', padding: '8px 4px' }}>暂无套件，可点击「新建套件」</div>
              )}
            </div>
          </div>

          {/* 右侧：筛选 + 列表 */}
          <div>
            {/* 筛选栏 */}
            <Row gutter={12} style={{ marginBottom: 16 }}>
              <Col>
                <Select
                  placeholder="类型" allowClear style={{ width: 130 }}
                  value={filters.type} onChange={(v) => setFilters({ ...filters, type: v })}
                  options={TYPE_OPTIONS}
                />
              </Col>
              <Col>
                <Select
                  placeholder="模块" allowClear style={{ width: 120 }}
                  value={filters.module} onChange={(v) => setFilters({ ...filters, module: v })}
                  options={MODULE_OPTIONS}
                />
              </Col>
              <Col>
                <Select
                  placeholder="优先级" allowClear style={{ width: 100 }}
                  value={filters.priority} onChange={(v) => setFilters({ ...filters, priority: v })}
                  options={PRIORITY_OPTIONS}
                />
              </Col>
              <Col>
                <Select
                  placeholder="状态" allowClear style={{ width: 110 }}
                  value={filters.status} onChange={(v) => setFilters({ ...filters, status: v })}
                  options={STATUS_OPTIONS}
                />
              </Col>
              <Col>
                <Input
                  placeholder="标签" allowClear style={{ width: 130 }}
                  prefix={<SearchOutlined />}
                  value={filters.tag} onChange={(e) => setFilters({ ...filters, tag: e.target.value || undefined })}
                />
              </Col>
            </Row>

            {/* 批量操作工具栏 */}
            {selectedRowKeys.length > 0 && (
              <Alert
                type="info" showIcon
                style={{ marginBottom: 12 }}
                message={
                  <Space>
                    <span>已选 {selectedRowKeys.length} 项</span>
                    <Button size="small" type="primary" icon={<PlayCircleOutlined />} onClick={handleBatchExecute} loading={executing}>
                      批量执行
                    </Button>
                    <Button size="small" danger icon={<DeleteOutlined />} onClick={handleBatchDelete}>
                      批量删除
                    </Button>
                    <Button size="small" type="link" onClick={() => setSelectedRowKeys([])}>取消选择</Button>
                  </Space>
                }
              />
            )}

            <Table
              size="small"
              rowKey="id"
              dataSource={cases}
              loading={loading}
              columns={columns}
              scroll={{ x: 1400 }}
              rowSelection={{
                selectedRowKeys,
                onChange: setSelectedRowKeys,
              }}
              pagination={{
                current: page,
                pageSize,
                total,
                showSizeChanger: true,
                showTotal: (t) => `共 ${t} 条`,
                onChange: (p, ps) => { setPage(p); setPageSize(ps); },
              }}
            />
          </div>
        </div>
      </Card>

      {/* 新建/编辑 Drawer */}
      <Drawer
        title={editingCase ? '编辑测试用例' : '新建测试用例'}
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        width={680}
        extra={
          <Space>
            <Button onClick={() => setDrawerOpen(false)}>取消</Button>
            <Button type="primary" onClick={handleSave} loading={saving}>保存</Button>
          </Space>
        }
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="用例名称" rules={[{ required: true, message: '请输入用例名称' }]}>
            <Input placeholder="如：向量检索失败模拟-AI诊断链路验证" maxLength={200} />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <TextArea rows={2} placeholder="用例说明" />
          </Form.Item>
          <Row gutter={12}>
            <Col span={8}>
              <Form.Item name="type" label="类型" rules={[{ required: true }]}>
                <Select options={TYPE_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="module" label="模块" rules={[{ required: true }]}>
                <Select options={MODULE_OPTIONS} />
              </Form.Item>
            </Col>
            <Col span={8}>
              <Form.Item name="priority" label="优先级" rules={[{ required: true }]}>
                <Select options={PRIORITY_OPTIONS} />
              </Form.Item>
            </Col>
          </Row>
          <Form.Item name="preconditions" label="前置条件">
            <TextArea rows={2} placeholder="如：需要登录 admin 账号" />
          </Form.Item>
          <Form.Item label="测试步骤">
            <div style={{ marginBottom: 8 }}>
              {(steps || []).map((s, idx) => (
                <div key={idx} style={{ display: 'flex', marginBottom: 8 }}>
                  <span style={{ width: 32, color: '#999', lineHeight: '32px' }}>{idx + 1}.</span>
                  <Input
                    value={s}
                    placeholder={`步骤 ${idx + 1}`}
                    onChange={(e) => {
                      const next = [...steps];
                      next[idx] = e.target.value;
                      setSteps(next);
                    }}
                  />
                  <Button
                    type="text" danger
                    disabled={steps.length === 1}
                    onClick={() => setSteps(steps.filter((_, i) => i !== idx))}
                  >
                    <DeleteOutlined />
                  </Button>
                </div>
              ))}
              <Button type="dashed" icon={<PlusOutlined />} onClick={() => setSteps([...steps, ''])}>
                添加步骤
              </Button>
            </div>
          </Form.Item>
          <Form.Item name="expected_result" label="期望结果">
            <TextArea rows={2} placeholder="如：vector_search 节点状态为 failed，AI 诊断返回结构化报告" />
          </Form.Item>
          <Form.Item label="标签">
            <Select
              mode="tags" placeholder="输入回车添加标签" value={tags}
              onChange={(v) => setTags(v as string[])}
            />
          </Form.Item>
          <Form.Item name="script_path" label="脚本路径" tooltip="pytest 风格，如 backend/tests/integration/test_xxx.py 或 test_xxx.py::test_func">
            <Input placeholder="如：backend/tests/integration/test_vector_search_failure.py" />
          </Form.Item>
          <Row gutter={12}>
            <Col span={12}>
              <Form.Item name="auto" label="自动化" valuePropName="checked">
                <Switch checkedChildren="是" unCheckedChildren="否" />
              </Form.Item>
            </Col>
            <Col span={12}>
              <Form.Item name="status" label="状态">
                <Select options={STATUS_OPTIONS} />
              </Form.Item>
            </Col>
          </Row>
        </Form>
      </Drawer>

      {/* 导入 Modal */}
      <Modal
        title="导入测试用例"
        open={importOpen}
        onCancel={() => setImportOpen(false)}
        onOk={handleImportSubmit}
        confirmLoading={importing}
        okText="开始导入"
        width={640}
      >
        <Alert
          type="info" showIcon
          style={{ marginBottom: 12 }}
          message="JSON 格式：数组，每项含 name/module/type/priority/steps/expected_result/script_path/auto/tags/status 等字段"
        />
        <div style={{ marginBottom: 8 }}>
          <Upload beforeUpload={handleImportFile} accept=".json,application/json" showUploadList={false}>
            <Button icon={<UploadOutlined />}>选择 JSON 文件</Button>
          </Upload>
          <span style={{ marginLeft: 12, color: '#999' }}>或直接粘贴 JSON 内容到下方</span>
        </div>
        <TextArea
          rows={10}
          value={importJsonText}
          onChange={(e) => setImportJsonText(e.target.value)}
          placeholder='[{"name":"测试用例1","module":"general","type":"functional","priority":"P1","steps":["步骤1"],"expected_result":"期望结果"}]'
          style={{ fontFamily: 'monospace', fontSize: 12 }}
        />
        <div style={{ marginTop: 12 }}>
          <label style={{ marginRight: 8 }}>覆盖模式：</label>
          <Switch
            checked={importOverwrite}
            onChange={setImportOverwrite}
            checkedChildren="覆盖" unCheckedChildren="跳过"
          />
          <span style={{ marginLeft: 8, color: '#999' }}>
            {importOverwrite ? '遇到 name+module 重复时覆盖' : '遇到 name+module 重复时跳过'}
          </span>
        </div>
      </Modal>

      {/* 版本基线执行历史 Modal（C 批） */}
      <Modal
        title={`${baselineName} 基线执行历史`}
        open={historyOpen}
        onCancel={() => setHistoryOpen(false)}
        footer={null}
        width={760}
      >
        <Table
          size="small"
          rowKey="id"
          loading={historyLoading}
          dataSource={baselineRuns}
          pagination={false}
          columns={[
            { title: '范围', dataIndex: 'scope', key: 'scope', width: 100 },
            {
              title: '状态', dataIndex: 'status', key: 'status', width: 90,
              render: (s: string) => (
                <Tag color={s === 'success' ? 'green' : s === 'failed' ? 'red' : s === 'skipped' ? 'orange' : s === 'running' ? 'blue' : 'default'}>
                  {s}
                </Tag>
              ),
            },
            { title: '通过', dataIndex: 'passed', key: 'passed', width: 70 },
            { title: '失败', dataIndex: 'failed', key: 'failed', width: 70 },
            { title: '跳过', dataIndex: 'skipped', key: 'skipped', width: 70 },
            { title: '耗时(ms)', dataIndex: 'duration_ms', key: 'duration_ms', width: 100 },
            { title: '开始时间', dataIndex: 'started_at', key: 'started_at', render: (t: string) => (t ? fmtTime(t) : '-') },
          ]}
        />
      </Modal>

      {/* 新建测试套件 Modal */}
      <Modal
        title="新建测试套件"
        open={suiteModalOpen}
        onCancel={() => setSuiteModalOpen(false)}
        onOk={handleCreateSuite}
        okText="创建"
        cancelText="取消"
        width={440}
      >
        <Form form={suiteForm} layout="vertical" style={{ marginTop: 12 }}>
          <Form.Item name="name" label="套件名称" rules={[{ required: true, message: '请输入套件名称' }]}>
            <Input placeholder="如：RAG 回归套件" maxLength={60} />
          </Form.Item>
          <Form.Item name="module" label="关联模块" tooltip="用于筛选该套件对应的测试用例模块">
            <Select placeholder="选择模块" options={MODULE_OPTIONS} allowClear />
          </Form.Item>
        </Form>
      </Modal>

      {/* 新建版本基线 Modal（独立空基线，可配置套件或用例） */}
      <Modal
        title="新建版本基线"
        open={baselineModalOpen}
        onCancel={() => setBaselineModalOpen(false)}
        onOk={handleCreateBaseline}
        okText="创建（空基线）"
        cancelText="取消"
        width={560}
      >
        <Form
          form={baselineForm}
          layout="vertical"
          style={{ marginTop: 12 }}
          initialValues={{ mode: 'suite' }}
        >
          <Form.Item name="name" label="基线名称" rules={[{ required: true, message: '请输入基线名称' }]}>
            <Input placeholder="如：v2.0" maxLength={40} />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input placeholder="该基线用途/覆盖范围说明（可选）" />
          </Form.Item>
          <Form.Item name="mode" label="配置方式" tooltip="新建基线默认不含任何执行历史；可绑定测试套件或显式圈定用例">
            <Select
              options={[
                { value: 'suite', label: '绑定测试套件' },
                { value: 'cases', label: '指定具体用例' },
              ]}
            />
          </Form.Item>
          <Form.Item noStyle shouldUpdate={(a, b) => a.mode !== b.mode}>
            {({ getFieldValue }) =>
              getFieldValue('mode') === 'cases' ? (
                <Form.Item label="选择用例" required tooltip="为该基线显式圈定范围内的测试用例">
                  <Select
                    mode="multiple"
                    placeholder="搜索并选择用例"
                    value={baselineCaseIds}
                    onChange={(v) => setBaselineCaseIds(v as string[])}
                    optionFilterProp="label"
                    options={cases.map((c) => ({ value: c.id, label: `${c.name}（${c.module}）` }))}
                    maxTagCount="responsive"
                  />
                </Form.Item>
              ) : (
                <Form.Item name="suiteId" label="选择测试套件" tooltip="绑定套件后，该基线执行套件范围内的自动化启用用例">
                  <Select
                    placeholder="选择测试套件（可选）"
                    allowClear
                    options={suites.map((cs) => ({ value: cs.id, label: cs.name }))}
                    notFoundContent="暂无测试套件，请先新建套件"
                  />
                </Form.Item>
              )
            }
          </Form.Item>
        </Form>
      </Modal>

      {/* 配置脚本 Modal：批量给自动化用例设置脚本路径 */}
      <Modal
        title="配置脚本"
        open={scriptModalOpen}
        onCancel={() => setScriptModalOpen(false)}
        onOk={handleSaveScripts}
        confirmLoading={scriptSaving}
        okText="保存配置"
        cancelText="取消"
        width={820}
      >
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 12 }}
          message="为启用的自动化用例设置/修改脚本路径（pytest 风格），保存后即可被基线或批量执行使用。留空表示该用例无脚本（执行时跳过）。"
        />
        <Table
          size="small"
          rowKey="id"
          loading={scriptLoading}
          dataSource={scriptCases}
          pagination={{ pageSize: 8, showSizeChanger: false }}
          columns={[
            {
              title: '用例名称', dataIndex: 'name', key: 'name', width: 260, ellipsis: true,
              render: (v: string, r: TestCase) => (
                <Space size={4}>
                  <Tag color={TYPE_LABEL[r.type]?.color || 'default'}>{TYPE_LABEL[r.type]?.text || r.type}</Tag>
                  <Tooltip title={r.module}>{r.module}</Tooltip>
                  <span>{v}</span>
                </Space>
              ),
            },
            {
              title: '脚本路径', key: 'script_path', width: 460,
              render: (_: any, r: TestCase) => (
                <Input
                  placeholder="如 backend/tests/integration/test_xxx.py::test_func"
                  value={scriptPaths[r.id] || ''}
                  onChange={(e) => setScriptPaths((prev) => ({ ...prev, [r.id]: e.target.value }))}
                />
              ),
            },
          ]}
        />
      </Modal>
    </>
  );
}
