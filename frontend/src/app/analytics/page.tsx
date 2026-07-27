'use client';
import React, { useState, useEffect } from 'react';
import { Card, Row, Col, Statistic, Spin, Tabs, DatePicker, Table, Empty, Tooltip, Button, Tag, Space } from 'antd';
import {
  BookOutlined, MessageOutlined, UserOutlined, ClockCircleOutlined,
  ThunderboltOutlined, RiseOutlined, CheckCircleOutlined,
  DatabaseOutlined, AlertOutlined, TeamOutlined, InfoCircleOutlined, LikeOutlined, ReloadOutlined,
} from '@ant-design/icons';
import { Line, Column, Pie } from '@ant-design/charts';
import { analyticsApi, chatApi, opsApi } from '@/services/api';
import { AnalyticsOverview, HotQuestion } from '@/types';
import dayjs, { Dayjs } from 'dayjs';
import { fmtTime, nowBeijing } from '@/lib/time';

const { RangePicker } = DatePicker;

type TimeRange = [Dayjs, Dayjs];

/** 将时间范围转换为天数 */
const rangeToDays = (range: TimeRange): number => Math.max(1, range[1].diff(range[0], 'day') + 1);

/** 将时间范围转换为小时数（用于系统监控 API 调用趋势时间窗口，限 1~168） */
const rangeToHours = (range: TimeRange): number => Math.min(168, Math.max(1, rangeToDays(range) * 24));

/** 模块 B：将时间范围转换为后端 start_date/end_date 字符串（YYYY-MM-DD） */
const rangeToParams = (range: TimeRange) => ({
  start_date: range[0].format('YYYY-MM-DD'),
  end_date: range[1].format('YYYY-MM-DD'),
});

/** 将字节数格式化为人类可读的 KB/MB/GB */
const formatBytes = (bytes: number): string => {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(2)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
};

const EmptyChart: React.FC = () => (
  <div style={{ height: 300, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#999' }}>暂无数据</div>
);

/** 指标标题 + 说明 Tooltip 图标 */
const StatisticTitle: React.FC<{ title: string; tip: string }> = ({ title, tip }) => (
  <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
    {title}
    <Tooltip title={tip}>
      <InfoCircleOutlined style={{ color: '#999', fontSize: 12 }} />
    </Tooltip>
  </div>
);

// ==================== Tab 1: 知识库概览 ====================
const KnowledgeOverviewTab: React.FC<{ timeRange: TimeRange; refreshKey: number }> = ({ timeRange, refreshKey }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [knowledgeData, setKnowledgeData] = useState<any>(null);
  const [hotKnowledge, setHotKnowledge] = useState<{ name: string; value: number }[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, kn, hot] = await Promise.all([
          analyticsApi.getOverview(timeParams),
          analyticsApi.getKnowledge(timeParams),
          analyticsApi.getHotKnowledge(10),
        ]);
        setOverview(ov.data.data);
        setKnowledgeData(kn.data.data);
        setHotKnowledge((hot.data.data?.items || []).map((it: any) => ({ name: it.title || '未知文档', value: it.ref_count || 0 })));
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const typeDistribution = (knowledgeData?.type_distribution || []).map((t: any) => ({ type: t.type || '未知', count: t.count }));
  const statusDistribution = (knowledgeData?.status_distribution || []).map((s: any) => ({ name: s.status || '未知', value: s.count }));
  const dailyNew = knowledgeData?.daily_new || [];
  // 修复：仅当 dailyNew 最后一条为今日时取其 count，否则今日新增为 0（避免误读昨日数据为今日）
  const todayStr = nowBeijing().format('YYYY-MM-DD');
  const todayNew = dailyNew.length > 0 && dailyNew[dailyNew.length - 1]?.date === todayStr
    ? dailyNew[dailyNew.length - 1]?.count || 0
    : 0;

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title={<StatisticTitle title="知识总量" tip="知识库中所有知识条目总数" />} value={overview?.knowledge.total_items || 0} prefix={<BookOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title={<StatisticTitle title="今日新增" tip="今日新增的知识条目数" />} value={todayNew} prefix={<RiseOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title={<StatisticTitle title="待审批数" tip="处于待审批状态的电子流总数（含知识条目审批与问答对批量审批）" />} value={overview?.knowledge.pending_review || 0} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} valueStyle={{ color: '#faad14' }} />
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
            {hotKnowledge.length > 0 ? <Column data={hotKnowledge} xField="name" yField="value" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 2: 对话分析 ====================
const ChatAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number }> = ({ timeRange, refreshKey }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [chatData, setChatData] = useState<any>(null);
  const [hotQuestions, setHotQuestions] = useState<HotQuestion[]>([]);
  const [satisfactionTrend, setSatisfactionTrend] = useState<{ date: string; value: number }[]>([]);
  const [missedQuestions, setMissedQuestions] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ch, hq, qt, mq] = await Promise.all([
          analyticsApi.getOverview(timeParams),
          analyticsApi.getChat(timeParams),
          chatApi.getHotQuestions(),
          analyticsApi.getQualityTrend(timeParams),
          analyticsApi.getMissedQuestions(20),
        ]);
        setOverview(ov.data.data);
        setChatData(ch.data.data);
        setHotQuestions(hq.data.data?.items || []);
        setSatisfactionTrend((qt.data.data?.items || []).map((it: any) => ({ date: it.date, value: Math.round((it.satisfaction_rate || 0) * 100) })));
        setMissedQuestions((mq.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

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
    { title: '出现次数', dataIndex: 'count', key: 'count', width: 100,
      render: (v: number) => <span style={{ color: v >= 5 ? '#ff4d4f' : v >= 2 ? '#faad14' : '#52c41a' }}>{v || 1}</span> },
    { title: '最近出现', dataIndex: 'last_seen_at', key: 'last_seen_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title={<StatisticTitle title="对话总量" tip="累计对话会话总数" />} value={overview?.chat.total_sessions || 0} prefix={<MessageOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title={<StatisticTitle title="日均消息数" tip="时间范围内每日平均消息数" />} value={dailyAvg} prefix={<ThunderboltOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title={<StatisticTitle title="平均响应时间" tip="assistant 消息平均生成耗时" />} value={avgLatency ? `${avgLatency}ms` : '--'} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="满意度趋势">
            {satisfactionTrend.length > 0 ? <Line data={satisfactionTrend} xField="date" yField="value" height={300} smooth /> : <EmptyChart />}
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
              dataSource={missedQuestions}
              columns={missedColumns}
              rowKey="key"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
              locale={{ emptyText: <Empty description="暂无数据" /> }}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 3: 质量分析 ====================
const QualityAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number }> = ({ timeRange, refreshKey }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [qualityData, setQualityData] = useState<any>(null);
  const [qualityTrend, setQualityTrend] = useState<any[]>([]);
  const [lowQualityDist, setLowQualityDist] = useState<{ type: string; count: number }[]>([]);
  const [ttftTop, setTtftTop] = useState<any[]>([]);
  const [negativeFeedback, setNegativeFeedback] = useState<any[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, ql, qt, lq, tt, nf] = await Promise.all([
          analyticsApi.getOverview(timeParams),
          analyticsApi.getQuality(timeParams),
          analyticsApi.getQualityTrend(timeParams),
          analyticsApi.getLowQualityDist(timeParams),
          analyticsApi.getTtftTop(20),
          analyticsApi.getNegativeFeedback(100),
        ]);
        setOverview(ov.data.data);
        setQualityData(ql.data.data);
        setQualityTrend(qt.data.data?.items || []);
        setLowQualityDist((lq.data.data?.items || []).map((it: any) => ({ type: `${it.rating}星`, count: it.count })));
        setTtftTop((tt.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
        setNegativeFeedback((nf.data.data?.items || []).map((it: any, i: number) => ({ ...it, key: String(i + 1) })));
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  // 双趋势图共用一次 qualityTrend fetch
  const hitTrend = qualityTrend.map((it: any) => ({ date: it.date, value: Math.round((it.hit_rate || 0) * 100) }));
  const satisfactionTrend = qualityTrend.map((it: any) => ({ date: it.date, value: Math.round((it.satisfaction_rate || 0) * 100) }));

  const ratingDistribution = (qualityData?.rating_distribution || []).map((r: any) => ({
    type: `${r.rating}星`,
    count: r.count,
  }));

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  const ttftColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '首token耗时', dataIndex: 'ttft_ms', key: 'ttft_ms', width: 120,
      render: (v: number) => <span style={{ color: v > 2000 ? '#ff4d4f' : v > 1000 ? '#faad14' : '#52c41a' }}>{v}ms</span>,
      sorter: (a: any, b: any) => b.ttft_ms - a.ttft_ms },
    { title: '检索耗时', dataIndex: 'rag_ms', key: 'rag_ms', width: 120,
      render: (v: number) => v != null
        ? <span style={{ color: v > 3000 ? '#ff4d4f' : v > 1500 ? '#faad14' : '#52c41a' }}>{v}ms</span>
        : '-',
      sorter: (a: any, b: any) => (b.rag_ms || 0) - (a.rag_ms || 0) },
    { title: '总耗时', dataIndex: 'latency_ms', key: 'latency_ms', width: 100, render: (v: number) => `${v}ms` },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  const negativeFeedbackColumns = [
    { title: '排名', dataIndex: 'key', key: 'rank', width: 60 },
    { title: '用户', dataIndex: 'user_name', key: 'user_name', width: 120, ellipsis: true },
    { title: '原问题', dataIndex: 'question', key: 'question', width: 200, ellipsis: true },
    { title: '回答摘要', dataIndex: 'answer', key: 'answer', width: 220, ellipsis: true,
      render: (v: string) => v ? (v.length > 60 ? v.slice(0, 60) + '…' : v) : '-' },
    { title: '反馈类型', key: 'feedback_type', width: 120,
      render: (_: any, r: any) => {
        const tags: any[] = [];
        if (r.is_helpful === false) tags.push(<Tag key="d" color="red">点踩</Tag>);
        if (r.comment) tags.push(<Tag key="c" color="orange">意见</Tag>);
        if (r.correction) tags.push(<Tag key="cr" color="purple">纠正</Tag>);
        return tags.length > 0 ? <Space size={4} wrap>{tags}</Space> : '-';
      } },
    { title: '反馈意见', dataIndex: 'comment', key: 'comment', ellipsis: true,
      render: (v: string, r: any) => v || r.correction || '-' },
    { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #13c2c2' }}>
            <Statistic
              title={<StatisticTitle title="检索命中率" tip="有引用来源的 assistant 消息数 / 全部 assistant 消息数" />}
              value={overview?.quality?.hit_rate != null ? `${(overview.quality.hit_rate * 100).toFixed(1)}%` : '--'}
              prefix={<RiseOutlined style={{ color: '#13c2c2' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #eb2f96' }}>
            <Statistic
              title={<StatisticTitle title="准确率" tip="有帮助反馈数 / 全部反馈数" />}
              value={overview?.quality?.accuracy_rate != null ? `${(overview.quality.accuracy_rate * 100).toFixed(1)}%` : '--'}
              prefix={<CheckCircleOutlined style={{ color: '#eb2f96' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic
              title={<StatisticTitle title="满意度" tip="点赞或评分≥4 的反馈数 / 全部反馈数" />}
              value={overview?.quality?.satisfaction_rate != null ? `${(overview.quality.satisfaction_rate * 100).toFixed(1)}%` : '--'}
              prefix={<LikeOutlined style={{ color: '#52c41a' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #fa8c16' }}>
            <Statistic
              title={<StatisticTitle title="平均回复耗时" tip="assistant 消息平均生成耗时（首 token 至完整响应）" />}
              value={overview?.quality?.avg_latency_ms != null ? `${overview.quality.avg_latency_ms}ms` : '--'}
              prefix={<ThunderboltOutlined style={{ color: '#fa8c16' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic
              title={<StatisticTitle title="平均首token耗时" tip="assistant 消息从请求到首 token 输出的平均耗时，反映检索+预填充阶段性能" />}
              value={overview?.quality?.avg_ttft_ms != null ? `${overview.quality.avg_ttft_ms}ms` : '--'}
              prefix={<ClockCircleOutlined style={{ color: '#1677ff' }} />}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="检索命中率趋势">
            {hitTrend.length > 0 ? <Line data={hitTrend} xField="date" yField="value" height={300} smooth /> : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="满意度趋势">
            {satisfactionTrend.length > 0 ? <Line data={satisfactionTrend} xField="date" yField="value" height={300} smooth /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="低质量分布">
            {lowQualityDist.length > 0 ? <Pie data={lowQualityDist} angleField="count" colorField="type" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="反馈评分分布">
            {ratingDistribution.length > 0 ? <Pie data={ratingDistribution} angleField="count" colorField="type" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title="首token耗时 TOP20 问题排行">
            <Table
              dataSource={ttftTop}
              columns={ttftColumns}
              rowKey="key"
              size="small"
              pagination={false}
              scroll={{ y: 400 }}
              locale={{ emptyText: <Empty description="暂无首 token 耗时数据" /> }}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title={<StatisticTitle title="点踩反馈意见列表" tip="用户点踩按钮后提交的反馈意见，按时间倒序排列；含点踩、意见、纠正三类标签" />}>
            <Table
              dataSource={negativeFeedback}
              columns={negativeFeedbackColumns}
              rowKey="key"
              size="small"
              pagination={{ pageSize: 10, showSizeChanger: false, size: 'small' }}
              scroll={{ x: 'max-content', y: 400 }}
              locale={{ emptyText: <Empty description="暂无点踩反馈意见" /> }}
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 4: 用户分析 ====================
const UserAnalysisTab: React.FC<{ timeRange: TimeRange; refreshKey: number }> = ({ timeRange, refreshKey }) => {
  const days = rangeToDays(timeRange);
  const timeParams = rangeToParams(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [usersData, setUsersData] = useState<any>(null);
  const [newUsersCount, setNewUsersCount] = useState(0);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        const [ov, us, nut] = await Promise.all([
          analyticsApi.getOverview(timeParams),
          analyticsApi.getUsers(timeParams),
          analyticsApi.getNewUserTrend(timeParams),
        ]);
        setOverview(ov.data.data);
        setUsersData(us.data.data);
        setNewUsersCount((nut.data.data?.items || []).reduce((sum: number, it: any) => sum + (it.count || 0), 0));
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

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
            <Statistic title={<StatisticTitle title="活跃用户" tip="时间范围内有对话的用户数" />} value={usersData?.active_users || 0} prefix={<TeamOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title={<StatisticTitle title="新增用户" tip="时间范围内新增的用户数" />} value={newUsersCount} prefix={<UserOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic title={<StatisticTitle title="用户总数" tip="系统注册用户总数" />} value={overview?.users.total_users || 0} prefix={<UserOutlined style={{ color: '#722ed1' }} />} />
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
          <Card title={<StatisticTitle title="部门活跃度排行" tip="暂无数据（需接入部门字段）" />}>
            <EmptyChart />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title={<StatisticTitle title="用户留存率趋势" tip="暂无数据（需接入留存追踪）" />}>
            <EmptyChart />
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== Tab 5: 系统监控 ====================
const SystemMonitorTab: React.FC<{ timeRange: TimeRange; refreshKey: number }> = ({ timeRange, refreshKey }) => {
  const hours = rangeToHours(timeRange);
  const timeParams = rangeToParams(timeRange);
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [systemMetrics, setSystemMetrics] = useState<{
    error_rate: number | null;
    storage_usage_bytes: number | null;
    storage_usage_rate: number | null;
    api_call_trend: Array<{ timestamp: string; count: number }>;
  } | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    const load = async () => {
      setLoading(true);
      try {
        // 平均延迟走 overview；其余 4 个指标走 ops 系统监控端点
        const [ov, sys] = await Promise.all([
          analyticsApi.getOverview(timeParams),
          opsApi.getSystemMetrics({ hours }),
        ]);
        setOverview(ov.data.data);
        setSystemMetrics(sys.data?.data || null);
      } catch {} finally {
        setLoading(false);
      }
    };
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [timeParams.start_date, timeParams.end_date, refreshKey]);

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} />;

  // API 调用趋势数据：timestamp 格式化为短时间字符串
  const apiTrendData = (systemMetrics?.api_call_trend || []).map((p) => ({
    time: fmtTime(p.timestamp, 'MM-DD HH:mm'),
    count: Number(p.count.toFixed(2)),
  }));

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic
              title={<StatisticTitle title="平均延迟" tip="assistant 消息平均生成耗时" />}
              value={overview?.quality?.avg_latency_ms != null ? `${overview.quality.avg_latency_ms}ms` : '--'}
              prefix={<ThunderboltOutlined style={{ color: '#1677ff' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #ff4d4f' }}>
            <Statistic
              title={<StatisticTitle title="错误率" tip="5xx 错误占比（5 分钟瞬时速率）" />}
              value={systemMetrics?.error_rate != null ? `${(systemMetrics.error_rate * 100).toFixed(2)}%` : '--'}
              prefix={<AlertOutlined style={{ color: '#ff4d4f' }} />}
              valueStyle={{ color: '#ff4d4f' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic
              title={<StatisticTitle title="存储使用量" tip="PostgreSQL 数据库存储大小" />}
              value={systemMetrics?.storage_usage_bytes != null ? formatBytes(systemMetrics.storage_usage_bytes) : '--'}
              prefix={<DatabaseOutlined style={{ color: '#52c41a' }} />}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic
              title={<StatisticTitle title="存储使用率" tip="宿主机文件系统使用率（过滤 tmpfs/overlay）" />}
              value={systemMetrics?.storage_usage_rate != null ? `${(systemMetrics.storage_usage_rate * 100).toFixed(2)}%` : '--'}
              prefix={<DatabaseOutlined style={{ color: '#722ed1' }} />}
              valueStyle={{ color: '#722ed1' }}
            />
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title={<StatisticTitle title="API 调用量趋势" tip={'HTTP 请求速率（最近 ' + hours + ' 小时，按时间窗口聚合）'} />}>
            {apiTrendData.length > 0 ? (
              <Line
                data={apiTrendData}
                xField="time"
                yField="count"
                height={300}
                smooth
                tooltip={{ showMarkers: false }}
              />
            ) : (
              <EmptyChart />
            )}
          </Card>
        </Col>
      </Row>
    </div>
  );
};

// ==================== 主页面 ====================
export default function AnalyticsPage() {
  const [timeRange, setTimeRange] = useState<TimeRange>([dayjs().subtract(6, 'day'), dayjs()]);
  const [refreshKey, setRefreshKey] = useState(0);
  const [lastUpdate, setLastUpdate] = useState<Dayjs>(dayjs());

  // 手动刷新
  const handleRefresh = () => {
    setRefreshKey(k => k + 1);
    setLastUpdate(dayjs());
  };

  // 30 秒自动轮询刷新
  useEffect(() => {
    const timer = setInterval(() => {
      setRefreshKey(k => k + 1);
      setLastUpdate(dayjs());
    }, 30000);
    return () => clearInterval(timer);
  }, []);

  const items = [
    { key: 'knowledge', label: '知识库概览', children: <KnowledgeOverviewTab timeRange={timeRange} refreshKey={refreshKey} /> },
    { key: 'chat', label: '对话分析', children: <ChatAnalysisTab timeRange={timeRange} refreshKey={refreshKey} /> },
    { key: 'quality', label: '质量分析', children: <QualityAnalysisTab timeRange={timeRange} refreshKey={refreshKey} /> },
    { key: 'user', label: '用户分析', children: <UserAnalysisTab timeRange={timeRange} refreshKey={refreshKey} /> },
    { key: 'system', label: '系统监控', children: <SystemMonitorTab timeRange={timeRange} refreshKey={refreshKey} /> },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>数据看板</h1>
          <Tooltip title={`最后更新: ${lastUpdate.format('YYYY-MM-DD HH:mm:ss')}\n点击立即刷新\n（每 30 秒自动刷新）`}>
            <Button icon={<ReloadOutlined />} onClick={handleRefresh} size="small">刷新</Button>
          </Tooltip>
        </div>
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
