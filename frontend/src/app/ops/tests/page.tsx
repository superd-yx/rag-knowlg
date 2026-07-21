'use client';
import React, { useEffect, useState } from 'react';
import { Card, Row, Col, Table, Tag, Button, Modal, Radio, Statistic, message } from 'antd';
import { ReloadOutlined, PlayCircleOutlined } from '@ant-design/icons';
import { Line } from '@ant-design/charts';
import { opsApi } from '@/services/api';

export default function TestsPage() {
  const [runs, setRuns] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [scope, setScope] = useState('backend');
  const [starting, setStarting] = useState(false);

  const fetchData = async () => {
    setLoading(true);
    try {
      const res = await opsApi.getTestRuns({ page_size: 50 });
      setRuns(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
  }, []);

  const handleRun = async () => {
    setStarting(true);
    try {
      await opsApi.runTests({ scope });
      message.success('测试已触发');
      setRunModalOpen(false);
      setTimeout(fetchData, 3000);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '触发失败');
    } finally {
      setStarting(false);
    }
  };

  const lastRun = runs[0];
  const todayRuns = runs.filter((r) => r.started_at?.startsWith(new Date().toISOString().slice(0, 10))).length;
  const passedRate = runs.length ? ((runs.reduce((sum, r) => sum + (r.passed || 0), 0) / runs.reduce((sum, r) => sum + (r.total || 1), 0)) * 100).toFixed(1) : '0';
  const avgDuration = runs.length ? Math.round(runs.reduce((sum, r) => sum + (r.duration_ms || 0), 0) / runs.length) : 0;

  // 趋势数据（近 30 天每日通过率）
  const trendData: any[] = [];
  const dayMap = new Map<string, { passed: number; total: number }>();
  runs.forEach((r) => {
    if (!r.started_at) return;
    const day = r.started_at.slice(0, 10);
    if (!dayMap.has(day)) dayMap.set(day, { passed: 0, total: 0 });
    const d = dayMap.get(day)!;
    d.passed += r.passed || 0;
    d.total += r.total || 0;
  });
  dayMap.forEach((v, k) => {
    trendData.push({ day: k, pass_rate: v.total ? +((v.passed / v.total) * 100).toFixed(2) : 0 });
  });
  trendData.sort((a, b) => a.day.localeCompare(b.day));

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card>
            <Statistic
              title="最近一次状态"
              value={lastRun?.status || '--'}
              valueStyle={{ color: lastRun?.status === 'success' ? '#52c41a' : lastRun?.status === 'failed' ? '#ff4d4f' : '#1890ff' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="今日运行数" value={todayRuns} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="通过率（近 50 次）" value={passedRate} suffix="%" /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="平均耗时" value={avgDuration} suffix="ms" /></Card>
        </Col>
      </Row>

      <Card title="测试通过率趋势（近 30 天）" size="small" style={{ marginBottom: 16 }}>
        {trendData.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无数据</div>
        ) : (
          <Line
            data={trendData}
            xField="day"
            yField="pass_rate"
            height={240}
            yAxis={{ min: 0, max: 100, label: { formatter: (v: string) => `${v}%` } }}
            tooltip={{ formatter: (d: any) => ({ name: '通过率', value: `${d.pass_rate}%` }) }}
          />
        )}
      </Card>

      <Card
        title="测试运行历史"
        size="small"
        extra={
          <span>
            <Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading} style={{ marginRight: 8 }}>刷新</Button>
            <Button type="primary" icon={<PlayCircleOutlined />} onClick={() => setRunModalOpen(true)}>触发测试</Button>
          </span>
        }
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={runs}
          pagination={{ pageSize: 15 }}
          columns={[
            { title: '范围', dataIndex: 'scope', key: 'scope', width: 100 },
            {
              title: '状态',
              dataIndex: 'status',
              key: 'status',
              render: (s: string) => {
                const color = s === 'success' ? 'green' : s === 'failed' ? 'red' : 'blue';
                return <Tag color={color}>{s}</Tag>;
              },
            },
            { title: '通过', dataIndex: 'passed', key: 'passed', width: 80 },
            { title: '失败', dataIndex: 'failed', key: 'failed', width: 80 },
            { title: '跳过', dataIndex: 'skipped', key: 'skipped', width: 80 },
            { title: '总耗时(ms)', dataIndex: 'duration_ms', key: 'duration_ms', width: 120 },
            { title: '开始时间', dataIndex: 'started_at', key: 'started_at' },
          ]}
        />
      </Card>

      <Modal
        title="触发测试"
        open={runModalOpen}
        onCancel={() => setRunModalOpen(false)}
        onOk={handleRun}
        confirmLoading={starting}
        okText="开始测试"
      >
        <label>测试范围：</label>
        <Radio.Group value={scope} onChange={(e) => setScope(e.target.value)} style={{ marginLeft: 8 }}>
          <Radio.Button value="backend">backend</Radio.Button>
          <Radio.Button value="frontend">frontend</Radio.Button>
          <Radio.Button value="all">all</Radio.Button>
        </Radio.Group>
      </Modal>
    </div>
  );
}
