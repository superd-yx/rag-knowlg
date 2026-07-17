'use client';
import React from 'react';
import { Modal, Input, Steps, Spin } from 'antd';
import { ApprovalRequest, VersionDiff } from '@/types';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';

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
}

/**
 * 审批 Modal（含 Steps 进度条 + diff 展示）
 * 从 approval/page.tsx 提取，保持原有 UI 与行为不变。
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
}: ApproveModalProps) {
  return (
    <Modal
      title={action === 'approve' ? '确认通过' : '确认驳回'}
      open={open}
      onOk={onOk}
      onCancel={onCancel}
      width={action === 'approve' ? 900 : 520}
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

      <p>{action === 'approve' ? '确认通过此审批？' : '确认驳回此审批？'}</p>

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

      <Input.TextArea
        placeholder="审批意见（选填）…"
        value={comment}
        onChange={(e) => onCommentChange(e.target.value)}
        rows={3}
      />
    </Modal>
  );
}
