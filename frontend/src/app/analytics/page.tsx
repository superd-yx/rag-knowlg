'use client';
import React, { useState, useEffect, useMemo } from 'react';
import { Card, Row, Col, Statistic, Spin, Tabs, DatePicker, Table, Empty } from 'antd';
import {
  BookOutlined, MessageOutlined, UserOutlined, ClockCircleOutlined,
  ThunderboltOutlined, RiseOutlined, CheckCircleOutlined, RocketOutlined,
  DatabaseOutlined, AlertOutlined, TeamOutlined,
} from '@ant-design/icons';
import { Line, Column, Pie } from '@ant-design/charts';
import { analyticsApi, chatApi } from '@/services/api';
import { AnalyticsOverview, HotQuestion } from '@/types';
import dayjs, { Dayjs } from 'dayjs';

const { RangePicker } = DatePicker;

type TimeRange = [Dayjs, Dayjs];

/** 将时间范围转换为天数 */
const rangeToDays = (range: TimeRange): number => Math.max(1, range[1].diff(range[0], 'day') + 1);

/** 生成确定性 mock 每日趋势数据（非随机，避免重渲染抖动） */
const genMockDailyTrend = (days: number, base: number, variance: number): { date: string; value: number }[] => {
  const data: { date: string; value: number }[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const date = dayjs().subtract(i, 'day').format('YYYY-MM-DD');
    const noise = Math.sin(i * 1.7) * variance + Math.cos(i * 0.9) * variance * 0.5;
    const value = Math.max(0, Math.round(base + noise));
    data.push({ date, value });
  }
  return data;
};

/** 生成 mock 百分比趋势（0-100） */
const genMockPercentTrend = (days: number, base: number, variance: number): { date: string; value: number }[] => {
  const data: { date: string; value: number }[] = [];
  for (let i = days - 1; i >= 0; i--) {
    const date = dayjs().subtract(i, 'day').format('YYYY-MM-DD');
    const noise = Math.sin(i * 1.3) * variance;
    const value = Math.min(100, Math.max(0, Math.round(base + noise)));
    data.push({ date, value });
  }
  return data;
};

const EmptyChart: React.FC = () => (
  <div style={{ height: 300, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#999' }}>暂无数据</div>
);

// ==================== Tab 1: 知识库概览 ====================
const KnowledgeOverviewTab: React.FC<{ timeRange: TimeRange }> = ({ timeRange }) => {
  const days = rangeToDays(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [knowledgeData, setKnowledgeData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, kn] = await Promise.all([
          analyticsApi.getOverview(),
          analyticsApi.getKnowledge(days),
        ]);
        setOverview(ov.data.data);
        setKnowledgeData(kn.data.data);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
  }, [days]);

  // TODO: 后端补齐知识热度 TOP10 接口
  const mockHotKnowledge = useMemo(() => ([
    { name: 'SOP操作规范', value: 156 },
    { name: '设备维护手册', value: 134 },
    { name: '安全规程', value: 98 },
    { name: '质量标准', value: 87 },
    { name: '工艺流程', value: 76 },
    { name: '物料规格', value: 65 },
    { name: '检验规范', value: 54 },
    { name: '应急预案', value: 43 },
    { name: '培训资料', value: 38 },
    { name: '管理制度', value: 32 },
  ]), []);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const typeDistribution = (knowledgeData?.type_distribution || []).map((t: any) => ({ type: t.type || '未知', count: t.count }));
  const statusDistribution = (knowledgeData?.status_distribution || []).map((s: any) => ({ name: s.status || '未知', value: s.count }));
  const dailyNew = knowledgeData?.daily_new || [];
  const todayNew = dailyNew.length > 0 ? dailyNew[dailyNew.length - 1]?.count || 0 : 0;

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title="知识总量" value={overview?.knowledge.total_items || 0} prefix={<BookOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title="今日新增" value={todayNew} prefix={<RiseOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title="待审核数" value={overview?.knowledge.pending_review || 0} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} valueStyle={{ color: '#faad14' }} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="文档类型分布">
            {typeDistribution.length > 0 ? <Pie data={typeDistribution} angleField="count" colorField="type" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="知识状态分布">
            {statusDistribution.length > 0 ? <Column data={statusDistribution} xField="name" yField="value" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="知识热度 TOP10">
            <Column data={mockHotKnowledge} xField="name" yField="value" height={300} />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 2: 对话分析 ====================
const ChatAnalysisTab: React.FC<{ timeRange: TimeRange }> = ({ timeRange }) => {
  const days = rangeToDays(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [chatData, setChatData] = useState<any>(null);
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ch, hq] = await Promise.all([
          analyticsApi.getOverview(),
          analyticsApi.getChat(days),
          chatApi.getHotQuestions(),
        ]);
        setOverview(ov.data.data);
        setChatData(ch.data.data);
        setHotQuestions(hq.data.data?.items || []);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
  }, [days]);

  // TODO: 后端补齐满意度趋势接口
  const satisfactionTrend = useMemo(() => genMockPercentTrend(days, 85, 8), [days]);

  // TODO: 后端补齐未命中问题 TOP20 接口
  const mockMissedQuestions = useMemo(() => ([
    { key: '1', question: '如何处理设备故障代码E-102？', count: 8 },
    { key: '2', question: '最新版环保排放标准是什么？', count: 6 },
    { key: '3', question: 'CNC机床校准步骤详解', count: 5 },
    { key: '4', question: '供应商资质审核流程', count: 4 },
    { key: '5', question: '产品追溯码如何生成？', count: 4 },
  ]), []);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const totalMessages = chatData?.total_messages || 0;
  const dailyAvg = days > 0 ? Math.round(totalMessages / days) : 0;
  const avgLatency = chatData?.avg_latency_ms || 0;

  const hotQuestionColumns = [
    { title: '排名', render: (_: any, __: any, index: number) => index + 1, width: 60 },
    { title: '问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '分类', dataIndex: 'category', key: 'category', width: 120, render: (c: string) => c || '-' },
  ];

  const missedColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '未命中问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '出现次数', dataIndex: 'count', key: 'count', width: 100 },
  ];

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title="对话总量" value={overview?.chat.total_sessions || 0} prefix={<MessageOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title="日均消息数" value={dailyAvg} prefix={<ThunderboltOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title="平均响应时间" value={avgLatency ? `${avgLatency}ms` : '--'} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="满意度趋势">
            <Line data={satisfactionTrend} xField="date" yField="value" height={300} smooth />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="热门问题 TOP20">
            <Table
              dataSource={hotQuestions.slice(0, 20)}
              columns={hotQuestionColumns}
              rowKey="id"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
              locale={{ emptyText: <Empty description="暂无数据" /> }}
            />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="未命中问题 TOP20">
            <Table
              dataSource={mockMissedQuestions}
              columns={missedColumns}
              rowKey="key"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 3: 质量分析 ====================
const QualityAnalysisTab: React.FC<{ timeRange: TimeRange }> = ({ timeRange }) => {
  const days = rangeToDays(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [qualityData, setQualityData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ql] = await Promise.all([
          analyticsApi.getOverview(),
          analyticsApi.getQuality(),
        ]);
        setOverview(ov.data.data);
        setQualityData(ql.data.data);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
  }, [days]);

  // TODO: 后端补齐准确率/召回率每日趋势接口
  const accuracyTrend = useMemo(() => genMockPercentTrend(days, 88, 6), [days]);
  const recallTrend = useMemo(() => genMockPercentTrend(days, 82, 8), [days]);

  // TODO: 后端补齐低质量分布接口
  const mockLowQualityDist = useMemo(() => ([
    { type: '回答不相关', count: 12 },
    { type: '信息不完整', count: 8 },
    { type: '格式错误', count: 5 },
    { type: '引用错误', count: 3 },
  ]), []);

  const ratingDistribution = (qualityData?.rating_distribution || []).map((r: any) => ({
    type: `${r.rating}星`,
    count: r.count,
  }));

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #13c2c2' }}>
            <Statistic
              title="召回率 (Recall)"
              value={overview?.quality?.recall_rate != null ? `${(overview.quality.recall_rate * 100).toFixed(1)}%` : '--'}
              prefix={<RiseOutlined style={{ color: '#13c2c2' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #eb2f96' }}>
            <Statistic
              title="准确率 (Accuracy)"
              value={overview?.quality?.accuracy_rate != null ? `${(overview.quality.accuracy_rate * 100).toFixed(1)}%` : '--'}
              prefix={<CheckCircleOutlined style={{ color: '#eb2f96' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #fa8c16' }}>
            <Statistic
              title="平均回复耗时"
              value={overview?.quality?.avg_latency_ms != null ? `${overview.quality.avg_latency_ms}ms` : '--'}
              prefix={<ThunderboltOutlined style={{ color: '#fa8c16' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic
              title="平均首Token时间"
              value={overview?.quality?.avg_ttft_ms != null ? `${overview.quality.avg_ttft_ms}ms` : '--'}
              prefix={<RocketOutlined style={{ color: '#1677ff' }} />}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="准确率趋势">
            <Line data={accuracyTrend} xField="date" yField="value" height={300} smooth />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="召回率趋势">
            <Line data={recallTrend} xField="date" yField="value" height={300} smooth />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="低质量分布">
            <Pie data={mockLowQualityDist} angleField="count" colorField="type" height={300} />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="反馈评分分布">
            {ratingDistribution.length > 0 ? <Pie data={ratingDistribution} angleField="count" colorField="type" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 4: 用户分析 ====================
const UserAnalysisTab: React.FC<{ timeRange: TimeRange }> = ({ timeRange }) => {
  const days = rangeToDays(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [usersData, setUsersData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, us] = await Promise.all([
          analyticsApi.getOverview(),
          analyticsApi.getUsers(days),
        ]);
        setOverview(ov.data.data);
        setUsersData(us.data.data);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
  }, [days]);

  // TODO: 后端补齐部门排行接口
  const mockDeptRanking = useMemo(() => ([
    { name: '生产部', value: 45 },
    { name: '技术部', value: 38 },
    { name: '质检部', value: 32 },
    { name: '设备部', value: 28 },
    { name: '安全部', value: 22 },
    { name: '采购部', value: 18 },
    { name: '仓储部', value: 15 },
    { name: '行政部', value: 10 },
  ]), []);

  // TODO: 后端补齐留存率接口
  const mockRetentionTrend = useMemo(() => genMockPercentTrend(days, 72, 10), [days]);

  // TODO: 后端补齐新增用户接口
  const mockNewUsers = useMemo(() => Math.round((overview?.users.total_users || 0) * 0.1), [overview?.users.total_users]);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const roleDistribution = (usersData?.role_distribution || []).map((r: any) => ({
    name: r.role || '未知',
    value: r.count,
  }));

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title="活跃用户" value={usersData?.active_users || 0} prefix={<TeamOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title="新增用户" value={mockNewUsers} prefix={<UserOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic title="用户总数" value={overview?.users.total_users || 0} prefix={<UserOutlined style={{ color: '#722ed1' }} />} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="用户角色分布">
            {roleDistribution.length > 0 ? <Column data={roleDistribution} xField="name" yField="value" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="部门活跃度排行">
            <Column data={mockDeptRanking} xField="name" yField="value" height={300} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="用户留存率趋势">
            <Line data={mockRetentionTrend} xField="date" yField="value" height={300} smooth />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 5: 系统监控 ====================
const SystemMonitorTab: React.FC<{ timeRange: TimeRange }> = ({ timeRange }) => {
  const days = rangeToDays(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const ov = await analyticsApi.getOverview();
        setOverview(ov.data.data);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
  }, [days]);

  // TODO: 后端补齐 API 调用量接口
  const apiCallTrend = useMemo(() => genMockDailyTrend(days, 500, 150), [days]);

  // TODO: 后端补齐错误率接口
  const mockErrorRate = useMemo(() => (Math.sin(days * 0.3) * 0.5 + 1.2).toFixed(2), [days]);

  // TODO: 后端补齐存储使用量接口
  const mockStorageUsed = useMemo(() => ({
    total: 500,
    used: 187,
    percent: 37.4,
  }), []);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic
              title="平均延迟"
              value={overview?.quality?.avg_latency_ms != null ? `${overview.quality.avg_latency_ms}ms` : '--'}
              prefix={<ThunderboltOutlined style={{ color: '#1677ff' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #ff4d4f' }}>
            <Statistic
              title="错误率"
              value={`${mockErrorRate}%`}
              prefix={<AlertOutlined style={{ color: '#ff4d4f' }} />}
              valueStyle={{ color: '#ff4d4f' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic
              title="存储使用量"
              value={`${mockStorageUsed.used}GB / ${mockStorageUsed.total}GB`}
              prefix={<DatabaseOutlined style={{ color: '#52c41a' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic
              title="存储使用率"
              value={`${mockStorageUsed.percent}%`}
              prefix={<DatabaseOutlined style={{ color: '#722ed1' }} />}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="API 调用量趋势">
            <Line data={apiCallTrend} xField="date" yField="value" height={350} />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== 主页面 ====================
export default function AnalyticsPage() {
  const [timeRange, setTimeRange] = useState<TimeRange>([dayjs().subtract(6, 'day'), dayjs()]);

  const items = [
    { key: 'knowledge', label: '知识库概览', children: <KnowledgeOverviewTab timeRange={timeRange} /> },
    { key: 'chat', label: '对话分析', children: <ChatAnalysisTab timeRange={timeRange} /> },
    { key: 'quality', label: '质量分析', children: <QualityAnalysisTab timeRange={timeRange} /> },
    { key: 'user', label: '用户分析', children: <UserAnalysisTab timeRange={timeRange} /> },
    { key: 'system', label: '系统监控', children: <SystemMonitorTab timeRange={timeRange} /> },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>数据看板</h1>
        <RangePicker
          value={timeRange}
          onChange={(dates) => {
            if (dates && dates[0] && dates[1]) {
              setTimeRange([dates[0], dates[1]]);
            }
          }}
          presets={[
            { label: '今天', value: [dayjs(), dayjs()] },
            { label: '近7天', value: [dayjs().subtract(6, 'day'), dayjs()] },
            { label: '近30天', value: [dayjs().subtract(29, 'day'), dayjs()] },
            { label: '近90天', value: [dayjs().subtract(89, 'day'), dayjs()] },
          ]}
          allowClear={false}
        />
      </div>
      <Tabs items={items} />
    </div>
  );
}
