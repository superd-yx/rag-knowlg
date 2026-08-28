'use client';
import React, { useState } from 'react';
import { Button, Checkbox, Dropdown, Input, Modal } from 'antd';
import {
  PlusOutlined, EditOutlined, DeleteOutlined, MessageOutlined, PushpinOutlined,
  MoreOutlined, SearchOutlined, AppstoreOutlined,
} from '@ant-design/icons';
import { ChatSession } from '@/types';
import { CHAT_THEME } from './theme';
import { groupSessionsByBucket, formatSessionTime } from './sessionGroups';

export interface SessionListProps {
  sessions: ChatSession[];
  activeSessionId: string | null;
  renamingId: string | null;
  renameValue: string;
  pinnedSessionIds: string[];
  onTogglePin: (id: string) => void;
  onSelect: (id: string) => void;
  onDelete: (id: string) => void;
  onRename: (session: ChatSession) => void;
  onNewSession: () => void;
  onRenameValueChange: (v: string) => void;
  onRenameSubmit: (id: string) => void;
}

/**
 * 会话列表组件（左侧栏）
 *
 * 功能：
 * - 360→300px 浅灰面板；新建会话按钮灰底黑字，hover 浅蓝底蓝字
 * - 搜索框：标题模糊过滤，保留原分组结构
 * - 时间分组：置顶 / 今天 / 昨天 / 7天内 / 更早（置顶由 chat/page.tsx 持久化）
 * - 条目 hover 浮现「⋯」菜单：重命名 / 置顶此会话 / 批量管理 / 删除此对话
 * - 批量管理模式：复选框多选 + 底部操作栏（全选 / 退出 / 删除所选）
 * - 两行条目 + 选中态主色条
 */
export default function SessionList({
  sessions,
  activeSessionId,
  renamingId,
  renameValue,
  pinnedSessionIds,
  onTogglePin,
  onSelect,
  onDelete,
  onRename,
  onNewSession,
  onRenameValueChange,
  onRenameSubmit,
}: SessionListProps) {
  const [keyword, setKeyword] = useState('');
  const [manageMode, setManageMode] = useState(false);
  const [selectedIds, setSelectedIds] = useState<string[]>([]);

  const filteredSessions = keyword.trim()
    ? sessions.filter((s) => (s.title || '').toLowerCase().includes(keyword.trim().toLowerCase()))
    : sessions;
  const groups = groupSessionsByBucket(filteredSessions, pinnedSessionIds);
  const displayedIds = groups.flatMap((g) => g.items.map((i) => i.id));
  const allSelected = displayedIds.length > 0 && selectedIds.length === displayedIds.length;

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handleToggleAll = () => {
    setSelectedIds(allSelected ? [] : displayedIds);
  };

  const handleDeleteSelected = () => {
    if (selectedIds.length === 0) return;
    Modal.confirm({
      title: `确定删除选中的 ${selectedIds.length} 个对话？`,
      content: '删除后将无法恢复这些会话的全部消息',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: () => {
        selectedIds.forEach((id) => onDelete(id));
        setSelectedIds([]);
        setManageMode(false);
      },
    });
  };

  const handleDeleteOne = (item: ChatSession) => {
    Modal.confirm({
      title: '确定删除此对话？',
      content: '删除后将无法恢复该会话的全部消息',
      okText: '删除',
      okButtonProps: { danger: true },
      cancelText: '取消',
      onOk: () => onDelete(item.id),
    });
  };

  return (
    <div
      style={{
        width: CHAT_THEME.sidebarWidth,
        flexShrink: 0,
        height: '100%',
        background: CHAT_THEME.sidebarBg,
        borderRight: `1px solid ${CHAT_THEME.sidebarBorder}`,
        display: 'flex',
        flexDirection: 'column',
        overflow: 'hidden',
      }}
    >
      {/* 新建会话（侧栏顶部） */}
      <div style={{ padding: '16px 16px 12px' }}>
        <Button
          className="chat-new-session-btn"
          block
          icon={<PlusOutlined />}
          onClick={onNewSession}
          style={{ height: 40, borderRadius: 8, fontWeight: 500 }}
        >
          新建会话
        </Button>
      </div>

      {/* 会话历史统计（新建按钮下方） */}
      <div style={{ padding: '0 16px 10px', display: 'flex', alignItems: 'baseline', gap: 8 }}>
        <span style={{ fontSize: 16, fontWeight: 600, color: CHAT_THEME.textPrimary }}>会话历史</span>
        <span style={{ fontSize: 12, color: CHAT_THEME.textTertiary }}>共 {sessions.length} 条</span>
      </div>

      {/* 搜索框 */}
      <div style={{ padding: '0 16px 8px' }}>
        <Input
          allowClear
          prefix={<SearchOutlined style={{ color: CHAT_THEME.textTertiary }} />}
          placeholder="搜索会话…"
          value={keyword}
          onChange={(e) => setKeyword(e.target.value)}
          style={{ height: 34, borderRadius: 8, background: 'var(--bg-surface, #FFFFFF)', fontSize: 13 }}
        />
      </div>

      {/* 会话分组列表 */}
      <div style={{ flex: 1, overflow: 'auto', overscrollBehavior: 'contain', padding: '0 8px 16px' }}>
        {groups.length === 0 ? (
          <div style={{ padding: '48px 16px', textAlign: 'center' }}>
            <MessageOutlined style={{ fontSize: 28, color: 'var(--border-strong, #D1CFC8)' }} />
            <div style={{ marginTop: 8, fontSize: 12, color: CHAT_THEME.textTertiary }}>
              {keyword.trim() ? '未找到匹配会话' : '暂无会话，点击上方新建'}
            </div>
          </div>
        ) : (
          groups.map((group) => (
            <section key={group.bucket}>
              <div
                style={{
                  padding: '10px 12px 6px',
                  fontSize: 11,
                  fontWeight: 600,
                  color: CHAT_THEME.textTertiary,
                  letterSpacing: 0.3,
                  display: 'flex',
                  alignItems: 'center',
                  gap: 4,
                }}
              >
                {group.bucket === '置顶' && <PushpinOutlined style={{ fontSize: 10 }} />}
                {group.bucket}
              </div>
              {group.items.map((item) => {
                const active = activeSessionId === item.id;
                const renaming = renamingId === item.id;
                const selected = selectedIds.includes(item.id);
                const isPinned = pinnedSessionIds.includes(item.id);
                return (
                  <div
                    key={item.id}
                    className="chat-session-item"
                    data-active={active || undefined}
                    data-selected={selected || undefined}
                    onClick={() => {
                      if (manageMode) {
                        toggleSelect(item.id);
                        return;
                      }
                      if (!renaming) onSelect(item.id);
                    }}
                    style={{
                      cursor: 'pointer',
                      padding: '10px 12px',
                      marginBottom: 6,
                      border: `1px solid ${selected || active ? CHAT_THEME.primaryBorder : CHAT_THEME.sidebarBorder}`,
                      borderLeft: active ? `3px solid ${CHAT_THEME.primary}` : '3px solid transparent',
                      borderRadius: 8,
                      position: 'relative',
                      transition: 'background 0.15s ease, border-color 0.15s ease',
                    }}
                  >
                    {renaming ? (
                      <Input
                        size="small"
                        value={renameValue}
                        onChange={(e) => onRenameValueChange(e.target.value)}
                        onPressEnter={() => onRenameSubmit(item.id)}
                        onBlur={() => onRenameSubmit(item.id)}
                        onClick={(e) => e.stopPropagation()}
                        autoFocus
                        style={{ borderRadius: 6 }}
                      />
                    ) : manageMode ? (
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <Checkbox
                          checked={selected}
                          onClick={(e) => e.stopPropagation()}
                          onChange={() => toggleSelect(item.id)}
                        />
                        <div style={{ flex: 1, minWidth: 0 }}>
                          <div
                            title={item.title || '新对话'}
                            style={{
                              fontSize: 14,
                              fontWeight: 500,
                              color: CHAT_THEME.textPrimary,
                              whiteSpace: 'nowrap',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                          >
                            {item.title || '新对话'}
                          </div>
                          <div style={{ marginTop: 2, fontSize: 12, color: CHAT_THEME.textSecondary }}>
                            {item.message_count ?? 0} 条 · {formatSessionTime(item.updated_at)}
                          </div>
                        </div>
                      </div>
                    ) : (
                      <>
                        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                          <span
                            title={item.title || '新对话'}
                            style={{
                              flex: 1,
                              minWidth: 0,
                              fontSize: 14,
                              fontWeight: 500,
                              color: active ? 'var(--accent-primary, #2D3B5E)' : CHAT_THEME.textPrimary,
                              whiteSpace: 'nowrap',
                              overflow: 'hidden',
                              textOverflow: 'ellipsis',
                            }}
                          >
                            {item.title || '新对话'}
                          </span>
                          {isPinned && <PushpinOutlined style={{ fontSize: 11, color: CHAT_THEME.primary }} />}
                          <div className="chat-session-actions">
                            <Dropdown
                              trigger={['click']}
                              placement="bottomRight"
                              menu={{
                                items: [
                                  { key: 'rename', icon: <EditOutlined />, label: '重命名' },
                                  {
                                    key: 'pin',
                                    icon: <PushpinOutlined />,
                                    label: isPinned ? '取消置顶' : '置顶此会话',
                                  },
                                  { key: 'manage', icon: <AppstoreOutlined />, label: '批量管理' },
                                  { type: 'divider' },
                                  { key: 'delete', icon: <DeleteOutlined />, label: '删除此对话', danger: true },
                                ],
                                onClick: ({ key, domEvent }) => {
                                  domEvent.stopPropagation();
                                  if (key === 'rename') onRename(item);
                                  else if (key === 'pin') onTogglePin(item.id);
                                  else if (key === 'manage') setManageMode(true);
                                  else if (key === 'delete') handleDeleteOne(item);
                                },
                              }}
                            >
                              <Button
                                type="text"
                                size="small"
                                icon={<MoreOutlined />}
                                aria-label="更多操作"
                                style={{ color: CHAT_THEME.textSecondary, borderRadius: 6 }}
                                onClick={(e) => e.stopPropagation()}
                              />
                            </Dropdown>
                          </div>
                        </div>
                        <div
                          style={{
                            marginTop: 2,
                            fontSize: 12,
                            color: CHAT_THEME.textSecondary,
                            display: 'flex',
                            alignItems: 'center',
                            gap: 6,
                          }}
                        >
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                            <MessageOutlined style={{ fontSize: 11 }} />
                            {item.message_count ?? 0} 条
                          </span>
                          <span>·</span>
                          <span>{formatSessionTime(item.updated_at)}</span>
                        </div>
                      </>
                    )}
                  </div>
                );
              })}
            </section>
          ))
        )}
      </div>

      {/* 批量管理底部操作栏 */}
      {manageMode && (
        <div
          style={{
            height: 52,
            flexShrink: 0,
            background: 'var(--bg-elevated, #FFFFFF)',
            borderTop: `1px solid ${CHAT_THEME.sidebarBorder}`,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '0 12px',
            gap: 8,
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
            <Checkbox checked={allSelected} onChange={handleToggleAll} style={{ fontSize: 12 }}>
              全选
            </Checkbox>
            <span style={{ fontSize: 12, color: CHAT_THEME.textSecondary, whiteSpace: 'nowrap' }}>
              已选 {selectedIds.length} 项
            </span>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button size="small" onClick={() => { setManageMode(false); setSelectedIds([]); }}>
              退出管理
            </Button>
            <Button
              size="small"
              danger
              type="primary"
              disabled={selectedIds.length === 0}
              onClick={handleDeleteSelected}
            >
              删除所选
            </Button>
          </div>
        </div>
      )}

      {/* 条目背景 / hover 显隐操作 / 新建按钮样式 */}
      <style>{`
        .chat-session-item {
          background: var(--bg-surface, #FFFFFF);
        }
        .chat-session-item:hover {
          background: ${CHAT_THEME.surfaceHover};
        }
        .chat-session-item[data-active='true'],
        .chat-session-item[data-active='true']:hover {
          background: ${CHAT_THEME.primaryWeak};
        }
        .chat-session-item[data-selected='true'],
        .chat-session-item[data-selected='true']:hover {
          background: ${CHAT_THEME.primaryWeak};
        }
        .chat-session-item .chat-session-actions {
          opacity: 0;
          visibility: hidden;
          transition: opacity 0.15s ease, visibility 0.15s ease;
        }
        .chat-session-item:hover .chat-session-actions,
        .chat-session-item:focus-within .chat-session-actions {
          opacity: 1;
          visibility: visible;
        }
        .chat-new-session-btn {
          background: var(--accent-primary-soft, #E8EAF0) !important;
          border-color: var(--accent-primary-border, #C5CAD8) !important;
          color: var(--accent-primary, #2D3B5E) !important;
          transition: background 0.15s ease, color 0.15s ease, border-color 0.15s ease;
        }
        .chat-new-session-btn:hover,
        .chat-new-session-btn:focus-visible {
          background: var(--accent-primary, #2D3B5E) !important;
          border-color: var(--accent-primary, #2D3B5E) !important;
          color: var(--accent-on-primary, #FFFFFF) !important;
        }
        .chat-new-session-btn:active {
          background: var(--accent-primary, #2D3B5E) !important;
          border-color: var(--accent-primary, #2D3B5E) !important;
          color: var(--accent-on-primary, #FFFFFF) !important;
          opacity: 0.85;
        }
      `}</style>
    </div>
  );
}
