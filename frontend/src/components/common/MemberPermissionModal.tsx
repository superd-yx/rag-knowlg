'use client';
import React, { useState } from 'react';
import {
  Modal, Select, Button, Space, Tag, Empty, Spin, Typography, Avatar,
  Tooltip, message, Divider,
} from 'antd';
import {
  UserAddOutlined, DeleteOutlined, SafetyOutlined,
  TeamOutlined, SwapOutlined,
} from '@ant-design/icons';
import UserSelect from './UserSelect';
import { showErrorMessage } from '@/utils/errorMessage';

const { Text } = Typography;

// 角色配置（与后端 AgentMember/SkillMember.role 一致）
const ROLE_OPTIONS = [
  { value: 'read', label: '只读' },
  { value: 'modify', label: '修改' },
  { value: 'execute', label: '执行' },
];
const ROLE_TAG_COLORS: Record<string, string> = { read: 'default', modify: 'blue', execute: 'green' };
const ROLE_HINTS: Record<string, string> = {
  read: '可查看该对象及其执行结果',
  modify: '可编辑配置并执行',
  execute: '可执行、不可编辑配置',
};

export interface MemberItem {
  id?: string;
  user_id: string;
  role: string;
  username?: string | null;
  display_name?: string | null;
  employee_no?: string | null;
}

interface MemberPermissionModalProps {
  open: boolean;
  title: string;
  subtitle?: string;
  members: MemberItem[];
  loading?: boolean;
  // 可选角色列表（默认 read/modify/execute）；数据源等仅支持 read/execute 时传入
  roleOptions?: { value: string; label: string }[];
  onClose: () => void;
  onAdd: (userId: string, role: string) => Promise<void>;
  onUpdateRole: (userId: string, role: string) => Promise<void>;
  onRemove: (userId: string) => Promise<void>;
}

// 取用户展示名：display_name / username / user_id 前 8 位
function userDisplayName(m: MemberItem): string {
  return m.display_name || m.username || m.user_id?.slice(0, 8) || '-';
}

function userSubText(m: MemberItem): string {
  if (m.employee_no && m.username && m.employee_no !== m.username) {
    return `工号 ${m.employee_no} · ${m.username}`;
  }
  return m.username || m.employee_no || m.user_id || '-';
}

const AVATAR_COLORS = [
  { bg: 'linear-gradient(135deg,#e8f0ff 0%,#f0e8ff 100%)', color: '#1677ff' },
  { bg: 'linear-gradient(135deg,#e6fffb 0%,#e6f7ff 100%)', color: '#13c2c2' },
  { bg: 'linear-gradient(135deg,#f9f0ff 0%,#fff7e6 100%)', color: '#722ed1' },
  { bg: 'linear-gradient(135deg,#f6ffed 0%,#e6fffb 100%)', color: '#52c41a' },
];

export default function MemberPermissionModal({
  open,
  title,
  subtitle,
  members,
  loading,
  roleOptions,
  onClose,
  onAdd,
  onUpdateRole,
  onRemove,
}: MemberPermissionModalProps) {
  const roles = roleOptions || ROLE_OPTIONS;
  const [selectedUser, setSelectedUser] = useState<string | undefined>();
  const [role, setRole] = useState('execute');
  const [adding, setAdding] = useState(false);
  const [roleUpdatingId, setRoleUpdatingId] = useState<string | null>(null);

  const handleAdd = async () => {
    if (!selectedUser) {
      message.warning('请先搜索并选择用户');
      return;
    }
    setAdding(true);
    try {
      await onAdd(selectedUser, role);
      message.success('成员已添加');
      setSelectedUser(undefined);
      setRole('execute');
    } catch (e: any) {
      if (e?.errorFields) return;
      showErrorMessage(e, '添加成员失败');
    } finally {
      setAdding(false);
    }
  };

  const handleRoleChange = async (userId: string, newRole: string) => {
    setRoleUpdatingId(userId);
    try {
      await onUpdateRole(userId, newRole);
      message.success('权限已更新');
    } catch (e: any) {
      showErrorMessage(e, '更新权限失败');
    } finally {
      setRoleUpdatingId(null);
    }
  };

  return (
    <Modal
      title={
        <Space size={8}>
          <SafetyOutlined style={{ color: '#1677ff' }} />
          <span>{title}</span>
        </Space>
      }
      open={open}
      onCancel={onClose}
      footer={null}
      width={600}
      destroyOnClose
    >
      {subtitle && (
        <Text type="secondary" style={{ display: 'block', marginBottom: 12, fontSize: 12 }}>
          为 {subtitle} 配置成员权限；创建者与管理员拥有全部权限，无需添加
        </Text>
      )}

      {/* 添加成员：搜索用户（用户名/工号/姓名）+ 选择角色 */}
      <div
        style={{
          background: 'linear-gradient(135deg, #f5f9ff 0%, #f7f5ff 100%)',
          border: '1px solid #e6efff',
          borderRadius: 12,
          padding: '14px 16px',
          marginBottom: 16,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, marginBottom: 10 }}>
          <UserAddOutlined style={{ color: '#1677ff' }} />
          <Text strong style={{ fontSize: 13 }}>添加成员</Text>
        </div>
        <Space.Compact style={{ width: '100%' }}>
          <UserSelect
            value={selectedUser}
            onChange={setSelectedUser}
            placeholder="搜索用户名 / 工号 / 姓名"
            excludeIds={members.map((m) => m.user_id)}
          />
          <Select
            value={role}
            onChange={setRole}
            style={{ width: 100 }}
            options={roles}
          />
          <Button type="primary" icon={<UserAddOutlined />} onClick={handleAdd} loading={adding}>
            添加
          </Button>
        </Space.Compact>
      </div>

      {/* 成员列表 */}
      <Spin spinning={!!loading}>
        {members.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={<Text type="secondary" style={{ fontSize: 12 }}>暂无成员，可搜索用户名/工号添加</Text>}
            style={{ padding: '20px 0' }}
          />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {members.map((m, idx) => {
              const avatarStyle = AVATAR_COLORS[idx % AVATAR_COLORS.length];
              return (
                <div
                  key={m.id || m.user_id}
                  style={{
                    display: 'flex',
                    alignItems: 'center',
                    gap: 12,
                    padding: '10px 14px',
                    border: '1px solid #f0f0f0',
                    borderRadius: 12,
                    background: '#fff',
                    transition: 'all 0.2s',
                  }}
                  className="member-row"
                >
                  <Avatar
                    size={36}
                    style={{ background: avatarStyle.bg, color: avatarStyle.color, fontWeight: 600, flexShrink: 0 }}
                  >
                    {userDisplayName(m).slice(0, 1).toUpperCase()}
                  </Avatar>
                  <div style={{ flex: 1, minWidth: 0 }}>
                    <Text strong style={{ fontSize: 13, display: 'block', lineHeight: '18px' }}>
                      {userDisplayName(m)}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 11 }} ellipsis>
                      {userSubText(m)}
                    </Text>
                  </div>
                  <Tooltip title={ROLE_HINTS[m.role] || ''}>
                    <Tag
                      color={ROLE_TAG_COLORS[m.role] || 'default'}
                      style={{ borderRadius: 10, marginRight: 0, flexShrink: 0 }}
                    >
                      {roles.find((r) => r.value === m.role)?.label || m.role}
                    </Tag>
                  </Tooltip>
                  <Select
                    size="small"
                    value={m.role}
                    loading={roleUpdatingId === m.user_id}
                    disabled={roleUpdatingId === m.user_id}
                    onChange={(v) => handleRoleChange(m.user_id, v)}
                    options={roles}
                    style={{ width: 86, flexShrink: 0 }}
                    suffixIcon={<SwapOutlined />}
                  />
                  <Tooltip title="移除成员">
                    <Button
                      danger
                      size="small"
                      type="text"
                      icon={<DeleteOutlined />}
                      onClick={() => onRemove(m.user_id)}
                    />
                  </Tooltip>
                </div>
              );
            })}
          </div>
        )}
      </Spin>

      <Divider style={{ margin: '14px 0 6px' }} />
      <Text type="secondary" style={{ fontSize: 11 }}>
        <TeamOutlined /> 角色说明：只读 = 查看；修改 = 编辑配置并执行；执行 = 仅执行
      </Text>
    </Modal>
  );
}
