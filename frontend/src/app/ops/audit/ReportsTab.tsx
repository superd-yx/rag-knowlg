'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Table, Button, Switch, Select, DatePicker, Modal, Tag, Descriptions,
  Dropdown, message,
} from 'antd';
import { PlusOutlined, ReloadOutlined, DownloadOutlined, EyeOutlined, DownOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { fmtTime } from '@/lib/time';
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

  const onExport = async (id: string, format: 'word' | 'pdf') => {
    try {
      const res = await opsApi.exportAuditReport(id, format);
      const blob = new Blob([res.data], { type: 'application/octet-stream' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `audit_report_${id}.${format === 'word' ? 'docx' : 'pdf'}`;
      a.click();
      window.URL.revokeObjectURL(url);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '导出失败');
    }
  };

  const onExportMenuClick = (id: string, key: string) => {
    if (key === 'json') {
      onDownload(id);
    } else if (key === 'word' || key === 'pdf') {
      onExport(id, key);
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

          <Card title="日报模板预览" size="small" style={{ marginBottom: 16 }}>
            <p style={{ color: '#999', fontSize: 12, marginTop: 0 }}>
              生成 Word / PDF 报表时将按以下结构输出（数据来源于报表 summary 字段）：
            </p>
            <Descriptions size="small" column={1} bordered>
              <Descriptions.Item label="标题">审计合规{`{周期类型}`}报告（如：审计合规日报）</Descriptions.Item>
              <Descriptions.Item label="元信息">周期类型 / 生成时间 / 起止时间 / 生成人</Descriptions.Item>
              <Descriptions.Item label="一、摘要">总操作数 / 失败数 / 活跃用户数 / 异常告警数</Descriptions.Item>
              <Descriptions.Item label="二、按操作类型分布">by_action TOP10（操作类型 + 次数）</Descriptions.Item>
              <Descriptions.Item label="三、按资源类型分布">by_resource TOP10（资源类型 + 次数）</Descriptions.Item>
              <Descriptions.Item label="四、TOP10 活跃用户">top_users（用户 ID + 操作数 + 失败数）</Descriptions.Item>
              <Descriptions.Item label="五、业务实体维度">by_business_entity TOP10（仅当存在时输出）</Descriptions.Item>
              <Descriptions.Item label="六、按日分布">by_day（日期 + 操作数）</Descriptions.Item>
              <Descriptions.Item label="页脚">本报告由 RAG 知识库系统自动生成 | 生成时间：UTC</Descriptions.Item>
            </Descriptions>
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
                showSizeChanger: true,
                showQuickJumper: true,
                showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`,
                pageSizeOptions: ['10', '20', '50'],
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
                      {r.period_start ? fmtTime(r.period_start, 'YYYY-MM-DD HH:mm') : '-'} ~ {r.period_end ? fmtTime(r.period_end, 'YYYY-MM-DD HH:mm') : '-'}
                    </span>
                  ),
                },
                { title: '生成时间', dataIndex: 'generated_at', key: 'generated_at', width: 160, render: (v: string) => v ? fmtTime(v, 'YYYY-MM-DD HH:mm') : '-' },
                { title: '生成人', dataIndex: 'generated_by', key: 'generated_by', width: 110, render: (v: string) => v ? v.slice(0, 8) : '系统' },
                {
                  title: '操作',
                  key: 'action',
                  width: 200,
                  render: (_, r) => (
                    <div>
                      <Button size="small" icon={<EyeOutlined />} onClick={() => onShowDetail(r.id)} style={{ marginRight: 4 }}>查看</Button>
                      <Dropdown.Button
                        size="small"
                        icon={<DownOutlined />}
                        onClick={() => onDownload(r.id)}
                        menu={{
                          items: [
                            { key: 'json', label: 'JSON' },
                            { key: 'word', label: 'Word' },
                            { key: 'pdf', label: 'PDF' },
                          ],
                          onClick: ({ key }) => onExportMenuClick(r.id, key),
                        }}
                      >
                        <DownloadOutlined /> JSON
                      </Dropdown.Button>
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
              <Descriptions.Item label="生成时间">{fmtTime(currentReport.generated_at)}</Descriptions.Item>
              <Descriptions.Item label="起止时间" span={2}>
                {fmtTime(currentReport.period_start)} ~ {fmtTime(currentReport.period_end)}
              </Descriptions.Item>
            </Descriptions>
            <p style={{ marginTop: 16 }}><strong>摘要（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 400 }}>
              {JSON.stringify(currentReport.summary, null, 2)}
            </pre>
            {currentReport.summary?.by_business_entity &&
              currentReport.summary.by_business_entity.length > 0 && (
                <div style={{ marginTop: 16 }}>
                  <strong>业务实体维度（TOP10）：</strong>
                  <Table
                    size="small"
                    rowKey={(record: any, idx?: number) => `${record.resource_type}-${record.resource_id}-${idx ?? 0}`}
                    dataSource={currentReport.summary.by_business_entity}
                    pagination={false}
                    style={{ marginTop: 8 }}
                    columns={[
                      { title: '资源类型', dataIndex: 'resource_type', key: 'resource_type' },
                      { title: '资源 ID', dataIndex: 'resource_id', key: 'resource_id' },
                      { title: '操作次数', dataIndex: 'count', key: 'count', width: 100 },
                    ]}
                  />
                </div>
              )}
          </div>
        )}
      </Modal>
    </div>
  );
}
