'use client';
import React, { useEffect, useState } from 'react';
import { Table, Button, Tag, Space, message, Modal, Input, Select, Empty } from 'antd';
import { CheckOutlined, CloseOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';
import { fmtDateTime } from '@/lib/time';

const STATUS: Record<string, { color: string; text: string }> = {
  pending: { color: 'gold', text: '待审批' },
  approved: { color: 'green', text: '已通过' },
  rejected: { color: 'red', text: '已驳回' },
};

// 对齐设计稿 pill 胶囊状态样式（复用 .history-status-tag 语义）
function StatusPill({ status }: { status: string }) {
  const meta = STATUS[status];
  const color = meta?.color || 'default';
  const text = meta?.text || status;
  return <span className="status-pill" data-color={color}>{text}</span>;
}

/**
 * 租户访问申请审批面板（审批工作台内嵌）
 * - "我的申请"：我提交的租户申请
 * - "待我审批"：我作为租户管理员可审批的待处理申请（单级）
 * - "已办/全部"：已处理记录
 */
export default function TenantApplicationsPanel() {
  const [scope, setScope] = useState('mine');
  const [items, setItems] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [comment, setComment] = useState('');
  const [actionTarget, setActionTarget] = useState<any>(null);
  const [acting, setActing] = useState(false);
  // 批量审批（对齐设计稿单表 checkbox 批量）
  const [selectedRowKeys, setSelectedRowKeys] = useState<React.Key[]>([]);
  const [batchMode, setBatchMode] = useState<'approve' | 'reject' | null>(null);
  const [batchComment, setBatchComment] = useState('');
  const [batchActing, setBatchActing] = useState(false);

  const load = async (p = 1) => {
    setLoading(true);
    try {
      const params: any = { page: p, page_size: 20 };
      if (scope === 'mine') {
        params.scope = 'mine';
      } else {
        params.scope = 'all';
        params.status = scope === 'pending' ? 'pending' : undefined;
      }
      const res = await adminApi.listTenantApplications(params);
      setItems(res.data?.data?.items || []);
      setTotal(res.data?.data?.total || 0);
      setPage(p);
    } catch { message.error('加载租户申请失败'); }
    finally { setLoading(false); }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [scope]);

  const doApprove = async () => {
    setActing(true);
    try {
      await adminApi.approveTenantApplication(actionTarget.id, comment);
      message.success('已通过，用户获得该租户访问权限');
      setActionTarget(null); setComment('');
      load(page);
    } catch (err: any) { message.error(err?.response?.data?.detail || '操作失败'); }
    finally { setActing(false); }
  };

  const doReject = async () => {
    setActing(true);
    try {
      await adminApi.rejectTenantApplication(actionTarget.id, comment);
      message.success('已驳回该申请');
      setActionTarget(null); setComment('');
      load(page);
    } catch (err: any) { message.error(err?.response?.data?.detail || '操作失败'); }
    finally { setActing(false); }
  };

  const doBatch = async () => {
    if (!batchMode || selectedRowKeys.length === 0) return;
    setBatchActing(true);
    try {
      const res = await adminApi.batchTenantApplicationAction(selectedRowKeys as string[], batchMode, batchComment);
      message.success(res.data?.message || '批量处理完成');
      setBatchMode(null); setBatchComment('');
      setSelectedRowKeys([]);
      load(page);
    } catch (err: any) { message.error(err?.response?.data?.detail || '批量操作失败'); }
    finally { setBatchActing(false); }
  };

  return (
    <div>
      <Space style={{ marginBottom: 12 }} wrap>
        <span>视图：</span>
        <Select
          value={scope}
          onChange={(v) => { setScope(v); setPage(1); setSelectedRowKeys([]); }}
          style={{ width: 130 }}
          options={[
            { value: 'mine', label: '我的申请' },
            { value: 'pending', label: '待我审批' },
            { value: 'done', label: '已办/全部' },
          ]}
        />
        {scope === 'pending' && selectedRowKeys.length > 0 && (
          <>
            <Button type="primary" icon={<CheckOutlined />} onClick={() => setBatchMode('approve')}>批量通过 ({selectedRowKeys.length})</Button>
            <Button danger icon={<CloseOutlined />} onClick={() => setBatchMode('reject')}>批量驳回</Button>
          </>
        )}
      </Space>
      <Table
        size="small"
        rowKey="id"
        loading={loading}
        dataSource={items}
        rowSelection={scope === 'pending' ? {
          selectedRowKeys,
          onChange: (keys) => setSelectedRowKeys(keys as React.Key[]),
        } : undefined}
        columns={[
          { title: '申请租户', dataIndex: 'tenant_name', width: 160 },
          { title: '申请人', dataIndex: 'requester_name', width: 150 },
          { title: '申请角色', dataIndex: 'requested_role', width: 110,
            render: (v: any, r: any) => {
              const role = v || r.requested_roles || r.role || r.role_name;
              return role ? <Tag color="blue">{role}</Tag> : '-';
            } },
          { title: '申请理由', dataIndex: 'requester_reason', ellipsis: true, render: (v: any) => v || '-' },
          { title: '状态', dataIndex: 'status', width: 90, render: (v: any) => <StatusPill status={v} /> },
          { title: '申请时间', dataIndex: 'created_at', width: 150, render: (v: any) => (v ? fmtDateTime(v) : '-') },
          {
            title: '操作', key: 'action', width: 90,
            render: (_: any, r: any) => (r.status === 'pending' ? (
              <Button type="link" size="small" onClick={() => { setActionTarget(r); setComment(''); }}>审批</Button>
            ) : null),
          },
        ]}
        pagination={{
          current: page, pageSize: 20, total,
          onChange: (p) => { setPage(p); load(p); },
          showTotal: (t) => `共 ${t} 条`,
        }}
        locale={{ emptyText: <Empty description="暂无租户申请" /> }}
      />

      <Modal
        title={`审批租户申请 - ${actionTarget?.tenant_name || ''}`}
        open={!!actionTarget}
        onCancel={() => setActionTarget(null)}
        footer={actionTarget ? (
          <>
            <Button danger onClick={doReject} loading={acting}>驳回</Button>
            <Button type="primary" onClick={doApprove} loading={acting}>通过并授权</Button>
          </>
        ) : null}
        cancelText="关闭"
      >
        <p style={{ marginBottom: 4 }}>申请人：<b>{actionTarget?.requester_name}</b></p>
        <p style={{ marginBottom: 12 }}>申请理由：{actionTarget?.requester_reason || '-'}</p>
        <Input.TextArea rows={2} placeholder="审批意见（可选）" value={comment} onChange={(e) => setComment(e.target.value)} />
      </Modal>

      <Modal
        title={batchMode === 'approve' ? '批量通过租户申请' : '批量驳回租户申请'}
        open={!!batchMode}
        onCancel={() => setBatchMode(null)}
        onOk={doBatch}
        confirmLoading={batchActing}
        okText={batchMode === 'approve' ? '批量通过' : '批量驳回'}
        okButtonProps={batchMode === 'reject' ? { danger: true } : undefined}
        cancelText="取消"
      >
        <p style={{ marginBottom: 4 }}>已选 {selectedRowKeys.length} 条待审批申请，将<b>{batchMode === 'approve' ? '通过并授权' : '驳回'}</b>。</p>
        <Input.TextArea rows={2} placeholder="审批意见（可选）" value={batchComment} onChange={(e) => setBatchComment(e.target.value)} />
      </Modal>
    </div>
  );
}