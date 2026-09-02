'use client';
// 共享数据源管理弹窗：列表 / 新增 / 编辑 / 试运行 / 删除 / 成员权限。
// 供 Agent 市场与技能市场复用。成员制访问：数据源配置成员白名单后仅成员可被调用。
import React, { useState, useCallback, useEffect } from 'react';
import {
  Modal, Button, Table, Space, Tag, Form, Input, message, Select, Alert,
  Typography, Empty, Row, Col,
} from 'antd';
import {
  PlusOutlined, PlayCircleOutlined, DeleteOutlined,
  DatabaseOutlined, TeamOutlined,
} from '@ant-design/icons';
import TextArea from 'antd/es/input/TextArea';
import { agentApi } from '@/services/api';
import { AgentDataSource } from '@/types';
import { showErrorMessage } from '@/utils/errorMessage';
import MemberPermissionModal, { MemberItem } from '@/components/common/MemberPermissionModal';

const { Text } = Typography;

const SOURCE_TYPE_LABELS: Record<string, string> = {
  postgres: '主库 PostgreSQL', http_api: '外部 HTTP API', mysql: 'MySQL',
  oracle: 'Oracle', mongodb: 'MongoDB', elasticsearch: 'Elasticsearch',
  hdfs: 'HDFS', orm: '系统数据模型',
};
const SOURCE_TYPE_COLOR: Record<string, string> = {
  postgres: 'blue', http_api: 'cyan', mysql: 'geekblue', orm: 'green',
  oracle: 'red', mongodb: 'gold', elasticsearch: 'purple', hdfs: 'volcano',
};
const DS_ROLE_OPTIONS = [
  { value: 'read', label: '只读' },
  { value: 'execute', label: '执行' },
];

export default function DataSourceManagerModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const [dataSources, setDataSources] = useState<AgentDataSource[]>([]);
  const [loading, setLoading] = useState(false);
  // 新增/编辑
  const [dsEditModalOpen, setDsEditModalOpen] = useState(false);
  const [dsEditing, setDsEditing] = useState<AgentDataSource | null>(null);
  const [dsSaving, setDsSaving] = useState(false);
  const [dsForm] = Form.useForm();
  const [dsFormTestResult, setDsFormTestResult] = useState('');
  const [dsFormTestLoading, setDsFormTestLoading] = useState(false);
  // 试运行
  const [dsTestModalOpen, setDsTestModalOpen] = useState(false);
  const [dsTestTarget, setDsTestTarget] = useState<AgentDataSource | null>(null);
  const [dsTestResult, setDsTestResult] = useState('');
  const [dsTestLoading, setDsTestLoading] = useState(false);
  // 成员权限
  const [memberOpen, setMemberOpen] = useState(false);
  const [memberDs, setMemberDs] = useState<AgentDataSource | null>(null);
  const [members, setMembers] = useState<MemberItem[]>([]);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = await agentApi.listDataSources();
      setDataSources(res.data || []);
    } catch (err: any) { showErrorMessage(err, '加载数据源失败'); }
    finally { setLoading(false); }
  }, []);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  const handleNew = () => {
    setDsEditing(null);
    dsForm.resetFields();
    dsForm.setFieldsValue({ source_type: 'postgres', config: '' });
    setDsFormTestResult('');
    setDsEditModalOpen(true);
  };
  const handleEdit = (ds: AgentDataSource) => {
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
  const handleSave = async () => {
    let values: any;
    try { values = await dsForm.validateFields(); } catch { return; }
    setDsSaving(true);
    try {
      let config: Record<string, any> = {};
      try { config = JSON.parse(values.config || '{}'); }
      catch { message.error('config 必须是合法 JSON'); setDsSaving(false); return; }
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
      load();
    } catch (err: any) {
      if (err?.errorFields) return;
      showErrorMessage(err, '保存数据源失败');
    } finally { setDsSaving(false); }
  };
  const handleDelete = (ds: AgentDataSource) => {
    Modal.confirm({
      title: '确认删除数据源',
      icon: <DeleteOutlined />,
      content: `确定要删除数据源「${ds.display_name}」吗？`,
      okText: '确认删除',
      okType: 'danger',
      onOk: async () => {
        try {
          await agentApi.deleteDataSource(ds.id);
          message.success('数据源已删除');
          load();
        } catch (err: any) { showErrorMessage(err, '删除数据源失败'); }
      },
    });
  };
  const openTest = (ds: AgentDataSource) => {
    setDsTestTarget(ds);
    setDsTestResult('');
    setDsTestModalOpen(true);
  };
  const runTest = async () => {
    if (!dsTestTarget) return;
    setDsTestLoading(true);
    setDsTestResult('');
    try {
      const res = await agentApi.testDataSource(dsTestTarget.id, { inject: {} });
      const data = res.data?.data || res.data || {};
      if (data.success) {
        setDsTestResult(`查询成功（${data.elapsed_ms}ms，${data.row_count} 行）\n列：${(data.columns || []).join(', ')}\n\n${JSON.stringify(data.rows, null, 2)}`);
      } else {
        setDsTestResult(`查询失败：${data.error || '未知错误'}`);
      }
    } catch (err: any) { showErrorMessage(err, '试运行失败'); }
    finally { setDsTestLoading(false); }
  };
  const runFormTest = async () => {
    let values: any;
    try { values = await dsForm.validateFields(['source_type', 'config']); } catch { return; }
    setDsFormTestLoading(true);
    setDsFormTestResult('');
    try {
      let config: Record<string, any> = {};
      try { config = JSON.parse(values.config || '{}'); }
      catch { setDsFormTestResult('config 不是合法 JSON'); setDsFormTestLoading(false); return; }
      const res = await agentApi.testDataSourceConfig({ source_type: values.source_type, config });
      const data = res.data?.data || res.data || {};
      setDsFormTestResult(data.success
        ? `✓ 试运行成功（${data.elapsed_ms}ms，${data.row_count} 行）\n列：${(data.columns || []).join(', ')}\n${JSON.stringify(data.rows, null, 2)}`
        : `✗ 失败：${data.error || '未知错误'}`);
    } catch (err: any) { showErrorMessage(err, '试运行失败'); }
    finally { setDsFormTestLoading(false); }
  };
  // 成员权限
  const openMember = async (ds: AgentDataSource) => {
    setMemberDs(ds);
    setMemberOpen(true);
    try {
      const res = await agentApi.listDataSourceMembers(ds.id);
      setMembers(res.data || []);
    } catch (err: any) { showErrorMessage(err, '加载成员失败'); setMembers([]); }
  };
  const addMember = async (userId: string, role: string) => {
    if (!memberDs) return;
    await agentApi.addDataSourceMember(memberDs.id, { user_id: userId, role });
    const res = await agentApi.listDataSourceMembers(memberDs.id);
    setMembers(res.data || []);
  };
  const updateMemberRole = async (userId: string, role: string) => {
    if (!memberDs) return;
    await agentApi.updateDataSourceMemberRole(memberDs.id, userId, { user_id: userId, role });
    const res = await agentApi.listDataSourceMembers(memberDs.id);
    setMembers(res.data || []);
  };
  const removeMember = async (userId: string) => {
    if (!memberDs) return;
    await agentApi.removeDataSourceMember(memberDs.id, userId);
    const res = await agentApi.listDataSourceMembers(memberDs.id);
    setMembers(res.data || []);
  };

  return (
    <>
      <Modal
        title="数据源管理"
        open={open}
        onCancel={onClose}
        width={900}
        footer={null}
        destroyOnClose
      >
        <Alert
          className="alert-soft"
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="数据源用于 Agent 的 data_report 报告生成。配置成员白名单后，仅被授权的成员可访问该数据源调用 Agent。"
        />
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
          <Text type="secondary">已配置数据源：{dataSources.length}</Text>
          <Button type="primary" icon={<PlusOutlined />} onClick={handleNew}>新增数据源</Button>
        </div>
        <Table
          size="small"
          rowKey="id"
          loading={loading}
          dataSource={dataSources}
          locale={{ emptyText: <Empty description="暂无数据源" /> }}
          pagination={{ pageSize: 6, showSizeChanger: true, showQuickJumper: true, showTotal: (t, r) => `共 ${t} 条，第 ${Math.ceil(r[1] / 6)}/${Math.ceil(t / 6)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          columns={[
            { title: '名称', key: 'name', render: (_, r) => <Text strong>{r.display_name}</Text> },
            { title: '标识', dataIndex: 'name' },
            { title: '类型', dataIndex: 'source_type', width: 150, render: (v) => <Tag color={SOURCE_TYPE_COLOR[v] || 'default'} style={{ borderRadius: 10 }}>{SOURCE_TYPE_LABELS[v] || v}</Tag> },
            { title: '说明', dataIndex: 'description', ellipsis: true },
            { title: '操作', key: 'actions', width: 260, render: (_, r) => (
                <Space size={0}>
                  <Button size="small" type="link" onClick={() => handleEdit(r)}>编辑</Button>
                  <Button size="small" type="link" onClick={() => openTest(r)}>试运行</Button>
                  <Button size="small" type="link" icon={<TeamOutlined />} onClick={() => openMember(r)}>成员</Button>
                  <Button size="small" type="link" danger onClick={() => handleDelete(r)}>删除</Button>
                </Space>
              ) },
          ]}
        />
      </Modal>

      {/* 新增/编辑 */}
      <Modal
        title={dsEditing ? '编辑数据源' : '新增数据源'}
        open={dsEditModalOpen}
        onCancel={() => { setDsEditModalOpen(false); setDsEditing(null); }}
        width={600}
        footer={[
          <Button key="test" icon={<PlayCircleOutlined />} loading={dsFormTestLoading} onClick={runFormTest}>试运行</Button>,
          <Button key="cancel" onClick={() => { setDsEditModalOpen(false); setDsEditing(null); }}>取消</Button>,
          <Button key="ok" type="primary" loading={dsSaving} onClick={handleSave}>保存</Button>,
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
          <Form.Item name="source_type" label="类型" rules={[{ required: true }]} extra="切换类型会更新格式提示">
            <Select
              onChange={() => setDsFormTestResult('')}
              options={Object.entries(SOURCE_TYPE_LABELS).map(([value, label]) => ({ value, label }))}
            />
          </Form.Item>
          <Form.Item name="description" label="说明"><Input placeholder="可选" /></Form.Item>
          <Form.Item name="config" label="config（JSON）" rules={[{ required: true, message: '请输入 config JSON' }]}>
            <TextArea rows={6} placeholder='{"sql": "SELECT ...", "params": {}, "max_rows": 500}' className="code-textarea" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 试运行 */}
      <Modal
        title={`试运行数据源：${dsTestTarget?.display_name || ''}`}
        open={dsTestModalOpen}
        onCancel={() => setDsTestModalOpen(false)}
        footer={<Space><Button onClick={() => setDsTestModalOpen(false)}>关闭</Button><Button type="primary" icon={<PlayCircleOutlined />} onClick={runTest} loading={dsTestLoading}>运行</Button></Space>}
        width={680}
      >
        {dsTestResult ? (
          <pre style={{ whiteSpace: 'pre-wrap', background: '#f5f5f5', padding: 12, borderRadius: 4, maxHeight: 400, overflow: 'auto', fontSize: 12 }}>{dsTestResult}</pre>
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="点击「运行」测试数据源连通性" />
        )}
      </Modal>

      {/* 成员权限 */}
      <MemberPermissionModal
        open={memberOpen}
        title="数据源成员"
        subtitle={memberDs ? `数据源「${memberDs.display_name}」：配置成员后仅成员可访问并调用` : undefined}
        members={members}
        roleOptions={DS_ROLE_OPTIONS}
        onClose={() => setMemberOpen(false)}
        onAdd={addMember}
        onUpdateRole={updateMemberRole}
        onRemove={removeMember}
      />
    </>
  );
}