'use client';
import React, { useState, useEffect, useCallback } from 'react';
import { Card, Spin, Empty, Tag, Space, Typography, Button, message, Tooltip } from 'antd';
import { LinkOutlined, AuditOutlined, SafetyCertificateOutlined, FileSearchOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { governanceApi } from '@/services/api';
import type { LineageData } from '@/types';
import { fmtTime } from '@/lib/time';

const { Text } = Typography;

const SOURCE_LABELS: Record<string, string> = { document: '文件', sync: '同步', api: '接口' };

/**
 * 资产「质量与血缘」卡片（P1-16 Task 12.4 信任视图）
 *
 * 展示该资产加工链路节点质量分（GET /governance/lineage?asset_id= + /quality），
 * 并回链证据链（跳 /chat?panel=evidence 语义入口）。
 * 无治理权限（403）时降级展示引导文案，不阻塞普通知识查看。
 */
export default function QualityLineageCard({ itemId, title }: { itemId: string; title?: string }) {
  const router = useRouter();
  const [loading, setLoading] = useState(false);
  const [data, setData] = useState<LineageData | null>(null);
  const [forbidden, setForbidden] = useState(false);
  const [error, setError] = useState('');

  const load = useCallback(async () => {
    setLoading(true);
    setForbidden(false);
    setError('');
    try {
      const resp = await governanceApi.getLineage({ asset_id: itemId });
      setData(resp.data?.data || null);
    } catch (err: any) {
      if (err.response?.status === 403 || err.response?.status === 401) {
        setForbidden(true);
      } else {
        setError(err.response?.data?.detail || err.message || '加载血缘失败');
      }
    } finally {
      setLoading(false);
    }
  }, [itemId]);

  useEffect(() => {
    load();
  }, [load]);

  if (loading) {
    return (
      <div style={{ textAlign: 'center', padding: 24 }}>
        <Spin size="small" tip="加载血缘…" />
      </div>
    );
  }

  if (forbidden) {
    return (
      <div style={{ background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 8, padding: '10px 12px' }}>
        <Space>
          <AuditOutlined style={{ color: 'var(--text-tertiary, #8E8E9E)' }} />
          <Text type="secondary" style={{ fontSize: 12 }}>
            治理血缘需管理员/治理角色权限，请联系管理员开通后查看本资产加工链路质量分
          </Text>
        </Space>
      </div>
    );
  }

  if (error) {
    return (
      <div style={{ background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 8, padding: '10px 12px' }}>
        <Space>
          <Text type="secondary" style={{ fontSize: 12 }}>血缘加载失败：{error}</Text>
          <Button type="link" size="small" onClick={load}>重试</Button>
        </Space>
      </div>
    );
  }

  const chain = data?.chain || [];
  const scored = chain.filter((c) => c.quality_score != null);
  const latestScore = chain[0]?.quality_score;
  const avgScore = scored.length > 0 ? scored.reduce((s, c) => s + (c.quality_score as number), 0) / scored.length : null;

  return (
    <Card
      size="small"
      title={<Space><SafetyCertificateOutlined />质量与血缘</Space>}
      extra={
        <Button
          type="link"
          size="small"
          icon={<FileSearchOutlined />}
          onClick={() => router.push('/chat?panel=evidence')}
        >
          回链证据链
        </Button>
      }
      style={{ marginTop: 12 }}
      styles={{ body: { padding: 12 } }}
    >
      {chain.length === 0 ? (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description={<span style={{ fontSize: 12 }}>该资产暂无血缘记录（尚未经治理链路发布）</span>}
        />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          {/* 质量分概览 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
            <div>
              <Text type="secondary" style={{ fontSize: 11, display: 'block' }}>最新质量分</Text>
              <Text style={{ fontSize: 22, fontWeight: 700, color: (latestScore ?? 0) >= 0.6 ? 'var(--status-success, #2D6A4F)' : 'var(--status-error, #B91C1C)' }}>
                {latestScore != null ? Math.round(latestScore * 100) : '-'}
              </Text>
              {latestScore != null && <Text type="secondary" style={{ fontSize: 12 }}>/100</Text>}
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 11, display: 'block' }}>平均质量分</Text>
              <Text style={{ fontSize: 16, fontWeight: 600 }}>{avgScore != null ? Math.round(avgScore * 100) : '-'}</Text>
              {avgScore != null && <Text type="secondary" style={{ fontSize: 12 }}>/100</Text>}
            </div>
            <div>
              <Text type="secondary" style={{ fontSize: 11, display: 'block' }}>加工批次</Text>
              <Text style={{ fontSize: 16, fontWeight: 600 }}>{chain.length}</Text>
            </div>
            <Tag color="geekblue" style={{ marginLeft: 'auto' }}>v{data?.version ?? '-'}</Tag>
          </div>

          {/* 加工链路节点（血缘链） */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6, maxHeight: 220, overflowY: 'auto' }}>
            {chain.map((c, i) => {
              const score = c.quality_score;
              return (
                <div
                  key={i}
                  style={{
                    display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap',
                    background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '6px 10px',
                  }}
                >
                  <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>{SOURCE_LABELS[c.source_type || ''] || c.source_type || '文件'}</Tag>
                  <span className="font-mono" style={{ fontSize: 11, color: 'var(--text-primary, #1A1A2E)' }}>{c.run_id.slice(0, 12)}…</span>
                  <Tag style={{ margin: 0, fontSize: 11 }}>v{c.version ?? '-'}</Tag>
                  {score != null ? (
                    <Tag color={score >= 0.9 ? 'green' : score >= 0.6 ? 'orange' : 'red'} style={{ margin: 0, fontSize: 11 }}>
                      质量 {Math.round(score * 100)}%
                    </Tag>
                  ) : (
                    <Tag style={{ margin: 0, fontSize: 11 }}>无评分</Tag>
                  )}
                  <Tooltip title={c.paragraph_hash}>
                    <Text type="secondary" style={{ fontSize: 11, fontFamily: 'var(--font-mono)' }}>
                      {c.paragraph_hash ? `段落 ${c.paragraph_hash.slice(0, 8)}…` : '无段落哈希'}
                    </Text>
                  </Tooltip>
                  <Text type="secondary" style={{ fontSize: 11, marginLeft: 'auto' }}>{fmtTime(c.created_at, 'MM-DD HH:mm')}</Text>
                </div>
              );
            })}
          </div>

          <Button type="link" size="small" icon={<LinkOutlined />} style={{ alignSelf: 'flex-start', padding: 0 }} onClick={() => message.info('可前往「治理链路追踪」按批次查看完整节点流')}>
            查看完整链路 →
          </Button>
        </div>
      )}
    </Card>
  );
}
