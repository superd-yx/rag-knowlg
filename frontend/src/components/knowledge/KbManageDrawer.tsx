'use client';
import React, { useEffect, useState } from 'react';
import {
  Drawer, Tabs, Table, Button, Form, Input, Select, Switch, Space,
  Tag, message, Modal, Spin, Alert,
} from 'antd';
import { PlusOutlined, DeleteOutlined, ReloadOutlined } from '@ant-design/icons';
import { knowledgeApi } from '@/services/api';
import {
  KnowledgeBase, KnowledgeBaseMember, KnowledgeClassification,
  CLASSIFICATION_LABELS, CLASSIFICATION_COLORS, KB_MEMBER_ROLE_LABELS,
} from '@/types';
import UserSelect from '@/components/common/UserSelect';

interface Props {
  open: boolean;
  kb: KnowledgeBase | null;
  onClose: () => void;
  onUpdated?: () => void;
}

const CLASSIFICATION_OPTIONS = (Object.keys(CLASSIFICATION_LABELS) as KnowledgeClassification[]).map((k) => ({
  label: CLASSIFICATION_LABELS[k],
  value: k,
}));

const KbManageDrawer: React.FC<Props> = ({ open, kb, onClose, onUpdated }) => {
  const [activeTab, setActiveTab] = useState('policy');
  const [members, setMembers] = useState<KnowledgeBaseMember[]>([]);
  const [membersLoading, setMembersLoading] = useState(false);
  const [myPermission, setMyPermission] = useState<string | null>(null);
  const [policyForm] = Form.useForm();
  const [policySubmitting, setPolicySubmitting] = useState(false);
  const [addMemberOpen, setAddMemberOpen] = useState(false);
  const [addMemberForm] = Form.useForm();

  const isKbAdmin = myPermission === 'kb_admin';

  // 加载成员列表 + 当前用户权限
  const loadMembers = async (kbId: string) => {
    setMembersLoading(true);
    try {
      const [memRes, permRes] = await Promise.all([
        knowledgeApi.listKbMembers(kbId),
        knowledgeApi.getMyKbPermission(kbId),
      ]);
      setMembers(memRes.data.data.items || []);
      setMyPermission(permRes.data.data.role || null);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载成员失败');
      setMembers([]);
    } finally {
      setMembersLoading(false);
    }
  };

  useEffect(() => {
    if (open && kb) {
      loadMembers(kb.id);
      // 初始化策略表单
      policyForm.setFieldsValue({
        default_classification: kb.default_classification || 'internal',
        // M1: 密级上限
        max_classification: kb.max_classification || kb.default_classification || 'internal',
        allow_confidential_preview: kb.allow_confidential_preview || false,
        allow_confidential_download: kb.allow_confidential_download || false,
        allow_secret_preview: kb.allow_secret_preview || false,
        allow_secret_download: kb.allow_secret_download || false,
      });
      setActiveTab('policy');
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, kb]);

  const handlePolicySubmit = async () => {
    if (!kb) return;
    try {
      const values = await policyForm.validateFields();
      setPolicySubmitting(true);
      await knowledgeApi.updateBase(kb.id, values);
      message.success('密级策略已更新');
      onUpdated?.();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(typeof err.response.data.detail === 'string' ? err.response.data.detail : '更新失败');
      }
    } finally {
      setPolicySubmitting(false);
    }
  };

  const handleAddMember = async () => {
    if (!kb) return;
    try {
      const values = await addMemberForm.validateFields();
      await knowledgeApi.addKbMember(kb.id, { user_id: values.user_id, role: values.role });
      message.success('成员已添加');
      setAddMemberOpen(false);
      addMemberForm.resetFields();
      loadMembers(kb.id);
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleUpdateMemberRole = async (userId: string, role: string) => {
    if (!kb) return;
    try {
      await knowledgeApi.updateKbMember(kb.id, userId, role);
      message.success('角色已更新');
      loadMembers(kb.id);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '更新失败');
    }
  };

  const handleDeleteMember = (record: KnowledgeBaseMember) => {
    if (!kb) return;
    Modal.confirm({
      title: '确认移除成员',
      content: `确定要移除成员 "${record.display_name || record.username || record.user_id}" 吗？`,
      okType: 'danger',
      okText: '移除',
      cancelText: '取消',
      onOk: async () => {
        try {
          await knowledgeApi.deleteKbMember(kb.id, record.user_id);
          message.success('成员已移除');
          loadMembers(kb.id);
        } catch (err: any) {
          message.error(err.response?.data?.detail || '移除失败');
        }
      },
    });
  };

  const memberColumns = [
    {
      title: '用户', dataIndex: 'user_id', key: 'user',
      render: (_: any, record: KnowledgeBaseMember) =>
        `${record.display_name || ''} ${record.username ? '(' + record.username + ')' : ''}`.trim() || record.user_id,
    },
    {
      title: '角色', dataIndex: 'role', key: 'role', width: 180,
      render: (role: string, record: KnowledgeBaseMember) => (
        isKbAdmin ? (
          <Select
            value={role}
            size="small"
            style={{ width: '100%' }}
            onChange={(val) => handleUpdateMemberRole(record.user_id, val)}
            options={Object.entries(KB_MEMBER_ROLE_LABELS).map(([v, label]) => ({ value: v, label }))}
          />
        ) : (
          <Tag color={role === 'kb_admin' ? 'red' : role === 'kb_editor' ? 'blue' : 'default'}>
            {KB_MEMBER_ROLE_LABELS[role] || role}
          </Tag>
        )
      ),
    },
    {
      title: '授予时间', dataIndex: 'granted_at', key: 'granted_at', width: 160,
      render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-',
    },
    {
      title: '操作', key: 'actions', width: 80,
      render: (_: any, record: KnowledgeBaseMember) =>
        isKbAdmin ? (
          <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteMember(record)} />
        ) : null,
    },
  ];

  return (
    <Drawer
      title={kb ? `管理知识库：${kb.name}` : '管理知识库'}
      open={open}
      onClose={onClose}
      width={720}
      destroyOnClose
    >
      {kb && (
        <>
          {!isKbAdmin && (
            <Alert
              style={{ marginBottom: 16 }}
              type="info"
              showIcon
              message="您不是该知识库的管理员，仅可查看成员与策略，无法修改"
            />
          )}
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            items={[
              {
                key: 'policy',
                label: '密级策略',
                children: (
                  <Form form={policyForm} layout="vertical" disabled={!isKbAdmin}>
                    <Form.Item
                      name="default_classification"
                      label="默认密级"
                      tooltip="新建知识条目时若未指定密级，则取此默认值"
                    >
                      <Select options={CLASSIFICATION_OPTIONS} />
                    </Form.Item>
                    {/* M1: 密级上限——库内条目密级不得超过该值；下调前须先处理更高密级条目 */}
                    <Form.Item
                      name="max_classification"
                      label="密级上限"
                      tooltip="库内条目密级不得超过该值；下调前须先处理更高密级条目"
                    >
                      <Select options={CLASSIFICATION_OPTIONS} />
                    </Form.Item>
                    <Alert
                      type="warning"
                      message="机密/绝密访问策略"
                      description="关闭表示需走访问审批流程；开启表示该密级文档允许 KB 成员直接预览/下载"
                      style={{ marginBottom: 16 }}
                    />
                    <Form.Item
                      name="allow_confidential_preview"
                      label="机密文档：允许直接预览"
                      valuePropName="checked"
                    >
                      <Switch />
                    </Form.Item>
                    <Form.Item
                      name="allow_confidential_download"
                      label="机密文档：允许直接下载"
                      valuePropName="checked"
                    >
                      <Switch />
                    </Form.Item>
                    <Form.Item
                      name="allow_secret_preview"
                      label="绝密文档：允许直接预览"
                      valuePropName="checked"
                    >
                      <Switch />
                    </Form.Item>
                    <Form.Item
                      name="allow_secret_download"
                      label="绝密文档：允许直接下载"
                      valuePropName="checked"
                    >
                      <Switch />
                    </Form.Item>
                    {isKbAdmin && (
                      <Space>
                        <Button type="primary" loading={policySubmitting} onClick={handlePolicySubmit}>保存策略</Button>
                      </Space>
                    )}
                  </Form>
                ),
              },
              {
                key: 'members',
                label: '成员管理',
                children: (
                  <>
                    <Space style={{ marginBottom: 16 }}>
                      {isKbAdmin && (
                        <Button type="primary" icon={<PlusOutlined />} onClick={() => setAddMemberOpen(true)}>
                          添加成员
                        </Button>
                      )}
                      <Button icon={<ReloadOutlined />} onClick={() => loadMembers(kb.id)}>刷新</Button>
                    </Space>
                    <Table
                      dataSource={members}
                      rowKey="id"
                      size="small"
                      loading={membersLoading}
                      columns={memberColumns}
                      pagination={false}
                    />
                  </>
                ),
              },
            ]}
          />
        </>
      )}

      <Modal
        title="添加成员"
        open={addMemberOpen}
        onOk={handleAddMember}
        onCancel={() => { setAddMemberOpen(false); addMemberForm.resetFields(); }}
      >
        <Form form={addMemberForm} layout="vertical">
          <Form.Item name="user_id" label="选择用户" rules={[{ required: true, message: '请选择用户' }]}>
            <UserSelect
              placeholder="搜索用户名/工号"
              excludeIds={members.map((m) => m.user_id)}
            />
          </Form.Item>
          <Form.Item name="role" label="角色" initialValue="kb_viewer" rules={[{ required: true }]}>
            <Select options={Object.entries(KB_MEMBER_ROLE_LABELS).map(([v, label]) => ({ value: v, label }))} />
          </Form.Item>
        </Form>
      </Modal>
    </Drawer>
  );
};

export default KbManageDrawer;
