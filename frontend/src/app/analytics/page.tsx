'use client';
import React, { useState, useEffect } from 'react';
import { Card, Row, Col, Statistic, Table, Spin, Select } from 'antd';
import { BookOutlined, MessageOutlined, UserOutlined, StarOutlined, ClockCircleOutlined } from '@ant-design/icons';
import { analyticsApi } from '@/services/api';
import { AnalyticsOverview } from '@/types';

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

  return (
    <div>
      <h1 style={{ fontSize: 20, fontWeight: 600, marginBottom: 16 }}>数据看板</h1>
      <Row gutter={[16, 16]}>
        <Col span={6}>
          <Card><Statistic title="知识库总数" value={overview?.knowledge.total_bases || 0} prefix={<BookOutlined />} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="知识条目数" value={overview?.knowledge.total_items || 0} prefix={<BookOutlined />} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="待审核数" value={overview?.knowledge.pending_review || 0} prefix={<ClockCircleOutlined />} valueStyle={{ color: '#faad14' }} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="用户总数" value={overview?.users.total_users || 0} prefix={<UserOutlined />} /></Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]} style={{ marginTop: 16 }}>
        <Col span={12}>
          <Card title="对话统计">
            <Row gutter={16}>
              <Col span={12}><Statistic title="总会话数" value={overview?.chat.total_sessions || 0} prefix={<MessageOutlined />} /></Col>
              <Col span={12}><Statistic title="今日消息" value={overview?.chat.today_messages || 0} prefix={<MessageOutlined />} /></Col>
            </Row>
            {chatData && (
              <div style={{ marginTop: 16 }}>
                <p style={{ fontVariantNumeric: 'tabular-nums' }}>平均响应时间: {chatData.avg_latency_ms}ms</p>
                <p style={{ fontVariantNumeric: 'tabular-nums' }}>平均评分: {chatData.avg_rating} / 5</p>
                <p style={{ fontVariantNumeric: 'tabular-nums' }}>有帮助数: {chatData.helpful_count}</p>
              </div>
            )}
          </Card>
        </Col>
        <Col span={12}>
          <Card title="知识统计">
            {knowledgeData && (
              <>
                <p>每日新增趋势（近30天）：</p>
                <Table
                  dataSource={knowledgeData.daily_new?.slice(-7) || []}
                  columns={[
                    { title: '日期', dataIndex: 'date', key: 'date' },
                    { title: '新增数', dataIndex: 'count', key: 'count' },
                  ]}
                  pagination={false}
                  size="small"
                />
                <p style={{ marginTop: 12 }}>文档类型分布：</p>
                <Table
                  dataSource={knowledgeData.type_distribution || []}
                  columns={[
                    { title: '类型', dataIndex: 'type', key: 'type' },
                    { title: '数量', dataIndex: 'count', key: 'count' },
                  ]}
                  pagination={false}
                  size="small"
                />
              </>
            )}
          </Card>
        </Col>
      </Row>
    </div>
  );
}