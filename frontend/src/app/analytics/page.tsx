'use client';
import React, { useState, useEffect } from 'react';
import { Card, Row, Col, Statistic, Spin, Tabs, DatePicker, Table, Empty, Tooltip, Button, Tag, Space, Typography, message, Skeleton, Modal, Switch, Drawer, Checkbox } from 'antd';
const { Text } = Typography;
import {
  BookOutlined, MessageOutlined, UserOutlined, ClockCircleOutlined,
  ThunderboltOutlined, RiseOutlined, CheckCircleOutlined,
  DatabaseOutlined, AlertOutlined, TeamOutlined, InfoCircleOutlined, LikeOutlined, ReloadOutlined,
  DownloadOutlined, FullscreenOutlined, FullscreenExitOutlined, SettingOutlined,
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

/** 指标下钻 Modal */
const DrilldownModal: React.FC<{
  open: boolean;
  title: string;
  loading: boolean;
  columns: any[];
  data: any[];
  onClose: () => void;
}> = ({ open, title, loading, columns, data, onClose }) => {
  const tableColumns = columns.map((col: any) => {
    const base: any = {
      title: col.title,
      dataIndex: col.dataIndex,
      key: col.key,
      width: col.width,
      ellipsis: col.ellipsis,
    };
    if (col.render) {
      // 简单的 render 表达式支持（仅用于 is_helpful / rate 等简单场景）
      base.render = (_: any, record: any) => {
        try {
          const fn = new Function('record', `with(record) { return ${col.render}; }`);
          return fn(record);
        } catch {
          return record[col.dataIndex];
        }
      };
    }
    return base;
  });

  return (
    <Modal
      title={title}
      open={open}
      onCancel={onClose}
      footer={null}
      width={800}
      styles={{ body: { maxHeight: '60vh', overflow: 'auto' } }}
    >
      <Table
        columns={tableColumns}
        dataSource={data}
        rowKey={(r: any) => r.id || r.date || r.category || r.username || Math.random().toString()}
        size="small"
        loading={loading}
        pagination={data.length > 20 ? { pageSize: 20, size: 'small' } : false}
        scroll={{ y: 400 }}
        locale={{ emptyText: <Empty description="暂无数据" /> }}
      />
    </Modal>
  );
};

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
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch {} finally {
      setDrillLoading(false);
    }
  };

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

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
    </div>
  );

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
          <Card style={{ borderLeft: '3px solid #1677ff', cursor: 'pointer' }} onClick={() => handleDrilldown('knowledge_total', '知识总量明细')}>
            <Statistic title={<StatisticTitle title="知识总量" tip="知识库中所有知识条目总数，点击查看详情" />} value={overview?.knowledge.total_items || 0} prefix={<BookOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a', cursor: 'pointer' }} onClick={() => handleDrilldown('knowledge_today_new', '今日新增明细')}>
            <Statistic title={<StatisticTitle title="今日新增" tip="今日新增的知识条目数，点击查看详情" />} value={todayNew} prefix={<RiseOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14', cursor: 'pointer' }} onClick={() => handleDrilldown('knowledge_pending_review', '待审批明细')}>
            <Statistic title={<StatisticTitle title="待审批数" tip="处于待审批状态的电子流总数，点击查看详情" />} value={overview?.knowledge.pending_review || 0} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} valueStyle={{ color: '#faad14' }} />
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

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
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
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch {} finally {
      setDrillLoading(false);
    }
  };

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

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
          </Col>
        ))}
      </Row>
    </div>
  );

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
          <Card style={{ borderLeft: '3px solid #1677ff', cursor: 'pointer' }} onClick={() => handleDrilldown('chat_total_sessions', '对话会话明细')}>
            <Statistic title={<StatisticTitle title="对话总量" tip="累计对话会话总数，点击查看详情" />} value={overview?.chat.total_sessions || 0} prefix={<MessageOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a', cursor: 'pointer' }} onClick={() => handleDrilldown('chat_daily_avg', '每日消息明细')}>
            <Statistic title={<StatisticTitle title="日均消息数" tip="时间范围内每日平均消息数，点击查看详情" />} value={dailyAvg} prefix={<ThunderboltOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #faad14', cursor: 'pointer' }} onClick={() => handleDrilldown('chat_avg_latency', '响应耗时明细')}>
            <Statistic title={<StatisticTitle title="平均响应时间" tip="assistant 消息平均生成耗时，点击查看详情" />} value={avgLatency ? `${avgLatency}ms` : '--'} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} />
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

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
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
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch {} finally {
      setDrillLoading(false);
    }
  };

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

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3, 4, 5].map(i => (
          <Col xs={24} sm={12} md={8} lg={6} xl={6} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
        </Col>
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton active paragraph={{ rows: 6 }} /></Card>
        </Col>
      </Row>
    </div>
  );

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
          <Card style={{ borderLeft: '3px solid #13c2c2', cursor: 'pointer' }} onClick={() => handleDrilldown('quality_hit_rate', '检索命中率明细')}>
            <Statistic
              title={<StatisticTitle title="检索命中率" tip="有引用来源的 assistant 消息数 / 全部 assistant 消息数，点击查看详情" />}
              value={overview?.quality?.hit_rate != null ? `${(overview.quality.hit_rate * 100).toFixed(1)}%` : '--'}
              prefix={<RiseOutlined style={{ color: '#13c2c2' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #eb2f96', cursor: 'pointer' }} onClick={() => handleDrilldown('quality_accuracy', '准确率明细')}>
            <Statistic
              title={<StatisticTitle title="准确率" tip="有帮助反馈数 / 全部反馈数，点击查看详情" />}
              value={overview?.quality?.accuracy_rate != null ? `${(overview.quality.accuracy_rate * 100).toFixed(1)}%` : '--'}
              prefix={<CheckCircleOutlined style={{ color: '#eb2f96' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #52c41a', cursor: 'pointer' }} onClick={() => handleDrilldown('quality_satisfaction', '满意度明细')}>
            <Statistic
              title={<StatisticTitle title="满意度" tip="点赞或评分>=4 的反馈数 / 全部反馈数，点击查看详情" />}
              value={overview?.quality?.satisfaction_rate != null ? `${(overview.quality.satisfaction_rate * 100).toFixed(1)}%` : '--'}
              prefix={<LikeOutlined style={{ color: '#52c41a' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #fa8c16', cursor: 'pointer' }} onClick={() => handleDrilldown('quality_avg_latency', '回复耗时明细')}>
            <Statistic
              title={<StatisticTitle title="平均回复耗时" tip="assistant 消息平均生成耗时，点击查看详情" />}
              value={overview?.quality?.avg_latency_ms != null ? `${overview.quality.avg_latency_ms}ms` : '--'}
              prefix={<ThunderboltOutlined style={{ color: '#fa8c16' }} />}
            />
          </Card>
        </Col>
        <Col xs={24} sm={12} md={8} lg={6} xl={6}>
          <Card style={{ borderLeft: '3px solid #1677ff', cursor: 'pointer' }} onClick={() => handleDrilldown('quality_avg_ttft', '首token耗时明细')}>
            <Statistic
              title={<StatisticTitle title="平均首token耗时" tip="assistant 消息从请求到首 token 输出的平均耗时，点击查看详情" />}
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

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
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
  // 下钻状态
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillTitle, setDrillTitle] = useState('');
  const [drillLoading, setDrillLoading] = useState(false);
  const [drillColumns, setDrillColumns] = useState<any[]>([]);
  const [drillData, setDrillData] = useState<any[]>([]);

  const handleDrilldown = async (metric: string, title: string) => {
    setDrillTitle(title);
    setDrillOpen(true);
    setDrillLoading(true);
    setDrillData([]);
    try {
      const res = await analyticsApi.drilldown(metric, timeParams);
      const d = res.data.data;
      setDrillColumns(d.columns || []);
      setDrillData(d.items || []);
    } catch {} finally {
      setDrillLoading(false);
    }
  };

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

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3].map(i => (
          <Col span={8} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        {[1, 2].map(i => (
          <Col span={12} key={i}>
            <Card><Skeleton.Input active block size="large" /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
    </div>
  );

  const roleDistribution = (usersData?.role_distribution || []).map((r: any) => ({
    name: r.role || '未知',
    value: r.count,
  }));

  const deptActivity = (usersData?.dept_activity || []).map((d: any) => ({
    name: d.department,
    value: d.user_count,
  }));

  const retentionTrend = (usersData?.retention_trend || []).map((r: any) => ({
    date: r.week,
    value: r.retention_rate ? Math.round(r.retention_rate * 100) : 0,
  }));

  return (
    <div>
      <Row gutter={[16, 16]}>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #1677ff', cursor: 'pointer' }} onClick={() => handleDrilldown('users_active', '活跃用户明细')}>
            <Statistic title={<StatisticTitle title="活跃用户" tip="时间范围内有对话的用户数，点击查看详情" />} value={usersData?.active_users || 0} prefix={<TeamOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #52c41a', cursor: 'pointer' }} onClick={() => handleDrilldown('users_new', '新增用户明细')}>
            <Statistic title={<StatisticTitle title="新增用户" tip="时间范围内新增的用户数，点击查看详情" />} value={newUsersCount} prefix={<UserOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={8}>
          <Card style={{ borderLeft: '3px solid #722ed1', cursor: 'pointer' }} onClick={() => handleDrilldown('users_total', '用户总数明细')}>
            <Statistic title={<StatisticTitle title="用户总数" tip="系统注册用户总数，点击查看详情" />} value={overview?.users.total_users || 0} prefix={<UserOutlined style={{ color: '#722ed1' }} />} />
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
          <Card title={<StatisticTitle title="部门活跃度排行" tip="按部门统计活跃用户数和消息数" />}>
            {deptActivity.length > 0 ? <Column data={deptActivity} xField="name" yField="value" height={300} /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card title={<StatisticTitle title="用户留存率趋势" tip="每周末活跃用户中下一周仍活跃的比例" />}>
            {retentionTrend.length > 0 ? <Line data={retentionTrend} xField="date" yField="value" height={300} smooth /> : <EmptyChart />}
          </Card>
        </Col>
      </Row>

      <DrilldownModal open={drillOpen} title={drillTitle} loading={drillLoading} columns={drillColumns} data={drillData} onClose={() => setDrillOpen(false)} />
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

  if (loading) return (
    <div>
      <Row gutter={[16, 16]}>
        {[1, 2, 3, 4].map(i => (
          <Col span={6} key={i}>
            <Card><Skeleton active paragraph={{ rows: 1 }} /></Card>
          </Col>
        ))}
      </Row>
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={24}>
          <Card><Skeleton.Input active block size="large" /></Card>
        </Col>
      </Row>
    </div>
  );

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
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [activeTabKey, setActiveTabKey] = useState('knowledge');
  const fullscreenRef = React.useRef<HTMLDivElement>(null);
  // tabKeys 必须在使用它的 useState 初始化器之前声明，避免 TDZ 错误
  const tabKeys = ['knowledge', 'chat', 'quality', 'user', 'system'];
  // 可定制看板
  const [customizeOpen, setCustomizeOpen] = useState(false);
  const [visibleTabs, setVisibleTabs] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem('analytics_visible_tabs');
      return saved ? JSON.parse(saved) : tabKeys;
    } catch { return tabKeys; }
  });
  const [tabOrder, setTabOrder] = useState<string[]>(() => {
    try {
      const saved = localStorage.getItem('analytics_tab_order');
      return saved ? JSON.parse(saved) : tabKeys;
    } catch { return tabKeys; }
  });

  const saveCustomization = (tabs: string[], order: string[]) => {
    setVisibleTabs(tabs);
    setTabOrder(order);
    localStorage.setItem('analytics_visible_tabs', JSON.stringify(tabs));
    localStorage.setItem('analytics_tab_order', JSON.stringify(order));
    message.success('看板布局已保存');
    setCustomizeOpen(false);
  };

  // 当隐藏当前激活的 tab 时，自动切换到第一个可见 tab
  useEffect(() => {
    if (!visibleTabs.includes(activeTabKey)) {
      setActiveTabKey(visibleTabs[0] || 'knowledge');
    }
  }, [visibleTabs, activeTabKey]);

  // 大屏模式自动轮播
  useEffect(() => {
    if (!isFullscreen) return;
    const timer = setInterval(() => {
      setActiveTabKey((prev) => {
        const idx = tabKeys.indexOf(prev);
        return tabKeys[(idx + 1) % tabKeys.length];
      });
    }, 15000);
    return () => clearInterval(timer);
  }, [isFullscreen]);

  // 进入/退出全屏
  const toggleFullscreen = async () => {
    if (!isFullscreen) {
      try {
        if (fullscreenRef.current?.requestFullscreen) {
          await fullscreenRef.current.requestFullscreen();
        }
      } catch {}
      setIsFullscreen(true);
    } else {
      try {
        if (document.fullscreenElement && document.exitFullscreen) {
          await document.exitFullscreen();
        }
      } catch {}
      setIsFullscreen(false);
    }
  };

  // 监听全屏退出事件
  useEffect(() => {
    const handleChange = () => {
      if (!document.fullscreenElement) {
        setIsFullscreen(false);
      }
    };
    document.addEventListener('fullscreenchange', handleChange);
    return () => document.removeEventListener('fullscreenchange', handleChange);
  }, []);

  // 手动刷新
  const handleRefresh = () => {
    setRefreshKey(k => k + 1);
    setLastUpdate(dayjs());
  };

  // 导出 Excel
  const [exporting, setExporting] = useState(false);
  const handleExport = async () => {
    setExporting(true);
    try {
      const res = await analyticsApi.exportData({
        start_date: timeRange[0].format('YYYY-MM-DD'),
        end_date: timeRange[1].format('YYYY-MM-DD'),
      });
      const blob = new Blob([res.data], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `analytics_${timeRange[0].format('YYYYMMDD')}_${timeRange[1].format('YYYYMMDD')}.xlsx`;
      a.click();
      window.URL.revokeObjectURL(url);
      message.success('导出成功');
    } catch {
      message.error('导出失败');
    } finally {
      setExporting(false);
    }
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

  // 时段对比
  const [compareMode, setCompareMode] = useState(false);
  const [compareRange, setCompareRange] = useState<TimeRange>([dayjs().subtract(13, 'day'), dayjs().subtract(7, 'day')]);
  const [compareLoading, setCompareLoading] = useState(false);
  const [compareResult, setCompareResult] = useState<any>(null);
  const [compareModalOpen, setCompareModalOpen] = useState(false);

  const handleCompare = async () => {
    setCompareLoading(true);
    try {
      const res = await analyticsApi.getCompare({
        start_a: timeRange[0].format('YYYY-MM-DD'),
        end_a: timeRange[1].format('YYYY-MM-DD'),
        start_b: compareRange[0].format('YYYY-MM-DD'),
        end_b: compareRange[1].format('YYYY-MM-DD'),
      });
      setCompareResult(res.data?.data || res.data);
      setCompareModalOpen(true);
    } catch {
      message.error('对比分析失败');
    } finally {
      setCompareLoading(false);
    }
  };

  const renderDelta = (delta: number, isInverse = false) => {
    if (delta === 0) return <Tag style={{ borderRadius: 10 }}>0%</Tag>;
    const positive = delta > 0;
    const isGood = isInverse ? !positive : positive;
    const color = isGood ? 'green' : 'red';
    const arrow = positive ? '↑' : '↓';
    return <Tag color={color} style={{ borderRadius: 10 }}>{arrow} {Math.abs(delta)}%</Tag>;
  };

  const compareColumns = [
    { title: '指标', dataIndex: 'metric', key: 'metric', width: 160 },
    {
      title: '时段 A',
      dataIndex: 'value_a',
      key: 'value_a',
      width: 140,
      render: (v: any) => <Text strong>{v}</Text>,
    },
    {
      title: '时段 B',
      dataIndex: 'value_b',
      key: 'value_b',
      width: 140,
      render: (v: any) => <Text>{v}</Text>,
    },
    {
      title: '变化',
      dataIndex: 'delta',
      key: 'delta',
      width: 100,
      render: (v: number, r: any) => renderDelta(v, r.inverse),
    },
  ];

  const buildCompareData = (result: any) => {
    if (!result) return [];
    const a = result.period_a?.stats || {};
    const b = result.period_b?.stats || {};
    const d = result.delta || {};
    return [
      { metric: '知识新增', value_a: a.kb_new, value_b: b.kb_new, delta: d.kb_new },
      { metric: '知识总量', value_a: a.kb_total, value_b: b.kb_total, delta: d.kb_new },
      { metric: '会话数', value_a: a.chat_sessions, value_b: b.chat_sessions, delta: d.chat_sessions },
      { metric: '消息数', value_a: a.chat_messages, value_b: b.chat_messages, delta: d.chat_messages },
      { metric: '平均响应时间(ms)', value_a: a.chat_avg_resp_ms, value_b: b.chat_avg_resp_ms, delta: d.chat_avg_resp_ms, inverse: true },
      { metric: '检索命中率(%)', value_a: a.hit_rate, value_b: b.hit_rate, delta: d.hit_rate },
      { metric: '满意度(%)', value_a: a.satisfaction_rate, value_b: b.satisfaction_rate, delta: d.satisfaction_rate },
      { metric: '准确率(%)', value_a: a.accuracy_rate, value_b: b.accuracy_rate, delta: d.accuracy_rate },
      { metric: '活跃用户', value_a: a.active_users, value_b: b.active_users, delta: d.active_users },
      { metric: '新增用户', value_a: a.new_users, value_b: b.new_users, delta: d.new_users },
    ];
  };

  const refreshTip = `最后更新: ${lastUpdate.format('YYYY-MM-DD HH:mm:ss')}\n点击立即刷新\n（每 30 秒自动刷新）`;

  const datePresets: { label: string; value: [Dayjs, Dayjs] }[] = [
              { label: '今天', value: [dayjs(), dayjs()] },
              { label: '近7天', value: [dayjs().subtract(6, 'day'), dayjs()] },
              { label: '近30天', value: [dayjs().subtract(29, 'day'), dayjs()] },
              { label: '近90天', value: [dayjs().subtract(89, 'day'), dayjs()] },
            ];

  return (
    <div ref={fullscreenRef} style={isFullscreen ? { background: '#0a0e27', minHeight: '100vh', padding: 24 } : {}}>
      {!isFullscreen && (
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>数据看板</h1>
            <Tooltip title={refreshTip}>
              <Button icon={<ReloadOutlined />} onClick={handleRefresh} size="small">刷新</Button>
            </Tooltip>
            <Button icon={<DownloadOutlined />} onClick={handleExport} size="small" loading={exporting}>导出Excel</Button>
            <Switch
              checked={compareMode}
              onChange={setCompareMode}
              checkedChildren="对比"
              unCheckedChildren="对比"
              size="small"
            />
            {compareMode && (
              <Button
                type="primary"
                size="small"
                onClick={handleCompare}
                loading={compareLoading}
              >
                开始对比
              </Button>
            )}
            <Button
              icon={<FullscreenOutlined />}
              size="small"
              onClick={toggleFullscreen}
              type="dashed"
            >
              大屏模式
            </Button>
            <Button
              icon={<SettingOutlined />}
              size="small"
              onClick={() => setCustomizeOpen(true)}
              type="dashed"
            >
              自定义
            </Button>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {compareMode && (
              <>
                <Text type="secondary" style={{ fontSize: 12 }}>时段B:</Text>
                <RangePicker
                  value={compareRange}
                  onChange={(dates) => {
                    if (dates && dates[0] && dates[1]) {
                      setCompareRange([dates[0], dates[1]]);
                    }
                  }}
                  size="small"
                  allowClear={false}
                />
              </>
            )}
            <Text type="secondary" style={{ fontSize: 12 }}>{compareMode ? '时段A:' : ''}</Text>
            <RangePicker
              value={timeRange}
              onChange={(dates) => {
                if (dates && dates[0] && dates[1]) {
                  setTimeRange([dates[0], dates[1]]);
                }
              }}
              presets={datePresets}
              allowClear={false}
              size={compareMode ? 'small' : 'middle'}
            />
          </div>
        </div>
      )}
      {isFullscreen && (
        <div style={{
          display: 'flex', justifyContent: 'space-between', alignItems: 'center',
          marginBottom: 16, padding: '0 4px',
        }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
            <Text strong style={{ color: '#fff', fontSize: 24 }}>数据大屏</Text>
            <Tag color="blue" style={{ borderRadius: 10 }}>自动轮播中 · 15秒/页</Tag>
            <Text style={{ color: 'rgba(255,255,255,0.6)', fontSize: 13 }}>
              {lastUpdate.format('YYYY-MM-DD HH:mm:ss')} 更新
            </Text>
          </div>
          <Button
            icon={<FullscreenExitOutlined />}
            onClick={toggleFullscreen}
            ghost
            danger
          >
            退出大屏
          </Button>
        </div>
      )}
      <Tabs
        activeKey={isFullscreen ? activeTabKey : undefined}
        onChange={isFullscreen ? setActiveTabKey : undefined}
        items={items.filter(item => visibleTabs.includes(item.key))}
        tabBarStyle={isFullscreen ? { color: 'rgba(255,255,255,0.85)', borderBottom: '1px solid rgba(255,255,255,0.1)' } : undefined}
        tabBarExtraContent={isFullscreen ? (
          <div style={{ display: 'flex', gap: 4, padding: '4px 0' }}>
            {tabKeys.map((k) => (
              <div
                key={k}
                onClick={() => setActiveTabKey(k)}
                style={{
                  width: 40, height: 4, borderRadius: 2, cursor: 'pointer',
                  background: activeTabKey === k ? '#1890ff' : 'rgba(255,255,255,0.2)',
                  transition: 'background 0.3s',
                }}
              />
            ))}
          </div>
        ) : undefined}
      />
      {isFullscreen && (
        <div style={{ textAlign: 'center', padding: '12px 0', color: 'rgba(255,255,255,0.4)', fontSize: 12 }}>
          按 ESC 退出大屏模式 · 数据每 30 秒自动刷新
        </div>
      )}

      {/* 时段对比结果 Modal */}
      <Modal
        title="时段对比分析"
        open={compareModalOpen}
        onCancel={() => setCompareModalOpen(false)}
        footer={null}
        width={700}
      >
        <Table
          columns={compareColumns}
          dataSource={buildCompareData(compareResult)}
          rowKey="metric"
          size="small"
          pagination={false}
        />
      </Modal>

      {/* 看板自定义 Modal */}
      <Modal
        title="自定义看板"
        open={customizeOpen}
        onCancel={() => setCustomizeOpen(false)}
        onOk={() => saveCustomization(visibleTabs, tabOrder)}
        okText="保存"
        width={500}
      >
        <div style={{ marginBottom: 16 }}>
          <Text strong>选择要显示的看板标签页：</Text>
        </div>
        <Checkbox.Group
          value={visibleTabs}
          onChange={(vals) => setVisibleTabs(vals as string[])}
          style={{ width: '100%' }}
        >
          <Space direction="vertical" style={{ width: '100%' }}>
            {tabKeys.map((k) => {
              const labels: Record<string, string> = {
                knowledge: '知识库概览',
                chat: '对话分析',
                quality: '质量分析',
                user: '用户分析',
                system: '系统监控',
              };
              return (
                <Checkbox key={k} value={k}>{labels[k] || k}</Checkbox>
              );
            })}
          </Space>
        </Checkbox.Group>
      </Modal>
    </div>
  );
}
