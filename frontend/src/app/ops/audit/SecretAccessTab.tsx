'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Table, Button, DatePicker, Modal, Tag, Descriptions, Statistic, message,
} from 'antd';
import { PlusOutlined, ReloadOutlined, EyeOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { fmtTime } from '@/lib/time';
import { opsApi } from '@/services/api';

/**
 * M7: 密级维度 Tab——展示 secret_access_weekly 密级周报
 *
 * 数据来源：GET /ops/audit/reports?period_type=secret_access_weekly
 * 生成入口：POST /ops/audit/reports/generate {period_type: secret_access_weekly}
 */
export default function SecretAccessTab() {
  const [reports, setReports] = useState<any[]>([]);
  const [reportsTotal, setReportsTotal] = useState(0);
  const [reportsPage, setReportsPage] = useState(1);
  const [reportsLoading, setReportsLoading] = useState(false);
  const [genRange, setGenRange] = useState<[dayjs.Dayjs, dayjs.Dayjs] | null>(null);
  const [generating, setGenerating] = useState(false);
  const [detailOpen, setDetailOpen] = useState(false);
  const [currentReport, setCurrentReport] = useState<any>(null);

  const fetchReports = useCallback(async (page = reportsPage) => {
    setReportsLoading(true);
    try {
      const res = await opsApi.getAuditReports({ page, page_size: 20, period_type: 'secret_access_weekly' });
      setReports(res.data.data.items || []);
      setReportsTotal(res.data.data.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载密级周报失败');
    } finally {
      setReportsLoading(false);
    }
  }, [reportsPage]);

  useEffect(() => {
    fetchReports(1);
  }, []);

  const onGenerate = async () => {
    if (!genRange) {
      message.warning('请选择时间范围');
      return;
    }
    setGenerating(true);
    try {
      await opsApi.generateAuditReport({
        period_type: 'secret_access_weekly',
        period_start: genRange[0].toISOString(),
        period_end: genRange[1].toISOString(),
      });
      message.success('密级周报生成已触发');
      fetchReports(1);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '生成失败');
    } finally {
      setGenerating(false);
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

  const summary = currentReport?.summary || {};
  const byUser = summary.by_user || [];

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card size="small"><Statistic title="敏感访问次数" value={summary.total_sensitive_access ?? 0} /></Card>
        </Col>
        <Col span={6}>
          <Card size="small"><Statistic title="被拦截次数" value={summary.blocked_count ?? 0} valueStyle={{ color: (summary.blocked_count ?? 0) > 0 ? '#ff4d4f' : undefined }} /></Card>
        </Col>
        <Col span={6}>
          <Card size="small"><Statistic title="令牌签发" value={summary.token_issued ?? 0} /></Card>
        </Col>
        <Col span={6}>
          <Card size="small"><Statistic title="令牌使用" value={summary.token_used ?? 0} /></Card>
        </Col>
      </Row>

      <Card title="生成密级周报（secret_access_weekly）" size="small" style={{ marginBottom: 16 }}>
        <Row gutter={8} align="middle">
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
        <p style={{ color: '#999', fontSize: 12, marginBottom: 0, marginTop: 8 }}>
          按用户汇总 secret/confidential 访问次数、被拦截次数（allowed=false）、令牌使用情况；由审计日志中的
          retrieve / document_access_attempt / token_issued / token_used 事件聚合。
        </p>
      </Card>

      <Card
        title="密级周报历史"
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
              title: '敏感访问',
              key: 'sensitive',
              width: 100,
              render: (_, r) => r.summary?.total_sensitive_access ?? '-',
            },
            {
              title: '拦截',
              key: 'blocked',
              width: 80,
              render: (_, r) => <Tag color={(r.summary?.blocked_count ?? 0) > 0 ? 'red' : 'default'}>{r.summary?.blocked_count ?? 0}</Tag>,
            },
            {
              title: '令牌 签发/使用',
              key: 'token',
              width: 110,
              render: (_, r) => `${r.summary?.token_issued ?? 0} / ${r.summary?.token_used ?? 0}`,
            },
            {
              title: '操作',
              key: 'action',
              width: 100,
              render: (_, r) => <Button size="small" icon={<EyeOutlined />} onClick={() => onShowDetail(r.id)}>查看</Button>,
            },
          ]}
        />
      </Card>

      <Modal
        title="密级周报详情"
        open={detailOpen}
        onCancel={() => setDetailOpen(false)}
        footer={null}
        width={760}
      >
        {currentReport && (
          <div>
            <Descriptions size="small" column={2} bordered>
              <Descriptions.Item label="周期类型">{currentReport.period_type}</Descriptions.Item>
              <Descriptions.Item label="生成时间">{fmtTime(currentReport.generated_at)}</Descriptions.Item>
              <Descriptions.Item label="起止时间" span={2}>
                {fmtTime(currentReport.period_start)} ~ {fmtTime(currentReport.period_end)}
              </Descriptions.Item>
              <Descriptions.Item label="敏感访问">{summary.total_sensitive_access ?? 0}</Descriptions.Item>
              <Descriptions.Item label="被拦截">{summary.blocked_count ?? 0}</Descriptions.Item>
              <Descriptions.Item label="令牌签发">{summary.token_issued ?? 0}</Descriptions.Item>
              <Descriptions.Item label="令牌使用">{summary.token_used ?? 0}</Descriptions.Item>
            </Descriptions>
            <p style={{ marginTop: 16 }}><strong>按用户汇总：</strong></p>
            <Table
              size="small"
              rowKey={(record: any, idx?: number) => `${record.user_id}-${idx ?? 0}`}
              dataSource={byUser}
              pagination={byUser.length > 10 ? { pageSize: 10 } : false}
              columns={[
                { title: '用户 ID', dataIndex: 'user_id', key: 'user_id', render: (v: string) => v.slice(0, 8) },
                { title: '敏感访问', dataIndex: 'sensitive_access', key: 'sensitive_access', width: 100 },
                { title: '被拦截', dataIndex: 'blocked', key: 'blocked', width: 90, render: (v: number) => v > 0 ? <Tag color="red">{v}</Tag> : v ?? 0 },
                { title: '令牌使用', dataIndex: 'token_used', key: 'token_used', width: 90 },
                { title: '涉及密级', dataIndex: 'classifications', key: 'classifications', render: (v: string[]) => (v || []).map((c) => <Tag key={c} color={c === 'secret' ? 'red' : 'orange'}>{c}</Tag>) },
              ]}
            />
            <p style={{ marginTop: 16 }}><strong>完整摘要（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 260 }}>
              {JSON.stringify(currentReport.summary, null, 2)}
            </pre>
          </div>
        )}
      </Modal>
    </div>
  );
}
