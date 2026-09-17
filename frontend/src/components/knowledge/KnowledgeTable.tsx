'use client';
import React, { useState } from 'react';
import { Card, Table, Button, Input, Select, Tag, Space, Modal, Typography, Spin, message, Dropdown, Alert } from 'antd';
import { UploadOutlined, SearchOutlined, EditOutlined, HistoryOutlined, DeleteOutlined, DownloadOutlined, CheckCircleOutlined, RedoOutlined, EyeOutlined, ReloadOutlined } from '@ant-design/icons';
import { KnowledgeBase, KnowledgeItem, CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, CLASSIFICATION_CARD_COLORS, KnowledgeClassification } from '@/types';
import { knowledgeApi } from '@/services/api';
import QualityLineageCard from '@/components/knowledge/QualityLineageCard';
import dynamic from 'next/dynamic';
// FilePreview 按需引入（ssr:false，避免 SSG 阶段加载 react-pdf/canvas 依赖）
const FilePreview = dynamic(() => import('./FilePreview'), {
  ssr: false,
  loading: () => (
    <div style={{ padding: 32, textAlign: 'center' }}>
      <Spin size="small" />
    </div>
  ),
});

export interface KnowledgeTableProps {
  items: KnowledgeItem[];
  loading: boolean;
  bases: KnowledgeBase[];
  selectedBase: string | null;
  searchKeyword: string;
  statusFilter: string | null;
  onBaseChange: (val: string | null) => void;
  onSearchChange: (val: string) => void;
  onStatusFilterChange: (val: string | null) => void;
  onUploadClick: () => void;
  onEdit: (record: KnowledgeItem) => void;
  onViewVersions: (record: KnowledgeItem) => void;
  onDelete: (id: string) => void;
  onDownload: (record: KnowledgeItem) => void;
  onResubmit: (record: KnowledgeItem) => void;
  onReupload: (record: KnowledgeItem) => void;
  /** M8: 申请编辑授权（edit 访问审批入口） */
  onRequestEdit?: (record: KnowledgeItem) => void;
  /** Task6: 解析停滞时触发重新解析（回调内调用 reprocess 并刷新列表） */
  onReprocess?: (record: KnowledgeItem) => void;
  /** 已有左侧知识库树面板时隐藏顶部"知识库"下拉，避免重复 */
  hideBaseFilter?: boolean;
}

/**
 * 知识条目表格组件
 * 从 knowledge/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function KnowledgeTable({
  items,
  loading,
  bases,
  selectedBase,
  searchKeyword,
  statusFilter,
  onBaseChange,
  onSearchChange,
  onStatusFilterChange,
  onUploadClick,
  onEdit,
  onViewVersions,
  onDelete,
  onDownload,
  onResubmit,
  onReupload,
  onRequestEdit,
  onReprocess,
  hideBaseFilter = false,
}: KnowledgeTableProps) {

  // Task6: 解析停滞阈值——pending/parsed 超过该时长仍未推进则判定为停滞（30 分钟）
  const PARSE_STALL_THRESHOLD_MS = 30 * 60 * 1000;
  const isParseStalled = (record: KnowledgeItem): boolean => {
    const t = record.updated_at || record.created_at;
    if (!t) return false;
    return Date.now() - new Date(t).getTime() > PARSE_STALL_THRESHOLD_MS;
  };

  // 文件类型识别配置（对齐设计稿 .file-type-icon / .type-badge）
  const FILE_TYPE_CONFIG: Record<string, { label: string; color: string; bg: string; soft: string }> = {
    pdf: { label: 'PDF', color: '#B91C1C', bg: 'var(--status-error)', soft: '#FEE2E2' },
    doc: { label: 'Word', color: '#2D4A7E', bg: 'var(--status-info)', soft: '#E8EEF5' },
    docx: { label: 'Word', color: '#2D4A7E', bg: 'var(--status-info)', soft: '#E8EEF5' },
    xls: { label: 'Excel', color: '#2D6A4F', bg: 'var(--status-success)', soft: '#E8F5EE' },
    xlsx: { label: 'Excel', color: '#2D6A4F', bg: 'var(--status-success)', soft: '#E8F5EE' },
    csv: { label: 'Excel', color: '#2D6A4F', bg: 'var(--status-success)', soft: '#E8F5EE' },
    ppt: { label: 'PPT', color: '#B7791F', bg: 'var(--status-warning)', soft: '#FEF6E4' },
    pptx: { label: 'PPT', color: '#B7791F', bg: 'var(--status-warning)', soft: '#FEF6E4' },
    txt: { label: 'TXT', color: '#8E8E9E', bg: 'var(--text-tertiary)', soft: '#F5F4F1' },
    md: { label: 'TXT', color: '#8E8E9E', bg: 'var(--text-tertiary)', soft: '#F5F4F1' },
    markdown: { label: 'TXT', color: '#8E8E9E', bg: 'var(--text-tertiary)', soft: '#F5F4F1' },
  };
  const getFileConfig = (ft?: string) => {
    const ext = (ft || 'txt').toLowerCase();
    return FILE_TYPE_CONFIG[ext] || { label: (ft || 'TEXT').toUpperCase() || 'TEXT', color: '#8E8E9E', bg: 'var(--text-tertiary)', soft: '#F5F4F1' };
  };

  // 类型/密级筛选 + 复选批量删除 + 预览（design-remediation-plan 知识管理）
  const [typeFilter, setTypeFilter] = useState<string | null>(null);
  const [classFilter, setClassFilter] = useState<string | null>(null);
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [previewItem, setPreviewItem] = useState<KnowledgeItem | null>(null);

  // P0-02: 到期状态判定（未过期 / 临期(≤7天) / 已过期；无 expire_at 视为长期有效）
  const getExpiryStatus = (record: KnowledgeItem): { label: string; color: string; hint?: string } => {
    if (!record.expire_at) return { label: '长期', color: 'default' };
    const expireTs = new Date(record.expire_at).getTime();
    const now = Date.now();
    if (expireTs < now) return { label: '已过期', color: 'red' };
    if (expireTs - now <= 7 * 24 * 60 * 60 * 1000) return { label: '临期', color: 'orange' };
    return { label: '未过期', color: 'green' };
  };

  const visibleItems = React.useMemo(() => {
    let result = items;
    if (typeFilter) result = result.filter((i) => i.file_type === typeFilter);
    if (classFilter) result = result.filter((i) => (i.classification || 'internal') === classFilter);
    return result;
  }, [items, typeFilter, classFilter]);

  // 文件类型选项：从当前数据去重提取
  const fileTypeOptions = React.useMemo(() => {
    const set = new Set(items.map((i) => i.file_type).filter(Boolean));
    return Array.from(set).sort();
  }, [items]);

  const handleBatchDelete = () => {
    if (selectedRowKeys.length === 0) return;
    Modal.confirm({
      title: `确认删除所选 ${selectedRowKeys.length} 个知识条目？`,
      content: '删除后不可恢复，请谨慎操作。',
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await Promise.all(selectedRowKeys.map((id) => onDelete(String(id))));
          message.success('批量删除已提交');
          setSelectedRowKeys([]);
        } catch { message.error('部分删除失败'); }
      },
    });
  };

  // 列收敛：对齐设计稿 .kb-table（复选 / 知识条目ID / 标题+类型图标 / 知识库 / 类型 / 密级 / 更新时间 / 操作）
  const columns = [
    { title: '知识条目ID', key: 'item_id', width: 150, ellipsis: true,
      render: (_: any, record: KnowledgeItem) => (
        <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text-secondary, #6B7280)' }} title={record.id}>{record.id}</span>
      ),
    },
    { title: '标题', dataIndex: 'title', key: 'title', ellipsis: true,
      render: (_: string, record: KnowledgeItem) => {
        const cfg = getFileConfig(record.file_type);
        return (
          <div style={{ display: 'flex', alignItems: 'center', gap: 12, minWidth: 0 }}>
            <span style={{ width: 26, height: 26, borderRadius: '50%', background: cfg.bg, color: '#fff', display: 'inline-flex', alignItems: 'center', justifyContent: 'center', flexShrink: 0 }}>
              <svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round"><path d="M14.5 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V7.5L14.5 2z"/><polyline points="14 2 14 8 20 8"/></svg>
            </span>
            <span style={{ fontWeight: 500, color: 'var(--text-primary)', whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{record.title || '-'}</span>
          </div>
        );
      },
    },
    { title: '知识库', dataIndex: 'kb_name', key: 'kb_name', width: 130, ellipsis: true, render: (text: string) => text || '-' },
    { title: '类型', dataIndex: 'file_type', key: 'file_type', width: 80,
      render: (t: string) => {
        const cfg = getFileConfig(t);
        return <span style={{ display: 'inline-flex', padding: '2px 8px', borderRadius: 4, fontSize: 11, fontWeight: 500, fontFamily: 'var(--font-mono)', background: cfg.soft, color: cfg.color }}>{cfg.label}</span>;
      },
    },
    { title: '密级', dataIndex: 'classification', key: 'classification', width: 90,
      render: (c: string) => {
        const cls = (c || 'internal') as KnowledgeClassification;
        const label = CLASSIFICATION_LABELS[cls] || c || '内部公开';
        // 与知识库卡片密级样式统一（CLASSIFICATION_CARD_COLORS hex 色板）
        const color = CLASSIFICATION_CARD_COLORS[cls] || 'blue';
        return <Tag color={color}>{label}</Tag>;
      },
    },
    { title: '更新时间', key: 'updated_at', width: 120,
      render: (_: string, record: KnowledgeItem) => {
        const t = record.updated_at || record.created_at;
        return t ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(t)) : '-';
      },
    },
    // 整改项8: 状态列（五态：驳回/解析中/已发布/上传失败/待审）——置于「到期」列左侧
    // Task6: pending/parsed 判定「解析中」，超过停滞阈值渲染「解析停滞」
    { title: '状态', key: 'status', width: 100,
      render: (_: any, record: KnowledgeItem) => {
        const s = record.status || '';
        if (s === 'pending' || s === 'parsed') {
          const stalled = isParseStalled(record);
          return <Tag color={stalled ? 'warning' : 'processing'} style={{ margin: 0 }}>{stalled ? '解析停滞' : '解析中'}</Tag>;
        }
        const meta: Record<string, { text: string; color: string }> = {
          rejected: { text: '驳回', color: 'red' },
          indexed: { text: '已发布', color: '#2D6A4F' },
          approved: { text: '已发布', color: '#2D6A4F' },
          published: { text: '已发布', color: '#2D6A4F' },
          active: { text: '已发布', color: '#2D6A4F' },
          upload_failed: { text: '上传失败', color: 'orange' },
        };
        const m = meta[s] || { text: '待审', color: 'default' };
        return <Tag color={m.color} style={{ margin: 0 }}>{m.text}</Tag>;
      },
    },
    // P0-02: 到期状态列（未过期/临期/已过期，按 expire_at 判断）
    { title: '到期', key: 'expire_at', width: 110,
      render: (_: string, record: KnowledgeItem) => {
        const st = getExpiryStatus(record);
        const expireText = record.expire_at
          ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit' }).format(new Date(record.expire_at))
          : null;
        return (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
            <Tag color={st.color} style={{ margin: 0, width: 'fit-content' }}>{st.label}</Tag>
            {expireText && <span style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{expireText}</span>}
          </div>
        );
      },
    },
    // M8: 复核状态列（密级条目需定期复核；needs_review 由 celery 任务扫描 next_review_at 标记）
    { title: '复核', key: 'review', width: 100,
      render: (_: any, record: KnowledgeItem) => {
        const cls = record.classification || 'internal';
        if (record.needs_review) {
          return <Tag color="volcano">待复核</Tag>;
        }
        if (cls === 'confidential' || cls === 'secret') {
          const due = record.next_review_at
            ? new Intl.DateTimeFormat('zh-CN', { month: '2-digit', day: '2-digit' }).format(new Date(record.next_review_at))
            : null;
          return (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
              <Tag color="blue" style={{ margin: 0, width: 'fit-content' }}>正常</Tag>
              {due && <span style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>下次 {due}</span>}
            </div>
          );
        }
        return <span style={{ color: 'var(--text-tertiary, #8E8E9E)', fontSize: 12 }}>-</span>;
      },
    },
    { title: '操作', key: 'actions', width: 280,
      render: (_: any, record: KnowledgeItem) => (
        <Space>
          <Button type="text" size="small" icon={<EyeOutlined />} aria-label="预览" onClick={() => setPreviewItem(record)} />
          <Button type="text" size="small" icon={<DownloadOutlined />} aria-label="下载" title={record.file_type ? '下载' : '无原文件可下载'} disabled={!record.file_type} onClick={() => onDownload(record)} />
          <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑" onClick={() => onEdit(record)} />
          <Button type="text" size="small" icon={<HistoryOutlined />} aria-label="版本历史" onClick={() => onViewVersions(record)} />
          {/* Task6: 解析停滞时提供「重新解析」入口 */}
          {(record.status === 'pending' || record.status === 'parsed') && isParseStalled(record) && (
            <Button type="text" size="small" icon={<ReloadOutlined />} aria-label="重新解析" title="解析停滞，重新触发解析" style={{ color: 'var(--status-warning, #faad14)' }} onClick={() => onReprocess?.(record)}>
              重新解析
            </Button>
          )}
          {/* M8: 编辑授权申请入口（机密/绝密条目） */}
          {(record.classification === 'confidential' || record.classification === 'secret') && onRequestEdit && (
            <Button type="text" size="small" icon={<EditOutlined />} aria-label="申请编辑权限" title="申请编辑权限（需审批）" style={{ color: '#722ed1' }} onClick={() => onRequestEdit(record)}>
              申请编辑
            </Button>
          )}
          {record.status === 'rejected' && (
            <Dropdown
              trigger={['click']}
              menu={{
                items: [
                  { key: 'resubmit', icon: <CheckCircleOutlined style={{ color: '#52c41a' }} />, label: '重新提交审批', onClick: () => onResubmit(record) },
                  { key: 'reupload', icon: <RedoOutlined style={{ color: '#1677ff' }} />, label: '重新上传文件替换原文档', onClick: () => onReupload(record) },
                ],
              }}
            >
              <Button type="text" size="small" icon={<RedoOutlined />} aria-label="重新提交/重新上传" title="重新提交或重新上传" style={{ color: '#1677ff' }} />
            </Dropdown>
          )}
          <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => onDelete(record.id)} aria-label="删除" />
        </Space>
      ),
    },
  ];

  return (
    <Card>
      <Space style={{ marginBottom: 16 }} wrap>
        {!hideBaseFilter && (
          <Select
            placeholder="选择知识库筛选…"
            allowClear
            style={{ width: 200 }}
            value={selectedBase ?? undefined}
            onChange={(val) => onBaseChange(val ?? null)}
            options={bases.map((b) => ({ label: b.name, value: b.id }))}
          />
        )}
        <Input
          allowClear
          placeholder="搜索知识…"
          value={searchKeyword}
          onChange={(e) => onSearchChange(e.target.value)}
          prefix={<SearchOutlined />}
          style={{ width: 300 }}
        />
        <Select
          placeholder="文件类型筛选…"
          allowClear
          style={{ width: 140 }}
          value={typeFilter ?? undefined}
          onChange={(val) => setTypeFilter(val ?? null)}
          options={fileTypeOptions.map((t) => ({ label: t, value: t }))}
        />
        <Select
          placeholder="密级筛选…"
          allowClear
          style={{ width: 140 }}
          value={classFilter ?? undefined}
          onChange={(val) => setClassFilter(val ?? null)}
          options={(Object.keys(CLASSIFICATION_LABELS) as KnowledgeClassification[]).map((c) => ({
            label: CLASSIFICATION_LABELS[c], value: c,
          }))}
        />
        <Select
          placeholder="状态筛选…"
          allowClear
          style={{ width: 150 }}
          value={statusFilter ?? undefined}
          onChange={(val) => onStatusFilterChange(val ?? null)}
          options={[
            { label: '已审批', value: 'approved' },
            { label: '待审批', value: 'pending_review' },
            { label: '草稿', value: 'draft' },
            { label: '已拒绝', value: 'rejected' },
            { label: '已归档', value: 'archived' },
            { label: '已解析', value: 'parsed' },
            { label: '已索引', value: 'indexed' },
            { label: '已发布', value: 'published' },
            { label: '上传失败', value: 'upload_failed' },
            { label: '失败', value: 'failed' },
          ]}
        />
        <Button type="primary" icon={<UploadOutlined />} onClick={onUploadClick}>
          上传文档
        </Button>
        {selectedRowKeys.length > 0 && (
          <Button danger icon={<DeleteOutlined />} onClick={handleBatchDelete}>
            删除所选 ({selectedRowKeys.length})
          </Button>
        )}
      </Space>
      <Table
        columns={columns}
        dataSource={visibleItems}
        rowKey="id"
        loading={loading}
        scroll={{ x: 'max-content' }}
        rowSelection={{ selectedRowKeys, onChange: setSelectedRowKeys }}
        pagination={{ pageSize: 20, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/20)}/${Math.ceil(total/20)} 页`, pageSizeOptions: ['10', '20', '50'] }} />

      <Modal
        title={previewItem ? `知识条目预览：${previewItem.title}` : '预览'}
        open={!!previewItem}
        onCancel={() => setPreviewItem(null)}
        footer={null}
        width={760}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
      >
        {previewItem && (
              <>
                <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                  {(() => {
                  const cls = (previewItem.classification || 'internal') as KnowledgeClassification;
                  return <Tag color={CLASSIFICATION_COLORS[cls]}>{CLASSIFICATION_LABELS[cls]}</Tag>;
                })()}
                  <Tag>{previewItem.file_type || 'text'}</Tag>
                  <Tag color="blue">v{previewItem.version}</Tag>
                  {previewItem.kb_name && <Tag color="geekblue">{previewItem.kb_name}</Tag>}
                </div>
                {previewItem.permission_denied ? (
                  <Alert
                    type="warning"
                    showIcon
                    message="无权限查看该文档内容"
                    description="该文档为机密/绝密级别，当前账号无查看权限。如需访问，请联系知识库管理员或在下方发起访问审批。"
                  />
                ) : (
                  <FilePreview
                    fileUrl={knowledgeApi.getItemFileUrl(previewItem.id)}
                    fileType={previewItem.file_type}
                    fileName={previewItem.title || previewItem.id}
                    content={previewItem.content}
                    itemId={previewItem.id}
                    classification={previewItem.classification}
                  />
                )}
                {/* P1-16 信任视图：资产质量与血缘卡片（回链证据链） */}
                <QualityLineageCard itemId={previewItem.id} title={previewItem.title} />
              </>
            )}
      </Modal>
    </Card>
  );
}
