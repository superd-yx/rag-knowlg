'use client';
import React, { useEffect, useState } from 'react';
import { Form, Input, InputNumber, Button, message, Row, Col, Select, Switch, Tag } from 'antd';
import {
  SettingOutlined, ClearOutlined, BugOutlined, FileTextOutlined,
  HomeOutlined, HolderOutlined, DeleteOutlined, LockOutlined,
} from '@ant-design/icons';
import { opsApi, adminApi } from '@/services/api';
import { useAuthStore } from '@/stores';
import PromptConfigForm from './PromptConfigForm';

// 仅 admin / super_admin 可配置（与后端写端点权限一致）
function useCanConfig(): boolean {
  const authUser = useAuthStore((s) => s.user);
  return authUser?.role === 'super_admin' || authUser?.role === 'admin';
}

export default function ConfigPage() {
  const [activeKey, setActiveKey] = useState('home');
  const items = [
    { key: 'home', label: '首页配置', title: '首页热门问题配置', icon: <HomeOutlined />, panel: <HomePageConfigBlock /> },
    { key: 'monitoring', label: '监控配置', title: '监控告警阈值', icon: <SettingOutlined />, panel: <MonitoringConfigForm /> },
    { key: 'pipeline', label: '流水线配置', title: '部署与流水线', icon: <ClearOutlined />, panel: <PipelineConfigForm /> },
    { key: 'tests', label: '测试配置', title: '自动化测试参数', icon: <BugOutlined />, panel: <TestConfigForm /> },
    { key: 'prompts', label: 'Prompt 模板', title: 'Prompt 模板库', icon: <FileTextOutlined />, panel: <PromptConfigForm /> },
    { key: 'list', label: '配置列表', title: '配置项一览', icon: <SettingOutlined />, panel: <ConfigListBlock /> },
  ];
  const current = items.find((i) => i.key === activeKey)!;
  return (
    <div className="config-settings">
      <div className="config-nav">
        {items.map((i) => (
          <div key={i.key} className={`config-nav-item${i.key === activeKey ? ' active' : ''}`} onClick={() => setActiveKey(i.key)}>
            <span className="config-nav-title">{i.label}</span>
          </div>
        ))}
      </div>
      <div className="config-panel">
        <div className="config-card">
          <div className="config-card-title">{current.icon}{current.title}</div>
          {current.panel}
        </div>
      </div>
    </div>
  );
}

// 首页热门问题配置（手动 / 自动双模式，接入 /admin/chat-config/hot-questions）
function HomePageConfigBlock() {
  const [mode, setMode] = useState<'manual' | 'auto'>('manual');
  const [rows, setRows] = useState<{ id: string; question: string; category?: string }[]>([]);
  const [autoRows, setAutoRows] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [refreshingList, setRefreshingList] = useState(false);
  // 自动模式附加参数（本地配置持久化，随策略一并保存）
  const [autoParam, setAutoParam] = useState(() => {
    try {
      const saved = JSON.parse(localStorage.getItem('rag_ops_hot_auto_param') || 'null');
      return saved && typeof saved === 'object'
        ? { source: '对话记录', frequency: '每 6 小时', maxCount: 6, exclude: [] as string[], ...saved }
        : { source: '对话记录', frequency: '每 6 小时', maxCount: 6, exclude: ['测试', '临时'] as string[] };
    } catch {
      return { source: '对话记录', frequency: '每 6 小时', maxCount: 6, exclude: ['测试', '临时'] as string[] };
    }
  });
  // 自动参数变更时持久化，保证最大数量/排除关键词等刷新后仍生效
  useEffect(() => {
    localStorage.setItem('rag_ops_hot_auto_param', JSON.stringify(autoParam));
  }, [autoParam]);

  // 按「最大数量 + 排除关键词」过滤出最终展示的自动列表
  const displayAutoRows = (autoRows || [])
    .filter((a: any) => !((autoParam.exclude || []).some((k) => k && (String(a.question || '')).includes(k))))
    .slice(0, Math.max(0, autoParam.maxCount));

  const loadConfig = async () => {
    setLoading(true);
    try {
      const res = await adminApi.getHotQuestionsConfig();
      const data = res.data?.data || {};
      setMode(data.strategy === 'auto' ? 'auto' : 'manual');
      setRows((data.manual || []).map((m: any) => ({
        id: m.id, question: m.question || '', category: m.category || '',
      })));
      setAutoRows(data.auto || []);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载热门问题配置失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { loadConfig(); }, []);

  const saveConfig = async () => {
    setSaving(true);
    try {
      await adminApi.updateHotQuestionsConfig({
        strategy: mode,
        manual_questions: rows.map((r) => ({ question: r.question, category: r.category || undefined })),
        count: autoParam.maxCount,
      });
      message.success('首页配置已保存');
      loadConfig();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  // 立即生效：不受更新频率限制，直接重新统计并实时更新到首页
  const handleApplyNow = async () => {
    setRefreshing(true);
    try {
      // 携带展示数量，让首页自动列表立即按配置条数生效
      const res = await adminApi.refreshAutoHotQuestions({ count: autoParam.maxCount });
      message.success(res?.data?.data?.task_id ? `已立即生效，首页热门问题将实时更新为 ${autoParam.maxCount} 条` : '已触发立即生效');
      loadConfig();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '立即生效失败');
    } finally {
      setRefreshing(false);
    }
  };

  // 刷新列表：按当前「最大数量 + 排除关键词」设置重新加载并展示热门问题列表
  const handleRefreshList = async () => {
    setRefreshingList(true);
    try {
      await loadConfig();
      message.success(`已刷新热门问题列表，展示最热门 ${Math.max(0, autoParam.maxCount)} 条`);
    } catch {
      // loadConfig 内部已提示
    } finally {
      setRefreshingList(false);
    }
  };

  const updateRow = (id: string, patch: Partial<{ question: string; category?: string }>) => {
    setRows((prev) => prev.map((r) => (r.id === id ? { ...r, ...patch } : r)));
  };

  const removeRow = (id: string) => {
    setRows((prev) => prev.filter((r) => r.id !== id));
  };

  const addRow = () => {
    setRows((prev) => [...prev, { id: `new-${Date.now()}`, question: '', category: '' }]);
  };

  return (
    <div>
      {/* 模式切换 + 保存 */}
      <div className="hq-mode-row">
        <div className="hq-mode-switch">
          <button
            type="button"
            className={`hq-mode-btn${mode === 'manual' ? ' active' : ''}`}
            onClick={() => setMode('manual')}
          >手动模式</button>
          <button
            type="button"
            className={`hq-mode-btn${mode === 'auto' ? ' active' : ''}`}
            onClick={() => setMode('auto')}
          >自动模式</button>
        </div>
        <Button type="primary" size="small" loading={saving} onClick={saveConfig}>保存</Button>
        {mode === 'manual' && <Button size="small" loading={loading} onClick={loadConfig}>刷新</Button>}
      </div>

      {mode === 'manual' ? (
        <div>
          {rows.map((r) => (
            <div className="hq-row" style={{ gridTemplateColumns: '28px 1fr 200px 28px' }} key={r.id}>
              <span className="hq-drag"><HolderOutlined /></span>
              <Input
                value={r.question}
                placeholder="输入热门问题"
                onChange={(e) => updateRow(r.id, { question: e.target.value })}
              />
              <Input
                value={r.category}
                placeholder="分类（可选）"
                onChange={(e) => updateRow(r.id, { category: e.target.value })}
              />
              <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => removeRow(r.id)} />
            </div>
          ))}
          <Button type="dashed" block icon={<DeleteOutlined />} onClick={addRow} style={{ marginTop: 8 }}>
            添加热门问题
          </Button>
        </div>
      ) : (
        <div>
          {/* 第一行：数据源 / 更新频率 / 最大数量 */}
          <div className="hq-auto-hint" style={{ marginBottom: 8 }}>
            <span>数据源</span>
            <Select
              style={{ width: 140 }}
              placeholder="选择数据源"
              value={autoParam.source}
              onChange={(v) => setAutoParam((p) => ({ ...p, source: v }))}
              options={[
                { value: '对话记录', label: '对话记录' },
                { value: '搜索记录', label: '搜索记录' },
                { value: '未命中问题', label: '未命中问题' },
              ]}
            />
            <span>更新频率</span>
            <Select
              style={{ width: 130 }}
              value={autoParam.frequency}
              onChange={(v) => setAutoParam((p) => ({ ...p, frequency: v }))}
              options={[
                { value: '每 6 小时', label: '每 6 小时' },
                { value: '每 12 小时', label: '每 12 小时' },
                { value: '每天', label: '每天' },
              ]}
            />
            <span>最大数量</span>
            <InputNumber min={3} max={12} value={autoParam.maxCount} onChange={(v) => setAutoParam((p) => ({ ...p, maxCount: v ?? 6 }))} />
          </div>
          {/* 第二行（下一行）：排除关键词 + 操作按钮 */}
          <div className="hq-auto-hint" style={{ marginBottom: 12 }}>
            <span>排除关键词</span>
            <Select
              mode="tags"
              style={{ minWidth: 260, flex: 1 }}
              placeholder="输入关键词后回车可新增"
              value={autoParam.exclude}
              onChange={(v) => setAutoParam((p) => ({ ...p, exclude: (v || []).map(String) }))}
              tokenSeparators={[',', '，']}
            />
            <button className="btn-ghost" onClick={handleRefreshList} disabled={refreshingList}>
              <SettingOutlined /> {refreshingList ? '刷新中…' : '刷新列表'}
            </button>
            <button className="btn-ghost" onClick={handleApplyNow} disabled={refreshing}>
              {refreshing ? '生效中…' : '立即生效'}
            </button>
          </div>

          {/* 自动统计列表（按最大数量 + 排除关键词过滤展示） */}
          <div style={{ marginTop: 8 }}>
            {displayAutoRows.length === 0 ? (
              <div className="hq-auto-hint" style={{ color: 'var(--text-tertiary, #8e8e9e)' }}>
                {autoRows.length === 0 ? '暂无自动统计结果，点击「立即生效」按近 7 天对话频次生成' : '当前设置下无匹配的热门问题，请调整最大数量或排除关键词'}
              </div>
            ) : (
              displayAutoRows.map((a, idx) => (
                <div className="hq-preview-card" key={a.id || idx}>
                  <span className="hq-preview-idx">{idx + 1}</span>
                  <span className="hq-preview-title">{a.question}</span>
                  <span className="tag tag-default" style={{ marginLeft: 'auto' }}>提问 {a.ask_count ?? 0} 次</span>
                </div>
              ))
            )}
            <div className="hq-auto-hint" style={{ marginTop: 8, color: 'var(--text-tertiary, #8e8e9e)' }}>
              点击「刷新列表」按当前设置重新加载；点击「立即生效」不受更新频率限制，直接将最新热门问题实时更新到首页。
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

// 非管理员只读提示
function ReadonlyHint({ visible }: { visible: boolean }) {
  if (!visible) return null;
  return (
    <div className="hq-auto-hint" style={{ marginBottom: 12, color: 'var(--text-tertiary, #8e8e9e)' }}>
      <LockOutlined /> 当前账号只读，配置仅管理员（admin / super_admin）可修改
    </div>
  );
}

function MonitoringConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const isAdmin = useCanConfig();

  useEffect(() => {
    opsApi.getMonitoringConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载监控配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updateMonitoringConfig(values);
      message.success('监控配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  const onTestAlert = async () => {
    try {
      await opsApi.testAlert();
      message.success('测试告警已触发');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '触发失败');
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <ReadonlyHint visible={!isAdmin} />
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="HighTTFT 阈值（秒）" name="ttft_threshold_sec">
            <InputNumber min={1} max={60} step={0.5} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="HighErrorRate 阈值（0~1）" name="error_rate_threshold">
            <InputNumber min={0} max={1} step={0.01} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="LowCacheHitRate 阈值（0~1）" name="cache_hit_rate_threshold">
            <InputNumber min={0} max={1} step={0.01} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="CeleryTaskBacklog 阈值" name="celery_backlog_threshold">
            <InputNumber min={1} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="HighDBConnections 阈值" name="db_connections_threshold">
            <InputNumber min={1} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="采集间隔（秒）" name="collect_interval_sec">
            <InputNumber min={10} max={3600} style={{ width: '100%' }} disabled={!isAdmin} />
          </Form.Item>
        </Col>
      </Row>
      <Button type="primary" onClick={onSave} loading={loading} disabled={!isAdmin}>保存</Button>
      <Button style={{ marginLeft: 8 }} onClick={onTestAlert} disabled={!isAdmin}>测试告警</Button>
    </Form>
  );
}

function PipelineConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const isAdmin = useCanConfig();

  useEffect(() => {
    opsApi.getPipelineConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载流水线配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updatePipelineConfig(values);
      message.success('流水线配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <ReadonlyHint visible={!isAdmin} />
      <Form.Item label="Docker Registry 地址" name="docker_registry">
        <Input placeholder="如 registry.example.com/rag" disabled={!isAdmin} />
      </Form.Item>
      <Form.Item label="部署目标 SSH 主机" name="deploy_ssh_host">
        <Input placeholder="如 prod-server.example.com" disabled={!isAdmin} />
      </Form.Item>
      <Form.Item label="部署 SSH 用户" name="deploy_ssh_user">
        <Input placeholder="如 deploy" disabled={!isAdmin} />
      </Form.Item>
      <Form.Item label="环境变量（JSON）" name="env_vars">
        <Input.TextArea rows={4} placeholder='{"KEY":"value"}' disabled={!isAdmin} />
      </Form.Item>
      <Button type="primary" onClick={onSave} loading={loading} disabled={!isAdmin}>保存</Button>
    </Form>
  );
}

function TestConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const isAdmin = useCanConfig();

  useEffect(() => {
    opsApi.getTestConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载测试配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updateTestConfig(values);
      message.success('测试配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <ReadonlyHint visible={!isAdmin} />
      <Form.Item label="测试范围（逗号分隔：backend,frontend）" name="scope">
        <Input placeholder="backend,frontend" disabled={!isAdmin} />
      </Form.Item>
      <Form.Item label="并发数" name="concurrency">
        <InputNumber min={1} max={10} style={{ width: '100%' }} disabled={!isAdmin} />
      </Form.Item>
      <Form.Item label="超时（秒）" name="timeout">
        <InputNumber min={60} max={3600} style={{ width: '100%' }} disabled={!isAdmin} />
      </Form.Item>
      <Button type="primary" onClick={onSave} loading={loading} disabled={!isAdmin}>保存</Button>
    </Form>
  );
}

// 配置项一览（B 批：聚合 /ops/config/list）
function ConfigListBlock() {
  const [items, setItems] = useState<any[]>([]);
  const [stats, setStats] = useState<any>({});
  const [loading, setLoading] = useState(false);
  const [category, setCategory] = useState<string | undefined>(undefined);

  const load = async () => {
    setLoading(true);
    try {
      const res = await opsApi.getConfigList(category ? { category } : undefined);
      const data = res.data?.data || {};
      setItems(data.items || []);
      setStats(data.stats || {});
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载配置列表失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, [category]);

  const categoryOptions = [
    { label: '全部', value: '' },
    { label: '监控配置', value: 'monitoring' },
    { label: '流水线配置', value: 'pipeline' },
    { label: '测试配置', value: 'tests' },
    { label: '备份配置', value: 'backup' },
  ];

  return (
    <div>
      <div className="stat-row" style={{ marginBottom: 16 }}>
        <div className="stat-card-block">
          <div className="stat-block-label">配置项总数</div>
          <div className="stat-block-value">{stats.monitoring?.count + stats.pipeline?.count + stats.tests?.count + stats.backup?.count || items.length}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label">监控配置</div>
          <div className="stat-block-value">{stats.monitoring?.count ?? 0}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label">流水线配置</div>
          <div className="stat-block-value">{stats.pipeline?.count ?? 0}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label">测试/备份配置</div>
          <div className="stat-block-value">{(stats.tests?.count ?? 0) + (stats.backup?.count ?? 0)}</div>
        </div>
      </div>

      <div className="panel-toolbar" style={{ marginBottom: 12 }}>
        <div className="panel-toolbar-left">
          <select
            className="page-size-select"
            value={category || ''}
            onChange={(e) => setCategory(e.target.value || undefined)}
            style={{ height: 30 }}
          >
            {categoryOptions.map((o) => (
              <option key={o.value} value={o.value}>{o.label}</option>
            ))}
          </select>
        </div>
        <div className="panel-toolbar-right">
          <Button size="small" icon={<SettingOutlined />} loading={loading} onClick={load}>刷新</Button>
        </div>
      </div>

      <div style={{ overflowX: 'auto' }}>
        <table className="data-table">
          <thead>
            <tr>
              <th>配置项</th>
              <th>分类</th>
              <th>作用域</th>
              <th>当前值</th>
              <th>修改人</th>
              <th>修改时间</th>
            </tr>
          </thead>
          <tbody>
            {items.length === 0 ? (
              <tr><td colSpan={6} style={{ textAlign: 'center', color: 'var(--text-tertiary, #8e8e9e)', padding: 32 }}>暂无配置记录</td></tr>
            ) : items.map((it) => (
              <tr key={it.id}>
                <td className="font-medium">{it.key}</td>
                <td><span className="tag tag-default">{it.category_label}</span></td>
                <td>
                  {it.scope === 'tenant' ? (
                    <Tag color="blue">租户自定义</Tag>
                  ) : (
                    <Tag>全局默认</Tag>
                  )}
                </td>
                <td className="font-mono text-sm" style={{ maxWidth: 320 }}>
                  {typeof it.value === 'object' ? JSON.stringify(it.value) : String(it.value ?? '-')}
                </td>
                <td>{it.updated_by}</td>
                <td className="font-mono text-sm">{it.updated_at ? new Date(it.updated_at).toLocaleString('zh-CN', { hour12: false }) : '-'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
