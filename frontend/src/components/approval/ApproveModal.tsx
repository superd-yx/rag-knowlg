'use client';
import React, { useState, useEffect } from 'react';
import { Modal, Input, Steps, Spin, Table, Tag, Typography, Button, Divider, message, Empty, Timeline, Watermark, Alert, Space, Drawer } from 'antd';
import { SwapOutlined } from '@ant-design/icons';
import { ApprovalRequest, VersionDiff, QAPair, ApprovalRecordItem, CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, KnowledgeClassification } from '@/types';
import { useAuthStore } from '@/stores';
import { useRouter } from 'next/navigation';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import dynamic from 'next/dynamic';
// react-pdf 在 SSG 时会加载 canvas 原生模块导致构建失败，用 ssr:false 动态导入
const FilePreview = dynamic(() => import('@/components/knowledge/FilePreview'), { ssr: false, loading: () => <Spin size="small" /> });
import UserSelect from '@/components/common/UserSelect';
import { approvalApi } from '@/services/api';
import { fmtTime } from '@/lib/time';
import { APPROVAL_TYPE_META } from '@/components/approval/ApprovalTable';

const { Text, Paragraph } = Typography;

// 状态：中文 + 语义色（对齐设计稿）
const STATUS_META: Record<string, { text: string; color: string }> = {
  pending: { text: '待审', color: 'pending' },
  approved: { text: '已通过', color: 'success' },
  rejected: { text: '已驳回', color: 'failed' },
  recalled: { text: '已召回', color: 'cancelled' },
  withdrawn: { text: '已撤回', color: 'cancelled' },
};
const PRIORITY_META = { high: ['error', '高'] as const, medium: ['warning', '中'] as const, low: ['default', '低'] as const };
const approvalTitleOf = (r: ApprovalRequest): string => {
  if (r.request_type === 'document_access') return r.doc_item_title || r.knowledge_title || '-';
  const base = r.knowledge_title || r.knowledge_id || '-';
  if (r.request_type === 'qa_pairs' && r.qa_count != null) return `${base}（${r.qa_count} 条）`;
  return base;
};
// 审批类型 · 圆形图标徽章（对齐设计稿 .type-badge）
function TypeBadgeMini({ type }: { type: string }) {
  const meta = APPROVAL_TYPE_META[type] || APPROVAL_TYPE_META.knowledge_item;
  return (
    <span className="type-badge">
      <span className="type-badge-icon" data-tone={meta.color}>{meta.icon}</span>
      <span>{meta.label}</span>
    </span>
  );
}

export interface KnowledgeItemPreview {
  id: string;
  title: string;
  content: string;
  file_type: string | null;
  kb_name: string | null;
  version: number;
  status: string;
  tags: string[];
  // Task 6.3: 原文件信息（用于 FilePreview）
  file_size?: number | null;
  file_url?: string | null;
}

// qa_deletion 类型：待删除 QA 对列表 + 所属知识条目上下文
export interface QaDeletionPreview {
  request_type: 'qa_deletion';
  knowledge_item: {
    id: string;
    title: string;
    kb_name: string;
    kb_id: string;
    version: number;
    status: string;
    file_type: string | null;
  };
  qa_pairs: QAPair[];
  qa_count: number;
}

export interface ApproveModalProps {
  open: boolean;
  action: 'approve' | 'reject' | null;
  request: ApprovalRequest | null;
  comment: string;
  onCommentChange: (v: string) => void;
  onOk: () => void;
  onCancel: () => void;
  diffData: VersionDiff | null;
  diffLoading: boolean;
  // 步骤项：description 支持富文本（如审批人列表 + Tooltip 看全）
  stepsItems: { title: string; description?: React.ReactNode }[];
  currentStepIndex: number;
  // Phase D: QA 对批量审批相关
  qaPairs: QAPair[];
  qaPairsLoading: boolean;
  // B4: 知识条目内容预览（knowledge 类型审批用）
  itemData: KnowledgeItemPreview | null;
  itemLoading: boolean;
  // qa_deletion 类型：待删除 QA 对 + 所属知识条目
  qaDeletionData: QaDeletionPreview | null;
  qaDeletionLoading: boolean;
  // Task 17: 转审成功回调（刷新列表 + 关闭主 Modal）
  onSuccess?: () => void;
  readOnly?: boolean;  // NEW: for history detail viewing
  // design-remediation-plan 审批：快捷意见（点击填充审批意见框）
  quickOpinions?: string[];
}

/**
 * 审批 Modal（含 Steps 进度条 + diff 展示 + QA 对明细 + 转审 + 审批记录）
 *
 * Phase D 改动：
 * - 新增 qaPairs / qaPairsLoading props
 * - request_type === 'qa_pairs' 时展示 QA 对明细列表（替代版本 diff 区块）
 * - 标题动态：qa_pairs → 批量审批 QA 对
 *
 * Task 17 改动：
 * - footer 加"转审"按钮（与通过/驳回并列）
 * - 二级 Modal：UserSelect + 转审理由 TextArea
 * - 新增 onSuccess 回调，转审成功后由父组件刷新列表 + 关闭主 Modal
 */
export default function ApproveModal({
  open,
  action,
  request,
  comment,
  onCommentChange,
  onOk,
  onCancel,
  diffData,
  diffLoading,
  stepsItems,
  currentStepIndex,
  qaPairs,
  qaPairsLoading,
  itemData,
  itemLoading,
  qaDeletionData,
  qaDeletionLoading,
  onSuccess,
  readOnly,
  quickOpinions,
}: ApproveModalProps) {
  // 当前登录用户（用于文件预览水印）
  const currentUser = useAuthStore((s) => s.user);
  const router = useRouter();
  const watermarkContent = currentUser
    ? `${currentUser.display_name || currentUser.username}（${currentUser.employee_no || currentUser.username}）`
    : '';
  const isQaPairs = request?.request_type === 'qa_pairs';
  const isQaDeletion = request?.request_type === 'qa_deletion';
  const isKnowledgeDeletion = request?.request_type === 'knowledge_deletion';
  const isDocumentAccess = request?.request_type === 'document_access';
  const [contentExpanded, setContentExpanded] = useState(false);
  const [selectedQaIds, setSelectedQaIds] = useState<string[]>([]);
  // QA 对列表分页状态（受控）
  const [qaPage, setQaPage] = useState(1);
  const [qaPageSize, setQaPageSize] = useState(10);
  // Task 17: 转审相关 state
  const [delegateModalOpen, setDelegateModalOpen] = useState(false);
  const [delegateToId, setDelegateToId] = useState<string>('');
  const [delegateReason, setDelegateReason] = useState('');
  const [delegating, setDelegating] = useState(false);
  // Task 18: 审批记录
  const [records, setRecords] = useState<ApprovalRecordItem[]>([]);
  const [recordsLoading, setRecordsLoading] = useState(false);

  useEffect(() => {
    if (!request?.id || !open) return;
    setQaPage(1);
    setRecordsLoading(true);
    approvalApi.getRecords(request.id)
      .then(resp => {
        // 后端返回 {data: {items: [...], total: N}}，需取 items 字段
        const data = resp.data?.data;
        const items = Array.isArray(data) ? data : (data?.items || []);
        setRecords(items as ApprovalRecordItem[]);
      })
      .catch(() => setRecords([]))
      .finally(() => setRecordsLoading(false));
  }, [request?.id, open]);

  const modalTitle = (() => {
    if (readOnly) {
      return '审批详情';
    }
    if (isQaPairs) {
      return action === 'approve' ? '批量审批 QA 对' : '驳回 QA 对审批';
    }
    if (isQaDeletion) {
      return action === 'approve' ? '审批删除 QA 对' : '驳回删除 QA 对审批';
    }
    if (isKnowledgeDeletion) {
      return action === 'approve' ? '审批删除知识条目' : '驳回删除知识条目审批';
    }
    if (isDocumentAccess) {
      return action === 'approve' ? '审批文档访问申请' : '驳回文档访问申请';
    }
    return action === 'approve' ? '确认通过' : '确认驳回';
  })();

  // Task 17: 转审确认
  const handleDelegate = async () => {
    if (!delegateToId) {
      message.warning('请选择目标审批人');
      return;
    }
    if (!delegateReason.trim()) {
      message.warning('请填写转审理由');
      return;
    }
    if (!request) return;
    setDelegating(true);
    try {
      await approvalApi.delegate(request.id, delegateToId, delegateReason);
      message.success('转审成功');
      setDelegateModalOpen(false);
      onSuccess?.();  // 刷新列表 + 关闭主 Modal
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '转审失败');
    } finally {
      setDelegating(false);
    }
  };

  const handlePartialQA = async (action: 'approve' | 'reject') => {
    if (!request || selectedQaIds.length === 0) return;
    try {
      const res = await approvalApi.partialQAAction(request.id, selectedQaIds, action, comment);
      message.success(res.data.message);
      setSelectedQaIds([]);
      onSuccess?.();
    } catch (e: any) {
      message.error(e?.response?.data?.detail || '操作失败');
    }
  };

  const qaColumns = [
    { title: '#', key: 'idx', width: 50,
      render: (_: any, __: any, idx: number) => idx + 1 },
    { title: '问题', dataIndex: 'question', key: 'question', ellipsis: true,
      render: (t: string) => <Text style={{ fontSize: 13 }}>{t}</Text> },
    { title: '答案', dataIndex: 'answer', key: 'answer', ellipsis: true,
      render: (t: string) => <Text type="secondary" style={{ fontSize: 13 }}>{t}</Text> },
    { title: '类型', dataIndex: 'qa_type', key: 'qa_type', width: 80,
      render: (t: string) => <Tag>{t || '-'}</Tag> },
    { title: '质量分', dataIndex: 'quality_score', key: 'quality_score', width: 80,
      render: (v: number) => v != null ? v.toFixed(2) : '-' },
  ];

  return (
    <>
    <Drawer
      title={modalTitle}
      open={open}
      placement="right"
      width={isQaPairs || isQaDeletion ? 900 : (isDocumentAccess ? 720 : (action === 'approve' ? 900 : 560))}
      onClose={onCancel}
      // 对齐设计稿 .drawer-body：body 占满抽屉高度滚动，footer 固定在底部
      styles={{ body: { overflow: 'auto', overscrollBehavior: 'contain' } }}
      footer={readOnly ? [
        <Button key="close" onClick={onCancel}>关闭</Button>
      ] : [
        <Button key="cancel" onClick={onCancel}>取消</Button>,
        <Button
          key="delegate"
          icon={<SwapOutlined />}
          disabled={request?.status !== 'pending'}
          onClick={() => {
            setDelegateToId('');
            setDelegateReason('');
            setDelegateModalOpen(true);
          }}
        >
          转审
        </Button>,
        <Button
          key="ok"
          type="primary"
          className={action === 'approve' ? 'btn-confirm-approve' : undefined}
          onClick={onOk}
        >
          {action === 'approve' ? '确认通过' : '确认驳回'}
        </Button>,
      ]}
    >
      {/* 高保真设计稿：抽屉顶部基础信息区（承接列表收敛列：类型/标题/申请人/提交时间/优先级/状态） */}
      {request && (
        <div className="approval-basic-info">
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">审批类型</span>
            <TypeBadgeMini type={request.request_type || 'knowledge_item'} />
          </div>
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">标题</span>
            <span className="approval-basic-info-value">{approvalTitleOf(request)}</span>
          </div>
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">申请人</span>
            <span className="approval-basic-info-value">{request.submitter_name || '-'}</span>
          </div>
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">提交时间</span>
            <span className="approval-basic-info-value">{fmtTime(request.created_at, 'MM-DD HH:mm')}</span>
          </div>
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">优先级</span>
            {(() => {
              const meta = APPROVAL_TYPE_META[request.request_type || 'knowledge_item'];
              const p: 'high' | 'medium' | 'low' = (request as any).priority || meta?.priority || 'medium';
              const [color, label] = PRIORITY_META[p];
              return <Tag color={color}>{label}</Tag>;
            })()}
          </div>
          <div className="approval-basic-info-item">
            <span className="approval-basic-info-label">状态</span>
            {(() => {
              const meta = STATUS_META[request.status] || { text: request.status || '-', color: 'default' };
              return <Tag className={`history-status-tag ${meta.color}`} bordered={false}>{meta.text}</Tag>;
            })()}
          </div>
        </div>
      )}

      {/* 驳回详情：引导跳转到该知识条目重新上传入口 */}
      {readOnly && request?.status === 'rejected' && !isDocumentAccess && request?.knowledge_id && (
        <div style={{ marginBottom: 16 }}>
          <Button
            type="primary"
            onClick={() =>
              router.push(`/knowledge?tab=${encodeURIComponent('知识条目')}&id=${encodeURIComponent(request.knowledge_id)}`)
            }
          >
            前往该知识条目重新上传
          </Button>
        </div>
      )}

      {/* Task 12.4: 审批流程进度条 */}
      {request && (
        <div style={{ marginBottom: 16 }}>
          <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
            审批流程{request.workflow_name ? `：${request.workflow_name}` : ''}
          </div>
          <Steps
            direction="vertical"
            size="small"
            current={currentStepIndex}
            items={stepsItems}
            status={request.status === 'rejected' ? 'error' : 'process'}
          />
        </div>
      )}

      {/* Phase D: qa_pairs 类型展示 QA 对明细 */}
      {isQaPairs ? (
        <div style={{ marginBottom: 16 }}>
          <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
            待审批 QA 对（共 {qaPairs.length} 条，批量{action === 'approve' ? '通过' : '驳回'}将作用于全部）：
          </div>
          {qaPairsLoading ? (
            <div style={{ textAlign: 'center', padding: 24 }}>
              <Spin tip="加载 QA 对明细…" />
            </div>
          ) : (
            <Table
              columns={qaColumns}
              dataSource={qaPairs}
              rowKey="id"
              size="small"
              pagination={{
                current: qaPage,
                pageSize: qaPageSize,
                showSizeChanger: true,
                pageSizeOptions: ['10', '20', '50'],
                showTotal: (total) => `共 ${total} 条`,
                onChange: (page, size) => {
                  setQaPage(page);
                  setQaPageSize(size);
                },
                onShowSizeChange: (_current, size) => {
                  setQaPage(1);
                  setQaPageSize(size);
                },
              }}
              rowSelection={{
                selectedRowKeys: selectedQaIds,
                onChange: (keys) => setSelectedQaIds(keys as string[]),
              }}
            />
          )}
          {!readOnly && isQaPairs && selectedQaIds.length > 0 && (
            <div style={{ marginBottom: 12, marginTop: 12 }}>
              <Space>
                <Button size="small" type="primary" onClick={() => handlePartialQA('approve')}>通过选中 ({selectedQaIds.length})</Button>
                <Button size="small" danger onClick={() => handlePartialQA('reject')}>驳回选中 ({selectedQaIds.length})</Button>
              </Space>
            </div>
          )}
        </div>
      ) : isQaDeletion ? (
        <div style={{ marginBottom: 16 }}>
          <Alert
            type="warning"
            message="QA 对删除审批"
            description="审批通过后将删除以下问答对（仅删除问答对本身，不会删除关联的知识条目）。"
            style={{ marginBottom: 16 }}
            showIcon
          />
          {/* 所属知识条目上下文 */}
          {qaDeletionData?.knowledge_item && (
            <div style={{ marginBottom: 16, padding: 12, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13, fontWeight: 500 }}>
                所属知识条目（仅供参考，不会被删除）：
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <Text strong style={{ fontSize: 13 }}>{qaDeletionData.knowledge_item.title}</Text>
                {qaDeletionData.knowledge_item.file_type && <Tag>{qaDeletionData.knowledge_item.file_type}</Tag>}
                <Tag color="blue">v{qaDeletionData.knowledge_item.version}</Tag>
                {qaDeletionData.knowledge_item.kb_name && (
                  <Tag color="geekblue">{qaDeletionData.knowledge_item.kb_name}</Tag>
                )}
                <Tag color={qaDeletionData.knowledge_item.status === 'approved' ? 'green' : 'orange'}>
                  {qaDeletionData.knowledge_item.status}
                </Tag>
              </div>
            </div>
          )}
          {/* 待删除 QA 对列表 */}
          <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
            待删除 QA 对（共 {qaDeletionData?.qa_count ?? 0} 条，批量{action === 'approve' ? '删除' : '驳回'}将作用于全部）：
          </div>
          {qaDeletionLoading ? (
            <div style={{ textAlign: 'center', padding: 24 }}>
              <Spin tip="加载待删除 QA 对…" />
            </div>
          ) : qaDeletionData && qaDeletionData.qa_pairs.length > 0 ? (
            <Table
              columns={qaColumns}
              dataSource={qaDeletionData.qa_pairs}
              rowKey="id"
              size="small"
              pagination={{
                current: qaPage,
                pageSize: qaPageSize,
                showSizeChanger: true,
                pageSizeOptions: ['10', '20', '50'],
                showTotal: (total) => `共 ${total} 条`,
                onChange: (page, size) => {
                  setQaPage(page);
                  setQaPageSize(size);
                },
                onShowSizeChange: (_current, size) => {
                  setQaPage(1);
                  setQaPageSize(size);
                },
              }}
            />
          ) : (
            <div style={{ color: '#999', padding: 16, background: '#fafafa', borderRadius: 4 }}>
              暂无待删除的 QA 对
            </div>
          )}
          <p style={{ marginTop: 12 }}>
            {action === 'approve' ? '确认删除以上问答对？此操作不可撤销。' : '确认驳回此删除申请？驳回后问答对将保持原状。'}
          </p>
        </div>
      ) : isKnowledgeDeletion ? (
        <div style={{ marginBottom: 16 }}>
          <Alert
            type="warning"
            message="知识条目删除审批"
            description="审批通过后将删除该知识条目及其所有关联内容（QA 对、文档切片、向量数据等），此操作不可撤销。"
            style={{ marginBottom: 16 }}
            showIcon
          />
          {/* Show knowledge item info */}
          {itemData && (
            <div style={{ padding: 16, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
              <div style={{ marginBottom: 8, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <Text strong style={{ fontSize: 14 }}>{itemData.title}</Text>
                {itemData.file_type && <Tag>{itemData.file_type}</Tag>}
                <Tag color="blue">v{itemData.version}</Tag>
                {itemData.kb_name && <Tag color="geekblue">{itemData.kb_name}</Tag>}
                <Tag color="orange">{itemData.status}</Tag>
              </div>
              {itemData.content && (
                <Paragraph
                  style={{ fontSize: 13, color: '#333', marginBottom: 0, whiteSpace: 'pre-wrap' }}
                  ellipsis={contentExpanded ? false : { rows: 4, expandable: true, symbol: '展开全部' }}
                >
                  {itemData.content}
                </Paragraph>
              )}
            </div>
          )}
          <p style={{ marginTop: 12 }}>
            {action === 'approve' ? '确认删除该知识条目？此操作不可撤销。' : '确认驳回此删除申请？驳回后知识条目将保持原状。'}
          </p>
        </div>
      ) : isDocumentAccess ? (
        <>
          {/* 模块 A：document_access 类型展示访问申请详情 */}
          <Alert
            type="info"
            message="文档访问审批"
            description={
              request?.access_type === 'edit'
                ? '审批通过后将授予申请人该文档所在知识库的编辑权限（自动到期，可配置时长）'
                : '审批通过后将向申请人发放 30 分钟有效的临时访问令牌'
            }
            style={{ marginBottom: 16 }}
            showIcon
          />
          {/* M2: 双人复核进度（secret 文档访问）——如"待复核 1/2" */}
          {request?.required_approvals && request.required_approvals > 1 && (
            <div style={{ marginBottom: 16, padding: '10px 16px', background: '#fffbe6', borderRadius: 4, border: '1px solid #ffe58f' }}>
              <Text type="secondary" style={{ fontSize: 13 }}>双人复核：</Text>
              <Tag color={request.status === 'partially_approved' ? 'processing' : 'warning'} style={{ marginLeft: 4 }}>
                {request.status === 'partially_approved' ? '待复核' : '待审批'} {request.approved_by_ids?.length || 0}/{request.required_approvals}
              </Tag>
              <Text type="secondary" style={{ fontSize: 12, marginLeft: 8 }}>
                需 {request.required_approvals} 名审批人复核通过后发放访问令牌
              </Text>
            </div>
          )}
          <div style={{ marginBottom: 16, padding: 16, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center' }}>
              <div>
                <Text type="secondary" style={{ fontSize: 13 }}>申请文档：</Text>
                <Text strong style={{ fontSize: 13, marginLeft: 4 }}>
                  {request?.doc_item_title || request?.knowledge_title || '-'}
                </Text>
              </div>
            </div>
            <div style={{ marginTop: 12, display: 'flex', flexWrap: 'wrap', gap: 12 }}>
              <div>
                <Text type="secondary" style={{ fontSize: 13 }}>访问方式：</Text>
                <Tag
                  color={request?.access_type === 'download' ? 'red' : request?.access_type === 'edit' ? 'purple' : 'orange'}
                  style={{ marginLeft: 4 }}
                >
                  {request?.access_type === 'download' ? '下载' : request?.access_type === 'edit' ? '编辑授权' : '预览'}
                </Tag>
              </div>
              <div>
                <Text type="secondary" style={{ fontSize: 13 }}>文档密级：</Text>
                {(() => {
                  const cls = (request?.doc_classification || 'internal') as KnowledgeClassification;
                  const label = CLASSIFICATION_LABELS[cls] || request?.doc_classification || '-';
                  const color = CLASSIFICATION_COLORS[cls] || 'blue';
                  return <Tag color={color} style={{ marginLeft: 4 }}>{label}</Tag>;
                })()}
              </div>
              {/* M8: edit 授权申请详情（时长/原因） */}
              {request?.access_type === 'edit' && (
                <>
                  <div>
                    <Text type="secondary" style={{ fontSize: 13 }}>授权时长：</Text>
                    <Text strong style={{ fontSize: 13, marginLeft: 4 }}>{request?.edit_duration_days ?? '-'} 天</Text>
                  </div>
                  <div style={{ width: '100%' }}>
                    <Text type="secondary" style={{ fontSize: 13 }}>申请原因：</Text>
                    <Text style={{ fontSize: 13, marginLeft: 4 }}>{request?.edit_reason || '-'}</Text>
                  </div>
                </>
              )}
            </div>
            <div style={{ marginTop: 12 }}>
              <Text type="secondary" style={{ fontSize: 13 }}>申请人：</Text>
              <Text style={{ fontSize: 13, marginLeft: 4 }}>{request?.submitter_name || '-'}</Text>
            </div>
          </div>
          {/* Document content preview for document_access */}
          {itemData && (
            <div style={{ marginTop: 16 }}>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>文档内容预览：</div>
              <div style={{ padding: 16, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
                <Paragraph
                  style={{ fontSize: 13, color: '#333', marginBottom: 0, whiteSpace: 'pre-wrap' }}
                  ellipsis={contentExpanded ? false : { rows: 6, expandable: true, symbol: '展开全部' }}
                >
                  {itemData.content || '(无内容)'}
                </Paragraph>
                {itemData.content && itemData.content.length > 300 && (
                  <Button type="link" size="small" style={{ padding: 0, marginTop: 4 }} onClick={() => setContentExpanded(!contentExpanded)}>
                    {contentExpanded ? '收起' : '展开全部'}
                  </Button>
                )}
                {itemData.file_url && (
                  <>
                    <Divider style={{ margin: '12px 0' }} />
                    <Watermark content={watermarkContent} gap={[120, 120]} font={{ color: 'rgba(0,0,0,0.15)', fontSize: 14 }}>
                      <div style={{ maxHeight: 400, overflow: 'auto', border: '1px solid #f0f0f0', borderRadius: 4, padding: 8 }}>
                        <FilePreview
                          fileUrl={itemData.file_url}
                          fileType={itemData.file_type}
                          fileName={itemData.title}
                          content={itemData.content}
                        />
                      </div>
                    </Watermark>
                  </>
                )}
              </div>
            </div>
          )}
          <p>{action === 'approve' ? '确认通过此访问申请？' : '确认驳回此访问申请？'}</p>
        </>
      ) : (
        <>
          <p>{action === 'approve' ? '确认通过此审批？' : '确认驳回此审批？'}</p>

          {/* B4: 知识条目内容预览（approve + reject 均显示，方便审批人查看） */}
          <div style={{ marginBottom: 16 }}>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>知识条目内容：</div>
            {itemLoading ? (
              <div style={{ textAlign: 'center', padding: 24 }}>
                <Spin tip="加载条目内容…" />
              </div>
            ) : itemData ? (
              <div style={{ padding: 16, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
                <div style={{ marginBottom: 8, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                  <Text strong style={{ fontSize: 14 }}>{itemData.title}</Text>
                  {itemData.file_type && <Tag>{itemData.file_type}</Tag>}
                  <Tag color="blue">v{itemData.version}</Tag>
                  {itemData.kb_name && <Tag color="geekblue">{itemData.kb_name}</Tag>}
                  <Tag color={itemData.status === 'approved' ? 'green' : 'orange'}>{itemData.status}</Tag>
                </div>
                <Paragraph
                  style={{ fontSize: 13, color: '#333', marginBottom: 0, whiteSpace: 'pre-wrap' }}
                  ellipsis={contentExpanded ? false : { rows: 8, expandable: true, symbol: '展开全部' }}
                >
                  {itemData.content || '(无内容)'}
                </Paragraph>
                {itemData.content && itemData.content.length > 500 && (
                  <Button type="link" size="small" style={{ padding: 0, marginTop: 4 }} onClick={() => setContentExpanded(!contentExpanded)}>
                    {contentExpanded ? '收起' : '展开全部'}
                  </Button>
                )}
                {itemData.file_url && (
                  <>
                    <Divider style={{ margin: '16px 0 12px' }} />
                    <div style={{ marginBottom: 8, color: '#666', fontSize: 13, fontWeight: 500 }}>
                      原文件预览
                      {itemData.file_size && (
                        <span style={{ marginLeft: 8, color: '#999', fontSize: 12 }}>
                          ({(itemData.file_size / 1024).toFixed(1)} KB)
                        </span>
                      )}
                    </div>
                    <Watermark content={watermarkContent} gap={[120, 120]} font={{ color: 'rgba(0,0,0,0.15)', fontSize: 14 }}>
                      <div style={{ maxHeight: 500, overflow: 'auto', border: '1px solid #f0f0f0', borderRadius: 4, padding: 8 }}>
                        <FilePreview
                          fileUrl={itemData.file_url}
                          fileType={itemData.file_type}
                          fileName={itemData.title}
                          content={itemData.content}
                        />
                      </div>
                    </Watermark>
                  </>
                )}
              </div>
            ) : (
              <div style={{ color: '#999', padding: 16, background: '#fafafa', borderRadius: 4 }}>
                暂无条目内容
              </div>
            )}
          </div>

          {/* Task 14.3: approve 时展示新旧版本 diff */}
          {action === 'approve' && (
            <div style={{ marginBottom: 16 }}>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>版本变更对比：</div>
              {diffLoading ? (
                <div style={{ textAlign: 'center', padding: 24 }}>
                  <Spin tip="加载版本差异…" />
                </div>
              ) : diffData ? (
                <VersionDiffViewer
                  fromContent={diffData.from_content}
                  toContent={diffData.to_content}
                  diffLines={diffData.diff}
                  emptyText="该条目暂无可对比的历史版本"
                />
              ) : (
                <div style={{ color: '#999', padding: 16, background: '#fafafa', borderRadius: 4 }}>
                  该条目暂无可对比的历史版本
                </div>
              )}
            </div>
          )}
        </>
      )}

      {/* Task 18: 审批记录 */}
      <Divider style={{ margin: '16px 0 12px' }} />
      <div style={{ marginBottom: 8, color: '#666', fontSize: 13, fontWeight: 500 }}>
        审批记录
      </div>
      {recordsLoading ? (
        <Spin size="small" />
      ) : records.length === 0 ? (
        <Empty description="暂无审批记录" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <Timeline
          items={records.map(r => ({
            color: r.action === 'approve' ? 'green' : r.action === 'reject' ? 'red' : 'blue',
            children: (
              <div>
                <div style={{ fontWeight: 500 }}>
                  {r.approver_name}
                  {r.approver_employee_no && <span style={{ color: '#999', marginLeft: 8, fontWeight: 'normal' }}>（{r.approver_employee_no}）</span>}
                </div>
                <div style={{ color: '#666', fontSize: 12, marginTop: 4 }}>
                  {r.action === 'approve' && '通过审批'}
                  {r.action === 'reject' && '驳回'}
                  {r.action === 'delegate' && `转审给 ${r.delegate_to_name || ''}${r.delegate_to_employee_no ? `（${r.delegate_to_employee_no}）` : ''}`}
                </div>
                {r.comment && (
                  <div style={{ color: '#333', fontSize: 13, marginTop: 4, padding: '4px 8px', background: '#fafafa', borderRadius: 4 }}>
                    {r.comment}
                  </div>
                )}
                {r.delegate_reason && (
                  <div style={{ color: '#333', fontSize: 13, marginTop: 4, padding: '4px 8px', background: '#fafafa', borderRadius: 4 }}>
                    转审理由：{r.delegate_reason}
                  </div>
                )}
                <div style={{ color: '#999', fontSize: 11, marginTop: 4 }}>
                  {fmtTime(r.created_at)}
                </div>
              </div>
            ),
          }))}
        />
      )}

      {!readOnly && (
        <>
          {quickOpinions && quickOpinions.length > 0 && (
            <div style={{ marginBottom: 12 }}>
              <div style={{ marginBottom: 6, color: '#666', fontSize: 12 }}>快捷意见</div>
              <Space wrap>
                {quickOpinions.map((opt) => (
                  <Button
                    key={opt}
                    size="small"
                    onClick={() => onCommentChange(opt)}
                  >
                    {opt}
                  </Button>
                ))}
              </Space>
            </div>
          )}
          <Input.TextArea
            placeholder="审批意见（选填）…"
            value={comment}
            onChange={(e) => onCommentChange(e.target.value)}
            rows={3}
          />
        </>
      )}
    </Drawer>

    {/* Task 17: 转审二级 Modal */}
    <Modal
      title="转审给其他审批人"
      open={delegateModalOpen}
      onCancel={() => setDelegateModalOpen(false)}
      onOk={handleDelegate}
      confirmLoading={delegating}
      okText="确认转审"
      cancelText="取消"
    >
      <div style={{ marginBottom: 16 }}>
        <div style={{ marginBottom: 8, color: '#666' }}>选择目标审批人</div>
        <UserSelect
          value={delegateToId}
          onChange={setDelegateToId}
          excludeIds={[]}
        />
      </div>
      <div>
        <div style={{ marginBottom: 8, color: '#666' }}>转审理由（必填）</div>
        <Input.TextArea
          value={delegateReason}
          onChange={(e) => setDelegateReason(e.target.value)}
          rows={3}
          placeholder="请说明转审原因"
        />
      </div>
    </Modal>
    </>
  );
}
