'use client';
import React, { useEffect, useState } from 'react';
import {
  Card, Row, Col, Progress, Spin, InputNumber, Button, Space, Tag, message, Tooltip, Empty,
} from 'antd';
import { SaveOutlined, ReloadOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';

interface Props {
  tenantId: string;
  tenantName?: string;
  editable?: boolean; // 仅全局管理员可编辑配额
}

const METRICS: Array<{ key: string; limitKey: string; label: string; tip: string; unit?: string; fmt?: (v: number) => string }> = [
  { key: 'users', limitKey: 'max_users', label: '用户数', tip: '当前用户数 / 租户上限' },
  { key: 'knowledge_bases', limitKey: 'max_knowledge_bases', label: '知识库', tip: '当前知识库数 / 租户上限' },
  { key: 'knowledge_items', limitKey: 'max_knowledge_items', label: '知识条目', tip: '当前知识条目数 / 租户上限' },
  { key: 'storage_mb', limitKey: 'max_storage_mb', label: '存储空间', tip: '当前存储用量 / 存储配额（MB）', fmt: (v: number) => `${v} MB` },
  { key: 'chats', limitKey: 'max_concurrent_chats', label: '对话', tip: '当前会话数 / 并发对话配额' },
];

/**
 * 租户资源配额面板
 * 展示配额使用率进度条；全局管理员可编辑配额上限（0 表示不限制）。
 */
export default function TenantQuotaPanel({ tenantId, tenantName, editable = false }: Props) {
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [quota, setQuota] = useState<any>(null);
  const [usage, setUsage] = useState<any>(null);
  const [limits, setLimits] = useState<Record<string, number>>({});

  const load = async () => {
    setLoading(true);
    try {
      const res = await adminApi.getTenantQuota(tenantId);
      const data = res.data?.data;
      setQuota(data?.quota || null);
      setUsage(data?.usage || null);
      setLimits(data?.quota ? { ...data.quota } : {});
    } catch {
      message.error('加载租户配额失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId]);

  const handleSave = async () => {
    setSaving(true);
    try {
      await adminApi.updateTenantQuota(tenantId, limits);
      message.success('配额已更新，下次创建资源时生效');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const renderUsage = (usageKey: string, limitKey: string, percentColor: string) => {
    const used = usage?.[usageKey] ?? 0;
    const limit = quota?.[limitKey] ?? 0;
    if (limit <= 0) {
      return <span style={{ color: '#52c41a', fontSize: 12 }}>不限制</span>;
    }
    const percent = Math.min(100, Math.round((used / limit) * 100));
    return (
      <Progress
        percent={percent}
        size="small"
        status={percent >= 100 ? 'exception' : percent >= 80 ? 'active' : 'normal'}
        strokeColor={percent >= 100 ? '#f5222d' : percent >= 80 ? '#faad14' : '#4B3FE3'}
        format={() => `${used}/${limit}`}
      />
    );
  };

  if (loading && !quota) {
    return <div style={{ textAlign: 'center', padding: 40 }}><Spin /></div>;
  }
  if (!quota) {
    return <Empty description="暂无配额数据" />;
  }

  return (
    <div>
      <div style={{ marginBottom: 16 }}>
        <Tag color="blue">{tenantName}</Tag>
        <span style={{ color: '#666', fontSize: 13 }}>
          {editable ? '（全局管理员可编辑配额，0 表示不限制）' : '（只读视图）'}
        </span>
      </div>

      <Row gutter={[16, 16]}>
        {METRICS.map((m) => (
          <Col span={12} key={m.key}>
            <Card size="small" title={m.label} extra={
              <Tooltip title={m.tip}><span style={{ fontSize: 12, color: '#999' }}>使用率</span></Tooltip>
            }>
              {renderUsage(m.key, m.limitKey, '#4B3FE3')}
            </Card>
          </Col>
        ))}
      </Row>

      {/* 技能 / Agent 用量（无配额上限，仅展示当前用量） */}
      <div style={{ marginTop: 16, display: 'flex', gap: 24, flexWrap: 'wrap', fontSize: 13, color: '#5a5a6e' }}>
        <span>技能：<strong style={{ color: '#2d3b5e' }}>{usage?.skills ?? 0}</strong> 个</span>
        <span>Agent：<strong style={{ color: '#2d3b5e' }}>{usage?.agents ?? 0}</strong> 个</span>
        <span>今日对话：<strong style={{ color: '#2d3b5e' }}>{usage?.chats_today ?? 0}</strong> 次</span>
      </div>

      {editable && (
        <>
          <div style={{ marginTop: 24, fontWeight: 600, color: '#333', marginBottom: 12 }}>配额上限设置</div>
          <Row gutter={16}>
            {Object.keys(quota || {}).map((k) => (
              <Col span={12} key={k} style={{ marginBottom: 12 }}>
                <label style={{ display: 'block', marginBottom: 4, color: '#666', fontSize: 13 }}>
                  {({ max_users: '最大用户数', max_knowledge_bases: '最大知识库数', max_knowledge_items: '最大知识条目数', max_storage_mb: '最大存储空间 (MB)', max_api_calls_per_day: '每日 API 调用上限', max_concurrent_chats: '最大并发对话数' } as Record<string, string>)[k] || k}
                </label>
                <InputNumber
                  min={0}
                  style={{ width: '100%' }}
                  value={limits[k]}
                  onChange={(v) => setLimits((prev) => ({ ...prev, [k]: v ?? 0 }))}
                />
              </Col>
            ))}
          </Row>
          <Space style={{ marginTop: 8 }}>
            <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>
              保存配额
            </Button>
            <Button icon={<ReloadOutlined />} onClick={load}>重新加载</Button>
          </Space>
        </>
      )}
    </div>
  );
}