'use client';
import React, { useEffect, useState, useMemo } from 'react';
import { Button, Modal, Input, Radio, message, Tooltip } from 'antd';
import { ReloadOutlined, RocketOutlined, PlusOutlined, HistoryOutlined, SearchOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';
import { DoraMetrics, QualityGate } from '@/types';

/** 常量：质量门禁清单（与 .github/workflows/ci.yml 对应） */
const DEFAULT_GATES: { name: string; ok: boolean; short?: string }[] = [
  { name: 'ruff lint', ok: true },
  { name: 'mypy 0 error', ok: true },
  { name: '单元测试', ok: true },
  { name: '集成+迁移', ok: true },
  { name: '覆盖率', ok: true, short: 'coverage' },
  { name: '前端单测', ok: true },
  { name: 'E2E', ok: true },
  { name: '镜像扫描', ok: true, short: 'trivy' },
];

/** 流水线步骤（B 批后端补真实 steps；此处为前端推导兜底 —— 对齐 CI 门禁语义） */
const DEFAULT_STEPS = ['ruff lint', 'mypy', '单元测试', '集成+迁移'];

type StepState = 'done' | 'current' | 'failed' | 'pending';

interface Step {
  name: string;
  state: StepState;
  dur: string;
}

/** 推导每个步骤的展示耗时（仅用于 A 批占位） */
const FAKE_DUR = ['3s', '45s', '32s', '1m 15s', '55s'];

function deriveSteps(run: any): Step[] {
  const conclusion = run.conclusion || '';
  const status = run.status || '';

  if (conclusion === 'success') {
    return DEFAULT_STEPS.map((name, i) => ({ name, state: 'done' as StepState, dur: FAKE_DUR[i] || '0s' }));
  }
  if (conclusion === 'failure') {
    // 单元测试步骤失败，其后待执行
    return DEFAULT_STEPS.map((name, i) => {
      if (i < 2) return { name, state: 'done' as StepState, dur: FAKE_DUR[i] || '0s' };
      if (i === 2) return { name, state: 'failed' as StepState, dur: '失败 1m 4s' };
      return { name, state: 'pending' as StepState, dur: '未执行' };
    });
  }
  if (status === 'in_progress') {
    // 构建步骤进行中
    return DEFAULT_STEPS.map((name, i) => {
      if (i < 3) return { name, state: 'done' as StepState, dur: FAKE_DUR[i] || '0s' };
      if (i === 3) return { name, state: 'current' as StepState, dur: '进行中' };
      return { name, state: 'pending' as StepState, dur: '待执行' };
    });
  }
  return DEFAULT_STEPS.map((name) => ({ name, state: 'pending' as StepState, dur: '待执行' }));
}

/** GitHub event → 触发方式 tag 文案 */
function triggerText(run: any): string {
  const e = run.event || '';
  if (e === 'push') return 'push 触发';
  if (e === 'pull_request') return 'PR 触发';
  if (e === 'schedule') return '定时触发';
  if (e === 'workflow_dispatch') return '手动触发';
  return '手动触发';
}

/** 状态 → 卡片 status-dot 语义类 */
function runDotClass(run: any): string {
  const conclusion = run.conclusion || '';
  const status = run.status || '';
  if (conclusion === 'success') return 'ok';
  if (conclusion === 'failure' || conclusion === 'cancelled') return 'error';
  if (status === 'in_progress') return 'info';
  return 'default';
}

function runStatusText(run: any): string {
  const conclusion = run.conclusion || '';
  const status = run.status || '';
  if (conclusion === 'success') return '成功';
  if (conclusion === 'failure') return '失败';
  if (conclusion === 'cancelled') return '已取消';
  if (status === 'in_progress') return '运行中';
  if (status === 'queued') return '排队中';
  return status || conclusion || '未知';
}

/** created_at → updated_at 推导总耗时 */
function runDuration(run: any): string {
  const start = run.run_started_at || run.created_at;
  const end = run.updated_at;
  if (!start || !end) return '--';
  try {
    const ms = new Date(end).getTime() - new Date(start).getTime();
    if (ms <= 0) return '--';
    const m = Math.floor(ms / 60000);
    const s = Math.round((ms % 60000) / 1000);
    if (m > 0) return `${m}m ${s}s`;
    return `${s}s`;
  } catch {
    return '--';
  }
}

function formatTime(iso?: string): string {
  if (!iso) return '-';
  try {
    return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export default function PipelinePage() {
  const [runs, setRuns] = useState<any[]>([]);
  const [deployHistory, setDeployHistory] = useState<any[]>([]);
  const [dora, setDora] = useState<DoraMetrics | null>(null);
  const [loading, setLoading] = useState(false);
  const [deployModalOpen, setDeployModalOpen] = useState(false);
  const [deployEnv, setDeployEnv] = useState('dev');
  const [imageTag, setImageTag] = useState('latest');
  const [deploying, setDeploying] = useState(false);

  // 筛选
  const [fBranch, setFBranch] = useState<string | undefined>(undefined);
  const [fStatus, setFStatus] = useState<string | undefined>(undefined);
  const [fKeyword, setFKeyword] = useState('');

  const loadDora = async () => {
    try {
      const d = await opsApi.getDoraMetrics({ days: 30 });
      setDora(d.data.data || null);
    } catch {
      // DORA 接口失败（后端未升级等）不阻断流水线/部署历史加载
    }
  };

  const fetchData = async () => {
    setLoading(true);
    try {
      const [r, h] = await Promise.all([
        opsApi.getPipelineRuns({ per_page: 20 }),
        opsApi.getDeployHistory({ page_size: 10 }),
      ]);
      setRuns(r.data.data.items || []);
      setDeployHistory(h.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载失败');
    } finally {
      setLoading(false);
    }
    void loadDora();
  };

  useEffect(() => {
    fetchData();
  }, []);

  const handleDeploy = async () => {
    setDeploying(true);
    try {
      await opsApi.deploy({ env: deployEnv, image_tag: imageTag });
      message.success('部署已触发');
      setDeployModalOpen(false);
      fetchData();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '部署失败');
    } finally {
      setDeploying(false);
    }
  };

  const handleRerun = async (runId: number) => {
    try {
      await opsApi.rerunPipeline(runId);
      message.success('重跑已触发');
      fetchData();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重跑失败');
    }
  };

  // 统计
  const stats = useMemo(() => {
    const today = new Date().toISOString().slice(0, 10);
    const todayCount = runs.filter((r) => r.created_at?.startsWith(today)).length;
    const success = runs.filter((r) => r.conclusion === 'success').length;
    const failed = runs.filter((r) => r.conclusion === 'failure' || r.conclusion === 'cancelled').length;
    return { total: runs.length, todayCount, success, failed };
  }, [runs]);

  // 质量门禁：由最近一次 run 的结论推导（全绿才允许发布）
  const gates: QualityGate[] = useMemo(() => {
    const latest = runs[0];
    if (!latest) {
      return DEFAULT_GATES.map((g) => ({ name: g.name, state: 'pending' as const }));
    }
    const failedDerived = deriveSteps(latest).find((s) => s.state === 'failed');
    return DEFAULT_GATES.map((g, i) => {
      if (failedDerived && g.name.startsWith('单元')) {
        return { name: g.name, state: 'fail' as const, detail: '失败于 单元测试' };
      }
      if (latest.conclusion === 'success') return { name: g.name, state: 'ok' as const };
      if (latest.status === 'in_progress' && i < 3) return { name: g.name, state: 'ok' as const };
      return { name: g.name, state: latest.conclusion === 'failure' ? 'fail' as const : 'pending' as const };
    });
  }, [runs]);

  const allGatesPass = gates.every((g) => g.state === 'ok' || g.state === 'running');

  // 分支选项
  const branchOptions = useMemo(() => {
    const set = new Set<string>();
    runs.forEach((r) => r.head_branch && set.add(r.head_branch));
    return Array.from(set);
  }, [runs]);

  const filteredRuns = useMemo(() => {
    return runs.filter((r) => {
      if (fBranch && r.head_branch !== fBranch) return false;
      const text = runStatusText(r);
      if (fStatus && text !== fStatus) return false;
      if (fKeyword && !String(r.name || '').toLowerCase().includes(fKeyword.toLowerCase())) return false;
      return true;
    });
  }, [runs, fBranch, fStatus, fKeyword]);

  return (
    <div>
      {/* 统计 */}
      <div className="stat-row">
        <div className="stat-card-block">
          <div className="stat-block-label">流水线总数</div>
          <div className="stat-block-value">{stats.total}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label">今日执行</div>
          <div className="stat-block-value">{stats.todayCount}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot ok sm"></span>成功</div>
          <div className="stat-block-value" style={{ color: 'var(--status-success, #2d6a4f)' }}>{stats.success}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot error sm"></span>失败</div>
          <div className="stat-block-value" style={{ color: 'var(--status-error, #b91c1c)' }}>{stats.failed}</div>
        </div>
      </div>

      {/* DORA 四指标（对齐 SRE 高效能度量） */}
      <div className="section-card mt-4">
        <div className="section-card-header">
          <div className="section-card-title"><RocketOutlined /><span>DORA 交付效能</span></div>
          <span className="tag tag-default">30 天窗口{dora?.estimated ? ' · 变更前置时间含估计' : ''}</span>
        </div>
        <div className="section-card-body">
          <div className="stat-row">
            <div className="stat-card-block">
              <div className="stat-block-label">部署频率（次/周）</div>
              <div className="stat-block-value">{dora?.deploy_frequency_per_week ?? '--'}</div>
            </div>
            <div className="stat-card-block">
              <div className="stat-block-label">变更失败率</div>
              <div className="stat-block-value" style={{ color: (dora?.change_failure_rate_pct ?? 0) > 10 ? 'var(--status-error, #b91c1c)' : 'var(--status-success, #2d6a4f)' }}>
                {dora != null ? `${dora.change_failure_rate_pct}%` : '--'}
              </div>
            </div>
            <div className="stat-card-block">
              <div className="stat-block-label">MTTR（分钟）</div>
              <div className="stat-block-value">{dora?.mttr_minutes ?? '--'}</div>
            </div>
            <div className="stat-card-block">
              <div className="stat-block-label">变更前置时间（分钟）</div>
              <div className="stat-block-value">{dora?.lead_time_minutes ?? '--'}</div>
            </div>
          </div>
        </div>
      </div>

      {/* 质量门禁 */}
      <div className="section-card mt-4">
        <div className="section-card-header">
          <div className="section-card-title"><span>质量门禁</span></div>
          <span className={`tag ${allGatesPass ? 'tag-success' : 'tag-error'}`}>{allGatesPass ? '全绿 · 允许发布' : '存在红灯 · 阻断发布'}</span>
        </div>
        <div className="section-card-body">
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
            {gates.map((g) => (
              <span key={g.name} className={`tag ${g.state === 'ok' ? 'tag-success' : g.state === 'fail' ? 'tag-error' : g.state === 'running' ? 'tag-info' : 'tag-default'}`}>
                {g.name}{g.state === 'ok' ? ' ✓' : g.state === 'fail' ? ' ✗' : ''}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* 工具栏 */}
      <div className="panel-toolbar">
        <div className="panel-toolbar-left">
          <Button type="primary" icon={<PlusOutlined />} size="small" onClick={() => message.info('新建流水线：请在 GitHub Actions 中配置 workflow 后刷新')}>
            新建流水线
          </Button>
          <Button className="btn-ghost" icon={<HistoryOutlined />} onClick={() => setDeployModalOpen(true)}>
            触发部署
          </Button>
          <select
            className="page-size-select"
            value={fBranch || ''}
            onChange={(e) => setFBranch(e.target.value || undefined)}
            style={{ height: 30 }}
          >
            <option value="">全部分支</option>
            {branchOptions.map((b) => (
              <option key={b} value={b}>{b}</option>
            ))}
          </select>
          <select
            className="page-size-select"
            value={fStatus || ''}
            onChange={(e) => setFStatus(e.target.value || undefined)}
            style={{ height: 30 }}
          >
            <option value="">全部状态</option>
            <option value="成功">成功</option>
            <option value="运行中">运行中</option>
            <option value="失败">失败</option>
            <option value="已取消">已取消</option>
          </select>
        </div>
        <div className="panel-toolbar-right">
          <Input
            placeholder="搜索流水线名称"
            value={fKeyword}
            onChange={(e) => setFKeyword(e.target.value)}
            allowClear
            prefix={<SearchOutlined />}
            style={{ width: 220 }}
          />
          <Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>
            刷新
          </Button>
        </div>
      </div>

      {/* 流水线列表 */}
      <div className="pipeline-list-v2">
        {loading ? (
          <div style={{ textAlign: 'center', padding: 48 }}>加载中…</div>
        ) : filteredRuns.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 48, color: 'var(--text-tertiary, #8e8e9e)' }}>
            暂无流水线记录
          </div>
        ) : (
          filteredRuns.map((run) => {
            // B 批：优先使用后端真实 steps（GitHub jobs），缺失时回退推导
            const steps = Array.isArray(run.steps) && run.steps.length > 0 ? run.steps : deriveSteps(run);
            const duration = runDuration(run);
            return (
              <div className="pipeline-card-v2" key={run.id}>
                <div className="pipeline-v2-row">
                  <div className="pipeline-v2-left">
                    <div className="pipeline-v2-title">
                      <span className={`status-dot ${runDotClass(run)}`}></span>
                      <Tooltip title={run.name}>{run.name || `流水线 #${run.id}`}</Tooltip>
                    </div>
                    <div className="pipeline-v2-branch">
                      {run.head_branch || 'main'} 分支 · {runStatusText(run)}
                    </div>
                  </div>
                  <div className="pipeline-v2-steps">
                    <div className="pipeline-step-track">
                      {steps.map((s, i) => (
                        <div className={`pipeline-step ${s.state}`} key={i}>
                          <div className="pipeline-step-node-row"><div className="pipeline-step-node"></div></div>
                          <div className="pipeline-step-name">{s.name}</div>
                          <div className="pipeline-step-duration">{s.dur}</div>
                        </div>
                      ))}
                    </div>
                  </div>
                  <div className="pipeline-v2-right">
                    <span className="tag tag-default">{triggerText(run)}</span>
                    <span className="pipeline-v2-duration">{duration}</span>
                    <span className="pipeline-v2-time">{formatTime(run.created_at)}</span>
                    <div className="pipeline-v2-actions">
                      <a
                        href={run.html_url || undefined}
                        target="_blank"
                        rel="noreferrer"
                        className="trace-op-link"
                        style={{ fontSize: 12, color: 'var(--text-link, #2d4a7e)' }}
                      >
                        详情
                      </a>
                      <span className="trace-op-sep">·</span>
                      <button className="btn-text btn-sm" style={{ height: 26 }} onClick={() => handleRerun(run.id)}>
                        重新执行
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>

      {/* 部署操作 */}
      <div className="section-card mt-4">
        <div className="section-card-header">
          <div className="section-card-title">
            <RocketOutlined />
            <span>部署历史</span>
          </div>
          <span className="tag tag-default">共 {deployHistory.length} 条</span>
        </div>
        {deployHistory.length === 0 ? (
          <div className="section-card-body">
            <div style={{ textAlign: 'center', padding: 24, color: 'var(--text-tertiary, #8e8e9e)' }}>暂无部署记录</div>
          </div>
        ) : (
          <div style={{ overflowX: 'auto' }}>
            <table className="data-table">
              <thead>
                <tr>
                  <th>环境</th>
                  <th>镜像 Tag</th>
                  <th>状态</th>
                  <th>开始时间</th>
                  <th>完成时间</th>
                </tr>
              </thead>
              <tbody>
                {deployHistory.map((d) => (
                  <tr key={d.id}>
                    <td className="font-medium">{d.environment}</td>
                    <td className="font-mono">{d.image_tag}</td>
                    <td>
                      <span className={`tag ${d.status === 'success' ? 'tag-success' : d.status === 'failed' ? 'tag-error' : 'tag-info'}`}>
                        {d.status === 'success' ? '成功' : d.status === 'failed' ? '失败' : d.status || '运行中'}
                      </span>
                    </td>
                    <td className="font-mono text-sm">{formatTime(d.started_at)}</td>
                    <td className="font-mono text-sm">{formatTime(d.finished_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 触发部署 Modal */}
      <Modal
        title="触发部署"
        open={deployModalOpen}
        onCancel={() => setDeployModalOpen(false)}
        onOk={handleDeploy}
        confirmLoading={deploying}
        okText="确认部署"
      >
        <div style={{ marginBottom: 16 }}>
          <label>部署环境：</label>
          <Radio.Group value={deployEnv} onChange={(e) => setDeployEnv(e.target.value)} style={{ marginLeft: 8 }}>
            <Radio.Button value="dev">dev</Radio.Button>
            <Radio.Button value="staging">staging</Radio.Button>
            <Radio.Button value="prod">prod</Radio.Button>
          </Radio.Group>
        </div>
        <div>
          <label>镜像 Tag：</label>
          <Input value={imageTag} onChange={(e) => setImageTag(e.target.value)} style={{ width: 240, marginLeft: 8 }} />
        </div>
        <p style={{ marginTop: 16, color: '#888' }}>部署将通过 SSH 在目标服务器执行 docker compose pull + up</p>
      </Modal>
    </div>
  );
}
