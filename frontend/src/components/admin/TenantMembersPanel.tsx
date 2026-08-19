'use client';
import React, { useState, useEffect } from 'react';
import {
  Table, Button, Modal, Form, Select, Tag, Space, Popconfirm, message, Empty,
} from 'antd';
import { UserAddOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';

const ROLE_LABELS: Record<string, string> = {
  super_admin: '超级管理员', admin: '管理员', knowledge_manager: '知识管理员',
  approver: '审批人', editor: '编辑者', viewer: '只读用户', api_user: 'API用户',
  tenant_admin: '租户管理员',
};

interface Props {
  tenantId: string;
}

/**
 * 租户成员管理面板：列出本租户成员，支持添加（从全局未分配用户中挑选）与移出。
 * 数据访问由后端租户作用域校验保证隔离。
 */
export default function TenantMembersPanel({ tenantId }: Props) {
  const [users, setUsers] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [assignOpen, setAssignOpen] = useState(false);
  const [candidateUsers, setCandidateUsers] = useState<any[]>([]);
  const [assignForm] = Form.useForm();
  const [assigning, setAssigning] = useState(false);
  const [page, setPage] = useState(1);
  const [total, setTotal] = useState(0);

  const load = async (p = 1) => {
    setLoading(true);
    try {
      const res = await adminApi.listTenantUsers(tenantId, { page: p, page_size: 20 });
      const data = res.data?.data;
      setUsers(data?.items || []);
      setTotal(data?.total || 0);
      setPage(p);
    } catch {
      message.error('加载成员失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId]);

  const openAssign = async () => {
    setAssignOpen(true);
    assignForm.resetFields();
    try {
      const res = await adminApi.listUsers({ page: 1, page_size: 100 });
      const items = res.data?.data?.items || [];
      setCandidateUsers(items.map((u: any) => ({
        label: `${u.display_name || u.username} (${u.username})`,
        value: u.id,
      })));
    } catch {}
  };

  const handleAssign = async () => {
    try {
      const values = await assignForm.validateFields();
      setAssigning(true);
      await adminApi.assignTenantUsers(tenantId, { user_ids: values.user_ids });
      message.success('分配成功');
      setAssignOpen(false);
      load(page);
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '分配失败');
    } finally {
      setAssigning(false);
    }
  };

  const handleRemove = async (userId: string) => {
    try {
      await adminApi.removeTenantUser(tenantId, userId);
      message.success('已移出租户');
      load(page);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    }
  };

  return (
    <div>
      <div style={{ marginBottom: 12, textAlign: 'right' }}>
        <Button type="primary" size="small" icon={<UserAddOutlined />} onClick={openAssign}>添加成员</Button>
      </div>
      <Table
        size="small"
        columns={[
          { title: '用户名', dataIndex: 'username', key: 'username' },
          { title: '显示名称', dataIndex: 'display_name', key: 'display_name', render: (v: string) => v || '-' },
          { title: '角色', dataIndex: 'role', key: 'role', render: (v: string) => <Tag>{ROLE_LABELS[v] || v}</Tag> },
          {
            title: '操作', key: 'actions', width: 80,
            render: (_: any, record: any) => (
              <Popconfirm title="将该用户移出租户？" onConfirm={() => handleRemove(record.id)}>
                <Button type="link" danger size="small">移出</Button>
              </Popconfirm>
            ),
          },
        ]}
        dataSource={users}
        rowKey="id"
        loading={loading}
        pagination={{ pageSize: 5, current: page, total, onChange: (p) => load(p) }}
        locale={{ emptyText: <Empty description="暂无成员" /> }}
      />

      {/* 添加成员 Modal */}
      <Modal
        title="添加成员"
        open={assignOpen}
        onOk={handleAssign}
        onCancel={() => setAssignOpen(false)}
        confirmLoading={assigning}
        okText="分配"
      >
        <Form form={assignForm} layout="vertical">
          <Form.Item name="user_ids" label="选择用户" rules={[{ required: true, message: '请选择用户' }]}>
            <Select
              mode="multiple"
              showSearch
              placeholder="搜索并选择用户"
              filterOption={false}
              onSearch={async (kw) => {
                try {
                  const res = await adminApi.listUsers({ page: 1, page_size: 100, keyword: kw || undefined });
                  const items = res.data?.data?.items || [];
                  setCandidateUsers(items.map((u: any) => ({
                    label: `${u.display_name || u.username} (${u.username})`,
                    value: u.id,
                  })));
                } catch {}
              }}
              options={candidateUsers}
              optionFilterProp="label"
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}