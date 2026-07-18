'use client';
import React from 'react';
import { Table, Tag, Button, Space } from 'antd';
import { CheckOutlined, CloseOutlined } from '@ant-design/icons';
import { ApprovalRequest } from '@/types';

export interface ApprovalTableProps {
  dataSource: ApprovalRequest[];
  loading?: boolean;
  showActions?: boolean;
  onAction?: (record: ApprovalRequest, action: 'approve' | 'reject') => void;
}

/**
 * 审批表格组件
 * 从 approval/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function ApprovalTable({ dataSource, loading, showActions = false, onAction }: ApprovalTableProps) {
  const statusColor: Record<string, string> = {
    pending: 'processing', approved: 'success', rejected: 'error', recalled: 'warning',
  };

  const columns: any[] = [
    // Phase D: 新增"类型"列，区分知识条目审批 / QA 对批量审批
    { title: '类型', dataIndex: 'request_type', key: 'request_type', width: 110,
      render: (t: string) => t === 'qa_pairs'
        ? <Tag color="purple">QA对批量</Tag>
        : <Tag color="blue">知识条目</Tag> },
    { title: '知识条目/QA对所属', dataIndex: 'knowledge_title', key: 'knowledge_title', width: 200, ellipsis: true,
      render: (text: string, record: any) => text || (record.knowledge_id ? record.knowledge_id.substring(0, 8) + '...' : '-') },
    // Phase D: 新增"QA数量"列，仅 qa_pairs 类型有值
    { title: 'QA数量', dataIndex: 'qa_count', key: 'qa_count', width: 90,
      render: (v: number) => v != null ? v : '-' },
    { title: '提交人', dataIndex: 'submitter_name', key: 'submitter_name', width: 140,
      render: (text: string, record: any) => text || (record.submitter_id ? record.submitter_id.substring(0, 8) + '...' : '-') },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: string) => <Tag color={statusColor[s] || 'default'}>{s}</Tag> },
    { title: '当前步骤', dataIndex: 'current_step_name', key: 'current_step_name', width: 120,
      render: (text: string) => {
        if (!text) return '-';
        const colors: Record<string, string> = {
          '自动审核': 'blue',
          '知识管理员初审': 'orange',
          '部门主管复审': 'gold',
          '已完成': 'green',
        };
        return <Tag color={colors[text] || 'default'}>{text}</Tag>;
      } },
    { title: '当前处理人', dataIndex: 'current_assignee_name', key: 'current_assignee', width: 140,
      render: (name: string, record: any) => {
        if (!name) return '-';
        const empNo = record.current_assignee_employee_no;
        return empNo ? `${name}（${empNo}）` : name;
      } },
    { title: '提交时间', dataIndex: 'created_at', key: 'created_at', width: 180,
      render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
  ];

  if (showActions && onAction) {
    columns.push({
      title: '操作', key: 'actions', width: 160,
      render: (_: any, record: ApprovalRequest) => record.status === 'pending' ? (
        <Space>
          <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => onAction(record, 'approve')}>通过</Button>
          <Button danger size="small" icon={<CloseOutlined />} onClick={() => onAction(record, 'reject')}>驳回</Button>
        </Space>
      ) : null,
    });
  }

  return (
    <Table columns={columns} dataSource={dataSource} rowKey="id" loading={loading}
      pagination={{ pageSize: 20 }} />
  );
}
