'use client';
import React, { useState, useEffect, useMemo } from 'react';
import { Card, Table, Button, Tag, Space, message, Modal, Input, Tabs, Steps, Spin, Typography } from 'antd';
import { CheckOutlined, CloseOutlined } from '@ant-design/icons';
import dynamic from 'next/dynamic';
import { approvalApi, analyticsApi, knowledgeApi } from '@/services/api';
import { ApprovalRequest, VersionDiff, QAPair } from '@/types';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import ApprovalTable from '@/components/approval/ApprovalTable';
import ApproveModal, { KnowledgeItemPreview } from '@/components/approval/ApproveModal';

const FilePreview = dynamic(() => import('@/components/knowledge/FilePreview'), { ssr: false, loading: () => <Spin size="small" /> });
const { Paragraph } = Typography;

export default function ApprovalPage() {
  const [pending, setPending] = useState<ApprovalRequest[]>([]);
  const [history, setHistory] = useState<ApprovalRequest[]>([]);
  const [loading, setLoading] = useState(false);
  const [comment, setComment] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [currentAction, setCurrentAction] = useState<'approve' | 'reject' | null>(null);
  const [currentId, setCurrentId] = useState<string | null>(null);
  // Task 12.4 / 14.3: 当前选中的审批请求 + 版本 diff
  const [currentRequest, setCurrentRequest] = useState<ApprovalRequest | null>(null);
  const [approveDiffData, setApproveDiffData] = useState<VersionDiff | null>(null);
  const [approveDiffLoading, setApproveDiffLoading] = useState(false);
  // Phase D: QA 对批量审批明细
  const [qaPairsList, setQaPairsList] = useState<QAPair[]>([]);
  const [qaPairsLoading, setQaPairsLoading] = useState(false);
  // B4: 知识条目内容预览
  const [itemPreview, setItemPreview] = useState<KnowledgeItemPreview | null>(null);
  const [itemLoading, setItemLoading] = useState(false);
  const [previewModalOpen, setPreviewModalOpen] = useState(false);
  const [previewItem, setPreviewItem] = useState<KnowledgeItemPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);

  useEffect(() => {
    loadPending();
    loadHistory();
  }, []);

  const loadPending = async () => {
    setLoading(true);
    try {
      const res = await approvalApi.listPending();
      setPending(res.data.data.items || []);
    } catch {} finally {
      setLoading(false);
    }
  };

  const loadHistory = async () => {
    try {
      const res = await approvalApi.listHistory();
      setHistory(res.data.data.items || []);
    } catch {}
  };

  // Task 14.3: 打开 approve Modal 时加载最新版本与上一版本的 diff
  const loadApproveDiff = async (req: ApprovalRequest) => {
    setApproveDiffData(null);
    setApproveDiffLoading(true);
    try {
      const versionsRes = await knowledgeApi.listVersions(req.knowledge_id);
      const versionsList = versionsRes.data.data.items || [];
      // 需要至少 2 条记录（当前版本 + 至少一个历史版本）才能对比
      if (versionsList.length >= 2) {
        const current = versionsList[0]; // 当前版本在前
        const prev = versionsList[1];    // 上一历史版本
        const diffRes = await knowledgeApi.getDiff(
          req.knowledge_id,
          String(prev.version),
          String(current.version),
        );
        setApproveDiffData(diffRes.data.data);
      }
    } catch {
      // diff 加载失败不阻塞审批流程
    } finally {
      setApproveDiffLoading(false);
    }
  };

  // Phase D: 打开 Modal 时加载 QA 对明细（仅 qa_pairs 类型）
  const loadQaPairs = async (req: ApprovalRequest) => {
    setQaPairsList([]);
    setQaPairsLoading(true);
    try {
      const res = await approvalApi.listRequestQAPairs(req.id);
      setQaPairsList(res.data.data.items || []);
    } catch {
      // 加载失败不阻塞审批
    } finally {
      setQaPairsLoading(false);
    }
  };

  // B4: 打开 Modal 时加载知识条目内容（仅 knowledge_item 类型）
  const loadItemPreview = async (req: ApprovalRequest) => {
    setItemPreview(null);
    setItemLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      setItemPreview(res.data.data);
    } catch {
      // 加载失败不阻塞审批
    } finally {
      setItemLoading(false);
    }
  };

  const handlePreviewFile = async (req: ApprovalRequest) => {
    setPreviewModalOpen(true);
    setPreviewItem(null);
    setPreviewLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      setPreviewItem(res.data.data);
    } catch {
      // 加载失败不阻塞
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleAction = (record: ApprovalRequest, action: 'approve' | 'reject') => {
    setCurrentId(record.id);
    setCurrentRequest(record);
    setCurrentAction(action);
    setComment('');
    setApproveDiffData(null);
    setQaPairsList([]);
    setItemPreview(null);
    setModalOpen(true);
    // 根据类型加载不同明细
    if (record.request_type === 'qa_pairs') {
      loadQaPairs(record);
    } else if (record.request_type === 'document_access') {
      // 模块 A：document_access 类型无需加载条目内容/版本对比，详情来自 auto_check_result
      return;
    } else {
      // B4: knowledge_item 类型加载条目内容 + 版本对比（approve + reject 均显示）
      loadItemPreview(record);
      loadApproveDiff(record);
    }
  };

  const handleWithdraw = (record: ApprovalRequest) => {
    Modal.confirm({
      title: '确认撤回',
      content: `确定要撤回审批电子流 ${record.ticket_id || record.id} 吗？撤回后该审批将终止。`,
      okText: '确认撤回',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.withdraw(record.id);
          message.success('审批已撤回');
          loadPending();
          loadHistory();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '撤回失败');
        }
      },
    });
  };

  const confirmAction = async () => {
    if (!currentId || !currentAction) return;
    try {
      if (currentAction === 'approve') {
        await approvalApi.approve(currentId, comment);
        message.success('审批已通过');
      } else {
        await approvalApi.reject(currentId, comment);
        message.success('审批已驳回');
      }
      // 埋点：审批操作
      try {
        analyticsApi.trackEvent({ event_type: 'approval_action', event_data: { request_id: currentId, action: currentAction } });
      } catch {}
      setModalOpen(false);
      loadPending();
      loadHistory();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };

  // Task 12.4 / 16: 计算 Steps 的当前节点 + 节点审批人信息
  const stepsItems = useMemo(() => {
    if (!currentRequest) return [];
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) {
      // 单步审批：只展示一个"审批"节点
      return [{ title: '审批' }];
    }
    return ws.map((s: any) => {
      // Task 16: 构造审批人信息
      let description = '';
      const approvers = s.approvers || [];
      if (approvers.length > 0) {
        // 已配置具体审批人
        const names = approvers
          .map((a: any) => `${a.name}（${a.employee_no || a.id.slice(0, 8)}）`)
          .join('、');
        description = `审批人：${names}`;
      } else if (s.role) {
        // 按 role 兜底
        description = `按角色 ${s.role}`;
      } else if (s.type === 'auto') {
        description = '系统自动审核';
      }
      return {
        title: s?.name || '审批步骤',
        description,
      };
    });
  }, [currentRequest]);

  const currentStepIndex = useMemo(() => {
    if (!currentRequest) return 0;
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) return 0;
    // current_step 超出范围时（已完成），停在最后一步
    return Math.min(currentRequest.current_step, ws.length - 1);
  }, [currentRequest]);

  return (
    <div>
      <Tabs defaultActiveKey="pending">
        <Tabs.TabPane tab={`待审批 (${pending.length})`} key="pending">
          <Card>
            <ApprovalTable dataSource={pending} loading={loading} showActions onAction={handleAction} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="审批历史" key="history">
          <Card>
            <ApprovalTable dataSource={history} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} />
          </Card>
        </Tabs.TabPane>
      </Tabs>

      <ApproveModal
        open={modalOpen}
        action={currentAction}
        request={currentRequest}
        comment={comment}
        onCommentChange={setComment}
        onOk={confirmAction}
        onCancel={() => setModalOpen(false)}
        diffData={approveDiffData}
        diffLoading={approveDiffLoading}
        stepsItems={stepsItems}
        currentStepIndex={currentStepIndex}
        qaPairs={qaPairsList}
        qaPairsLoading={qaPairsLoading}
        itemData={itemPreview}
        itemLoading={itemLoading}
        onSuccess={() => {
          setModalOpen(false);
          loadPending();
          loadHistory();
        }}
      />

      <Modal
        title="文件预览"
        open={previewModalOpen}
        onCancel={() => { setPreviewModalOpen(false); setPreviewItem(null); }}
        footer={null}
        width={900}
        styles={{ body: { maxHeight: '75vh', overflow: 'auto' } }}
      >
        {previewLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}>
            <Spin tip="加载文件…" />
          </div>
        ) : previewItem ? (
          <div>
            <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <span style={{ fontWeight: 500 }}>{previewItem.title}</span>
              {previewItem.file_type && <Tag>{previewItem.file_type}</Tag>}
              <Tag color="blue">v{previewItem.version}</Tag>
              {previewItem.file_size && (
                <span style={{ color: '#999', fontSize: 12 }}>
                  ({(previewItem.file_size / 1024).toFixed(1)} KB)
                </span>
              )}
            </div>
            {previewItem.file_url ? (
              <FilePreview
                fileUrl={previewItem.file_url}
                fileType={previewItem.file_type}
                fileName={previewItem.title}
                content={previewItem.content}
              />
            ) : (
              <div style={{ padding: 16, background: '#fafafa', borderRadius: 4 }}>
                <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{previewItem.content || '(无内容)'}</Paragraph>
              </div>
            )}
          </div>
        ) : (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无文件内容</div>
        )}
      </Modal>
    </div>
  );
}