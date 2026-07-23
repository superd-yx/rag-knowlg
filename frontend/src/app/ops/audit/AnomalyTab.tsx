'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Table, Button, Tag, Switch, Modal, Form, Input, Select, InputNumber, Drawer, Row, Col, message,
} from 'antd';
import { PlusOutlined, EditOutlined, DeleteOutlined, ExperimentOutlined, ReloadOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const RULE_TYPES = [
  { value: 'failure_rate_spike', label: '失败率突增' },
  { value: 'ip_concentration', label: 'IP 集中访问' },
  { value: 'user_frequency_spike', label: '用户频率突增' },
  { value: 'off_hours_sensitive', label: '非工作时间敏感操作' },
];

const SEVERITY_OPTIONS = [
  { value: 'critical', label: 'critical' },
  { value: 'warning', label: 'warning' },
  { value: 'info', label: 'info' },
];

const severityColor = (s?: string) => {
  if (s === 'critical') return 'red';
  if (s === 'warning') return 'orange';
  return 'blue';
};

const statusColor = (s?: string) => {
  if (s === 'open') return 'red';
  if (s === 'acknowledged') return 'orange';
  if (s === 'resolved') return 'green';
  return 'default';
};

const summarizeConfig = (ruleType: string, config: any) => {
  if (!config) return '-';
  const c = typeof config === 'string' ? JSON.parse(config) : config;
  switch (ruleType) {
    case 'failure_rate_spike':
      return `窗口${c.window_minutes || 5}min / 阈值${c.threshold || 0.5} / 最小${c.min_total || 10}`;
    case 'ip_concentration':
      return `窗口${c.window_minutes || 5}min / 最大用户${c.max_unique_users || 3} / 最小操作${c.min_operations || 20}`;
    case 'user_frequency_spike':
      return `窗口${c.window_minutes || 5}min / 阈值${c.threshold || 50}`;
    case 'off_hours_sensitive':
      return `动作${(c.actions || []).join(',')} / ${c.severity || 'warning'}`;
    default:
      return JSON.stringify(c);
  }
};

export default function AnomalyTab() {
  const [rules, setRules] = useState<any[]>([]);
  const [alerts, setAlerts] = useState<any[]>([]);
  const [alertsTotal, setAlertsTotal] = useState(0);
  const [alertsPage, setAlertsPage] = useState(1);
  const [alertsLoading, setAlertsLoading] = useState(false);
  const [rulesLoading, setRulesLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingRule, setEditingRule] = useState<any>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [currentAlert, setCurrentAlert] = useState<any>(null);
  const [alertFilter, setAlertFilter] = useState<any>({});
  const [form] = Form.useForm();
  const watchedRuleType = Form.useWatch('rule_type', form);

  const fetchRules = useCallback(async () => {
    setRulesLoading(true);
    try {
      const res = await opsApi.getAuditRules();
      setRules(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载规则失败');
    } finally {
      setRulesLoading(false);
    }
  }, []);

  const fetchAlerts = useCallback(async (page = alertsPage) => {
    setAlertsLoading(true);
    try {
      const res = await opsApi.getAuditAlerts({ page, page_size: 20, ...alertFilter });
      setAlerts(res.data.data.items || []);
      setAlertsTotal(res.data.data.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载告警失败');
    } finally {
      setAlertsLoading(false);
    }
  }, [alertsPage, alertFilter]);

  useEffect(() => {
    fetchRules();
    fetchAlerts(1);
  }, []);

  const onAddRule = () => {
    setEditingRule(null);
    form.resetFields();
    form.setFieldsValue({
      rule_type: 'failure_rate_spike',
      enabled: true,
      config: { window_minutes: 5, threshold: 0.5, min_total: 10 },
    });
    setModalOpen(true);
  };

  const onEditRule = (rule: any) => {
    setEditingRule(rule);
    form.setFieldsValue({
      name: rule.name,
      rule_type: rule.rule_type,
      enabled: rule.enabled,
      config: typeof rule.config === 'string' ? JSON.parse(rule.config) : rule.config || {},
    });
    setModalOpen(true);
  };

  const onSubmitRule = async () => {
    try {
      const values = await form.validateFields();
      const payload = {
        name: values.name,
        rule_type: values.rule_type,
        enabled: values.enabled,
        config: values.config || {},
      };
      if (editingRule) {
        await opsApi.updateAuditRule(editingRule.id, payload);
        message.success('规则已更新');
      } else {
        await opsApi.createAuditRule(payload);
        message.success('规则已创建');
      }
      setModalOpen(false);
      fetchRules();
    } catch (err: any) {
      if (err.response) {
        message.error(err.response?.data?.detail || '保存失败');
      }
    }
  };

  const onDeleteRule = async (id: string) => {
    Modal.confirm({
      title: '确认删除规则？',
      onOk: async () => {
        try {
          await opsApi.deleteAuditRule(id);
          message.success('已删除');
          fetchRules();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '删除失败');
        }
      },
    });
  };

  const onTestRule = async (id: string) => {
    try {
      const res = await opsApi.testAuditRule(id);
      const data = res.data.data;
      Modal.info({
        title: '规则测试结果（dry-run）',
        content: (
          <div>
            <p>命中数：<strong>{data.hits || data.matched_count || 0}</strong></p>
            {data.details && <pre style={{ maxHeight: 300, overflow: 'auto' }}>{JSON.stringify(data.details, null, 2)}</pre>}
          </div>
        ),
      });
    } catch (err: any) {
      message.error(err.response?.data?.detail || '测试失败');
    }
  };

  const onToggleRule = async (rule: any, enabled: boolean) => {
    try {
      await opsApi.updateAuditRule(rule.id, { enabled });
      message.success(`规则已${enabled ? '启用' : '禁用'}`);
      fetchRules();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '更新失败');
    }
  };

  const onAckAlert = async (id: string) => {
    try {
      await opsApi.ackAuditAlert(id);
      message.success('告警已确认');
      fetchAlerts();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '确认失败');
    }
  };

  const onShowAlertDetail = async (id: string) => {
    try {
      const res = await opsApi.getAuditAlert(id);
      setCurrentAlert(res.data.data);
      setDetailOpen(true);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载详情失败');
    }
  };

  const onAlertFilterChange = (key: string, value: any) => {
    const next = { ...alertFilter, [key]: value || undefined };
    setAlertFilter(next);
    setAlertsPage(1);
    setTimeout(() => fetchAlerts(1), 0);
  };

  // 动态阈值表单（watchedRuleType 在组件顶部已 watch）
  const renderConfigForm = () => {
    const ruleType = watchedRuleType;
    if (ruleType === 'failure_rate_spike') {
      return (
        <>
          <Form.Item label="窗口（分钟）" name={['config', 'window_minutes']} initialValue={5}>
            <InputNumber min={1} max={60} />
          </Form.Item>
          <Form.Item label="失败率阈值" name={['config', 'threshold']} initialValue={0.5}>
            <InputNumber min={0} max={1} step={0.1} />
          </Form.Item>
          <Form.Item label="最小操作总数" name={['config', 'min_total']} initialValue={10}>
            <InputNumber min={1} />
          </Form.Item>
        </>
      );
    }
    if (ruleType === 'ip_concentration') {
      return (
        <>
          <Form.Item label="窗口（分钟）" name={['config', 'window_minutes']} initialValue={5}>
            <InputNumber min={1} max={60} />
          </Form.Item>
          <Form.Item label="最大用户数" name={['config', 'max_unique_users']} initialValue={3}>
            <InputNumber min={1} />
          </Form.Item>
          <Form.Item label="最小操作数" name={['config', 'min_operations']} initialValue={20}>
            <InputNumber min={1} />
          </Form.Item>
        </>
      );
    }
    if (ruleType === 'user_frequency_spike') {
      return (
        <>
          <Form.Item label="窗口（分钟）" name={['config', 'window_minutes']} initialValue={5}>
            <InputNumber min={1} max={60} />
          </Form.Item>
          <Form.Item label="频率阈值" name={['config', 'threshold']} initialValue={50}>
            <InputNumber min={1} />
          </Form.Item>
        </>
      );
    }
    if (ruleType === 'off_hours_sensitive') {
      return (
        <>
          <Form.Item label="敏感动作" name={['config', 'actions']} initialValue={['delete', 'deploy', 'config_update']}>
            <Select mode="multiple" options={[
              { value: 'delete', label: 'delete' },
              { value: 'deploy', label: 'deploy' },
              { value: 'config_update', label: 'config_update' },
              { value: 'approve', label: 'approve' },
              { value: 'create', label: 'create' },
            ]} />
          </Form.Item>
          <Form.Item label="严重程度" name={['config', 'severity']} initialValue="warning">
            <Select options={SEVERITY_OPTIONS} />
          </Form.Item>
        </>
      );
    }
    return null;
  };

  return (
    <div>
      <Card
        title="异常检测规则"
        size="small"
        style={{ marginBottom: 16 }}
        extra={
          <div>
            <Button type="primary" icon={<PlusOutlined />} onClick={onAddRule} style={{ marginRight: 8 }}>新建规则</Button>
            <Button icon={<ReloadOutlined />} onClick={fetchRules} loading={rulesLoading}>刷新</Button>
          </div>
        }
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={rules}
          loading={rulesLoading}
          pagination={false}
          columns={[
            { title: '规则名', dataIndex: 'name', key: 'name', width: 160 },
            {
              title: '类型',
              dataIndex: 'rule_type',
              key: 'rule_type',
              width: 140,
              render: (v: string) => {
                const t = RULE_TYPES.find((r) => r.value === v);
                return <Tag>{t?.label || v}</Tag>;
              },
            },
            {
              title: '启用',
              dataIndex: 'enabled',
              key: 'enabled',
              width: 80,
              render: (v: boolean, r: any) => <Switch checked={v} onChange={(checked) => onToggleRule(r, checked)} size="small" />,
            },
            {
              title: '阈值摘要',
              key: 'config',
              render: (_, r) => summarizeConfig(r.rule_type, r.config),
            },
            { title: '最后触发', dataIndex: 'last_triggered_at', key: 'last_triggered_at', width: 180, render: (v: string) => v || '-' },
            {
              title: '操作',
              key: 'action',
              width: 220,
              render: (_, r) => (
                <div>
                  <Button size="small" icon={<ExperimentOutlined />} onClick={() => onTestRule(r.id)} style={{ marginRight: 4 }}>测试</Button>
                  <Button size="small" icon={<EditOutlined />} onClick={() => onEditRule(r)} style={{ marginRight: 4 }} />
                  <Button size="small" icon={<DeleteOutlined />} danger onClick={() => onDeleteRule(r.id)} />
                </div>
              ),
            },
          ]}
        />
      </Card>

      <Card
        title="异常告警列表"
        size="small"
        extra={
          <Row gutter={8}>
            <Col>
              <Select
                placeholder="严重程度"
                allowClear
                style={{ width: 120 }}
                options={SEVERITY_OPTIONS}
                onChange={(v) => onAlertFilterChange('severity', v)}
              />
            </Col>
            <Col>
              <Select
                placeholder="状态"
                allowClear
                style={{ width: 120 }}
                options={[
                  { value: 'open', label: 'open' },
                  { value: 'acknowledged', label: 'acknowledged' },
                  { value: 'resolved', label: 'resolved' },
                ]}
                onChange={(v) => onAlertFilterChange('status', v)}
              />
            </Col>
            <Col>
              <Button icon={<ReloadOutlined />} onClick={() => fetchAlerts()} loading={alertsLoading}>刷新</Button>
            </Col>
          </Row>
        }
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={alerts}
          loading={alertsLoading}
          pagination={{
            current: alertsPage,
            pageSize: 20,
            total: alertsTotal,
            onChange: (p) => { setAlertsPage(p); fetchAlerts(p); },
          }}
          columns={[
            { title: '标题', dataIndex: 'title', key: 'title' },
            {
              title: '严重程度',
              dataIndex: 'severity',
              key: 'severity',
              width: 100,
              render: (v: string) => <Tag color={severityColor(v)}>{v}</Tag>,
            },
            {
              title: '状态',
              dataIndex: 'status',
              key: 'status',
              width: 120,
              render: (v: string) => <Tag color={statusColor(v)}>{v}</Tag>,
            },
            { title: '规则', dataIndex: 'rule_name', key: 'rule_name', width: 140, render: (v: string) => v || '-' },
            { title: '触发时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
            {
              title: '操作',
              key: 'action',
              width: 160,
              render: (_, r) => (
                <div>
                  <Button size="small" onClick={() => onShowAlertDetail(r.id)} style={{ marginRight: 4 }}>详情</Button>
                  {r.status === 'open' && (
                    <Button size="small" type="primary" onClick={() => onAckAlert(r.id)}>确认</Button>
                  )}
                </div>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title={editingRule ? '编辑规则' : '新建规则'}
        open={modalOpen}
        onOk={onSubmitRule}
        onCancel={() => setModalOpen(false)}
        width={560}
        destroyOnClose
      >
        <Form form={form} layout="vertical">
          <Form.Item label="规则名" name="name" rules={[{ required: true, message: '请输入规则名' }]}>
            <Input placeholder="如：登录失败率突增检测" />
          </Form.Item>
          <Form.Item label="规则类型" name="rule_type" rules={[{ required: true }]}>
            <Select options={RULE_TYPES} onChange={() => form.setFieldValue('config', {})} />
          </Form.Item>
          <Form.Item label="启用" name="enabled" valuePropName="checked">
            <Switch />
          </Form.Item>
          {renderConfigForm()}
        </Form>
      </Modal>

      <Drawer
        title="告警详情"
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={640}
      >
        {currentAlert && (
          <div>
            <p><strong>标题：</strong>{currentAlert.title}</p>
            <p><strong>规则：</strong>{currentAlert.rule_name || '-'}</p>
            <p><strong>严重程度：</strong><Tag color={severityColor(currentAlert.severity)}>{currentAlert.severity}</Tag></p>
            <p><strong>状态：</strong><Tag color={statusColor(currentAlert.status)}>{currentAlert.status}</Tag></p>
            <p><strong>描述：</strong>{currentAlert.description || '-'}</p>
            <p><strong>触发时间：</strong>{currentAlert.created_at}</p>
            {currentAlert.acknowledged_by && (
              <p><strong>确认人：</strong>{currentAlert.acknowledged_by}（{currentAlert.acknowledged_at}）</p>
            )}
            <p><strong>上下文（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 400 }}>
              {JSON.stringify(currentAlert.context, null, 2)}
            </pre>
          </div>
        )}
      </Drawer>
    </div>
  );
}
