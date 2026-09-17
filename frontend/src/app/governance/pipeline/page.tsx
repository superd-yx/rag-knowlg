'use client';
import React, { useCallback, useEffect, useState } from 'react';
import {
  Button, Form, Input, Modal, Select, Space, Table, Tabs, Tooltip, message,
} from 'antd';
import {
  PlayCircleOutlined, ReloadOutlined, RedoOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import { governanceApi, knowledgeApi } from '@/services/api';
import { useRouter } from 'next/navigation';
import type { GovernancePipelineRun, PipelineResumeResult } from '@/types';
import { fmtTime } from '@/lib/time';
import PipelineTraceTab from '@/components/governance/PipelineTraceTab';
import ProcessingReviewTab from '../processing-review/ProcessingReviewTab';

/** 加工批次/链路追踪：PipelineRun 状态元信息 */
const PIPELINE_STATUS_META: Record<string, { label: string; tone: string }> = {
  pending: { label: '排队中', tone: 'muted' },
  running: { label: '执行中', tone: 'running' },
  success: { label: '已完成', tone: 'success' },
  failed: { label: '失败', tone: 'failed' },
  awaiting_review: { label: '待人工确认', tone: 'warning' },
  publishing: { label: '发布中', tone: 'running' },
};

/** 加工步骤中文标签（贯通解析/清洗/抽取/QA生成/校验/图谱构建/发布/完成与人工确认等，含可跳过步骤） */
const PIPELINE_STEP_LABELS: Record<string, string> = {
  parse: '解析', clean: '清洗', extract: '抽取', generate_qa: 'QA生成',
  validate: '校验', build_graph: '图谱构建', publish: '发布', done: '完成',
  manual_confirm: '人工确认', embed: '向量化', chunk: '切片', import: '导入',
};

const STEP_STATE_CLASS: Record<string, string> = {
  success: 'done', failed: 'failed', running: 'current', pending: 'pending', skipped: 'pending',
};

/** 数据类型（对应链路模板 key，GET /governance/pipeline-templates 三选一） */
const DATA_TYPE_OPTIONS = [
  { value: 'document', label: '文档全文切片向量化（document）' },
  { value: 'qa_generate', label: '智能 QA 对生成（qa_generate）' },
  { value: 'qa_import', label: '手动 QA 对导入（qa_import）' },
];

/** 来源类型中文标签（列表展示） */
const TEMPLATE_LABELS: Record<string, string> = {
  document: '文档', qa_generate: 'QA生成', qa_import: 'QA导入',
};

const StatusTag: React.FC<{ meta?: { label: string; tone: string }; fallback?: string }> = ({ meta, fallback }) => (
  <span className={`status-tag ${meta?.tone || 'muted'}`}>{meta?.label || fallback || '-'}</span>
);

/**
 * 加工流水线（信息架构重构 C1）
 *
 * 三 Tab（runs / review / trace）：
 * - 加工批次（runs）：触发加工批次（含 数据类型选择）→ 批次列表 → 步骤轨道 → 失败续跑（保持同一 run_id）
 * - 加工确认（review）：复用 /governance/processing-review（统一人工确认队列）
 * - 治理链路追踪（trace）：PipelineRun 列表 + 动态链路流程图 + 节点下钻
 * 旧链接 /governance/processing-review 已重定向到 ?tab=review。
 */
export default function GovernancePipelinePage() {
  const router = useRouter();
  const [activeTab, setActiveTab] = useState<'runs' | 'review' | 'trace'>('runs');

  // 加工批次
  const [runs, setRuns] = useState<GovernancePipelineRun[]>([]);
  const [runsLoading, setRunsLoading] = useState(false);
  const [items, setItems] = useState<Array<{ id: string; title: string }>>([]);
  const [createRunOpen, setCreateRunOpen] = useState(false);
  const [creatingRun, setCreatingRun] = useState(false);
  const [runForm] = Form.useForm();
  const [resumingId, setResumingId] = useState<string | null>(null);
  const [runDetails, setRunDetails] = useState<Record<string, GovernancePipelineRun>>({});
  const [expandedKeys, setExpandedKeys] = useState<string[]>([]);
  // 治理整改 Task 8：加工批次搜索/状态筛选（透传后端 keyword/status）
  const [runKeyword, setRunKeyword] = useState('');
  const [runStatus, setRunStatus] = useState('');

  const loadRuns = useCallback(async () => {
    setRunsLoading(true);
    try {
      const res = await governanceApi.listPipelineRuns({
        page: 1, page_size: 20,
        keyword: runKeyword.trim() ? runKeyword.trim() : undefined,
        status: runStatus || undefined,
      });
      setRuns(res.data?.data?.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加工批次列表加载失败');
      setRuns([]);
    } finally {
      setRunsLoading(false);
    }
  }, [runKeyword, runStatus]);

  const loadItems = useCallback(async () => {
    try {
      const res = await knowledgeApi.listItems({ page_size: 100, status: 'approved' });
      setItems(res.data?.data?.items || []);
    } catch {
      // 知识条目下拉为辅助输入，失败不阻塞页面
      setItems([]);
    }
  }, []);

  useEffect(() => {
    // 从 URL 读取 ?tab= 定位（runs / review / trace），默认 runs
    const tab = new URLSearchParams(window.location.search).get('tab');
    if (tab === 'review' || tab === 'trace') setActiveTab(tab);
  }, []);

  useEffect(() => {
    if (activeTab === 'runs') {
      loadRuns();
      loadItems();
    }
  }, [activeTab, loadRuns, loadItems]);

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
    const failedSteps = steps.filter((s) => s.status === 'failed' && s.error);
    return (
      <>
        <div className="step-track">
          {steps.length === 0 ? (
            <div className="pagination-info">该批次暂无步骤明细（可能仍在排队或尚未落 CleanTask 记录）。</div>
          ) : (
            steps.map((s, i) => {
              const state = STEP_STATE_CLASS[s.status] || 'pending';
              const isManualConfirm = s.task_type === 'manual_confirm';
              return (
                <div key={`${s.task_type}-${i}`} className={`step-track-node ${state}`}>
                  <span className="step-dot">{state === 'done' ? '✓' : state === 'failed' ? '!' : i + 1}</span>
                  <span className="step-node-label">
                    {isManualConfirm ? (
                      <a
                        onClick={(e) => { e.stopPropagation(); router.push(`/governance/pipeline?tab=review&run=${encodeURIComponent(detail?.run_id || '')}`); }}
                        style={{ cursor: 'pointer', color: 'var(--accent-primary, #1677ff)' }}
                        title="前往加工确认"
                      >
                        {PIPELINE_STEP_LABELS[s.task_type] || s.task_type}（点击确认）
                      </a>
                    ) : (
                      PIPELINE_STEP_LABELS[s.task_type] || s.task_type
                    )}
                    {s.status === 'skipped' ? '（跳过）' : ''}
                    {s.duration_ms != null ? ` · ${s.duration_ms}ms` : ''}
                  </span>
                  {i < steps.length - 1 && <span className="step-connector" />}
                </div>
              );
            })
          )}
        </div>
        {detail?.status === 'failed' && detail?.error && (
          <div style={{ marginTop: 8, color: 'var(--status-error, #B91C1C)', fontSize: 12 }}>
            批次失败原因：{detail.error}
          </div>
        )}
        {failedSteps.length > 0 && (
          <div style={{ marginTop: 4, color: 'var(--status-error, #B91C1C)', fontSize: 12 }}>
            失败步骤：{failedSteps.map((s) => `${PIPELINE_STEP_LABELS[s.task_type] || s.task_type}（${s.error}）`).join('；')}
          </div>
        )}
      </>
    );
  };

  const renderRunsTab = () => (
    <div className="config-stack">
      <div className="card-toolbar">
        <span className="page-subtitle">触发一次加工（按数据类型确定链路模板）→ 查看步骤明细 → 失败批次可从失败步骤续跑（保持同一 run_id）</span>
        <Space>
          <Input
            allowClear
            placeholder="Run ID / 来源"
            value={runKeyword}
            onChange={(e) => setRunKeyword(e.target.value)}
            onPressEnter={loadRuns}
            style={{ width: 220 }}
          />
          <Select
            allowClear
            placeholder="状态"
            value={runStatus || undefined}
            onChange={(v) => setRunStatus(v || '')}
            style={{ width: 140 }}
            options={Object.entries(PIPELINE_STATUS_META).map(([v, m]) => ({ value: v, label: m.label }))}
          />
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
            expandable={{ expandedRowKeys: expandedKeys, onExpand, expandedRowRender: (record: GovernancePipelineRun) => renderStepTrack(runDetails[record.run_id]) }}
            locale={{ emptyText: <div className="empty-state-v2"><div className="empty-desc">暂无加工批次，点击右上「触发加工批次」创建</div></div> }}
            columns={[
              { title: 'Run ID', dataIndex: 'run_id', key: 'run_id', render: (v: string) => <span className="font-mono text-sm">{v}</span> },
              { title: '来源', key: 'source', render: (_: any, row: GovernancePipelineRun) => <span>{row.source_title || row.source_id}</span> },
              {
                title: '数据类型', key: 'template', width: 120,
                render: (_: any, row: GovernancePipelineRun) => {
                  const key = row.pipeline_template || row.source_type || '';
                  return <span className="tag-pill default">{TEMPLATE_LABELS[key] || key || '-'}</span>;
                },
              },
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
          <Form.Item label="数据类型" name="source_type" initialValue="document" rules={[{ required: true, message: '请选择数据类型' }]}>
            <Select options={DATA_TYPE_OPTIONS} />
          </Form.Item>
          <div className="info-panel">提交后立即返回 run_id，加工在后台异步执行；不同类型对应不同链路模板（路口见「治理链路追踪」Tab）。</div>
        </Form>
      </Modal>
    </div>
  );

  return (
    <div>
      <div className="settings-page-header">
        <div>
          <h1 className="page-title">加工流水线</h1>
          <div className="page-subtitle">触发加工批次（按数据类型选链路模板）· 加工确认（统一人工队列）· 治理链路追踪（≤30 秒定位失败/低质量节点）</div>
        </div>
      </div>

      <Tabs
        activeKey={activeTab}
        onChange={(k) => setActiveTab(k as 'runs' | 'review' | 'trace')}
        items={[
          { key: 'runs', label: '加工批次', children: renderRunsTab() },
          { key: 'review', label: '加工确认', children: <ProcessingReviewTab /> },
          { key: 'trace', label: '治理链路追踪', children: <PipelineTraceTab /> },
        ]}
      />
    </div>
  );
}