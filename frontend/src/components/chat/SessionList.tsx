'use client';
import React from 'react';
import { Button, List, Card, Input, Empty, Popconfirm, Typography } from 'antd';
import { PlusOutlined, EditOutlined, DeleteOutlined } from '@ant-design/icons';
import { ChatSession } from '@/types';

const { Text } = Typography;

export interface SessionListProps {
  sessions: ChatSession[];
  activeSessionId: string | null;
  renamingId: string | null;
  renameValue: string;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onRename: (session: ChatSession) => void;
  onNewSession: () => void;
  onRenameValueChange: (v: string) => void;
  onRenameSubmit: (id: string) => void;
}

/**
 * 会话列表组件（左侧栏）
 * 从 chat/page.tsx 提取，保持原有 UI 与行为不变。
 */
export default function SessionList({
  sessions,
  activeSessionId,
  renamingId,
  renameValue,
  onSelect,
  onDelete,
  onRename,
  onNewSession,
  onRenameValueChange,
  onRenameSubmit,
}: SessionListProps) {
  return (
    <Card title="会话列表" style={{ width: 260, flexShrink: 0, height: '100%', overflow: 'hidden', display: 'flex', flexDirection: 'column' }} bodyStyle={{ padding: 0, flex: 1, overflow: 'hidden' }}>
      <div style={{ padding: '8px 12px' }}>
        <Button type="dashed" block icon={<PlusOutlined />} onClick={onNewSession}>新建对话</Button>
      </div>
      <div style={{ flex: 1, overflow: 'auto', overscrollBehavior: 'contain' }}>
        <List
          dataSource={sessions}
          renderItem={(item) => (
            <List.Item
              onClick={() => renamingId !== item.id && onSelect(item.id)}
              style={{
                cursor: 'pointer',
                padding: '8px 12px',
                background: activeSessionId === item.id ? '#e6f4ff' : 'transparent',
                borderLeft: activeSessionId === item.id ? '3px solid #1677ff' : '3px solid transparent',
                position: 'relative',
                display: 'flex',
                alignItems: 'center',
              }}
              className="session-item"
            >
              {renamingId === item.id ? (
                <Input
                  size="small"
                  value={renameValue}
                  onChange={(e) => onRenameValueChange(e.target.value)}
                  onPressEnter={() => onRenameSubmit(item.id)}
                  onBlur={() => onRenameSubmit(item.id)}
                  onClick={(e) => e.stopPropagation()}
                  autoFocus
                />
              ) : (
                <>
                  <Text ellipsis style={{ flex: 1 }} title={item.title || '新对话'}>
                    {item.title || '新对话'}
                  </Text>
                  <div className="session-actions" style={{ display: 'flex', gap: 4, marginLeft: 8 }}>
                    <Button
                      type="text"
                      size="small"
                      icon={<EditOutlined />}
                      aria-label="重命名会话"
                      onClick={(e) => { e.stopPropagation(); onRename(item); }}
                    />
                    <Popconfirm
                      title="确定删除此对话？"
                      onConfirm={(e) => { e?.stopPropagation(); onDelete(item.id); }}
                      onCancel={(e) => e?.stopPropagation()}
                    >
                      <Button
                        type="text"
                        size="small"
                        danger
                        icon={<DeleteOutlined />}
                        aria-label="删除会话"
                        onClick={(e) => e.stopPropagation()}
                      />
                    </Popconfirm>
                  </div>
                </>
              )}
            </List.Item>
          )}
          locale={{ emptyText: <Empty description="暂无会话" /> }}
        />
      </div>
    </Card>
  );
}
