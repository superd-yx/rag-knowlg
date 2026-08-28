'use client';
import React, { useEffect, useRef, useState } from 'react';
import { Card, Row, Col, Table, Tag, Button, Modal, Radio, Statistic, message, Drawer, Space, Spin, Empty } from 'antd';
import { ReloadOutlined, PlayCircleOutlined } from '@ant-design/icons';
import { Line } from '@ant-design/charts';
import { opsApi } from '@/services/api';

export default function TestRunsTab() {
  const [runs, setRuns] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [runModalOpen, setRunModalOpen] = useState(false);
  const [scope, setScope] = useState('backend');
  const [starting, setStarting] = useState(false);
  const [reportDrawerVisible, setReportDrawerVisible] = useState(false);
  const [reportLoading, setReportLoading] = useState(false);
  const [reportData, setReportData] = useState<any>(null);
  const [currentRunId, setCurrentRunId] = useState<string>('');
  const [expandedFailures, setExpandedFailures] = useState<Record<string, boolean>>({});
  const pollingRef = useRef<any>(null);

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

  const handleViewReport = async (runId: string) => {
    setCurrentRunId(runId);
    setReportDrawerVisible(true);
    setReportLoading(true);
    try {
      const res = await opsApi.getTestReport(runId);
      setReportData(res.data?.data || res.data);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '获取报告失败');
      setReportData(null);
    } finally {
      setReportLoading(false);
    }
  };

  const toggleFailure = (key: string) => {
    setExpandedFailures((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  useEffect(() => {
    fetchData();
    return () => {
      if (pollingRef.current) {
        clearInterval(pollingRef.current);
        pollingRef.current = null;
      }
    };
  }, []);

  const handleRun = async () => {
    setStarting(true);
    try {
      await opsApi.runTests({ scope });
      message.success('已触发测试运行');
      setRunModalOpen(false);
      fetchData(); // 立即刷新一次
      // 启动轮询：每 5 秒一次，最多 60 次（5 分钟）
      if (pollingRef.current) clearInterval(pollingRef.current);
      let count = 0;
      pollingRef.current = setInterval(async () => {
        count++;
        await fetchData();
        // 检查是否所有 pending/running 都已终态
        const { data } = await opsApi.getTestRuns({ page_size: 50 });
        const stillRunning = (data?.data?.items || data?.items || []).some(
          (r: any) => r.status === 'pending' || r.status === 'running'
        );
        if (!stillRunning || count >= 60) {
          if (pollingRef.current) {
            clearInterval(pollingRef.current);
            pollingRef.current = null;
          }
        }
      }, 5000);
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
    <>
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
                const color = s === 'success' ? 'green' : s === 'failed' ? 'red' : s === 'skipped' ? 'orange' : s === 'running' ? 'blue' : 'default';
                return <Tag color={color}>{s}</Tag>;
              },
            },
            { title: '通过', dataIndex: 'passed', key: 'passed', width: 80 },
            { title: '失败', dataIndex: 'failed', key: 'failed', width: 80 },
            { title: '跳过', dataIndex: 'skipped', key: 'skipped', width: 80 },
            { title: '总耗时(ms)', dataIndex: 'duration_ms', key: 'duration_ms', width: 120 },
            { title: '开始时间', dataIndex: 'started_at', key: 'started_at' },
            {
              title: '操作',
              key: 'action',
              width: 100,
              render: (_, r) => (
                <Button
                  size="small"
                  type="link"
                  disabled={!r.total || r.total === 0}
                  onClick={() => handleViewReport(r.id)}
                >
                  查看报告
                </Button>
              ),
            },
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

      <Drawer
        title={`测试报告 - run #${currentRunId}`}
        open={reportDrawerVisible}
        onClose={() => { setReportDrawerVisible(false); setReportData(null); setExpandedFailures({}); }}
        width={900}
      >
        {reportLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>
        ) : reportData ? (
          <div>
            {/* testsuite 汇总 */}
            {(reportData.testsuites || []).map((suite: any, sIdx: number) => (
              <Card key={sIdx} size="small" title={suite.name || `Suite ${sIdx + 1}`} style={{ marginBottom: 12 }}>
                <Space size="large">
                  <Tag color="blue">总计 {suite.tests}</Tag>
                  <Tag color="#2D6A4F">通过 {suite.tests - (suite.failures || 0) - (suite.errors || 0) - (suite.skipped || 0)}</Tag>
                  <Tag color="#B91C1C">失败 {suite.failures || 0}</Tag>
                  <Tag color="#B7791F">错误 {suite.errors || 0}</Tag>
                  <Tag color="default">跳过 {suite.skipped || 0}</Tag>
                  <Tag color="purple">耗时 {(suite.time || 0)}s</Tag>
                </Space>
                {/* testcase 列表 */}
                <div style={{ marginTop: 12 }}>
                  {(suite.testcases || []).map((tc: any, tcIdx: number) => {
                    const key = `${sIdx}-${tcIdx}`;
                    const status = tc.status || 'passed';
                    const color = status === 'passed' ? 'green' : status === 'failure' ? 'red' : status === 'error' ? 'orange' : 'default';
                    const hasFailure = status === 'failure' || status === 'error';
                    const stack = tc.stack_trace || tc.failure || tc.error || '';
                    return (
                      <div key={key} style={{ marginBottom: 8, padding: 8, background: '#fafafa', borderRadius: 4 }}>
                        <Space>
                          <Tag color={color}>{status}</Tag>
                          <span style={{ fontWeight: 500 }}>{tc.name}</span>
                          {tc.classname && <span style={{ color: '#999', fontSize: 12 }}>{tc.classname}</span>}
                          {hasFailure && (
                            <Button size="small" type="link" onClick={() => toggleFailure(key)}>
                              {expandedFailures[key] ? '收起' : '展开堆栈'}
                            </Button>
                          )}
                        </Space>
                        {hasFailure && expandedFailures[key] && (
                          <pre style={{ background: '#f5f5f5', padding: 8, marginTop: 8, fontSize: 12, maxHeight: 300, overflow: 'auto', whiteSpace: 'pre-wrap' }}>
                            {stack.split('\n').slice(0, 20).join('\n')}
                          </pre>
                        )}
                      </div>
                    );
                  })}
                </div>
              </Card>
            ))}
            {/* 跳过用例（test_cases 模式下） */}
            {reportData.skipped_cases && reportData.skipped_cases.length > 0 && (
              <Card size="small" title={`跳过用例（${reportData.skipped_cases.length}）`} style={{ marginTop: 12 }}>
                {reportData.skipped_cases.map((sc: any, idx: number) => (
                  <div key={idx} style={{ marginBottom: 4 }}>
                    <Tag color="default">跳过</Tag>
                    <span style={{ fontWeight: 500 }}>{sc.name}</span>
                    <span style={{ color: '#999', marginLeft: 8 }}>{sc.reason}</span>
                  </div>
                ))}
              </Card>
            )}
          </div>
        ) : (
          <Empty description="无报告数据" />
        )}
      </Drawer>
    </>
  );
}
