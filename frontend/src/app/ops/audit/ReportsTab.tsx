'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Table, Button, Switch, Select, DatePicker, Modal, Tag, Descriptions, message,
} from 'antd';
import { PlusOutlined, ReloadOutlined, DownloadOutlined, EyeOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { opsApi } from '@/services/api';

const PERIOD_OPTIONS = [
  { value: 'daily', label: '日报' },
  { value: 'weekly', label: '周报' },
  { value: 'monthly', label: '月报' },
];

export default function ReportsTab() {
  const [reports, setReports] = useState<any[]>([]);
  const [reportsTotal, setReportsTotal] = useState(0);
  const [reportsPage, setReportsPage] = useState(1);
  const [reportsLoading, setReportsLoading] = useState(false);
  const [schedule, setSchedule] = useState<any>({});
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [riskUsers, setRiskUsers] = useState<any[]>([]);
  const [riskUsersLoading, setRiskUsersLoading] = useState(false);
  const [genPeriodType, setGenPeriodType] = useState('daily');
  const [genRange, setGenRange] = useState<[dayjs.Dayjs, dayjs.Dayjs] | null>(null);
  const [generating, setGenerating] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [currentReport, setCurrentReport] = useState<any>(null);

  const fetchReports = useCallback(async (page = reportsPage) => {
    setReportsLoading(true);
    try {
      const res = await opsApi.getAuditReports({ page, page_size: 20 });
      setReports(res.data.data.items || []);
      setReportsTotal(res.data.data.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载报表失败');
    } finally {
      setReportsLoading(false);
    }
  }, [reportsPage]);

  const fetchSchedule = useCallback(async () => {
    setScheduleLoading(true);
    try {
      const res = await opsApi.getReportSchedule();
      setSchedule(res.data.data || {});
    } catch {
      // 静默
    } finally {
      setScheduleLoading(false);
    }
  }, []);

  const fetchRiskUsers = useCallback(async () => {
    setRiskUsersLoading(true);
    try {
      const res = await opsApi.getRiskUsers({ limit: 20 });
      setRiskUsers(res.data.data.items || []);
    } catch {
      // 静默
    } finally {
      setRiskUsersLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchReports(1);
    fetchSchedule();
    fetchRiskUsers();
  }, []);

  const onSaveSchedule = async () => {
    try {
      await opsApi.updateReportSchedule(schedule);
      message.success('订阅配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    }
  };

  const onGenerate = async () => {
    if (!genRange) {
      message.warning('请选择时间范围');
      return;
    }
    setGenerating(true);
    try {
      await opsApi.generateAuditReport({
        period_type: genPeriodType,
        period_start: genRange[0].toISOString(),
        period_end: genRange[1].toISOString(),
      });
      message.success('报表生成已触发');
      fetchReports(1);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '生成失败');
    } finally {
      setGenerating(false);
    }
  };

  const onDownload = async (id: string) => {
    try {
      const res = await opsApi.downloadAuditReport(id);
      const blob = new Blob([res.data], { type: 'application/octet-stream' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `audit_report_${id}.json`;
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '下载失败');
    }
  };

  const onShowDetail = async (id: string) => {
    try {
      const res = await opsApi.getAuditReport(id);
      setCurrentReport(res.data.data);
      setDetailOpen(true);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载详情失败');
    }
  };

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={16}>
          <Card title="报表订阅配置" size="small" loading={scheduleLoading} style={{ marginBottom: 16 }}>
            <Row gutter={16}>
              <Col span={8}>
                <div style={{ marginBottom: 8 }}>
                  <label>日报：</label>
                  <Switch
                    checked={schedule.daily_enabled}
                    onChange={(v) => setSchedule({ ...schedule, daily_enabled: v })}
                  />
                </div>
              </Col>
              <Col span={8}>
                <div style={{ marginBottom: 8 }}>
                  <label>周报：</label>
                  <Switch
                    checked={schedule.weekly_enabled}
                    onChange={(v) => setSchedule({ ...schedule, weekly_enabled: v })}
                  />
                </div>
              </Col>
              <Col span={8}>
                <div style={{ marginBottom: 8 }}>
                  <label>月报：</label>
                  <Switch
                    checked={schedule.monthly_enabled}
                    onChange={(v) => setSchedule({ ...schedule, monthly_enabled: v })}
                  />
                </div>
              </Col>
            </Row>
            <div style={{ marginTop: 8 }}>
              <label>收件人邮箱：</label>
              <Select
                mode="tags"
                style={{ width: '100%', marginTop: 4 }}
                placeholder="输入邮箱回车添加"
                value={schedule.email_recipients || []}
                onChange={(v) => setSchedule({ ...schedule, email_recipients: v })}
              />
            </div>
            <div style={{ marginTop: 8 }}>
              <Button type="primary" onClick={onSaveSchedule}>保存配置</Button>
            </div>
          </Card>

          <Card title="手动生成报表" size="small" style={{ marginBottom: 16 }}>
            <Row gutter={8} align="middle">
              <Col>
                <Select
                  style={{ width: 120 }}
                  value={genPeriodType}
                  onChange={setGenPeriodType}
                  options={PERIOD_OPTIONS}
                />
              </Col>
              <Col flex="auto">
                <DatePicker.RangePicker
                  style={{ width: '100%' }}
                  value={genRange as any}
                  onChange={(v) => setGenRange(v as any)}
                  showTime
                />
              </Col>
              <Col>
                <Button type="primary" icon={<PlusOutlined />} loading={generating} onClick={onGenerate}>
                  生成
                </Button>
              </Col>
            </Row>
          </Card>

          <Card
            title="报表历史"
            size="small"
            extra={<Button icon={<ReloadOutlined />} onClick={() => fetchReports()} loading={reportsLoading} size="small">刷新</Button>}
          >
            <Table
              size="small"
              rowKey="id"
              dataSource={reports}
              loading={reportsLoading}
              pagination={{
                current: reportsPage,
                pageSize: 20,
                total: reportsTotal,
                onChange: (p) => { setReportsPage(p); fetchReports(p); },
              }}
              columns={[
                {
                  title: '周期',
                  dataIndex: 'period_type',
                  key: 'period_type',
                  width: 80,
                  render: (v: string) => {
                    const t = PERIOD_OPTIONS.find((p) => p.value === v);
                    return <Tag>{t?.label || v}</Tag>;
                  },
                },
                {
                  title: '起止时间',
                  key: 'period',
                  render: (_, r) => (
                    <span style={{ fontSize: 12 }}>
                      {r.period_start ? dayjs(r.period_start).format('YYYY-MM-DD HH:mm') : '-'} ~ {r.period_end ? dayjs(r.period_end).format('YYYY-MM-DD HH:mm') : '-'}
                    </span>
                  ),
                },
                { title: '生成时间', dataIndex: 'generated_at', key: 'generated_at', width: 160, render: (v: string) => v ? dayjs(v).format('YYYY-MM-DD HH:mm') : '-' },
                { title: '生成人', dataIndex: 'generated_by', key: 'generated_by', width: 110, render: (v: string) => v ? v.slice(0, 8) : '系统' },
                {
                  title: '操作',
                  key: 'action',
                  width: 160,
                  render: (_, r) => (
                    <div>
                      <Button size="small" icon={<EyeOutlined />} onClick={() => onShowDetail(r.id)} style={{ marginRight: 4 }}>查看</Button>
                      <Button size="small" icon={<DownloadOutlined />} onClick={() => onDownload(r.id)} />
                    </div>
                  ),
                },
              ]}
            />
          </Card>
        </Col>
        <Col span={8}>
          <Card
            title="TOP 风险用户"
            size="small"
            extra={<Button icon={<ReloadOutlined />} onClick={fetchRiskUsers} loading={riskUsersLoading} size="small">刷新</Button>}
          >
            {riskUsers.length === 0 ? (
              <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无数据</div>
            ) : (
              riskUsers.map((u, idx) => (
                <div key={idx} style={{ padding: '8px 0', borderBottom: '1px solid #f0f0f0' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                    <span>
                      <Tag color={idx < 3 ? 'red' : 'default'}>#{idx + 1}</Tag>
                      {u.user_id ? u.user_id.slice(0, 8) : '-'}
                      {u.display_name && <span style={{ marginLeft: 8, color: '#999' }}>{u.display_name}</span>}
                    </span>
                    <strong style={{ color: '#ff4d4f' }}>{u.risk_score?.toFixed(1) || '0.0'}</strong>
                  </div>
                  <div style={{ fontSize: 11, color: '#999', marginTop: 4 }}>
                    失败 {u.failed_count || 0} · 非工作时间 {u.off_hours_count || 0} · 删除 {u.delete_count || 0}
                  </div>
                </div>
              ))
            )}
          </Card>
        </Col>
      </Row>

      <Modal
        title="报表详情"
        open={detailOpen}
        onCancel={() => setDetailOpen(false)}
        footer={null}
        width={720}
      >
        {currentReport && (
          <div>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label="周期类型">{currentReport.period_type}</Descriptions.Item>
              <Descriptions.Item label="生成时间">{currentReport.generated_at}</Descriptions.Item>
              <Descriptions.Item label="起止时间" span={2}>
                {currentReport.period_start} ~ {currentReport.period_end}
              </Descriptions.Item>
            </Descriptions>
            <p style={{ marginTop: 16 }}><strong>摘要（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 400 }}>
              {JSON.stringify(currentReport.summary, null, 2)}
            </pre>
          </div>
        )}
      </Modal>
    </div>
  );
}
