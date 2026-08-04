'use client';
import React from 'react';
import { Card, Table, Button, Input, Select, Tag, Space } from 'antd';
import { UploadOutlined, SearchOutlined, EditOutlined, HistoryOutlined, DeleteOutlined, DownloadOutlined, FolderOpenOutlined, CheckCircleOutlined, RedoOutlined } from '@ant-design/icons';
import { KnowledgeBase, KnowledgeItem, CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, KnowledgeClassification } from '@/types';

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
  onBatchUploadClick: () => void;
  onEdit: (record: KnowledgeItem) => void;
  onViewVersions: (record: KnowledgeItem) => void;
  onDelete: (id: string) => void;
  onDownload: (record: KnowledgeItem) => void;
  onResubmit: (record: KnowledgeItem) => void;
  onReupload: (record: KnowledgeItem) => void;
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
  onBatchUploadClick,
  onEdit,
  onViewVersions,
  onDelete,
  onDownload,
  onResubmit,
  onReupload,
}: KnowledgeTableProps) {
  const statusColor: Record<string, string> = {
    draft: 'default', pending_review: 'processing', approved: 'success', rejected: 'error', archived: 'warning', parsed: 'cyan', indexed: 'blue', failed: 'error',
  };

  const statusLabel: Record<string, string> = {
    draft: '草稿', pending_review: '待审批', approved: '已审批', rejected: '已拒绝', archived: '已归档', parsed: '已解析', indexed: '已索引', failed: '失败',
  };

  const columns = [
    { title: '知识条目ID', dataIndex: 'id', key: 'id', width: 280, ellipsis: true, render: (id: string) => id || '-' },
    { title: '知识条目名称', dataIndex: 'title', key: 'title', ellipsis: true, width: 200, render: (text: string) => text || '-' },
    { title: '所属知识库', dataIndex: 'kb_name', key: 'kb_name', width: 140, ellipsis: true, render: (text: string) => text || '-' },
    { title: '密级', dataIndex: 'classification', key: 'classification', width: 90,
      render: (c: string) => {
        const cls = (c || 'internal') as KnowledgeClassification;
        const label = CLASSIFICATION_LABELS[cls] || c || '内部公开';
        const color = CLASSIFICATION_COLORS[cls] || 'blue';
        return <Tag color={color}>{label}</Tag>;
      },
    },
    { title: '文件类型', dataIndex: 'file_type', key: 'file_type', width: 80 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: string) => <Tag color={statusColor[s] || 'default'}>{statusLabel[s] || s}</Tag> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 60 },
    { title: '创建者', dataIndex: 'created_by_name', key: 'created_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '最后修改人', dataIndex: 'updated_by_name', key: 'updated_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '审批人', dataIndex: 'approved_by_name', key: 'approved_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180,
      render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
    { title: '最后修改时间', dataIndex: 'updated_at', key: 'updated_at', width: 180,
      render: (text: string) => text ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(text)) : '-' },
    { title: '操作', key: 'actions', width: 240,
      render: (_: any, record: KnowledgeItem) => (
        <Space>
          <Button type="text" size="small" icon={<DownloadOutlined />} aria-label="下载" title={record.file_type ? '下载' : '无原文件可下载'} disabled={!record.file_type} onClick={() => onDownload(record)} />
          <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑" onClick={() => onEdit(record)} />
          <Button type="text" size="small" icon={<HistoryOutlined />} aria-label="版本历史" onClick={() => onViewVersions(record)} />
          {record.status === 'rejected' && (
            <Button type="text" size="small" icon={<CheckCircleOutlined />} aria-label="重新提交审批" title="重新提交审批" style={{ color: '#52c41a' }} onClick={() => onResubmit(record)} />
          )}
          {record.status === 'rejected' && (
            <Button type="text" size="small" icon={<RedoOutlined />} aria-label="重新上传" title="重新上传文件替换原文档" style={{ color: '#1677ff' }} onClick={() => onReupload(record)} />
          )}
          <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => onDelete(record.id)} aria-label="删除" />
        </Space>
      ),
    },
  ];

  return (
    <Card>
      <Space style={{ marginBottom: 16 }} wrap>
        <Select
          placeholder="选择知识库筛选…"
          allowClear
          style={{ width: 200 }}
          value={selectedBase ?? undefined}
          onChange={(val) => onBaseChange(val ?? null)}
          options={bases.map((b) => ({ label: b.name, value: b.id }))}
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
            { label: '失败', value: 'failed' },
          ]}
        />
        <Input.Search
          placeholder="搜索知识…"
          value={searchKeyword}
          onChange={(e) => onSearchChange(e.target.value)}
          prefix={<SearchOutlined />}
          style={{ width: 300 }}
        />
        <Button type="primary" icon={<UploadOutlined />} onClick={onUploadClick}>
          上传文档
        </Button>
        <Button icon={<FolderOpenOutlined />} onClick={onBatchUploadClick}>
          批量上传
        </Button>
      </Space>
      <Table columns={columns} dataSource={items} rowKey="id" loading={loading}
        scroll={{ x: 'max-content' }}
        pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 条` }} />
    </Card>
  );
}
