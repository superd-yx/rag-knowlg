'use client';
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button, Drawer, Form, Input, InputNumber, Modal, Popconfirm, Select, Space, Switch, Table, Tabs, Tooltip, message,
} from 'antd';
import {
  ApiOutlined, CloudUploadOutlined, PlayCircleOutlined, PlusOutlined,
  ReloadOutlined, ThunderboltOutlined, HistoryOutlined, ExperimentOutlined, ClusterOutlined, RedoOutlined,
} from '@ant-design/icons';
import { governanceApi, knowledgeApi } from '@/services/api';
import type {
  ConnectorCapability, ConnectorSample, ConnectorSyncRecord, GovernanceConnector, GovernancePipelineRun,
  GovernanceRegistryItem, PipelineResumeResult,
} from '@/types';
import { fmtTime } from '@/lib/time';

/**
 * 数据源接入页（治理工作台 Task 2.6.x）：
 * - 连接器：GET/POST /governance/connectors、POST /test、PUT /schedule、POST /sync、GET /syncs
 * - 统一能力视图：GET /governance/registry（按 capability 分组，标注来源载体）
 * - 加工批次：POST /governance/pipelines、GET /governance/pipelines、GET /{run_id}、POST /{run_id}/resume
 */

const CONNECTOR_TYPE_LABELS: Record<string, string> = {
  postgres: 'PostgreSQL',
  mysql: 'MySQL',
  http_api: 'HTTP API',
  object_storage: '对象存储',
  vector_db: '向量库',
  kafka: 'Kafka',
  dw_http: '数仓 HTTP',
};

const CAPABILITY_LABELS: Record<ConnectorCapability, string> = {
  query: '查询',
  ingest: '入库',
  event: '事件',
  auth: '认证',
};

/** 统一注册表来源载体标注（kind → 载体名） */
const REGISTRY_KIND_LABELS: Record<GovernanceRegistryItem['kind'], string> = {
  data_source: 'agent_data_sources',
  connector: 'governance_connectors',
  integration: 'integrations',
};

const REGISTRY_STATUS_META: Record<string, { label: string; tone: string }> = {
  connected: { label: '已连接', tone: 'success' },
  disconnected: { label: '未连接', tone: 'muted' },
  error: { label: '异常', tone: 'failed' },
  disabled: { label: '已禁用', tone: 'warning' },
};

const SYNC_STATUS_META: Record<string, { label: string; tone: string }> = {
  running: { label: '同步中', tone: 'running' },
  success: { label: '成功', tone: 'success' },
  failed: { label: '失败', tone: 'failed' },
  pending: { label: '排队中', tone: 'muted' },
};

const PIPELINE_STATUS_META: Record<string, { label: string; tone: string }> = {
  pending: { label: '排队中', tone: 'muted' },
  running: { label: '执行中', tone: 'running' },
  success: { label: '已完成', tone: 'success' },
  failed: { label: '失败', tone: 'failed' },
  awaiting_review: { label: '待人工确认', tone: 'warning' },
  publishing: { label: '发布中', tone: 'running' },
};

const PIPELINE_STEP_LABELS: Record<string, string> = {
  parse: '解析', clean: '清洗', extract: '抽取', generate_qa: 'QA生成',
  validate: '校验', build_graph: '图谱构建', done: '完成',
};

const STEP_STATE_CLASS: Record<string, string> = {
  success: 'done', failed: 'failed', running: 'current', pending: 'pending', skipped: 'pending',
};

/** 敏感凭证探测：键名命中敏感词且值非 vault:// 引用（命中即提示将被后端自动加密，不阻断提交） */
const SENSITIVE_KEY_RE = /(pass(word|wd)?|pwd|secret|token|api[_-]?key|access[_-]?key|credential|private[_-]?key|dsn|connection[_-]?string|conn[_-]?str|sasl_password)/i;
const findPlaintextCredentialKeys = (config: Record<string, unknown>, prefix = ''): string[] => {
  const keys: string[] = [];
  Object.entries(config || {}).forEach(([k, v]) => {
    const path = prefix ? `${prefix}.${k}` : k;
    if (v && typeof v === 'object' && !Array.isArray(v)) {
      keys.push(...findPlaintextCredentialKeys(v as Record<string, unknown>, path));
      return;
    }
    if (SENSITIVE_KEY_RE.test(k) && typeof v === 'string' && v.length > 0 && !String(v).startsWith('vault://')) {
      keys.push(path);
    }
  });
  return keys;
};

/** 展开行内展示 config 值：标量直接输出，嵌套结构序列化为 JSON */
const formatConfigValue = (value: unknown): string => {
  if (value === null || value === undefined) return '-';
  if (typeof value === 'string' || typeof value === 'number' || typeof value === 'boolean') return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
};

const StatusTag: React.FC<{ meta?: { label: string; tone: string }; fallback?: string }> = ({ meta, fallback }) => (
  <span className={`status-tag ${meta?.tone || 'muted'}`}>{meta?.label || fallback || '-'}</span>
);

export default function ConnectorsPage() {
  const [tab, setTab] = useState('connectors');

  // ===== 连接器 =====
  const [connectors, setConnectors] = useState<GovernanceConnector[]>([]);
  const [connectorsLoading, setConnectorsLoading] = useState(false);
  const [createOpen, setCreateOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createForm] = Form.useForm();
  const [configText, setConfigText] = useState('{\n  "target_kb_id": ""\n}');
  const [plaintextKeys, setPlaintextKeys] = useState<string[]>([]);
  // 各连接器类型的配置样例（必填字段 / 样例 config / 注意事项）
  const [samples, setSamples] = useState<Record<string, ConnectorSample>>({});
  const [samplesLoading, setSamplesLoading] = useState(false);
  const connectorType = Form.useWatch('connector_type', createForm);

  // 测试连通性
  const [testingId, setTestingId] = useState<string | null>(null);
  const [testResult, setTestResult] = useState<any>(null);
  const [testOpen, setTestOpen] = useState(false);

  // 调度
  const [schedOpen, setSchedOpen] = useState(false);
  const [schedTarget, setSchedTarget] = useState<GovernanceConnector | null>(null);
  const [schedSaving, setSchedSaving] = useState(false);
  const [schedForm] = Form.useForm();

  // 同步历史
  const [syncOpen, setSyncOpen] = useState(false);
  const [syncTarget, setSyncTarget] = useState<GovernanceConnector | null>(null);
  const [syncRows, setSyncRows] = useState<ConnectorSyncRecord[]>([]);
  const [syncLoading, setSyncLoading] = useState(false);
  const [syncingId, setSyncingId] = useState<string | null>(null);

  // ===== 统一能力视图 =====
  const [registry, setRegistry] = useState<GovernanceRegistryItem[]>([]);
  const [registryLoading, setRegistryLoading] = useState(false);
  const [registryError, setRegistryError] = useState<string | null>(null);
  const [registryCap, setRegistryCap] = useState<ConnectorCapability | undefined>(undefined);

  // ===== 加工批次 =====
  const [runs, setRuns] = useState<GovernancePipelineRun[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [items, setItems] = useState<Array<{ id: string; title: string }>>([]);
  const [createRunOpen, setCreateRunOpen] = useState(false);
  const [creatingRun, setCreatingRun] = useState(false);
  const [runForm] = Form.useForm();
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [runDetails, setRunDetails] = useState<Record<string, GovernancePipelineRun>>({});
  const [expandedKeys, setExpandedKeys] = useState<string[]>([]);

  // ==================== 加载 ====================
  const loadConnectors = useCallback(async () => {
    setConnectorsLoading(true);
    try {
      const res = await governanceApi.listConnectors();
      setConnectors(res.data?.data || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '连接器列表加载失败');
      setConnectors([]);
    } finally {
      setConnectorsLoading(false);
    }
  }, []);

  const loadSamples = useCallback(async () => {
    setSamplesLoading(true);
    try {
      const res = await governanceApi.getConnectorSamples();
      const list: ConnectorSample[] = res.data?.data?.types || [];
      setSamples(Object.fromEntries(list.map((s) => [s.connector_type, s])));
    } catch {
      // 样例为注册表单的辅助输入，失败不阻塞页面
      setSamples({});
    } finally {
      setSamplesLoading(false);
    }
  }, []);

  const loadRegistry = useCallback(async (cap?: ConnectorCapability) => {
    setRegistryLoading(true);
    setRegistryError(null);
    try {
      const res = await governanceApi.getRegistry(cap ? { capability: cap } : undefined);
      setRegistry(res.data?.data?.items || []);
    } catch (err: any) {
      setRegistry([]);
      setRegistryError(
        err.response?.status === 404
          ? (err.response?.data?.detail || '统一连接管理入口未启用（CONNECTOR_UNIFIED_ENTRY_ENABLE）')
          : (err.response?.data?.detail || '统一能力视图加载失败'),
      );
    } finally {
      setRegistryLoading(false);
    }
  }, []);

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    try {
      const res = await governanceApi.listPipelineRuns({ page: 1, page_size: 20 });
      setRuns(res.data?.data?.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加工批次列表加载失败');
      setRuns([]);
    } finally {
      setRunsLoading(false);
    }
  }, []);

  const loadItems = useCallback(async () => {
    try {
      const res = await knowledgeApi.listItems({ page_size: 100, status: 'approved' });
      setItems(res.data?.data?.items || []);
    } catch {
      // 知识条目下拉为辅助输入，失败不阻塞页面
      setItems([]);
    }
  }, []);

  useEffect(() => { loadConnectors(); }, [loadConnectors]);
  useEffect(() => { loadItems(); }, [loadItems]);
  useEffect(() => { loadSamples(); }, [loadSamples]);

  // ==================== 注册连接器 ====================
  useEffect(() => {
    try {
      const parsed = JSON.parse(configText || '{}');
      setPlaintextKeys(parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? findPlaintextCredentialKeys(parsed) : []);
    } catch {
      setPlaintextKeys([]);
    }
  }, [configText]);

  const handleCreate = async () => {
    let values: any;
    try {
      values = await createForm.validateFields();
    } catch {
      return;
    }
    let config: Record<string, unknown> = {};
    const raw = String(values.config_json ?? '').trim();
    if (raw) {
      try {
        const parsed = JSON.parse(raw);
        if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
          message.error('config 必须是一个 JSON 对象（{...}），请检查后重试');
          return;
        }
        config = parsed as Record<string, unknown>;
      } catch (e: any) {
        message.error(`config JSON 非法，已阻止提交：${e?.message || '解析失败'}`);
        return;
      }
    }
    const risky = findPlaintextCredentialKeys(config);
    if (risky.length) {
      // 明文凭证不再拦截：后端提交时会自动加密落库并在查询时脱敏回显，此处仅作提示
      message.info(`敏感字段（${risky.join('、')}）将在提交时由后端自动加密存入凭证保险库`);
    }
    setCreating(true);
    try {
      const res = await governanceApi.createConnector({
        name: values.name,
        connector_type: values.connector_type,
        config,
        capabilities: values.capabilities || undefined,
      });
      const created = res.data?.data;
      message.success(`连接器已注册：${created?.name || values.name}（能力：${(created?.capabilities || []).join('/') || '-'}）`);
      setCreateOpen(false);
      createForm.resetFields();
      setConfigText('{\n  "target_kb_id": ""\n}');
      loadConnectors();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '连接器注册失败');
    } finally {
      setCreating(false);
    }
  };

  const activeSample = connectorType ? samples[connectorType] : undefined;

  /** 用当前类型的样例 config 填充 JSON 文本框（格式化输出） */
  const handleFillSample = () => {
    if (!activeSample) {
      message.info('暂无可用的样例配置');
      return;
    }
    const text = JSON.stringify(activeSample.sample_config, null, 2);
    createForm.setFieldsValue({ config_json: text });
    setConfigText(text);
  };

  // ==================== 连通性测试 ====================
  const handleTest = async (row: GovernanceConnector) => {
    setTestingId(row.id);
    try {
      const res = await governanceApi.testConnector(row.id);
      setTestResult({ connector: row, result: res.data?.data });
      setTestOpen(true);
      loadConnectors();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '连通性测试失败');
    } finally {
      setTestingId(null);
    }
  };

  // ==================== 手动同步 ====================
  const handleSync = async (row: GovernanceConnector) => {
    setSyncingId(row.id);
    try {
      const res = await governanceApi.syncConnector(row.id);
      const data = res.data?.data;
      message.success(`同步已触发：sync_id=${data?.sync_id || '-'}（状态 ${data?.status || 'running'}）`);
      loadConnectors();
      openSyncHistory(row);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '触发同步失败');
    } finally {
      setSyncingId(null);
    }
  };

  // ==================== 调度配置 ====================
  const openSchedule = (row: GovernanceConnector) => {
    setSchedTarget(row);
    schedForm.setFieldsValue({
      cron: row.schedule?.cron || '',
      polling_seconds: row.schedule?.polling_seconds ?? undefined,
      enabled: row.enabled,
    });
    setSchedOpen(true);
  };

  const handleScheduleSave = async () => {
    if (!schedTarget) return;
    let values: any;
    try {
      values = await schedForm.validateFields();
    } catch {
      return;
    }
    setSchedSaving(true);
    try {
      await governanceApi.scheduleConnector(schedTarget.id, {
        cron: values.cron ? String(values.cron) : null,
        polling_seconds: values.polling_seconds != null ? Number(values.polling_seconds) : null,
        enabled: values.enabled,
      });
      message.success('连接器调度策略已更新');
      setSchedOpen(false);
      loadConnectors();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '调度策略更新失败');
    } finally {
      setSchedSaving(false);
    }
  };

  // ==================== 同步历史 ====================
  const openSyncHistory = async (row: GovernanceConnector) => {
    setSyncTarget(row);
    setSyncOpen(true);
    setSyncLoading(true);
    setSyncRows([]);
    try {
      const res = await governanceApi.listConnectorSyncs(row.id, { page: 1, page_size: 20 });
      setSyncRows(res.data?.data?.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '同步历史加载失败');
    } finally {
      setSyncLoading(false);
    }
  };

  // ==================== 加工批次 ====================
  const handleCreateRun = async () => {
    let values: any;
    try {
      values = await runForm.validateFields();
    } catch {
      return;
    }
    setCreatingRun(true);
    try {
      const res = await governanceApi.createPipeline({
        source_id: values.source_id,
        source_type: values.source_type || 'document',
      });
      const data = res.data?.data;
      message.success(`加工批次已创建，run_id=${data?.run_id || '-'}（状态 ${data?.status || 'pending'}）`);
      setCreateRunOpen(false);
      runForm.resetFields();
      loadRuns();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加工批次创建失败');
    } finally {
      setCreatingRun(false);
    }
  };

  const handleResume = async (run: GovernancePipelineRun) => {
    setResumingId(run.run_id);
    try {
      const res = await governanceApi.resumePipeline(run.run_id);
      const data: PipelineResumeResult | undefined = res.data?.data;
      const msg: string = res.data?.message || '';
      if (data?.status === 'success') {
        message.info(msg || '批次已完成，无需续跑');
      } else if (data?.status === 'awaiting_review' || data?.status === 'publishing') {
        message.warning(msg || '批次处于待确认/发布阶段，不支持步骤续跑');
      } else if (data?.resumed && data?.dispatched) {
        message.success(msg || '已派发续跑任务');
      } else {
        message.info(msg || `未派发续跑（resumed=${data?.resumed} / dispatched=${data?.dispatched}）`);
      }
      loadRuns();
      if (runDetails[run.run_id]) loadRunDetail(run.run_id);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '续跑失败');
    } finally {
      setResumingId(null);
    }
  };

  const loadRunDetail = useCallback(async (runId: string) => {
    try {
      const res = await governanceApi.getPipelineRun(runId);
      setRunDetails((cur) => ({ ...cur, [runId]: res.data?.data }));
    } catch (err: any) {
      message.error(err.response?.data?.detail || '批次详情加载失败');
    }
  }, []);

  const onExpand = (expanded: boolean, record: GovernancePipelineRun) => {
    setExpandedKeys((cur) => (expanded ? [...cur, record.run_id] : cur.filter((k) => k !== record.run_id)));
    if (expanded && !runDetails[record.run_id]) loadRunDetail(record.run_id);
  };

  const renderStepTrack = (detail?: GovernancePipelineRun) => {
    const steps = detail?.steps || [];
    if (!steps.length) {
      return <div className="pagination-info">该批次暂无步骤明细（可能仍在排队或尚未落 CleanTask 记录）。</div>;
    }
    return (
      <div className="step-track">
        {steps.map((s, i) => {
          const state = STEP_STATE_CLASS[s.status] || 'pending';
          return (
            <div key={`${s.task_type}-${i}`} className={`step-track-node ${state}`}>
              <span className="step-dot">{state === 'done' ? '✓' : state === 'failed' ? '!' : i + 1}</span>
              <span className="step-node-label">
                {PIPELINE_STEP_LABELS[s.task_type] || s.task_type}
                {s.duration_ms != null ? ` · ${s.duration_ms}ms` : ''}
              </span>
              {i < steps.length - 1 && <span className="step-connector" />}
            </div>
          );
        })}
      </div>
    );
  };

  // ==================== 分组 ====================
  const registryGroups = useMemo(() => {
    const caps: ConnectorCapability[] = ['query', 'ingest', 'event', 'auth'];
    return caps
      .map((c) => ({ capability: c, items: registry.filter((it) => (it.capabilities || []).includes(c)) }))
      .filter((g) => g.items.length > 0);
  }, [registry]);

  /** 展开行：展示已脱敏 config（敏感字段为引用/掩码，非敏感字段可读） */
  const renderConnectorConfig = (row: GovernanceConnector) => {
    const entries = Object.entries(row.config || {});
    if (!entries.length) {
      return <div className="pagination-info">该连接器未配置 config。</div>;
    }
    return (
      <table className="data-table">
        <thead>
          <tr><th>配置项</th><th>值（敏感字段已脱敏）</th></tr>
        </thead>
        <tbody>
          {entries.map(([k, v]) => (
            <tr key={k}>
              <td className="font-mono text-sm">{k}</td>
              <td className="font-mono text-sm text-tertiary">{formatConfigValue(v)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    );
  };

  const renderConnectorTab = () => (
    <div className="config-stack">
      <div className="card-toolbar">
        <span className="page-subtitle">连接器注册 · 连通性测试 · 调度策略 · 手动同步 · 同步历史</span>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={loadConnectors} loading={connectorsLoading}>刷新</Button>
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => { createForm.resetFields(); createForm.setFieldsValue({ connector_type: 'postgres' }); setCreateOpen(true); }}
          >
            注册连接器
          </Button>
        </Space>
      </div>

      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title"><ApiOutlined /> 连接器列表</div>
          <span className="page-subtitle">共 {connectors.length} 个</span>
        </div>
        <div className="section-card-body">
          <Table
            rowKey="id"
            loading={connectorsLoading}
            dataSource={connectors}
            pagination={false}
            size="small"
            scroll={{ x: 'max-content' }}
            expandable={{ expandedRowRender: (row: GovernanceConnector) => renderConnectorConfig(row) }}
            locale={{ emptyText: <div className="empty-state-v2"><div className="empty-desc">暂无连接器，点击右上「注册连接器」接入数据源</div></div> }}
            columns={[
              { title: '名称', dataIndex: 'name', key: 'name', render: (v: string) => <span className="font-medium">{v}</span> },
              { title: '类型', dataIndex: 'connector_type', key: 'connector_type', render: (v: string) => <span className="tag-pill default">{CONNECTOR_TYPE_LABELS[v] || v}</span> },
              {
                title: '能力标签', key: 'capabilities',
                render: (_: any, row: GovernanceConnector) => (
                  <Space size={4} wrap>
                    {(row.capabilities || []).length === 0
                      ? <span className="muted">-</span>
                      : (row.capabilities || []).map((c) => <span key={c} className="tag-pill primary">{CAPABILITY_LABELS[c] || c}</span>)}
                  </Space>
                ),
              },
              {
                title: '启用状态', key: 'enabled', width: 100,
                render: (_: any, row: GovernanceConnector) => (
                  <span className={`pill-status ${row.enabled ? 'success' : 'muted'}`}>{row.enabled ? '已启用' : '已禁用'}</span>
                ),
              },
              { title: '最近同步', key: 'last_sync_at', width: 160, render: (_: any, row: GovernanceConnector) => <span className="text-sm muted">{fmtTime(row.last_sync_at, 'YYYY-MM-DD HH:mm')}</span> },
              {
                title: '最近测试', key: 'last_test', width: 190,
                render: (_: any, row: GovernanceConnector) => (
                  <Space size={6} wrap>
                    <StatusTag
                      meta={row.last_test_status ? { label: row.last_test_status === 'ok' || row.last_test_status === 'success' ? '正常' : row.last_test_status, tone: row.last_test_status === 'ok' || row.last_test_status === 'success' ? 'success' : 'failed' } : undefined}
                      fallback="未测试"
                    />
                    <span className="text-sm muted">{fmtTime(row.last_test_at, 'MM-DD HH:mm')}</span>
                  </Space>
                ),
              },
              {
                title: '操作', key: 'actions', width: 300,
                render: (_: any, row: GovernanceConnector) => (
                  <Space size={4} wrap>
                    <Button size="small" type="link" icon={<ExperimentOutlined />} loading={testingId === row.id} onClick={() => handleTest(row)}>测试</Button>
                    <Popconfirm title="立即触发一次手动同步？" onConfirm={() => handleSync(row)}>
                      <Button size="small" type="link" icon={<CloudUploadOutlined />} loading={syncingId === row.id}>同步</Button>
                    </Popconfirm>
                    <Button size="small" type="link" icon={<ClusterOutlined />} onClick={() => openSchedule(row)}>调度</Button>
                    <Button size="small" type="link" icon={<HistoryOutlined />} onClick={() => openSyncHistory(row)}>同步历史</Button>
                  </Space>
                ),
              },
            ]}
          />
        </div>
      </div>
    </div>
  );

  const renderRegistryTab = () => (
    <div className="config-stack">
      <div className="card-toolbar">
        <div className="filter-chips">
          <button type="button" className={`filter-chip ${registryCap === undefined ? 'active' : ''}`} onClick={() => { setRegistryCap(undefined); loadRegistry(undefined); }}>全部能力</button>
          {(Object.keys(CAPABILITY_LABELS) as ConnectorCapability[]).map((c) => (
            <button type="button" key={c} className={`filter-chip ${registryCap === c ? 'active' : ''}`} onClick={() => { setRegistryCap(c); loadRegistry(c); }}>{CAPABILITY_LABELS[c]}</button>
          ))}
        </div>
        <Button icon={<ReloadOutlined />} onClick={() => loadRegistry(registryCap)} loading={registryLoading}>刷新</Button>
      </div>

      {registryError ? (
        <div className="section-card">
          <div className="section-card-body">
            <div className="error-state">
              <div className="error-title">统一能力视图不可用</div>
              <div className="error-desc">{registryError}</div>
              <div className="error-action"><Button onClick={() => loadRegistry(registryCap)}>重试</Button></div>
            </div>
          </div>
        </div>
      ) : registryLoading && registry.length === 0 ? (
        <div className="section-card"><div className="section-card-body"><div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载连接注册表…</div></div></div></div>
      ) : registryGroups.length === 0 ? (
        <div className="section-card"><div className="section-card-body"><div className="empty-state-v2"><div className="empty-title">暂无连接物</div><div className="empty-desc">按能力归并的连接物来自 agent_data_sources / governance_connectors / integrations 三类载体。</div></div></div></div>
      ) : (
        registryGroups.map((g) => (
          <div className="section-card" key={g.capability}>
            <div className="section-card-header">
              <div className="section-card-title">{CAPABILITY_LABELS[g.capability]}（{g.capability}）</div>
              <span className="page-subtitle">共 {g.items.length} 个连接物</span>
            </div>
            <div className="section-card-body">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>名称</th>
                    <th>来源载体</th>
                    <th>类型</th>
                    <th>状态</th>
                    <th>凭证引用</th>
                    <th>最近同步</th>
                  </tr>
                </thead>
                <tbody>
                  {g.items.map((it) => (
                    <tr key={`${it.kind}-${it.connector_id}`}>
                      <td className="font-medium">{it.name}</td>
                      <td><span className="tag-pill default">{REGISTRY_KIND_LABELS[it.kind] || it.kind}</span></td>
                      <td className="text-sm">{it.connector_type ? (CONNECTOR_TYPE_LABELS[it.connector_type] || it.connector_type) : '-'}</td>
                      <td><StatusTag meta={REGISTRY_STATUS_META[it.status]} fallback={it.status} /></td>
                      <td className="font-mono text-sm text-tertiary">{it.credential_ref || '-'}</td>
                      <td className="text-sm muted">{fmtTime(it.last_sync_at, 'MM-DD HH:mm')}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ))
      )}
    </div>
  );

  const renderPipelineTab = () => (
    <div className="config-stack">
      <div className="card-toolbar">
        <span className="page-subtitle">加工批次：触发一次加工 → 查看步骤明细 → 失败批次可从失败步骤续跑（保持同一 run_id）</span>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={loadRuns} loading={runsLoading}>刷新</Button>
          <Button type="primary" icon={<PlayCircleOutlined />} onClick={() => { runForm.resetFields(); runForm.setFieldsValue({ source_type: 'document' }); setCreateRunOpen(true); }}>
            触发加工批次
          </Button>
        </Space>
      </div>

      <div className="section-card">
        <div className="section-card-header">
          <div className="section-card-title"><ThunderboltOutlined /> 加工批次列表</div>
          <span className="page-subtitle">共 {runs.length} 条</span>
        </div>
        <div className="section-card-body">
          <Table
            rowKey="run_id"
            loading={runsLoading}
            dataSource={runs}
            pagination={false}
            size="small"
            scroll={{ x: 'max-content' }}
            expandable={{ expandedRowKeys: expandedKeys, onExpand: onExpand, expandedRowRender: (record: GovernancePipelineRun) => renderStepTrack(runDetails[record.run_id]) }}
            locale={{ emptyText: <div className="empty-state-v2"><div className="empty-desc">暂无加工批次，点击右上「触发加工批次」创建</div></div> }}
            columns={[
              { title: 'Run ID', dataIndex: 'run_id', key: 'run_id', render: (v: string) => <span className="font-mono text-sm">{v}</span> },
              { title: '来源', key: 'source', render: (_: any, row: GovernancePipelineRun) => <span>{row.source_title || row.source_id}</span> },
              { title: '来源类型', dataIndex: 'source_type', key: 'source_type', width: 110, render: (v: string) => <span className="tag-pill default">{v || '-'}</span> },
              {
                title: '状态', dataIndex: 'status', key: 'status', width: 130,
                render: (v: string) => <StatusTag meta={PIPELINE_STATUS_META[v]} fallback={v} />,
              },
              {
                title: '步骤汇总', key: 'step_summary', width: 180,
                render: (_: any, row: GovernancePipelineRun) => {
                  const s = row.step_summary;
                  if (!s) return <span className="muted">-</span>;
                  return <span className="text-sm">成功 {s.success} · 失败 {s.failed} · 跳过 {s.skipped} · 待执行 {s.pending}</span>;
                },
              },
              { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 160, render: (v: string) => <span className="text-sm muted">{fmtTime(v, 'MM-DD HH:mm:ss')}</span> },
              {
                title: '操作', key: 'actions', width: 150,
                render: (_: any, row: GovernancePipelineRun) => (
                  <Tooltip
                    title={
                      row.status === 'success' ? '批次已完成，无需续跑'
                        : row.status === 'awaiting_review' ? '批次处于待人工确认阶段，不支持步骤续跑'
                          : row.status === 'publishing' ? '批次处于发布阶段，不支持步骤续跑'
                            : row.status === 'failed' ? '从失败步骤续跑（保持同一 run_id）'
                              : '批次进行中/排队中，续跑将按后端返回结果处理'
                    }
                  >
                    <Button
                      size="small"
                      type={row.status === 'failed' ? 'primary' : 'default'}
                      icon={<RedoOutlined />}
                      loading={resumingId === row.run_id}
                      onClick={() => handleResume(row)}
                    >
                      续跑
                    </Button>
                  </Tooltip>
                ),
              },
            ]}
          />
        </div>
      </div>
    </div>
  );

  return (
    <div>
      <div className="settings-page-header">
        <div>
          <h1 className="page-title">数据源接入</h1>
          <div className="page-subtitle">连接器注册与调度 · 统一能力视图 · 加工批次与续跑（敏感凭证明文提交后自动加密存入凭证保险库，查询时脱敏回显）</div>
        </div>
      </div>

      <Tabs
        activeKey={tab}
        onChange={(k) => { setTab(k); if (k === 'registry') loadRegistry(registryCap); if (k === 'pipeline') loadRuns(); }}
        items={[
          { key: 'connectors', label: '连接器', children: renderConnectorTab() },
          { key: 'registry', label: '统一能力视图', children: renderRegistryTab() },
          { key: 'pipeline', label: '加工批次', children: renderPipelineTab() },
        ]}
      />

      {/* 注册连接器 */}
      <Modal title="注册连接器" open={createOpen} onOk={handleCreate} confirmLoading={creating} onCancel={() => setCreateOpen(false)} okText="注册" width={640}>
        <Form form={createForm} layout="vertical">
          <Form.Item label="名称" name="name" rules={[{ required: true, message: '请输入连接器名称' }]}>
            <Input placeholder="如：生产库只读 / 文档对象存储" maxLength={100} />
          </Form.Item>
          <Form.Item label="连接器类型" name="connector_type" rules={[{ required: true, message: '请选择连接器类型' }]}>
            <Select options={Object.keys(CONNECTOR_TYPE_LABELS).map((k) => ({ label: `${CONNECTOR_TYPE_LABELS[k]}（${k}）`, value: k }))} />
          </Form.Item>
          {activeSample && (
            <div className="info-panel">
              <Space direction="vertical" size={6}>
                <span className="config-item-desc">
                  必填字段：<span className="font-mono">{activeSample.required_fields.join('、') || '-'}</span>
                </span>
                {activeSample.notes && <span className="config-item-desc">{activeSample.notes}</span>}
                <button type="button" className="btn-ghost" onClick={handleFillSample} disabled={samplesLoading}>填充样例</button>
              </Space>
            </div>
          )}
          <Form.Item label="能力标签（留空按类型自动推导）" name="capabilities">
            <Select mode="multiple" allowClear options={(Object.keys(CAPABILITY_LABELS) as ConnectorCapability[]).map((c) => ({ label: `${CAPABILITY_LABELS[c]}（${c}）`, value: c }))} />
          </Form.Item>
          <Form.Item
            label="config（JSON）"
            name="config_json"
            initialValue={'{\n  "target_kb_id": ""\n}'}
            rules={[{
              validator: (_r, v) => {
                const s = String(v ?? '').trim();
                if (!s) return Promise.resolve();
                try { JSON.parse(s); return Promise.resolve(); } catch (e: any) { return Promise.reject(new Error(`JSON 非法：${e?.message || '解析失败'}`)); }
              },
            }]}
          >
            <Input.TextArea rows={7} spellCheck={false} onChange={(e) => setConfigText(e.target.value)} />
          </Form.Item>
          <div className="info-panel">
            <b>敏感字段（密码 / Token / access_key / secret_key / DSN）直接填写明文即可</b>——
            后端提交时会自动加密存入凭证保险库，并在查询时脱敏回显；也可直接填写
            <span className="font-mono"> vault://cred/&lt;id&gt; </span>引用。
          </div>
          {plaintextKeys.length > 0 && (
            <div className="info-panel" style={{ marginTop: 'var(--space-2)' }}>
              检测到敏感字段：{plaintextKeys.join('、')} —— 提交后将由后端自动加密存入凭证保险库并在查询时脱敏回显。
            </div>
          )}
        </Form>
      </Modal>

      {/* 连通性测试结果 */}
      <Modal title="连通性测试结果" open={testOpen} onCancel={() => setTestOpen(false)} footer={<Button onClick={() => setTestOpen(false)}>关闭</Button>} width={520}>
        {testResult && (
          <div className="config-stack">
            <div className="config-item">
              <div className="config-item-head">
                <span className="config-item-title">{testResult.connector?.name}</span>
                <StatusTag
                  meta={testResult.result?.status === 'ok' || testResult.result?.status === 'success'
                    ? { label: testResult.result?.status === 'ok' ? '连通正常' : '成功', tone: 'success' }
                    : { label: testResult.result?.status || '失败', tone: 'failed' }}
                />
              </div>
              <div className="config-item-desc">
                类型：{CONNECTOR_TYPE_LABELS[testResult.connector?.connector_type] || testResult.connector?.connector_type} ·
                耗时：{testResult.result?.elapsed_ms != null ? `${testResult.result.elapsed_ms} ms` : '-'}
              </div>
              <div className="config-item-desc">测试时间：{fmtTime(testResult.result?.last_test_at, 'YYYY-MM-DD HH:mm:ss')}</div>
            </div>
            {testResult.result?.detail && <div className="error-desc">{testResult.result.detail}</div>}
          </div>
        )}
      </Modal>

      {/* 调度配置 */}
      <Modal title={`调度策略：${schedTarget?.name || ''}`} open={schedOpen} onOk={handleScheduleSave} confirmLoading={schedSaving} onCancel={() => setSchedOpen(false)} okText="保存" width={520}>
        <Form form={schedForm} layout="vertical">
          <Form.Item label="cron（5 字段，留空表示不启用定时）" name="cron">
            <Input placeholder="*/5 * * * *" allowClear />
          </Form.Item>
          <Form.Item label="轮询间隔（秒，≥ 60；与 cron 二选一）" name="polling_seconds">
            <InputNumber min={60} step={30} style={{ width: '100%' }} placeholder="300" />
          </Form.Item>
          <Form.Item label="启用连接器" name="enabled" valuePropName="checked">
            <Switch />
          </Form.Item>
        </Form>
      </Modal>

      {/* 同步历史 */}
      <Drawer
        title={`同步历史：${syncTarget?.name || ''}`}
        placement="right"
        open={syncOpen}
        onClose={() => setSyncOpen(false)}
        width={720}
      >
        {syncLoading ? (
          <div className="loading-state"><div className="loading-spinner" /><div className="loading-text">加载同步记录…</div></div>
        ) : syncRows.length === 0 ? (
          <div className="empty-state-v2"><div className="empty-title">暂无同步记录</div><div className="empty-desc">点击「同步」触发一次离线入库后，此处展示状态 / 行数 / 游标 / 心跳 / 连续失败次数。</div></div>
        ) : (
          <Table
            rowKey="sync_id"
            dataSource={syncRows}
            pagination={false}
            size="small"
            scroll={{ x: 'max-content' }}
            columns={[
              { title: '状态', dataIndex: 'status', key: 'status', width: 100, render: (v: string) => <StatusTag meta={SYNC_STATUS_META[v]} fallback={v} /> },
              { title: '行数', dataIndex: 'rows_synced', key: 'rows_synced', width: 80, render: (v: number) => <span className="font-mono">{v ?? '-'}</span> },
              { title: '游标', dataIndex: 'cursor', key: 'cursor', width: 140, ellipsis: true, render: (v: string) => <span className="font-mono text-sm">{v || '-'}</span> },
              { title: '心跳', dataIndex: 'heartbeat_at', key: 'heartbeat_at', width: 150, render: (v: string) => <span className="text-sm muted">{fmtTime(v, 'MM-DD HH:mm:ss')}</span> },
              { title: '连续失败', dataIndex: 'consecutive_failures', key: 'consecutive_failures', width: 90, render: (v: number) => v ? <span className="tag-pill error">{v} 次</span> : <span className="muted">0</span> },
              { title: '开始时间', dataIndex: 'started_at', key: 'started_at', width: 150, render: (v: string) => <span className="text-sm muted">{fmtTime(v, 'MM-DD HH:mm:ss')}</span> },
            ]}
            expandable={{
              expandedRowRender: (row: ConnectorSyncRecord) => (
                <div>
                  <div className="config-item-desc">run_id：{row.run_id || '-'} · 资产：{row.asset_id || '-'} · 结束：{fmtTime(row.finished_at, 'YYYY-MM-DD HH:mm:ss')}</div>
                  {row.error ? <div className="error-desc">{row.error}</div> : <div className="pagination-info">无错误信息</div>}
                </div>
              ),
            }}
          />
        )}
      </Drawer>

      {/* 触发加工批次 */}
      <Modal title="触发加工批次" open={createRunOpen} onOk={handleCreateRun} confirmLoading={creatingRun} onCancel={() => setCreateRunOpen(false)} okText="触发" width={560}>
        <Form form={runForm} layout="vertical">
          <Form.Item label="知识条目 / 来源" name="source_id" rules={[{ required: true, message: '请选择知识条目' }]}>
            <Select
              showSearch
              optionFilterProp="label"
              placeholder="选择要加工的已审核知识条目"
              options={items.map((i) => ({ label: i.title, value: i.id }))}
              notFoundContent={items.length ? undefined : <span className="muted">暂无已审核知识条目</span>}
            />
          </Form.Item>
          <Form.Item label="来源类型" name="source_type" initialValue="document">
            <Select options={[
              { label: '文件（document）', value: 'document' },
              { label: '同步记录（sync）', value: 'sync' },
              { label: '接口（api）', value: 'api' },
            ]} />
          </Form.Item>
          <div className="info-panel">提交后立即返回 run_id，加工在后台异步执行；可在「加工批次」列表查看步骤明细并对失败批次续跑。</div>
        </Form>
      </Modal>
    </div>
  );
}
