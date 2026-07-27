'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Row, Col, Table, Tag, Button, Modal, message, Space, Input, Select,
  Drawer, Form, Switch, Tooltip, Statistic, Upload, Alert, Popconfirm, Typography,
} from 'antd';
import {
  ReloadOutlined, PlusOutlined, EditOutlined, DeleteOutlined, DownloadOutlined,
  UploadOutlined, PlayCircleOutlined, ExclamationCircleOutlined, SearchOutlined,
  ExportOutlined,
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

export default function TestCaseTab() {
  const [cases, setCases] = useState<TestCase[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);

  // 统计
  const [stats, setStats] = useState<{ total: number; auto: number; active: number; byType: Record<string, number> }>(
    { total: 0, auto: 0, active: 0, byType: {} }
  );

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
      items.forEach((it) => {
        byType[it.type] = (byType[it.type] || 0) + 1;
      });
      setStats({
        total: statRes.data.data.total || items.length,
        auto: items.filter((it) => it.auto).length,
        active: items.filter((it) => it.status === 'active').length,
        byType,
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
      render: (a: boolean) => a ? <Tag color="green">是</Tag> : <Tag>否</Tag>,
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

  return (
    <>
      {/* 顶部统计 */}
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card><Statistic title="用例总数" value={stats.total} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="自动化用例" value={stats.auto} valueStyle={{ color: '#52c41a' }} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="启用用例" value={stats.active} valueStyle={{ color: '#1890ff' }} /></Card>
        </Col>
        <Col span={6}>
          <Card>
            <div style={{ fontSize: 14, color: '#8c8c8c', marginBottom: 8 }}>按类型分布</div>
            <Space size={[4, 4]} wrap>
              {Object.entries(stats.byType).map(([t, n]) => {
                const info = TYPE_LABEL[t] || { text: t, color: 'default' };
                return <Tag key={t} color={info.color}>{info.text}: {n}</Tag>;
              })}
              {Object.keys(stats.byType).length === 0 && <Text type="secondary">暂无</Text>}
            </Space>
          </Card>
        </Col>
      </Row>

      <Card
        title="测试用例管理"
        size="small"
        extra={
          <Space wrap>
            <Button icon={<ReloadOutlined />} onClick={fetchCases} loading={loading}>刷新</Button>
            <Button icon={<PlusOutlined />} type="primary" onClick={openCreate}>新建用例</Button>
            <Button icon={<UploadOutlined />} onClick={() => setImportOpen(true)}>导入</Button>
            <Button icon={<DownloadOutlined />} onClick={() => handleExport('json')}>导出 JSON</Button>
            <Button icon={<ExportOutlined />} onClick={() => handleExport('csv')}>导出 CSV</Button>
          </Space>
        }
      >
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
          <Col flex="auto">
            <Input
              placeholder="关键词（名称/描述）" allowClear
              prefix={<SearchOutlined />}
              value={filters.keyword} onChange={(e) => setFilters({ ...filters, keyword: e.target.value || undefined })}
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
    </>
  );
}
