'use client';
import React, { useState } from 'react';
import { Modal, Input, Steps, Spin, Table, Tag, Typography, Button } from 'antd';
import { ApprovalRequest, VersionDiff, QAPair } from '@/types';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';

const { Text, Paragraph } = Typography;

export interface KnowledgeItemPreview {
  id: string;
  title: string;
  content: string;
  file_type: string | null;
  kb_name: string | null;
  version: number;
  status: string;
  tags: string[];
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
  stepsItems: { title: string }[];
  currentStepIndex: number;
  // Phase D: QA 对批量审批相关
  qaPairs: QAPair[];
  qaPairsLoading: boolean;
  // B4: 知识条目内容预览（knowledge 类型审批用）
  itemData: KnowledgeItemPreview | null;
  itemLoading: boolean;
}

/**
 * 审批 Modal（含 Steps 进度条 + diff 展示 + QA 对明细）
 *
 * Phase D 改动：
 * - 新增 qaPairs / qaPairsLoading props
 * - request_type === 'qa_pairs' 时展示 QA 对明细列表（替代版本 diff 区块）
 * - 标题动态：qa_pairs → 批量审批 QA 对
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
}: ApproveModalProps) {
  const isQaPairs = request?.request_type === 'qa_pairs';
  const [contentExpanded, setContentExpanded] = useState(false);

  const modalTitle = (() => {
    if (isQaPairs) {
      return action === 'approve' ? '批量审批 QA 对' : '驳回 QA 对审批';
    }
    return action === 'approve' ? '确认通过' : '确认驳回';
  })();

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
    <Modal
      title={modalTitle}
      open={open}
      onOk={onOk}
      onCancel={onCancel}
      width={isQaPairs ? 900 : (action === 'approve' ? 900 : 520)}
      styles={{ body: { maxHeight: '65vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
    >
      {/* Task 12.4: 审批流程进度条 */}
      {request && (
        <div style={{ marginBottom: 16 }}>
          <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
            审批流程{request.workflow_name ? `：${request.workflow_name}` : ''}
          </div>
          <Steps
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
              pagination={qaPairs.length > 10 ? { pageSize: 10 } : false}
            />
          )}
        </div>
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

      <Input.TextArea
        placeholder="审批意见（选填）…"
        value={comment}
        onChange={(e) => onCommentChange(e.target.value)}
        rows={3}
      />
    </Modal>
  );
}
