'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Radio, InputNumber, Switch, TimePicker, Button, Table, DatePicker, Tag, Select, message,
  Modal, Input, Form,
} from 'antd';
import { SaveOutlined, ReloadOutlined, InboxOutlined, DownloadOutlined, PlusOutlined, DeleteOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { fmtTime, fmtDate } from '@/lib/time';
import { opsApi } from '@/services/api';

const RETENTION_PRESETS = [
  { label: '90 天', value: 90 },
  { label: '180 天', value: 180 },
  { label: '365 天', value: 365 },
  { label: '自定义', value: -1 },
];

export default function RetentionTab() {
  const [config, setConfig] = useState<any>({
    retention_days: 90,
    realtime_push_enabled: true,
    off_hours_start: '22:00',
    off_hours_end: '06:00',
    risk_score_weights: { failed: 2.0, off_hours: 1.5, delete: 1.0 },
    permanent_resource_types: [],
  });
  const [customDays, setCustomDays] = useState<number | null>(90);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [archiveDate, setArchiveDate] = useState<dayjs.Dayjs | null>(null);
  const [archiving, setArchiving] = useState(false);
  const [archives, setArchives] = useState<any[]>([]);
  const [archivesLoading, setArchivesLoading] = useState(false);

  // 诉讼保留（Legal Hold）状态
  const [holds, setHolds] = useState<any[]>([]);
  const [holdsLoading, setHoldsLoading] = useState(false);
  const [holdFilter, setHoldFilter] = useState<{
    hold_type: 'user' | 'resource' | undefined;
    target: string; // user_id 或 resource_type
  }>({ hold_type: undefined, target: '' });
  const [holdModalOpen, setHoldModalOpen] = useState(false);
  const [holdSaving, setHoldSaving] = useState(false);
  const [holdForm, setHoldForm] = useState<{
    hold_type: 'user' | 'resource';
    user_id: string;
    resource_type: string;
    resource_id: string;
    reason: string;
    expires_at: dayjs.Dayjs | null;
  }>({
    hold_type: 'user',
    user_id: '',
    resource_type: '',
    resource_id: '',
    reason: '',
    expires_at: null,
  });

  const fetchConfig = useCallback(async () => {
    setLoading(true);
    try {
      const res = await opsApi.getRetention();
      const data = res.data.data || {};
      const merged = {
        retention_days: data.retention_days ?? 90,
        realtime_push_enabled: data.realtime_push_enabled ?? true,
        off_hours_start: data.off_hours_start ?? '22:00',
        off_hours_end: data.off_hours_end ?? '06:00',
        risk_score_weights: data.risk_score_weights || { failed: 2.0, off_hours: 1.5, delete: 1.0 },
        permanent_resource_types: data.permanent_resource_types || [],
      };
      setConfig(merged);
      setCustomDays(merged.retention_days);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载配置失败');
    } finally {
      setLoading(false);
    }
  }, []);

  const fetchArchives = useCallback(async () => {
    setArchivesLoading(true);
    try {
      const res = await opsApi.getAuditReports({ period_type: 'archive', page: 1, page_size: 50 });
      setArchives(res.data.data.items || []);
    } catch {
      // 静默
    } finally {
      setArchivesLoading(false);
    }
  }, []);

  const fetchHolds = useCallback(async () => {
    setHoldsLoading(true);
    try {
      const params: any = { page: 1, page_size: 50 };
      if (holdFilter.hold_type) {
        params.hold_type = holdFilter.hold_type;
        if (holdFilter.target) {
          if (holdFilter.hold_type === 'user') {
            params.user_id = holdFilter.target;
          } else {
            params.resource_type = holdFilter.target;
          }
        }
      }
      const res = await opsApi.getAuditHolds(params);
      setHolds(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载诉讼保留列表失败');
    } finally {
      setHoldsLoading(false);
    }
  }, [holdFilter]);

  useEffect(() => {
    fetchConfig();
    fetchArchives();
    fetchHolds();
  }, []);

  const onSave = async () => {
    const days = config.retention_days === -1 ? (customDays || 90) : config.retention_days;
    if (days <= 0) {
      message.warning('保留天数必须大于 0');
      return;
    }
    setSaving(true);
    try {
      await opsApi.updateRetention({
        ...config,
        retention_days: days,
      });
      message.success('配置已保存');
      fetchConfig();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const onArchiveNow = async () => {
    if (!archiveDate) {
      message.warning('请选择归档截止日期');
      return;
    }
    setArchiving(true);
    try {
      await opsApi.archiveNow({ before_date: archiveDate.format('YYYY-MM-DD') });
      message.success('归档任务已派发');
      setTimeout(fetchArchives, 2000);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '归档失败');
    } finally {
      setArchiving(false);
    }
  };

  const onDownloadArchive = async (id: string) => {
    try {
      const res = await opsApi.downloadAuditReport(id);
      const blob = new Blob([res.data], { type: 'application/octet-stream' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `audit_archive_${id}.json`;
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '下载失败');
    }
  };

  const onCreateHold = async () => {
    if (holdForm.hold_type === 'user') {
      if (!holdForm.user_id.trim()) {
        message.warning('请输入 user_id');
        return;
      }
    } else {
      if (!holdForm.resource_type.trim() || !holdForm.resource_id.trim()) {
        message.warning('请输入 resource_type 和 resource_id');
        return;
      }
    }
    setHoldSaving(true);
    try {
      const payload: any = { hold_type: holdForm.hold_type };
      if (holdForm.hold_type === 'user') {
        payload.user_id = holdForm.user_id.trim();
      } else {
        payload.resource_type = holdForm.resource_type.trim();
        payload.resource_id = holdForm.resource_id.trim();
      }
      if (holdForm.reason.trim()) {
        payload.reason = holdForm.reason.trim();
      }
      if (holdForm.expires_at) {
        payload.expires_at = holdForm.expires_at.toISOString();
      }
      await opsApi.createAuditHold(payload);
      message.success('诉讼保留已创建');
      setHoldModalOpen(false);
      setHoldForm({
        hold_type: 'user',
        user_id: '',
        resource_type: '',
        resource_id: '',
        reason: '',
        expires_at: null,
      });
      fetchHolds();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '创建诉讼保留失败');
    } finally {
      setHoldSaving(false);
    }
  };

  const onDeleteHold = async (id: string) => {
    try {
      await opsApi.deleteAuditHold(id);
      message.success('诉讼保留已解除');
      fetchHolds();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '解除诉讼保留失败');
    }
  };

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={12}>
          <Card title="保留策略配置" size="small" loading={loading}>
            <div style={{ marginBottom: 16 }}>
              <label>保留天数：</label>
              <Radio.Group
                value={config.retention_days === -1 ? -1 : (RETENTION_PRESETS.some((p) => p.value === config.retention_days) ? config.retention_days : -1)}
                onChange={(e) => setConfig({ ...config, retention_days: e.target.value })}
                style={{ marginLeft: 8 }}
              >
                {RETENTION_PRESETS.map((p) => (
                  <Radio.Button key={p.value} value={p.value}>{p.label}</Radio.Button>
                ))}
              </Radio.Group>
              {config.retention_days === -1 && (
                <InputNumber
                  min={1}
                  max={3650}
                  value={customDays || undefined}
                  onChange={(v) => setCustomDays(v)}
                  style={{ marginLeft: 8, width: 100 }}
                  addonAfter="天"
                />
              )}
            </div>

            <div style={{ marginBottom: 16 }}>
              <label>实时推送：</label>
              <Switch
                checked={config.realtime_push_enabled}
                onChange={(v) => setConfig({ ...config, realtime_push_enabled: v })}
                style={{ marginLeft: 8 }}
              />
              <span style={{ marginLeft: 8, color: '#999', fontSize: 12 }}>启用后审计事件实时推送到 Redis pubsub</span>
            </div>

            <div style={{ marginBottom: 16 }}>
              <label>非工作时间范围：</label>
              <TimePicker
                value={config.off_hours_start ? dayjs(config.off_hours_start, 'HH:mm') : null}
                format="HH:mm"
                onChange={(v) => setConfig({ ...config, off_hours_start: v ? v.format('HH:mm') : '22:00' })}
                style={{ marginLeft: 8 }}
              />
              <span style={{ margin: '0 8px' }}>~</span>
              <TimePicker
                value={config.off_hours_end ? dayjs(config.off_hours_end, 'HH:mm') : null}
                format="HH:mm"
                onChange={(v) => setConfig({ ...config, off_hours_end: v ? v.format('HH:mm') : '06:00' })}
              />
            </div>

            <div style={{ marginBottom: 16 }}>
              <label>风险评分权重：</label>
              <Row gutter={8} style={{ marginTop: 8 }}>
                <Col span={8}>
                  <label style={{ fontSize: 12 }}>失败操作：</label>
                  <InputNumber
                    min={0}
                    step={0.1}
                    value={config.risk_score_weights?.failed}
                    onChange={(v) => setConfig({
                      ...config,
                      risk_score_weights: { ...config.risk_score_weights, failed: v ?? 2.0 },
                    })}
                    style={{ width: '100%' }}
                  />
                </Col>
                <Col span={8}>
                  <label style={{ fontSize: 12 }}>非工作时间：</label>
                  <InputNumber
                    min={0}
                    step={0.1}
                    value={config.risk_score_weights?.off_hours}
                    onChange={(v) => setConfig({
                      ...config,
                      risk_score_weights: { ...config.risk_score_weights, off_hours: v ?? 1.5 },
                    })}
                    style={{ width: '100%' }}
                  />
                </Col>
                <Col span={8}>
                  <label style={{ fontSize: 12 }}>删除操作：</label>
                  <InputNumber
                    min={0}
                    step={0.1}
                    value={config.risk_score_weights?.delete}
                    onChange={(v) => setConfig({
                      ...config,
                      risk_score_weights: { ...config.risk_score_weights, delete: v ?? 1.0 },
                    })}
                    style={{ width: '100%' }}
                  />
                </Col>
              </Row>
            </div>

            <div style={{ marginBottom: 16 }}>
              <label>永久保留资源类型：</label>
              <Select
                mode="tags"
                value={config.permanent_resource_types || []}
                onChange={(v) => setConfig({ ...config, permanent_resource_types: v })}
                placeholder="输入资源类型如 drawing、recipe"
                style={{ marginLeft: 8, width: 'calc(100% - 140px)' }}
                tokenSeparators={[',', ' ', '\n']}
              />
              <div style={{ marginLeft: 8, marginTop: 4, color: '#999', fontSize: 12 }}>
                被列入的资源类型（如图纸/配方）所有审计日志永不归档删除，满足 GMP/IATF 16949 长期保留要求。
              </div>
            </div>

            <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={onSave}>
              保存配置
            </Button>
            <Button icon={<ReloadOutlined />} onClick={fetchConfig} style={{ marginLeft: 8 }} disabled={loading}>
              重新加载
            </Button>
          </Card>
        </Col>

        <Col span={12}>
          <Card title="立即归档" size="small">
            <div style={{ marginBottom: 8 }}>
              <label>归档截止日期：</label>
              <DatePicker
                value={archiveDate}
                onChange={(v) => setArchiveDate(v)}
                style={{ marginLeft: 8 }}
                placeholder="选择日期"
              />
            </div>
            <p style={{ fontSize: 12, color: '#999' }}>
              将归档所选日期之前的所有审计日志到 JSON 文件，并从数据库删除。归档后可通过下方列表下载。
            </p>
            <Button
              type="primary"
              danger
              icon={<InboxOutlined />}
              loading={archiving}
              onClick={onArchiveNow}
            >
              立即归档
            </Button>
          </Card>
        </Col>
      </Row>

      <Card
        title="诉讼保留（Legal Hold）"
        size="small"
        style={{ marginBottom: 16 }}
        extra={
          <Button
            type="primary"
            size="small"
            icon={<PlusOutlined />}
            onClick={() => setHoldModalOpen(true)}
          >
            新建 Hold
          </Button>
        }
      >
        <div style={{ marginBottom: 12, display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <span>类型：</span>
          <Select
            size="small"
            allowClear
            placeholder="全部"
            value={holdFilter.hold_type}
            onChange={(v) => setHoldFilter({ ...holdFilter, hold_type: v })}
            style={{ width: 120 }}
            options={[
              { label: '用户级 (user)', value: 'user' },
              { label: '资源级 (resource)', value: 'resource' },
            ]}
          />
          <span>筛选值：</span>
          <Input
            size="small"
            allowClear
            placeholder={holdFilter.hold_type === 'resource' ? 'resource_type' : 'user_id (UUID)'}
            value={holdFilter.target}
            onChange={(e) => setHoldFilter({ ...holdFilter, target: e.target.value })}
            style={{ width: 280 }}
          />
          <Button size="small" icon={<ReloadOutlined />} onClick={fetchHolds} loading={holdsLoading}>
            查询
          </Button>
        </div>
        <Table
          size="small"
          rowKey="id"
          dataSource={holds}
          loading={holdsLoading}
          pagination={{ pageSize: 10, size: 'small', showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          columns={[
            {
              title: '类型',
              dataIndex: 'hold_type',
              key: 'hold_type',
              width: 110,
              render: (v: string) => (
                <Tag color={v === 'user' ? 'blue' : 'purple'}>
                  {v === 'user' ? '用户级' : '资源级'}
                </Tag>
              ),
            },
            {
              title: '目标',
              key: 'target',
              render: (_, r) => (
                <span style={{ fontSize: 12 }}>
                  {r.hold_type === 'user' ? (
                    <>user: {r.user_id || '-'}</>
                  ) : (
                    <>{r.resource_type || '-'}/{r.resource_id || '-'}</>
                  )}
                </span>
              ),
            },
            { title: '原因', dataIndex: 'reason', key: 'reason', ellipsis: true, render: (v: string) => v || '-' },
            {
              title: '过期时间',
              dataIndex: 'expires_at',
              key: 'expires_at',
              width: 160,
              render: (v: string) => v ? fmtTime(v, 'YYYY-MM-DD HH:mm') : '永久',
            },
            {
              title: '创建时间',
              dataIndex: 'created_at',
              key: 'created_at',
              width: 160,
              render: (v: string) => v ? fmtTime(v, 'YYYY-MM-DD HH:mm') : '-',
            },
            {
              title: '操作',
              key: 'action',
              width: 100,
              render: (_, r) => (
                <Button
                  size="small"
                  danger
                  icon={<DeleteOutlined />}
                  onClick={() => onDeleteHold(r.id)}
                >
                  解除
                </Button>
              ),
            },
          ]}
        />
      </Card>

      <Modal
        title="新建诉讼保留（Legal Hold）"
        open={holdModalOpen}
        onOk={onCreateHold}
        confirmLoading={holdSaving}
        onCancel={() => setHoldModalOpen(false)}
        okText="创建"
        cancelText="取消"
        destroyOnClose
      >
        <Form layout="vertical" style={{ marginTop: 16 }}>
          <Form.Item label="Hold 类型" required>
            <Radio.Group
              value={holdForm.hold_type}
              onChange={(e) => setHoldForm({ ...holdForm, hold_type: e.target.value })}
            >
              <Radio.Button value="user">用户级 (user)</Radio.Button>
              <Radio.Button value="resource">资源级 (resource)</Radio.Button>
            </Radio.Group>
          </Form.Item>
          {holdForm.hold_type === 'user' ? (
            <Form.Item label="user_id (UUID)" required>
              <Input
                value={holdForm.user_id}
                onChange={(e) => setHoldForm({ ...holdForm, user_id: e.target.value })}
                placeholder="如 550e8400-e29b-41d4-a716-446655440000"
              />
            </Form.Item>
          ) : (
            <>
              <Form.Item label="resource_type" required>
                <Input
                  value={holdForm.resource_type}
                  onChange={(e) => setHoldForm({ ...holdForm, resource_type: e.target.value })}
                  placeholder="如 knowledge_item"
                />
              </Form.Item>
              <Form.Item label="resource_id (UUID)" required>
                <Input
                  value={holdForm.resource_id}
                  onChange={(e) => setHoldForm({ ...holdForm, resource_id: e.target.value })}
                  placeholder="如 550e8400-e29b-41d4-a716-446655440000"
                />
              </Form.Item>
            </>
          )}
          <Form.Item label="保留原因">
            <Input.TextArea
              rows={3}
              value={holdForm.reason}
              onChange={(e) => setHoldForm({ ...holdForm, reason: e.target.value })}
              placeholder="如 涉及质量事故调查，需保留相关审计日志"
            />
          </Form.Item>
          <Form.Item label="过期时间（留空表示永久）">
            <DatePicker
              showTime
              value={holdForm.expires_at}
              onChange={(v) => setHoldForm({ ...holdForm, expires_at: v })}
              style={{ width: '100%' }}
              placeholder="选择过期时间"
            />
          </Form.Item>
        </Form>
      </Modal>

      <Card
        title="归档文件列表"
        size="small"
        extra={<Button icon={<ReloadOutlined />} onClick={fetchArchives} loading={archivesLoading} size="small">刷新</Button>}
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={archives}
          loading={archivesLoading}
          pagination={{ pageSize: 20, size: 'small', showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          columns={[
            {
              title: '归档时间',
              dataIndex: 'generated_at',
              key: 'generated_at',
              width: 180,
              render: (v: string) => v ? fmtTime(v, 'YYYY-MM-DD HH:mm') : '-',
            },
            {
              title: '起止时间',
              key: 'period',
              render: (_, r) => (
                <span style={{ fontSize: 12 }}>
                  {r.period_start ? fmtDate(r.period_start) : '-'} ~ {r.period_end ? fmtDate(r.period_end) : '-'}
                </span>
              ),
            },
            {
              title: '类型',
              dataIndex: 'period_type',
              key: 'period_type',
              width: 100,
              render: (v: string) => <Tag>{v || 'archive'}</Tag>,
            },
            { title: '文件路径', dataIndex: 'file_path', key: 'file_path', ellipsis: true, render: (v: string) => v || '-' },
            {
              title: '操作',
              key: 'action',
              width: 100,
              render: (_, r) => (
                <Button size="small" icon={<DownloadOutlined />} onClick={() => onDownloadArchive(r.id)}>
                  下载
                </Button>
              ),
            },
          ]}
        />
      </Card>
    </div>
  );
}
