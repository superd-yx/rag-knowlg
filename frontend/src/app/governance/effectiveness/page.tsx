'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Row, Col, Statistic, Progress, Tag, Typography, Spin, Space, Table, Alert,
} from 'antd';
import {
  BookOutlined, ClockCircleOutlined, CheckCircleOutlined, ExclamationCircleOutlined,
  LikeOutlined, FrownOutlined, QuestionCircleOutlined,
} from '@ant-design/icons';
import { analyticsApi } from '@/services/api';

const { Text } = Typography;

const CATEGORY_META: Record<string, { label: string; color: string; icon: React.ReactNode }> = {
  missing: { label: '知识缺失', color: 'orange', icon: <QuestionCircleOutlined /> },
  retrieval_failed: { label: '检索失败', color: 'red', icon: <FrownOutlined /> },
  generation_error: { label: '生成错误', color: 'volcano', icon: <ExclamationCircleOutlined /> },
  permission: { label: '权限问题', color: 'purple', icon: <LikeOutlined /> },
  unclassified: { label: '未归类', color: 'default', icon: <ClockCircleOutlined /> },
};

export default function EffectivenessPage() {
  const [health, setHealth] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  const load = async () => {
    setLoading(true);
    try {
      const res = await analyticsApi.getKbHealth({ days: 30 });
      setHealth(res.data?.data || null);
    } catch {
      setHealth(null);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { load(); }, []);

  if (loading && !health) {
    return <div style={{ padding: 48, textAlign: 'center' }}><Spin size="large" /></div>;
  }

  const kb = health?.knowledge || {};
  const fb = health?.feedback || {};
  const qa = health?.quality || {};
  const categories = fb.categories || {};

  const categoryRows = Object.entries(CATEGORY_META).map(([key, meta]) => ({
    key,
    label: meta.label,
    count: categories[key] || 0,
    pct: fb.total ? Math.round(((categories[key] || 0) / fb.total) * 100) : 0,
  }));

  return (
    <div style={{ padding: 24, maxWidth: 1200, margin: '0 auto' }}>
      <div style={{ marginBottom: 16 }}>
        <Typography.Title level={4} style={{ marginBottom: 4 }}>知识库效果运营</Typography.Title>
        <Text type="secondary">知识健康度 · 用户反馈自动归类 · 问答质量（近 30 天，未归类反馈读取时自动归类）</Text>
      </div>

      <Row gutter={[16, 16]} style={{ marginBottom: 16 }}>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title="知识条目" value={kb.total_items ?? '--'} suffix={`过期 ${kb.expired_items ?? 0}`} prefix={<BookOutlined />} />
            <Progress
              percent={kb.total_items ? Math.round((kb.expiry_rate || 0) * 100) : 0}
              size="small"
              status={kb.expiry_rate > 0.2 ? 'exception' : kb.expiry_rate > 0.1 ? 'active' : 'success'}
              format={() => `过期率 ${kb.total_items ? Math.round((kb.expiry_rate || 0) * 100) : 0}%`}
              style={{ marginTop: 8 }}
            />
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title="生效中条目" value={kb.active_items ?? '--'} prefix={<CheckCircleOutlined />} valueStyle={{ color: 'var(--status-success)' }} />
            <Text type="secondary" style={{ fontSize: 12 }}>已生效且未过期，可被检索召回</Text>
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title="反馈满意度" value={fb.total ? Math.round((fb.satisfaction_rate || 0) * 100) : '--'} suffix={fb.total ? '%' : ''} prefix={<LikeOutlined />} />
            <Text type="secondary" style={{ fontSize: 12 }}>共 {fb.total ?? 0} 条反馈</Text>
          </Card>
        </Col>
        <Col xs={12} md={6}>
          <Card>
            <Statistic title="问答命中率" value={qa.total_qa ? Math.round((qa.hit_rate || 0) * 100) : '--'} suffix={qa.total_qa ? '%' : ''} prefix={<CheckCircleOutlined />} />
            <Text type="secondary" style={{ fontSize: 12 }}>
              平均生成 {qa.avg_latency_ms != null ? `${qa.avg_latency_ms} ms` : '--'} · 共 {qa.total_qa ?? 0} 次问答
            </Text>
          </Card>
        </Col>
      </Row>

      <Row gutter={[16, 16]}>
        <Col span={12}>
          <Card title="反馈问题自动归类" size="small">
            <Table
              rowKey="key"
              dataSource={categoryRows}
              pagination={false}
              size="small"
              columns={[
                { title: '问题类型', dataIndex: 'label', key: 'label' },
                { title: '数量', dataIndex: 'count', key: 'count', width: 100 },
                {
                  title: '占比',
                  dataIndex: 'pct',
                  key: 'pct',
                  render: (pct: number, row: any) => (
                    <Progress percent={pct} size="small" status={pct > 30 ? 'exception' : 'active'} />
                  ),
                },
              ]}
            />
            <div style={{ marginTop: 12 }}>
              <Space wrap>
                {Object.entries(CATEGORY_META).map(([key, meta]) => (
                  <Tag key={key} color={meta.color} icon={meta.icon}>{meta.label}：{categories[key] || 0}</Tag>
                ))}
              </Space>
            </div>
          </Card>
        </Col>
        <Col span={12}>
          <Card title="运营建议" size="small">
            <Space direction="vertical" style={{ width: '100%' }} size={8}>
              {(categories.retrieval_failed || 0) > (categories.missing || 0) && (
                <Alert type="warning" showIcon message="检索失败占比较高" description="建议检查索引覆盖、分词质量与相似度阈值，并补充同义词/改写规则。" />
              )}
              {(categories.missing || 0) > 0 && (
                <Alert type="info" showIcon message="存在知识缺失反馈" description="按反馈问题补充对应主题的知识条目，并关注缺失主题的热度。" />
              )}
              {(categories.permission || 0) > 0 && (
                <Alert type="warning" showIcon message="存在权限类反馈" description="检查密级/KB 成员授权配置，确认提问者是否应获得对应访问权限。" />
              )}
              {(categories.generation_error || 0) > 0 && (
                <Alert type="error" showIcon message="存在生成错误" description="检查 LLM 服务稳定性与上下文长度限制，必要时降级重试。" />
              )}
              {!health && <Alert type="info" showIcon message="暂无统计数据" description="产生对话反馈后自动归类并展示。" />}
            </Space>
          </Card>
        </Col>
      </Row>
    </div>
  );
}
