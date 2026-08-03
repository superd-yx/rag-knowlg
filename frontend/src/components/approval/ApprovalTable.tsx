'use client';
import React from 'react';
import { Table, Tag, Button, Space, Tooltip } from 'antd';
import { CheckOutlined, CloseOutlined, EyeOutlined, UndoOutlined } from '@ant-design/icons';
import { ApprovalRequest, CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, KnowledgeClassification } from '@/types';
import { useAuthStore } from '@/stores';

export interface ApprovalTableProps {
  dataSource: ApprovalRequest[];
  loading?: boolean;
  showActions?: boolean;
  onAction?: (record: ApprovalRequest, action: 'approve' | 'reject') => void;
  onPreview?: (record: ApprovalRequest) => void;
  onWithdraw?: (record: ApprovalRequest) => void;
  onRowClick?: (record: ApprovalRequest) => void;
}

/**
 * 审批表格组件
 * - 预览文件按钮：始终显示（只要传入 onPreview）
 * - 通过/驳回按钮：仅当当前登录用户是该请求的当前处理人时显示
 */
export default function ApprovalTable({ dataSource, loading, showActions = false, onAction, onPreview, onWithdraw, onRowClick }: ApprovalTableProps) {
  const statusColor: Record<string, string> = {
    pending: 'processing', approved: 'success', rejected: 'error', recalled: 'warning', withdrawn: 'default',
  };
  // 当前登录用户，用于判断是否为当前处理人
  const currentUser = useAuthStore((s) => s.user);

  const columns: any[] = [
    // 审批电子流 ID（完整显示，过长时 antd Table ellipsis + Tooltip 自动悬浮展示）
    { title: '审批电子流ID', dataIndex: 'ticket_id', key: 'ticket_id', width: 220, ellipsis: true,
      render: (ticketId: string, record: any) => ticketId || (record.id || '-'), },
    // Phase D: 新增"类型"列，区分知识条目审批 / QA 对批量审批 / 文档访问审批 / QA对删除审批
    { title: '类型', dataIndex: 'request_type', key: 'request_type', width: 110,
      render: (t: string) => {
        if (t === 'qa_pairs') return <Tag color="purple">QA对批量</Tag>;
        if (t === 'qa_deletion') return <Tag color="red">QA对删除</Tag>;
        if (t === 'document_access') return <Tag color="magenta">文档访问</Tag>;
        if (t === 'knowledge_deletion') return <Tag color="volcano">知识删除</Tag>;
        return <Tag color="blue">知识条目</Tag>;
      } },
    { title: '知识条目/QA对所属', dataIndex: 'knowledge_title', key: 'knowledge_title', width: 200, ellipsis: true,
      render: (text: string, record: any) => text || record.knowledge_id || '-' },
    // Phase D: 新增"QA数量"列，仅 qa_pairs 类型有值
    { title: 'QA数量', dataIndex: 'qa_count', key: 'qa_count', width: 90,
      render: (v: number) => v != null ? v : '-' },
    // 模块 A：document_access 类型展示访问方式 + 文档密级
    { title: '访问方式', dataIndex: 'access_type', key: 'access_type', width: 90,
      render: (t: string, record: any) => {
        if (record.request_type !== 'document_access' || !t) return '-';
        return <Tag color={t === 'download' ? 'red' : 'orange'}>{t === 'download' ? '下载' : '预览'}</Tag>;
      } },
    { title: '文档密级', dataIndex: 'doc_classification', key: 'doc_classification', width: 100,
      render: (c: string, record: any) => {
        if (record.request_type !== 'document_access' || !c) return '-';
        const cls = c as KnowledgeClassification;
        const label = CLASSIFICATION_LABELS[cls] || c;
        const color = CLASSIFICATION_COLORS[cls] || 'blue';
        return <Tag color={color}>{label}</Tag>;
      } },
    { title: '提交人', dataIndex: 'submitter_name', key: 'submitter_name', width: 140,
      render: (text: string, record: any) => text || record.submitter_id || '-' },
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

  // 判断当前登录用户是否为某条请求的当前处理人
  const isCurrentAssignee = (record: ApprovalRequest): boolean => {
    if (!currentUser) return false;
    // super_admin 始终可见操作按钮
    if (currentUser.role === 'super_admin') return true;
    // 优先用 current_assignee_id 精确匹配当前用户 id
    if (record.current_assignee_id && currentUser.id) {
      return record.current_assignee_id === currentUser.id;
    }
    // 兜底：无 id 时按 current_assignee_name 是否存在判断（后端 pending 已过滤）
    return record.current_assignee_name != null;
  };

  // 判断当前登录用户是否为某条请求的提交人（用于撤回按钮权限）
  const isSubmitter = (record: ApprovalRequest): boolean => {
    if (!currentUser) return false;
    if (currentUser.role === 'super_admin') return true;
    return record.submitter_id === currentUser.id;
  };

  // 操作列：预览按钮始终显示，通过/驳回仅当前处理人可见，撤回仅提交人可见
  columns.push({
    title: '操作', key: 'actions', width: 280,
    render: (_: any, record: ApprovalRequest) => (
      <Space>
        {onPreview && (
          <Button size="small" icon={<EyeOutlined />} onClick={() => onPreview(record)}>
            {record.request_type === 'qa_deletion' || record.request_type === 'qa_pairs' ? '查看 QA 对' : '预览文件'}
          </Button>
        )}
        {showActions && onAction && record.status === 'pending' && isCurrentAssignee(record) && (
          <>
            <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => onAction(record, 'approve')}>通过</Button>
            <Button danger size="small" icon={<CloseOutlined />} onClick={() => onAction(record, 'reject')}>驳回</Button>
          </>
        )}
        {showActions && onAction && record.status === 'pending' && !isCurrentAssignee(record) && !isSubmitter(record) && (
          <Tooltip title="您不是当前处理人，无法操作">
            <Tag color="default">非当前处理人</Tag>
          </Tooltip>
        )}
        {onWithdraw && record.status === 'pending' && isSubmitter(record) && (
          <Button size="small" icon={<UndoOutlined />} onClick={() => onWithdraw(record)}>撤回</Button>
        )}
      </Space>
    ),
  });

  return (
    <Table
      columns={columns}
      dataSource={dataSource}
      rowKey="id"
      loading={loading}
      pagination={{ pageSize: 20 }}
      onRow={(record) => ({
        onClick: () => onRowClick?.(record),
        style: { cursor: onRowClick ? 'pointer' : 'default' },
      })}
    />
  );
}
