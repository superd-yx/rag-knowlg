'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Radio, InputNumber, Switch, TimePicker, Button, Table, DatePicker, Tag, message,
} from 'antd';
import { SaveOutlined, ReloadOutlined, InboxOutlined, DownloadOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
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
  });
  const [customDays, setCustomDays] = useState<number | null>(90);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [archiveDate, setArchiveDate] = useState<dayjs.Dayjs | null>(null);
  const [archiving, setArchiving] = useState(false);
  const [archives, setArchives] = useState<any[]>([]);
  const [archivesLoading, setArchivesLoading] = useState(false);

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

  useEffect(() => {
    fetchConfig();
    fetchArchives();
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
        title="归档文件列表"
        size="small"
        extra={<Button icon={<ReloadOutlined />} onClick={fetchArchives} loading={archivesLoading} size="small">刷新</Button>}
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={archives}
          loading={archivesLoading}
          pagination={{ pageSize: 20, size: 'small' }}
          columns={[
            {
              title: '归档时间',
              dataIndex: 'generated_at',
              key: 'generated_at',
              width: 180,
              render: (v: string) => v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '-',
            },
            {
              title: '起止时间',
              key: 'period',
              render: (_, r) => (
                <span style={{ fontSize: 12 }}>
                  {r.period_start ? dayjs(r.period_start).format('YYYY-MM-DD') : '-'} ~ {r.period_end ? dayjs(r.period_end).format('YYYY-MM-DD') : '-'}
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
