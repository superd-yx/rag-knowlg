'use client';
import React, { useState, useEffect } from 'react';
import {
  Card, Radio, Button, Input, Form, Table, Tag, Space, message, Spin, Alert,
  Tooltip, Typography, Popconfirm, Statistic, Row, Col,
} from 'antd';
import {
  ReloadOutlined, PlusOutlined, DeleteOutlined, SaveOutlined, FireOutlined,
  ThunderboltOutlined, InfoCircleOutlined,
} from '@ant-design/icons';
import { adminApi } from '@/services/api';

const { Text, Paragraph } = Typography;

// 热门问题条目（manual / auto 共用）
interface HotQuestionItem {
  id: string;
  question: string;
  category?: string;
  sort_order: number;
  is_auto?: boolean;
  ask_count?: number;
  status?: string;
  updated_at?: string;
}

interface HotQuestionsConfig {
  strategy: 'manual' | 'auto';
  manual: HotQuestionItem[];
  auto: HotQuestionItem[];
  default_strategy: 'manual' | 'auto';
}

/**
 * 对话配置 Tab：6 个热门问题的两种策略管理
 * - manual：管理员手动维护（增删改 + 排序），覆盖 is_auto=False 的 6 条
 * - auto：基于 chat_messages 近 7 天统计 Top 6（Celery 任务定期刷新）
 */
export default function ChatConfigTab() {
  const [config, setConfig] = useState<HotQuestionsConfig | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  // 编辑态：手动配置列表（可增删改）
  const [manualEdit, setManualEdit] = useState<HotQuestionItem[]>([]);

  useEffect(() => {
    loadConfig();
  }, []);

  const loadConfig = async () => {
    setLoading(true);
    try {
      const res = await adminApi.getHotQuestionsConfig();
      const data = res.data.data as HotQuestionsConfig;
      setConfig(data);
      // 初始化编辑态：若 manual 为空（default 数据）也展示 6 条默认
      setManualEdit(
        (data.manual || []).map((q) => ({ ...q }))
      );
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载热门问题配置失败');
    } finally {
      setLoading(false);
    }
  };

  const handleSwitchStrategy = async (newStrategy: 'manual' | 'auto') => {
    if (!config) return;
    if (newStrategy === config.strategy) return;
    setSaving(true);
    try {
      await adminApi.updateHotQuestionsConfig({ strategy: newStrategy });
      message.success(`策略已切换为：${newStrategy === 'manual' ? '手动配置' : '自动排名'}`);
      loadConfig();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '切换策略失败');
    } finally {
      setSaving(false);
    }
  };

  const handleSaveManual = async () => {
    // 校验：最多 6 条，每条 question 非空
    const cleaned = manualEdit
      .map((q) => ({ ...q, question: (q.question || '').trim() }))
      .filter((q) => q.question);
    if (cleaned.length === 0) {
      message.warning('至少需要 1 条热门问题');
      return;
    }
    if (cleaned.length > 6) {
      message.warning('最多 6 条热门问题');
      return;
    }
    setSaving(true);
    try {
      await adminApi.updateHotQuestionsConfig({
        strategy: 'manual',
        manual_questions: cleaned.map((q, idx) => ({
          question: q.question,
          category: q.category || '管理员配置',
          role_scope: [],
        })),
      });
      message.success('热门问题已保存');
      loadConfig();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleRefreshAuto = async () => {
    setRefreshing(true);
    try {
      const res = await adminApi.refreshAutoHotQuestions();
      message.success(res.data.message || '刷新任务已提交，请稍后查看');
      // 延迟 2s 重新加载，给 Celery 任务执行时间
      setTimeout(() => {
        loadConfig();
        setRefreshing(false);
      }, 2000);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '刷新失败');
      setRefreshing(false);
    }
  };

  // ===== manual 编辑操作 =====
  const handleAddManual = () => {
    if (manualEdit.length >= 6) {
      message.warning('最多 6 条');
      return;
    }
    setManualEdit([
      ...manualEdit,
      {
        id: `new-${Date.now()}`,
        question: '',
        category: '管理员配置',
        sort_order: manualEdit.length,
      },
    ]);
  };

  const handleDeleteManual = (id: string) => {
    setManualEdit(manualEdit.filter((q) => q.id !== id));
  };

  const handleEditManual = (id: string, field: 'question' | 'category', value: string) => {
    setManualEdit(manualEdit.map((q) => (q.id === id ? { ...q, [field]: value } : q)));
  };

  const manualColumns = [
    {
      title: '序号', key: 'idx', width: 60,
      render: (_: any, __: any, idx: number) => <Text type="secondary">{idx + 1}</Text>,
    },
    {
      title: '热门问题', key: 'question',
      render: (_: any, record: HotQuestionItem) => (
        <Input.TextArea
          value={record.question}
          onChange={(e) => handleEditManual(record.id, 'question', e.target.value)}
          autoSize={{ minRows: 1, maxRows: 3 }}
          maxLength={500}
          showCount
          placeholder="请输入热门问题"
        />
      ),
    },
    {
      title: '分类', key: 'category', width: 180,
      render: (_: any, record: HotQuestionItem) => (
        <Input
          value={record.category || ''}
          onChange={(e) => handleEditManual(record.id, 'category', e.target.value)}
          maxLength={100}
          placeholder="如：设备维护"
        />
      ),
    },
    {
      title: '操作', key: 'actions', width: 80,
      render: (_: any, record: HotQuestionItem) => (
        <Popconfirm
          title="删除该条热门问题？"
          onConfirm={() => handleDeleteManual(record.id)}
          okText="删除"
          okType="danger"
          cancelText="取消"
        >
          <Button type="text" danger icon={<DeleteOutlined />} aria-label="删除" />
        </Popconfirm>
      ),
    },
  ];

  const autoColumns = [
    { title: '排名', key: 'rank', width: 70,
      render: (_: any, __: any, idx: number) => <Tag color="orange">#{idx + 1}</Tag> },
    { title: '热门问题', dataIndex: 'question', key: 'question', ellipsis: true },
    { title: '分类', dataIndex: 'category', key: 'category', width: 120,
      render: (c: string) => <Tag>{c || '自动统计'}</Tag> },
    { title: '近 7 天提问次数', dataIndex: 'ask_count', key: 'ask_count', width: 150,
      render: (n: number) => <Tag color="red">{n || 0} 次</Tag> },
    { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 180,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
  ];

  if (loading && !config) {
    return <div style={{ textAlign: 'center', padding: 40 }}><Spin tip="加载中…" /></div>;
  }

  if (!config) {
    return <Alert type="error" message="配置加载失败" />;
  }

  return (
    <div>
      {/* 策略选择 */}
      <Card
        size="small"
        style={{ marginBottom: 16 }}
        title={
          <Space>
            <FireOutlined style={{ color: '#ff4d4f' }} />
            <span>热门问题策略</span>
            <Tooltip title="manual=管理员手动维护 6 条；auto=基于近 7 天用户实际提问统计 Top 6，每小时自动刷新">
              <InfoCircleOutlined style={{ color: '#999' }} />
            </Tooltip>
          </Space>
        }
        extra={
          <Radio.Group
            value={config.strategy}
            onChange={(e) => handleSwitchStrategy(e.target.value)}
            disabled={saving}
          >
            <Radio.Button value="manual">手动配置</Radio.Button>
            <Radio.Button value="auto">自动排名</Radio.Button>
          </Radio.Group>
        }
      >
        <Row gutter={16}>
          <Col span={8}>
            <Statistic title="当前策略" valueRender={
              () => <Tag color={config.strategy === 'auto' ? 'red' : 'blue'}>
                {config.strategy === 'auto' ? '自动排名' : '手动配置'}
              </Tag>
            } />
          </Col>
          <Col span={8}>
            <Statistic title="手动配置条数" value={config.manual.length} suffix="/ 6" />
          </Col>
          <Col span={8}>
            <Statistic title="自动统计条数" value={config.auto.length} suffix="/ 6" />
          </Col>
        </Row>
      </Card>

      {/* 当前生效展示 + 编辑区 */}
      {config.strategy === 'manual' ? (
        <Card
          size="small"
          title={
            <Space>
              <span>手动配置热门问题</span>
              <Text type="secondary" style={{ fontSize: 12, fontWeight: 'normal' }}>
                （最多 6 条，按列表顺序展示）
              </Text>
            </Space>
          }
          extra={
            <Space>
              <Button icon={<PlusOutlined />} onClick={handleAddManual} disabled={manualEdit.length >= 6}>
                新增
              </Button>
              <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSaveManual}>
                保存
              </Button>
              <Button onClick={loadConfig} disabled={saving}>取消</Button>
            </Space>
          }
        >
          <Table
            columns={manualColumns}
            dataSource={manualEdit}
            rowKey="id"
            pagination={false}
            size="small"
            locale={{ emptyText: '暂无热门问题，点击「新增」添加' }}
          />
        </Card>
      ) : (
        <Card
          size="small"
          title={
            <Space>
              <span>自动排名热门问题</span>
              <Text type="secondary" style={{ fontSize: 12, fontWeight: 'normal' }}>
                （基于近 7 天用户实际提问频次统计，每小时自动刷新）
              </Text>
            </Space>
          }
          extra={
            <Space>
              <Tooltip title="立即触发刷新任务，无需等待整点 Celery beat">
                <Button
                  type="primary"
                  icon={<ThunderboltOutlined />}
                  loading={refreshing}
                  onClick={handleRefreshAuto}
                >
                  立即刷新
                </Button>
              </Tooltip>
              <Button icon={<ReloadOutlined />} onClick={loadConfig}>刷新列表</Button>
            </Space>
          }
        >
          {config.auto.length === 0 ? (
            <Alert
              type="info"
              message="暂无自动统计数据"
              description="近 7 天用户提问数据不足，可能尚未触发统计任务。点击「立即刷新」主动触发 Celery 任务，或等待整点自动执行。"
              showIcon
            />
          ) : (
            <Table
              columns={autoColumns}
              dataSource={config.auto}
              rowKey="id"
              pagination={false}
              size="small"
            />
          )}
        </Card>
      )}

      {/* 另一种策略的对比预览（折叠展示） */}
      {config.strategy === 'manual' && config.auto.length > 0 && (
        <Card size="small" style={{ marginTop: 16 }} title={<Text type="secondary">自动排名数据预览（当前未启用）</Text>}>
          <Table
            columns={autoColumns}
            dataSource={config.auto}
            rowKey="id"
            pagination={false}
            size="small"
          />
        </Card>
      )}
      {config.strategy === 'auto' && config.manual.length > 0 && (
        <Card size="small" style={{ marginTop: 16 }} title={<Text type="secondary">手动配置数据预览（当前未启用）</Text>}>
          <Table
            columns={[
              { title: '序号', key: 'idx', width: 60, render: (_: any, __: any, idx: number) => idx + 1 },
              { title: '热门问题', dataIndex: 'question', key: 'question', ellipsis: true },
              { title: '分类', dataIndex: 'category', key: 'category', width: 120 },
              { title: '更新时间', dataIndex: 'updated_at', key: 'updated_at', width: 180,
                render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
            ]}
            dataSource={config.manual}
            rowKey="id"
            pagination={false}
            size="small"
          />
        </Card>
      )}
    </div>
  );
}
