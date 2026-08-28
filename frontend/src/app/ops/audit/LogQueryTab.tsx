'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Table, Tag, Button, Form, Input, Select, DatePicker, Drawer, Statistic, message,
} from 'antd';
import { ReloadOutlined, DownloadOutlined, SearchOutlined } from '@ant-design/icons';
import { Line, Pie, Column } from '@ant-design/charts';
import dayjs from 'dayjs';
import { nowBeijing } from '@/lib/time';
import { opsApi, adminApi } from '@/services/api';

const { RangePicker } = DatePicker;

const ACTION_OPTIONS = ['login', 'logout', 'create', 'update', 'delete', 'approve', 'deploy', 'config_update', 'other'];
const RESOURCE_OPTIONS = ['knowledge', 'approval', 'admin', 'ops', 'auth', 'chat', 'analytics'];

export default function LogQueryTab() {
  const [logs, setLogs] = useState<any[]>([]);
  const [stats, setStats] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(50);
  const [detailOpen, setDetailOpen] = useState(false);
  const [currentLog, setCurrentLog] = useState<any>(null);
  const [form] = Form.useForm();

  const fetchLogs = useCallback(async (p = page, ps = pageSize) => {
    setLoading(true);
    try {
      const values = form.getFieldsValue();
      const params: any = { page: p, page_size: ps };
      if (values.time_range) {
        params.start_time = values.time_range[0].toISOString();
        params.end_time = values.time_range[1].toISOString();
      }
      if (values.user_id) params.user_id = values.user_id;
      if (values.action) params.action = values.action;
      if (values.resource_type) params.resource_type = values.resource_type;
      if (values.ip_address) params.ip_address = values.ip_address;
      if (values.keyword) params.keyword = values.keyword;
      const res = await opsApi.getAuditLogs(params);
      setLogs(res.data.data.items || []);
      setTotal(res.data.data.total || 0);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载审计日志失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, form]);

  const fetchStats = async () => {
    try {
      const res = await opsApi.getAuditStats();
      setStats(res.data.data);
    } catch (err: any) {
      // 静默失败
    }
  };

  const fetchUsers = async () => {
    try {
      const res = await adminApi.getSimpleUsers({ limit: 200 });
      setUsers(res.data.data.items || []);
    } catch (err) {
      // 静默
    }
  };

  useEffect(() => {
    fetchLogs(1);
    fetchStats();
    fetchUsers();
    const id = setInterval(fetchStats, 60000);
    return () => clearInterval(id);
  }, []);

  const onSearch = () => {
    setPage(1);
    fetchLogs(1);
  };

  const onReset = () => {
    form.resetFields();
    setPage(1);
    fetchLogs(1);
  };

  const onExport = async () => {
    try {
      const values = form.getFieldsValue();
      const params: any = { format: 'csv' };
      if (values.time_range) {
        params.start_time = values.time_range[0].toISOString();
        params.end_time = values.time_range[1].toISOString();
      }
      if (values.user_id) params.user_id = values.user_id;
      if (values.action) params.action = values.action;
      if (values.resource_type) params.resource_type = values.resource_type;
      if (values.ip_address) params.ip_address = values.ip_address;
      if (values.keyword) params.keyword = values.keyword;
      const res = await opsApi.exportAuditLogs(params);
      const blob = new Blob([res.data], { type: 'text/csv;charset=utf-8' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `audit_logs_${nowBeijing().format('YYYYMMDD_HHmmss')}.csv`;
      a.click();
      window.URL.revokeObjectURL(url);
      message.success('导出成功');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '导出失败');
    }
  };

  const showDetail = async (logId: string) => {
    try {
      const res = await opsApi.getAuditLog(logId);
      setCurrentLog(res.data.data);
      setDetailOpen(true);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载详情失败');
    }
  };

  const statusColor = (status?: number) => {
    if (!status) return 'default';
    if (status < 300) return 'green';
    if (status < 400) return 'blue';
    if (status < 500) return 'orange';
    return 'red';
  };

  // 提取修改前/后 JSON（优先顶层 before_value/after_value，兼容 detail 内 before/after、old_value/new_value）
  const extractDiff = (r: any): { before: any; after: any } => {
    const d = r?.detail || {};
    return {
      before: r?.before_value ?? d?.before ?? d?.old_value ?? d?.before_value,
      after: r?.after_value ?? d?.after ?? d?.new_value ?? d?.after_value,
    };
  };

  const renderDiff = (r: any) => {
    const { before, after } = extractDiff(r);
    return (
      <div className="audit-diff">
        {before !== undefined && before !== null && (
          <div className="audit-diff-col">
            <div className="audit-diff-label">修改前</div>
            <pre className="audit-diff-pre before">{JSON.stringify(before, null, 2)}</pre>
          </div>
        )}
        {after !== undefined && after !== null && (
          <div className="audit-diff-col">
            <div className="audit-diff-label">修改后</div>
            <pre className="audit-diff-pre after">{JSON.stringify(after, null, 2)}</pre>
          </div>
        )}
      </div>
    );
  };

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}><Card><Statistic title="今日操作总数" value={stats?.today_total ?? 0} /></Card></Col>
        <Col span={6}><Card><Statistic title="今日活跃用户" value={stats?.today_users ?? 0} /></Card></Col>
        <Col span={6}><Card><Statistic title="今日失败操作" value={stats?.today_failed ?? 0} valueStyle={{ color: (stats?.today_failed ?? 0) > 0 ? '#ff4d4f' : undefined }} /></Card></Col>
        <Col span={6}><Card><Statistic title="今日异常 IP" value={stats?.today_ips ?? 0} /></Card></Col>
      </Row>

      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={12}>
          <Card title="操作趋势（近 30 天）" size="small">
            {(stats?.by_day || []).length === 0 ? (
              <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无数据</div>
            ) : (
              <Line
                data={stats?.by_day || []}
                xField="day"
                yField="count"
                height={200}
              />
            )}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="操作类型分布" size="small">
            {(stats?.by_action || []).length === 0 ? (
              <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无数据</div>
            ) : (
              <Pie
                data={stats?.by_action || []}
                angleField="count"
                colorField="action"
                height={200}
                radius={0.8}
                legend={{ position: 'right' }}
              />
            )}
          </Card>
        </Col>
      </Row>

      <Card title="TOP 10 活跃用户" size="small" style={{ marginBottom: 16 }}>
        {(stats?.by_user || []).length === 0 ? (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无数据</div>
        ) : (
          <Column
            data={stats?.by_user || []}
            xField="display_name"
            yField="count"
            height={200}
            conversionTag={{ visible: false }}
          />
        )}
      </Card>

      <Card title="筛选条件" size="small" style={{ marginBottom: 16 }}>
        <Form form={form} layout="inline">
          <Form.Item name="time_range" label="时间范围">
            <RangePicker
              ranges={{
                '今天': [dayjs().startOf('day'), dayjs()],
                '近 7 天': [dayjs().subtract(7, 'day'), dayjs()],
                '近 30 天': [dayjs().subtract(30, 'day'), dayjs()],
                '近 90 天': [dayjs().subtract(90, 'day'), dayjs()],
              }}
              showTime
            />
          </Form.Item>
          <Form.Item name="user_id" label="用户">
            <Select
              style={{ width: 180 }}
              showSearch
              placeholder="选择用户"
              optionFilterProp="label"
              options={users.map((u) => ({ label: u.display_name || u.username, value: u.id }))}
              allowClear
            />
          </Form.Item>
          <Form.Item name="action" label="操作类型">
            <Select style={{ width: 140 }} allowClear options={ACTION_OPTIONS.map((a) => ({ label: a, value: a }))} />
          </Form.Item>
          <Form.Item name="resource_type" label="资源类型">
            <Select style={{ width: 140 }} allowClear options={RESOURCE_OPTIONS.map((a) => ({ label: a, value: a }))} />
          </Form.Item>
          <Form.Item name="ip_address" label="IP">
            <Input style={{ width: 140 }} allowClear placeholder="模糊匹配" />
          </Form.Item>
          <Form.Item name="keyword" label="关键词">
            <Input style={{ width: 180 }} allowClear placeholder="detail 内容" />
          </Form.Item>
          <Form.Item>
            <Button type="primary" icon={<SearchOutlined />} onClick={onSearch}>查询</Button>
            <Button style={{ marginLeft: 8 }} onClick={onReset}>重置</Button>
            <Button style={{ marginLeft: 8 }} icon={<DownloadOutlined />} onClick={onExport}>导出 CSV</Button>
            <Button style={{ marginLeft: 8 }} icon={<ReloadOutlined />} loading={loading} onClick={() => fetchLogs()}>刷新</Button>
          </Form.Item>
        </Form>
      </Card>

      <Card title={`审计日志列表（共 ${total} 条）`} size="small">
        <Table
          size="small"
          rowKey="id"
          dataSource={logs}
          loading={loading}
          expandable={{
            expandedRowRender: renderDiff,
            rowExpandable: (r) => {
              const { before, after } = extractDiff(r);
              return (before !== undefined && before !== null) || (after !== undefined && after !== null);
            },
          }}
          pagination={{
            current: page,
            pageSize: pageSize,
            total,
            showSizeChanger: true,
            pageSizeOptions: ['50', '100', '200'],
            onChange: (p, ps) => { setPage(p); setPageSize(ps); fetchLogs(p, ps); },
          }}
          columns={[
            { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 180 },
            { title: '用户', key: 'user', width: 120, render: (_, r) => r.user_id ? r.user_id.slice(0, 8) : '-' },
            { title: '操作', dataIndex: 'action', key: 'action', width: 110, render: (v: string) => <Tag>{v}</Tag> },
            { title: '资源类型', dataIndex: 'resource_type', key: 'resource_type', width: 110 },
            { title: '资源 ID', key: 'resource_id', width: 110, render: (_, r) => r.resource_id ? r.resource_id.slice(0, 8) : '-' },
            { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 130 },
            {
              title: '状态',
              key: 'status',
              width: 80,
              render: (_, r) => {
                const s = r.detail?.status;
                return <Tag color={statusColor(s)}>{s || '-'}</Tag>;
              },
            },
            { title: '耗时(ms)', key: 'duration', width: 100, render: (_, r) => r.detail?.duration_ms ?? '-' },
            {
              title: '操作',
              key: 'action_btn',
              width: 100,
              render: (_, r) => <Button size="small" onClick={() => showDetail(r.id)}>详情</Button>,
            },
          ]}
        />
      </Card>

      <Drawer
        title="审计日志详情"
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={640}
      >
        {currentLog && (
          <div>
            <p><strong>时间：</strong>{currentLog.created_at}</p>
            <p><strong>用户 ID：</strong>{currentLog.user_id || '-'}</p>
            <p><strong>租户 ID：</strong>{currentLog.tenant_id || '-'}</p>
            <p><strong>操作类型：</strong>{currentLog.action}</p>
            <p><strong>资源类型：</strong>{currentLog.resource_type || '-'}</p>
            <p><strong>资源 ID：</strong>{currentLog.resource_id || '-'}</p>
            <p><strong>IP：</strong>{currentLog.ip_address || '-'}</p>
            <p><strong>User-Agent：</strong>{currentLog.user_agent || '-'}</p>
            <p><strong>详情（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto' }}>
              {JSON.stringify(currentLog.detail, null, 2)}
            </pre>
          </div>
        )}
      </Drawer>
    </div>
  );
}
