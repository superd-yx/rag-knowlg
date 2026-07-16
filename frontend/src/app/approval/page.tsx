'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Tag, Space, message, Modal, Input, Tabs } from 'antd';
import { CheckOutlined, CloseOutlined } from '@ant-design/icons';
import { approvalApi } from '@/services/api';
import { ApprovalRequest } from '@/types';

export default function ApprovalPage() {
  const [pending, setPending] = useState<ApprovalRequest[]>([]);
  const [history, setHistory] = useState<ApprovalRequest[]>([]);
  const [loading, setLoading] = useState(false);
  const [comment, setComment] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [currentAction, setCurrentAction] = useState<'approve' | 'reject' | null>(null);
  const [currentId, setCurrentId] = useState<string | null>(null);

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

  const handleAction = (id: string, action: 'approve' | 'reject') => {
    setCurrentId(id);
    setCurrentAction(action);
    setComment('');
    setModalOpen(true);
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
      setModalOpen(false);
      loadPending();
      loadHistory();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };

  const statusColor: Record<string, string> = {
    pending: 'processing', approved: 'success', rejected: 'error', recalled: 'warning',
  };

  const columns = [
    { title: '知识条目', dataIndex: 'knowledge_title', key: 'knowledge_title', width: 200, ellipsis: true,
      render: (text: string, record: any) => text || (record.knowledge_id ? record.knowledge_id.substring(0, 8) + '...' : '-') },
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
    { title: '提交时间', dataIndex: 'created_at', key: 'created_at', width: 180,
      render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
    { title: '操作', key: 'actions', width: 160,
      render: (_: any, record: ApprovalRequest) => record.status === 'pending' ? (
        <Space>
          <Button type="primary" size="small" icon={<CheckOutlined />} onClick={() => handleAction(record.id, 'approve')}>通过</Button>
          <Button danger size="small" icon={<CloseOutlined />} onClick={() => handleAction(record.id, 'reject')}>驳回</Button>
        </Space>
      ) : null,
    },
  ];

  return (
    <div>
      <Tabs defaultActiveKey="pending">
        <Tabs.TabPane tab={`待审批 (${pending.length})`} key="pending">
          <Card>
            <Table columns={columns} dataSource={pending} rowKey="id" loading={loading}
              pagination={{ pageSize: 20 }} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="审批历史" key="history">
          <Card>
            <Table columns={columns.filter((c) => c.key !== 'actions')} dataSource={history} rowKey="id"
              pagination={{ pageSize: 20 }} />
          </Card>
        </Tabs.TabPane>
      </Tabs>

      <Modal
        title={currentAction === 'approve' ? '确认通过' : '确认驳回'}
        open={modalOpen}
        onOk={confirmAction}
        onCancel={() => setModalOpen(false)}
        styles={{ body: { overscrollBehavior: 'contain' } }}
      >
        <p>{currentAction === 'approve' ? '确认通过此审批？' : '确认驳回此审批？'}</p>
        <Input.TextArea
          placeholder="审批意见（选填）…"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          rows={3}
        />
      </Modal>
    </div>
  );
}