'use client';
import React from 'react';
import { Table, Tag, Button, Space, Tooltip } from 'antd';
import { CheckOutlined, CloseOutlined, EyeOutlined, UndoOutlined, AppstoreOutlined, DeleteOutlined, FileProtectOutlined, KeyOutlined } from '@ant-design/icons';
import { ApprovalRequest } from '@/types';
import { useAuthStore } from '@/stores';
import { fmtTime } from '@/lib/time';

// 审批类型：业务型图标 + 语义色（对齐 design-remediation-plan：平台业务型 vs 知识域型）
export const APPROVAL_TYPE_META: Record<string, { icon: React.ReactNode; label: string; color: string; priority: 'high' | 'medium' | 'low' }> = {
  knowledge_item: { icon: <FileProtectOutlined />, label: '知识发布', color: 'processing', priority: 'medium' },
  knowledge_deletion: { icon: <DeleteOutlined />, label: '知识删除', color: 'volcano', priority: 'high' },
  qa_pairs: { icon: <AppstoreOutlined />, label: 'QA对批量', color: 'purple', priority: 'medium' },
  qa_deletion: { icon: <DeleteOutlined />, label: 'QA对删除', color: 'error', priority: 'high' },
  document_access: { icon: <KeyOutlined />, label: '权限申请', color: 'magenta', priority: 'low' },
};

// 状态：中文 + 语义色（对齐设计稿：待审=金 / 审核中=蓝 / 已通过=绿 / 已驳回=红）
const STATUS_META: Record<string, { text: string; color: string }> = {
  pending: { text: '待审', color: 'pending' },
  in_review: { text: '审核中', color: 'running' },
  approved: { text: '已通过', color: 'success' },
  rejected: { text: '已驳回', color: 'failed' },
  recalled: { text: '已召回', color: 'cancelled' },
  withdrawn: { text: '已撤回', color: 'cancelled' },
};

// 申请人头像彩色变体：按姓名哈希取 6 色
const AVATAR_TONES = ['brand', 'success', 'warning', 'error', 'info', 'purple'] as const;
const applicantTone = (name: string): string => {
  let h = 0;
  for (let i = 0; i < name.length; i++) h = (h * 31 + name.charCodeAt(i)) >>> 0;
  return AVATAR_TONES[h % AVATAR_TONES.length];
};

// 审批类型 · 圆形图标徽章（对齐设计稿 .type-badge）
function TypeBadge({ type }: { type: string }) {
  const meta = APPROVAL_TYPE_META[type] || APPROVAL_TYPE_META.knowledge_item;
  return (
    <span className="type-badge">
      <span className="type-badge-icon" data-tone={meta.color}>{meta.icon}</span>
      <span>{meta.label}</span>
    </span>
  );
}

export interface ApprovalTableProps {
  dataSource: ApprovalRequest[];
  loading?: boolean;
  showActions?: boolean;
  onAction?: (record: ApprovalRequest, action: 'approve' | 'reject') => void;
  onPreview?: (record: ApprovalRequest) => void;
  onDetail?: (record: ApprovalRequest) => void;
  onWithdraw?: (record: ApprovalRequest) => void;
  onRowClick?: (record: ApprovalRequest) => void;
}

/**
 * 审批表格组件（对齐高保真设计稿：7 列收敛）
 * - 列：类型 / 标题 / 提交人 / 提交时间 / 优先级 / 状态 / 操作
 * - 低频业务列（电子流ID/QA数量/访问方式/文档密级/当前步骤/当前处理人/完成时间）移入详情抽屉
 * - 预览文件按钮：始终显示（只要传入 onPreview）
 * - 通过/驳回按钮：仅当当前登录用户是该请求的当前处理人时显示
 */
export default function ApprovalTable({ dataSource, loading, showActions = false, onAction, onPreview, onDetail, onWithdraw, onRowClick }: ApprovalTableProps) {
  // 处理人显示：彩色字母头像 + 姓名（对齐设计稿 .applicant-cell）
  const renderSubmitter = (name?: string) => {
    if (!name) return '-';
    const initial = name.charAt(0).toUpperCase();
    return (
      <span className="applicant-cell">
        <span className="applicant-avatar" data-tone={applicantTone(name)}>{initial}</span>
        <span>{name}</span>
      </span>
    );
  };
  // 当前登录用户，用于判断是否为当前处理人
  const currentUser = useAuthStore((s) => s.user);

  const columns: any[] = [
    // 类型：圆形图标徽章
    { title: '类型', dataIndex: 'request_type', key: 'request_type', width: 130,
      render: (t: string) => <TypeBadge type={t} /> },
    // 标题列（可读性）：doc_access 用申请文档名，其余用知识条目名，QA批量为 N 条
    { title: '标题', dataIndex: 'title', key: 'title', width: 260, ellipsis: true,
      render: (_: any, record: ApprovalRequest) => {
        if (record.request_type === 'document_access') return record.doc_item_title || record.knowledge_title || '-';
        const base = record.knowledge_title || record.knowledge_id || '-';
        if (record.request_type === 'qa_pairs' && record.qa_count != null) return `${base}（${record.qa_count} 条）`;
        return base;
      } },
    // 提交人：彩色字母头像 + 姓名
    { title: '申请人', dataIndex: 'submitter_name', key: 'submitter_name', width: 150,
      render: (text: string) => renderSubmitter(text || undefined) },
    // 提交时间：精确到月日时分
    { title: '提交时间', dataIndex: 'created_at', key: 'created_at', width: 140,
      render: (t: string) => fmtTime(t, 'MM-DD HH:mm') },
    // 优先级列：后端暂未下发 priority，缺省按类型语义给出（高/中/低）
    { title: '优先级', dataIndex: 'priority', key: 'priority', width: 90,
      render: (_: any, record: ApprovalRequest) => {
        const meta = APPROVAL_TYPE_META[record.request_type || 'knowledge_item'];
        const p: 'high' | 'medium' | 'low' = (record as any).priority || meta?.priority || 'medium';
        const map = { high: ['error', '高'] as const, medium: ['warning', '中'] as const, low: ['default', '低'] as const };
        const [color, label] = map[p];
        return <Tag color={color}>{label}</Tag>;
      } },
    // 状态：中文 + 语义色
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: string) => {
        const meta = STATUS_META[s] || { text: s || '-', color: 'default' };
        return <Tag className={`history-status-tag ${meta.color}`} bordered={false}>{meta.text}</Tag>;
      } },
  ];

  // 判断当前登录用户是否为某条请求的当前处理人
  const isCurrentAssignee = (record: ApprovalRequest): boolean => {
    if (!currentUser) return false;
    // super_admin 始终可见操作按钮
    if (currentUser.role === 'super_admin') return true;
    // M2 双人复核：partially_approved 请求后端已按审批人（approval_assignees）过滤，
    // 能进入待审批列表的即为当前审批人（current_assignee_id 仍是第一人，不能据此拦截第二人）
    if (record.status === 'partially_approved') return true;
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

  // 操作列：审批详情（历史）/ 通过·拒绝（当前处理人）/ 撤回（提交人），无边框语义按钮
  columns.push({
    title: '操作', key: 'actions', width: 230,
    render: (_: any, record: ApprovalRequest) => (
      <Space>
        {onDetail ? (
          <Button size="small" className="op-btn-borderless" icon={<EyeOutlined />} onClick={() => onDetail(record)}>审批详情</Button>
        ) : onPreview ? (
          <Button size="small" icon={<EyeOutlined />} onClick={() => onPreview(record)}>
            {record.request_type === 'qa_deletion' || record.request_type === 'qa_pairs' ? '查看 QA 对' : '预览文件'}
          </Button>
        ) : null}
        {showActions && onAction && record.status === 'pending' && isCurrentAssignee(record) && (
          <>
            <Button size="small" className="op-btn-approve" icon={<CheckOutlined />} onClick={() => onAction(record, 'approve')}>通过</Button>
            <Button size="small" className="op-btn-reject" icon={<CloseOutlined />} onClick={() => onAction(record, 'reject')}>拒绝</Button>
          </>
        )}
        {showActions && onAction && record.status === 'pending' && !isCurrentAssignee(record) && !isSubmitter(record) && (
          <Tooltip title="您不是当前处理人，无法操作">
            <Tag color="default">非当前处理人</Tag>
          </Tooltip>
        )}
        {onWithdraw && record.status === 'pending' && isSubmitter(record) && (
          <Button size="small" className="op-btn-withdraw" icon={<UndoOutlined />} onClick={() => onWithdraw(record)}>撤回</Button>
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
