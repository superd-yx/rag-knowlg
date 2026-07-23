'use client';
import React from 'react';
import { Drawer, Table, Tag, Button, Space } from 'antd';
import { KnowledgeItem, KnowledgeVersion } from '@/types';

export interface VersionDrawerProps {
  open: boolean;
  item: KnowledgeItem | null;
  versions: KnowledgeVersion[];
  loading: boolean;
  onClose: () => void;
  onViewDiff: (item: KnowledgeItem, version: KnowledgeVersion) => void;
  onRollback: (item: KnowledgeItem, version: KnowledgeVersion) => void;
}

/**
 * 版本历史抽屉
 * 从 knowledge/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function VersionDrawer({ open, item, versions, loading, onClose, onViewDiff, onRollback }: VersionDrawerProps) {
  return (
    <Drawer
      title={item ? `版本历史 - ${item.title}` : '版本历史'}
      open={open}
      onClose={onClose}
      width={720}
    >
      <Table
        dataSource={versions}
        rowKey={(r) => `${r.version}-${r.id || 'current'}`}
        loading={loading}
        pagination={false}
        size="small"
        columns={[
          { title: '版本', dataIndex: 'version', key: 'version', width: 70,
            render: (v: number, record: KnowledgeVersion) => (
              <Space>
                <Tag color={record.id === null ? 'green' : 'blue'}>v{v}</Tag>
                {record.id === null && <span style={{ color: '#999', fontSize: 12 }}>当前</span>}
              </Space>
            ) },
          { title: '变更原因', dataIndex: 'change_reason', key: 'change_reason', ellipsis: true,
            render: (t: string) => t || '-' },
          { title: '变更人', dataIndex: 'changed_by_name', key: 'changed_by', width: 160, ellipsis: true,
            render: (_: any, record: KnowledgeVersion) => {
              if (record.changed_by_name) {
                return record.changed_by_employee_no
                  ? `${record.changed_by_name}（${record.changed_by_employee_no}）`
                  : record.changed_by_name;
              }
              return '-';
            } },
          { title: '时间', dataIndex: 'created_at', key: 'created_at', width: 160,
            render: (t: string) => t ? new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) : '-' },
          { title: '操作', key: 'actions', width: 200,
            render: (_: any, record: KnowledgeVersion) => {
              if (!item) return null;
              // 当前版本不显示回滚/对比（无意义）
              if (record.id === null) {
                return <span style={{ color: '#999' }}>-</span>;
              }
              return (
                <Space>
                  <Button size="small" onClick={() => onViewDiff(item, record)}>查看差异</Button>
                  <Button size="small" type="primary" ghost onClick={() => onRollback(item, record)}>回滚到此版本</Button>
                </Space>
              );
            } },
        ]}
      />
    </Drawer>
  );
}
