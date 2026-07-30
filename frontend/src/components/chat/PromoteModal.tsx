'use client';
import React, { useEffect, useState } from 'react';
import { Modal, Select, Input, Form, message } from 'antd';
import { chatApi, knowledgeApi } from '@/services/api';
import { CLASSIFICATION_LABELS, KnowledgeClassification } from '@/types';
import { showErrorMessage } from '@/utils/errorMessage';

export interface PromoteAttachmentMeta {
  attachment_id: string;
  file_name: string;
  file_type: string;
}

export interface PromoteModalProps {
  open: boolean;
  attachments: PromoteAttachmentMeta[];
  onClose: () => void;
  onSuccess: (attachmentId: string, ticketId: string) => void;
}

/**
 * 附件转知识库 Modal
 *
 * 让用户选择目标知识库 + 标题 + 密级，将对话附件提升为知识库条目并提交审批。
 * 每次提升一个附件 → 一个知识条目（与 promote 接口单 attachment_id 语义一致）。
 */
export default function PromoteModal({ open, attachments, onClose, onSuccess }: PromoteModalProps) {
  const [kbList, setKbList] = useState<{ id: string; name: string }[]>([]);
  const [kbLoading, setKbLoading] = useState(false);
  const [selectedKbId, setSelectedKbId] = useState<string | undefined>(undefined);
  const [selectedAttachmentId, setSelectedAttachmentId] = useState<string | undefined>(undefined);
  const [title, setTitle] = useState<string>('');
  const [classification, setClassification] = useState<KnowledgeClassification>('internal');
  const [submitting, setSubmitting] = useState(false);

  // 打开时加载知识库列表 + 初始化默认选中附件
  useEffect(() => {
    if (!open) return;
    if (attachments.length > 0) {
      const first = attachments[0];
      setSelectedAttachmentId(first.attachment_id);
      setTitle(first.file_name);
    } else {
      setSelectedAttachmentId(undefined);
      setTitle('');
    }
    setSelectedKbId(undefined);
    setClassification('internal');
    setKbLoading(true);
    knowledgeApi
      .listBases({ page_size: 100 })
      .then((res) => {
        setKbList(res.data?.data?.items || []);
      })
      .catch(() => {
        setKbList([]);
      })
      .finally(() => setKbLoading(false));
  }, [open, attachments]);

  // 附件切换时同步默认标题
  const handleAttachmentChange = (aid: string) => {
    setSelectedAttachmentId(aid);
    const att = attachments.find((a) => a.attachment_id === aid);
    if (att) setTitle(att.file_name);
  };

  const handleOk = async () => {
    if (!selectedKbId) {
      message.warning('请选择目标知识库');
      return;
    }
    if (!selectedAttachmentId) {
      message.warning('请选择要上传的附件');
      return;
    }
    setSubmitting(true);
    try {
      const resp = await chatApi.promoteAttachment(selectedAttachmentId, {
        kb_id: selectedKbId,
        classification,
        title: title.trim() || undefined,
      });
      const data = resp.data.data;
      const ticketId = data.ticket_id || data.approval_request_id || '';
      message.success(`已上传到知识库并提交审批${ticketId ? `，审批单号：${ticketId}` : ''}`);
      onSuccess(selectedAttachmentId, ticketId);
      onClose();
    } catch (err: any) {
      showErrorMessage(err, '提交失败');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <Modal
      title="上传到知识库"
      open={open}
      onOk={handleOk}
      onCancel={onClose}
      confirmLoading={submitting}
      okText="提交审批"
      cancelText="取消"
      destroyOnClose
      maskClosable={false}
    >
      <Form layout="vertical" style={{ marginTop: 12 }}>
        {attachments.length > 1 && (
          <Form.Item label="选择附件" required>
            <Select
              value={selectedAttachmentId}
              onChange={handleAttachmentChange}
              placeholder="请选择要上传的附件"
              options={attachments.map((a) => ({ label: a.file_name, value: a.attachment_id }))}
            />
          </Form.Item>
        )}
        <Form.Item label="目标知识库" required>
          <Select
            value={selectedKbId}
            onChange={setSelectedKbId}
            loading={kbLoading}
            placeholder="请选择目标知识库"
            options={kbList.map((kb) => ({ label: kb.name, value: kb.id }))}
            showSearch
            optionFilterProp="label"
          />
        </Form.Item>
        <Form.Item label="标题">
          <Input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            placeholder="留空则使用附件文件名"
            maxLength={200}
          />
        </Form.Item>
        <Form.Item label="密级" required>
          <Select
            value={classification}
            onChange={(v: KnowledgeClassification) => setClassification(v)}
            options={(Object.keys(CLASSIFICATION_LABELS) as KnowledgeClassification[]).map((k) => ({
              label: CLASSIFICATION_LABELS[k],
              value: k,
            }))}
          />
        </Form.Item>
      </Form>
    </Modal>
  );
}
