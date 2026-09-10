'use client';
import React, { useState, useEffect } from 'react';
import { Card, Input, Button, Select, Checkbox, Tag, Space, Typography, Alert, Spin, Empty, Divider, Row, Col, Tooltip, message } from 'antd';
import {
  ExperimentOutlined, SafetyCertificateOutlined, LockOutlined, EyeOutlined,
  SendOutlined, ReloadOutlined, ArrowRightOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { governanceApi, knowledgeApi } from '@/services/api';
import { useAuthStore } from '@/stores';
import { CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, KnowledgeClassification } from '@/types';

const { Text, Title, Paragraph } = Typography;

// P1-17 Task 13.1：权限/合规沙盘
// 同一问题在「管理员视角 vs 受限用户视角」下的检索隔离对比演示（复用 P0-01 密级/KB 成员源头过滤）
// 数据来自后端 POST /api/v1/governance/preview-search（仅 admin/super_admin 可调用）

const ROLE_OPTIONS = [
  { value: 'editor', label: '编辑者' },
  { value: 'viewer', label: '只读用户' },
];

const SAMPLE_QUESTIONS = [
  '公司薪酬保密制度与高管任命流程',
  '报销审批流程是什么？',
  '设备维护与检修规程',
];

interface PreviewSource {
  title: string;
  chunk_id: string;
  content: string;
  relevance_score: number;
  classification?: string;
  kb_name?: string;
  kb_id?: string;
  source?: string;
}

interface PreviewView {
  role: string;
  label: string;
  sources: PreviewSource[];
  total: number;
  permission_blocked: number;
  summary: string;
}

interface PreviewResult {
  query: string;
  tenant_id?: string | null;
  elapsed_ms: number;
  restricted: { role: string; kb_memberships: string[] };
  views: { admin: PreviewView; restricted: PreviewView };
  blocked_docs: Array<{ title: string; classification: string; kb_name?: string; chunk_count?: number }>;
}

const classificationTag = (cls?: string) => {
  const key = (cls as KnowledgeClassification) || 'public';
  return (
    <Tag color={CLASSIFICATION_COLORS[key]} style={{ margin: 0, fontSize: 11 }}>
      {CLASSIFICATION_LABELS[key] || cls}
    </Tag>
  );
};

const SOURCE_LABELS: Record<string, string> = {
  vector: '向量检索',
  keyword: '关键词检索',
  graph: '知识图谱',
  document: '文档检索',
  qa_pair: '问答对',
};

export default function ComplianceSandboxPage() {
  const router = useRouter();
  const { user, currentTenantId } = useAuthStore();
  const isAdmin = user && ['super_admin', 'admin', 'tenant_admin'].includes(user.role);

  const [query, setQuery] = useState(SAMPLE_QUESTIONS[0]);
  const [asRole, setAsRole] = useState('viewer');
  const [kbMemberships, setKbMemberships] = useState<string[]>([]);
  const [noKbAccess, setNoKbAccess] = useState(true);
  const [kbOptions, setKbOptions] = useState<Array<{ value: string; label: string }>>([]);
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<PreviewResult | null>(null);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!isAdmin) return;
    knowledgeApi.listBases({ page_size: 100 }).then((res) => {
      const items = res.data?.data?.items ?? res.data?.data ?? [];
      setKbOptions(items.map((kb: any) => ({ value: kb.id, label: kb.name })));
    }).catch(() => {});
  }, [isAdmin]);

  const handleRun = async () => {
    if (!query.trim()) {
      message.warning('请输入演示问题');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const res = await governanceApi.previewSearch({
        query: query.trim(),
        as_role: asRole,
        tenant_id: currentTenantId,
        kb_memberships: noKbAccess ? [] : kbMemberships,
        kb_role: asRole === 'editor' ? 'kb_editor' : asRole === 'viewer' ? 'kb_viewer' : 'kb_viewer',
        top_k: 10,
      });
      setResult(res.data?.data || null);
    } catch (err: any) {
      setError(err.response?.data?.detail || '预览检索失败');
      setResult(null);
    } finally {
      setLoading(false);
    }
  };

  const renderSourceList = (sources: PreviewSource[]) => {
    if (!sources.length) {
      return (
        <Empty
          image={Empty.PRESENTED_IMAGE_SIMPLE}
          description="该视角未检索到可访问内容"
          style={{ padding: '24px 0' }}
        />
      );
    }
    return (
      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {sources.map((s, i) => (
          <div key={s.chunk_id || i} style={{ border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 8, padding: '8px 12px', background: '#FAFAF8' }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <Text strong style={{ fontSize: 13 }}>{s.title}</Text>
              {classificationTag(s.classification)}
              <Tag style={{ margin: 0, fontSize: 11 }}>{SOURCE_LABELS[s.source || 'document'] || s.source}</Tag>
              {s.kb_name && <Text type="secondary" style={{ fontSize: 11 }}>{s.kb_name}</Text>}
              <span style={{ marginLeft: 'auto', fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>
                相关度 {(s.relevance_score * 100).toFixed(0)}%
              </span>
            </div>
            <div style={{ fontSize: 12, color: 'var(--text-secondary, #55556B)', marginTop: 4, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>
              {s.content || '（无内容摘要）'}
            </div>
          </div>
        ))}
      </div>
    );
  };

  if (!isAdmin) {
    return (
      <div style={{ maxWidth: 960, margin: '0 auto' }}>
        <Alert
          type="warning"
          showIcon
          icon={<SafetyCertificateOutlined />}
          message="权限沙盘仅对管理员开放"
          description="该演示页用于向管理员/审计人员展示密级与 KB 成员权限的源头过滤效果，普通用户请前往智能对话体验实际检索结果。"
          action={<Button type="primary" onClick={() => router.push('/chat')}>前往智能对话</Button>}
        />
      </div>
    );
  }

  return (
    <div style={{ maxWidth: 1200, margin: '0 auto' }}>
      <Title level={4} style={{ marginTop: 0 }}>权限 / 合规沙盘</Title>
      <Paragraph type="secondary" style={{ marginBottom: 16 }}>
        同一问题分别在「管理员视角」与「受限用户视角（编辑者 / 只读用户）」下检索，直观对比 P0-01 密级/KB 成员源头过滤的隔离效果。
        下方默认展示样式样例（管理员 vs 只读用户），点击「运行权限对比」可获取真实数据；演示与对话链路共用同一检索接口与权限语义。
      </Paragraph>

      {/* 输入区 */}
      <Card size="small" style={{ marginBottom: 16 }}>
        <Space direction="vertical" size={12} style={{ width: '100%' }}>
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
            {SAMPLE_QUESTIONS.map((q) => (
              <Tag key={q} color={query === q ? 'blue' : 'default'} style={{ cursor: 'pointer', padding: '2px 10px' }} onClick={() => setQuery(q)}>
                {q}
              </Tag>
            ))}
          </div>
          <Input.TextArea
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="输入演示问题，观察不同权限视角下的检索隔离..."
            autoSize={{ minRows: 2, maxRows: 4 }}
          />
          <div style={{ display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap' }}>
            <Space>
              <Text type="secondary" style={{ fontSize: 12 }}>受限视角角色</Text>
              <Select value={asRole} onChange={setAsRole} options={ROLE_OPTIONS} style={{ width: 130 }} size="middle" />
            </Space>
            <Space>
              <Text type="secondary" style={{ fontSize: 12 }}>模拟 KB 权限</Text>
              <Checkbox checked={noKbAccess} onChange={(e) => setNoKbAccess(e.target.checked)}>
                无任何 KB 成员资格（仅 public/internal 可见）
              </Checkbox>
            </Space>
            {!noKbAccess && (
              <Select
                mode="multiple"
                placeholder="授予受限用户的 KB 成员资格"
                value={kbMemberships}
                onChange={setKbMemberships}
                options={kbOptions}
                style={{ minWidth: 320, maxWidth: 480 }}
                allowClear
              />
            )}
          </div>
          <Space>
            <Button type="primary" icon={<SendOutlined />} loading={loading} onClick={handleRun}>
              运行权限对比
            </Button>
            <Button icon={<ReloadOutlined />} onClick={() => { setResult(null); setAsRole('viewer'); setNoKbAccess(true); setKbMemberships([]); setError(''); }}>
              重置
            </Button>
          </Space>
        </Space>
      </Card>

      {error && <Alert type="error" showIcon message={error} style={{ marginBottom: 16 }} />}

      {loading && (
        <div style={{ textAlign: 'center', padding: 60 }}>
          <Spin tip="双视角检索对比中..." />
        </div>
      )}

      {result && !loading && (
        <Space direction="vertical" size={16} style={{ width: '100%' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <Text type="secondary" style={{ fontSize: 13 }}>问题：</Text>
            <Text strong>{result.query}</Text>
            <Tag color="purple" style={{ margin: 0 }}>{result.elapsed_ms}ms</Tag>
            <Tag style={{ margin: 0 }}>对比：管理员 vs {ROLE_OPTIONS.find((o) => o.value === asRole)?.label || '只读用户'}</Tag>
          </div>

          <Row gutter={16}>
            {/* 管理员视角 */}
            <Col xs={24} lg={12}>
              <Card
                size="small"
                title={
                  <Space>
                    <EyeOutlined style={{ color: '#2D3B5E' }} />
                    <span>管理员视角</span>
                    <Tag color="green" style={{ margin: 0 }}>全量可见</Tag>
                    <Tag color="blue" style={{ margin: 0 }}>{result.views.admin.total} 条来源</Tag>
                  </Space>
                }
                style={{ height: '100%' }}
              >
                <div style={{ background: '#F0F4FA', borderRadius: 8, padding: '8px 12px', marginBottom: 12, fontSize: 13 }}>
                  {result.views.admin.summary}
                </div>
                {renderSourceList(result.views.admin.sources)}
              </Card>
            </Col>

            {/* 受限用户视角 */}
            <Col xs={24} lg={12}>
              <Card
                size="small"
                title={
                  <Space>
                    <LockOutlined style={{ color: '#B7791F' }} />
                    <span>{ROLE_OPTIONS.find((o) => o.value === asRole)?.label || '受限用户'}视角</span>
                    <Tag color="orange" style={{ margin: 0 }}>{result.views.restricted.total} 条来源</Tag>
                    {result.views.restricted.permission_blocked > 0 && (
                      <Tooltip title="密级/KB 成员源头拦截的文档数">
                        <Tag color="red" style={{ margin: 0 }}>源头拦截 {result.views.restricted.permission_blocked}</Tag>
                      </Tooltip>
                    )}
                  </Space>
                }
                style={{ height: '100%' }}
              >
                <div style={{ background: '#FDF6EC', borderRadius: 8, padding: '8px 12px', marginBottom: 12, fontSize: 13 }}>
                  {result.views.restricted.summary}
                </div>
                {renderSourceList(result.views.restricted.sources)}
              </Card>
            </Col>
          </Row>

          {/* 被隔离文档 */}
          <Card
            size="small"
            title={
              <Space>
                <SafetyCertificateOutlined style={{ color: '#B91C1C' }} />
                <span>被隔离文档（管理员可见 · 受限用户不可见）</span>
                <Tag color="red" style={{ margin: 0 }}>{result.blocked_docs.length} 篇</Tag>
              </Space>
            }
          >
            {result.blocked_docs.length === 0 ? (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="当前问题下无被隔离的密级文档" />
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                {result.blocked_docs.map((d, i) => (
                  <div key={i} style={{ display: 'flex', alignItems: 'center', gap: 10, border: '1px solid #F5D9D9', background: '#FFF7F7', borderRadius: 8, padding: '8px 12px', flexWrap: 'wrap' }}>
                    <LockOutlined style={{ color: '#B91C1C' }} />
                    <Text strong style={{ fontSize: 13 }}>{d.title}</Text>
                    {classificationTag(d.classification)}
                    {d.kb_name && <Text type="secondary" style={{ fontSize: 12 }}>{d.kb_name}</Text>}
                    <Tag color="volcano" style={{ margin: 0, fontSize: 11 }}>{(d.chunk_count ?? 0)} 个片段</Tag>
                  </div>
                ))}
              </div>
            )}
          </Card>

          <Divider style={{ margin: '4px 0' }} />
          <div style={{ textAlign: 'center' }}>
            <Button type="link" icon={<ArrowRightOutlined />} onClick={() => router.push('/chat')}>
              前往智能对话，以实际账号体验检索结果
            </Button>
          </div>
        </Space>
      )}

      <Divider />
      <Space direction="vertical" size={4}>
        <Text type="secondary" style={{ fontSize: 12 }}>
          <ExperimentOutlined /> 演示说明：受限视角使用「模拟角色 + KB 成员资格」构造用户上下文（与对话链路同一 user_context 语义），
          由检索器在源头执行密级过滤，被拦截内容不会出现在检索结果中。
        </Text>
        <Text type="secondary" style={{ fontSize: 12 }}>
          安全约束：本页仅管理员可访问；后端接口强制 admin/super_admin/tenant_admin 鉴权，且租户作用域收敛到调用者自身租户。
        </Text>
      </Space>
    </div>
  );
}
