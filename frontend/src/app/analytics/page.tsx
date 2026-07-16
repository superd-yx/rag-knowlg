'use client';
import React, { useState, useEffect } from 'react';
import { Card, Row, Col, Statistic, Spin } from 'antd';
import { BookOutlined, MessageOutlined, UserOutlined, StarOutlined, ClockCircleOutlined, ThunderboltOutlined, RiseOutlined, CheckCircleOutlined, RocketOutlined } from '@ant-design/icons';
import { analyticsApi } from '@/services/api';
import { AnalyticsOverview } from '@/types';

const CHART_COLORS = ['#1677ff', '#52c41a', '#faad14', '#ff4d4f', '#722ed1', '#13c2c2', '#eb2f96', '#fa8c16'];

const SimpleBarChart = ({ data, dataKey, nameKey, color, title }: { data: any[]; dataKey: string; nameKey: string; color: string; title: string }) => {
  if (!data || data.length === 0) {
    return <div style={{ height: 200, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#999' }}>暂无数据</div>;
  }
  const maxVal = Math.max(...data.map((d: any) => d[dataKey] || 0), 1);
  const last7 = data.slice(-7);
  return (
    <div>
      <div style={{ fontSize: 12, color: '#999', marginBottom: 8 }}>{title}</div>
      <div style={{ display: 'flex', alignItems: 'flex-end', gap: 8, height: 180, paddingBottom: 24, borderBottom: '1px solid #f0f0f0' }}>
        {last7.map((item: any, i: number) => {
          const h = Math.max(4, ((item[dataKey] || 0) / maxVal) * 140);
          return (
            <div key={i} style={{ flex: 1, display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 4 }}>
              <span style={{ fontSize: 11, color: '#1677ff', fontWeight: 500 }}>{item[dataKey] || 0}</span>
              <div style={{ width: '100%', maxWidth: 40, height: h, background: color, borderRadius: '4px 4px 0 0', transition: 'height 0.3s', minWidth: 20 }} />
              <span style={{ fontSize: 10, color: '#999', writingMode: 'vertical-rl' }}>{item[nameKey]?.slice(5) || ''}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
};

const SimplePieChart = ({ data, nameKey, dataKey }: { data: any[]; nameKey: string; dataKey: string }) => {
  if (!data || data.length === 0) {
    return <div style={{ height: 200, display: 'flex', alignItems: 'center', justifyContent: 'center', color: '#999' }}>暂无数据</div>;
  }
  const total = data.reduce((sum: number, d: any) => sum + (d[dataKey] || 0), 0) || 1;
  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
      {data.map((item: any, i: number) => {
        const pct = Math.round(((item[dataKey] || 0) / total) * 100);
        const color = CHART_COLORS[i % CHART_COLORS.length];
        return (
          <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <div style={{ width: 12, height: 12, borderRadius: 3, background: color, flexShrink: 0 }} />
            <span style={{ fontSize: 13, flex: 1, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{item[nameKey] || item.type}</span>
            <div style={{ flex: 2, height: 14, background: '#f5f5f5', borderRadius: 7, overflow: 'hidden' }}>
              <div style={{ width: `${pct}%`, height: '100%', background: color, borderRadius: 7, transition: 'width 0.5s', minWidth: pct > 0 ? 8 : 0 }} />
            </div>
            <span style={{ fontSize: 12, color: '#999', width: 40, textAlign: 'right' }}>{item[dataKey] || 0}</span>
            <span style={{ fontSize: 12, color: '#1677ff', width: 40, textAlign: 'right' }}>{pct}%</span>
          </div>
        );
      })}
    </div>
  );
};

export default function AnalyticsPage() {
  const [overview, setOverview] = useState<AnalyticsOverview | null>(null);
  const [knowledgeData, setKnowledgeData] = useState<any>(null);
  const [chatData, setChatData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    loadData();
  }, []);

  const loadData = async () => {
    setLoading(true);
    try {
      const [ov, kn, ch] = await Promise.all([
        analyticsApi.getOverview(),
        analyticsApi.getKnowledge(30),
        analyticsApi.getChat(30),
      ]);
      setOverview(ov.data.data);
      setKnowledgeData(kn.data.data);
      setChatData(ch.data.data);
    } catch {} finally {
      setLoading(false);
    }
  };

  if (loading) return <Spin size="large" style={{ display: 'block', margin: '100px auto' }} aria-live="polite" />;

  const dailyNew = knowledgeData?.daily_new || [];
  const dailyMessages = chatData?.daily_messages || [];
  const typeDistribution = knowledgeData?.type_distribution || [];
  const feedbackDistribution = chatData?.feedback_distribution;

  return (
    <div>
      <h1 style={{ fontSize: 20, fontWeight: 600, marginBottom: 16 }}>数据看板</h1>

      {/* 基础指标卡片 */}
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title="知识库总数" value={overview?.knowledge.total_bases || 0} prefix={<BookOutlined style={{ color: '#1677ff' }} />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title="知识条目数" value={overview?.knowledge.total_items || 0} prefix={<BookOutlined style={{ color: '#52c41a' }} />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title="待审核数" value={overview?.knowledge.pending_review || 0} prefix={<ClockCircleOutlined style={{ color: '#faad14' }} />} valueStyle={{ color: '#faad14' }} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic title="用户总数" value={overview?.users.total_users || 0} prefix={<UserOutlined style={{ color: '#722ed1' }} />} />
          </Card>
        </Col>
      </Row>

      {/* 质量指标卡片 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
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

      {/* 对话统计卡片 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #1677ff' }}>
            <Statistic title="总会话数" value={overview?.chat.total_sessions || 0} prefix={<MessageOutlined />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #52c41a' }}>
            <Statistic title="今日消息" value={overview?.chat.today_messages || 0} prefix={<MessageOutlined />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #faad14' }}>
            <Statistic title="平均响应时间" value={chatData?.avg_latency_ms ? `${chatData.avg_latency_ms}ms` : '--'} prefix={<ThunderboltOutlined />} />
          </Card>
        </Col>
        <Col span={6}>
          <Card style={{ borderLeft: '3px solid #722ed1' }}>
            <Statistic title="平均评分" value={chatData?.avg_rating ? `${chatData.avg_rating} / 5` : '--'} prefix={<StarOutlined />} />
          </Card>
        </Col>
      </Row>

      {/* 图表区域 - 第一行 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="每日新增知识条目趋势">
            <SimpleBarChart data={dailyNew} dataKey="count" nameKey="date" color="#1677ff" title="最近7天新增数量" />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="每日对话量趋势">
            <SimpleBarChart data={dailyMessages} dataKey="count" nameKey="date" color="#52c41a" title="最近7天消息数量" />
          </Card>
        </Col>
      </Row>

      {/* 图表区域 - 第二行 */}
      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="知识条目类型分布">
            <SimplePieChart data={typeDistribution} nameKey="type" dataKey="count" />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="反馈质量分布">
            <SimplePieChart
              data={feedbackDistribution || [
                { type: '有帮助', count: Math.round((overview?.quality?.accuracy_rate || 0) * 100) },
                { type: '无帮助', count: Math.round(100 - (overview?.quality?.accuracy_rate || 0) * 100) },
              ]}
              nameKey="type"
              dataKey="count"
            />
          </Card>
        </Col>
      </Row>
    </div>
  );
}