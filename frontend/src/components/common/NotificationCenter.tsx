'use client';
import React, { useState, useEffect, useCallback, useRef } from 'react';
import {
  Badge, Popover, Button, List, Typography, Empty, Spin, Tag, Space, message,
} from 'antd';
import {
  MailOutlined, InfoCircleOutlined,
} from '@ant-design/icons';
import api from '@/services/api';
import { useRouter } from 'next/navigation';

const { Text } = Typography;

const TYPE_COLORS: Record<string, string> = {
  approval_pending: 'orange',
  approval_approved: 'green',
  approval_rejected: 'red',
  approval_delegated: 'blue',
  approval_timeout_warning: 'gold',
  approval_timeout: 'volcano',
  skill_published: 'cyan',
  skill_unpublished: 'default',
  agent_published: 'geekblue',
  agent_unpublished: 'default',
  system_alert: 'red',
  system_health: 'green',
  info: 'default',
};

interface Notification {
  id: string;
  title: string;
  content: string;
  notification_type: string;
  type_label: string;
  is_read: boolean;
  request_id: string | null;
  created_at: string | null;
}

export default function NotificationCenter() {
  const [open, setOpen] = useState(false);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifications, setNotifications] = useState<Notification[]>([]);
  const [loading, setLoading] = useState(false);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const router = useRouter();

  // 按通知类型映射跳转目标；无法精确映射的类型沿用对应页面列表，其余仅标记已读
  const notifPath = (item: Notification): string | null => {
    const t = item.notification_type;
    if (t.startsWith('approval')) return '/approval';
    if (t === 'skill_published' || t === 'skill_unpublished') return '/skill-market';
    if (t === 'agent_published' || t === 'agent_unpublished') return '/agent-market';
    return t === 'system_alert' || t === 'system_health' ? '/governance' : null;
  };

  const handleClickItem = (item: Notification) => {
    const path = notifPath(item);
    if (path) {
      setOpen(false);
      router.push(path);
    }
    if (!item.is_read) handleMarkRead(item.id);
  };

  const fetchNotifications = useCallback(async () => {
    try {
      const res = await api.get('/notifications', {
        params: { page: 1, page_size: 10 },
      });
      const data = res.data?.data || res.data || {};
      setNotifications(data.items || []);
      setUnreadCount(data.unread_count || 0);
    } catch {
      // 静默失败
    }
  }, []);

  const fetchUnreadCount = useCallback(async () => {
    try {
      const res = await api.get('/notifications/unread-count');
      const data = res.data?.data || res.data || {};
      setUnreadCount(data.unread_count || 0);
    } catch {
      // 静默失败
    }
  }, []);

  useEffect(() => {
    fetchNotifications();
    // 每 30 秒轮询未读数
    pollingRef.current = setInterval(fetchUnreadCount, 30000);
    return () => {
      if (pollingRef.current) clearInterval(pollingRef.current);
    };
  }, [fetchNotifications, fetchUnreadCount]);

  const handleMarkRead = async (id: string) => {
    try {
      await api.post(`/notifications/${id}/read`);
      setNotifications((prev) =>
        prev.map((n) => (n.id === id ? { ...n, is_read: true } : n))
      );
      setUnreadCount((prev) => Math.max(0, prev - 1));
    } catch {
      message.error('标记失败');
    }
  };

  const handleMarkAllRead = async () => {
    try {
      await api.post('/notifications/read-all');
      setNotifications((prev) => prev.map((n) => ({ ...n, is_read: true })));
      setUnreadCount(0);
      message.success('已全部标记为已读');
    } catch {
      message.error('操作失败');
    }
  };

  const handleOpenChange = (visible: boolean) => {
    setOpen(visible);
    if (visible) {
      fetchNotifications();
    }
  };

  const formatTime = (dateStr: string | null) => {
    if (!dateStr) return '';
    const date = new Date(dateStr);
    const now = new Date();
    const diffMs = now.getTime() - date.getTime();
    const diffMin = Math.floor(diffMs / 60000);
    const diffHour = Math.floor(diffMs / 3600000);
    const diffDay = Math.floor(diffMs / 86400000);

    if (diffMin < 1) return '刚刚';
    if (diffMin < 60) return `${diffMin} 分钟前`;
    if (diffHour < 24) return `${diffHour} 小时前`;
    if (diffDay < 7) return `${diffDay} 天前`;
    return date.toLocaleDateString('zh-CN');
  };

  const content = (
    <div style={{ width: 380, maxHeight: 480 }}>
      <div style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'center',
        padding: '8px 0', borderBottom: '1px solid #f0f0f0', marginBottom: 8,
      }}>
        <Text strong style={{ fontSize: 16 }}>
          <MailOutlined style={{ marginRight: 8 }} />
          消息通知
        </Text>
        <Space>
          {unreadCount > 0 && (
            <Button type="link" size="small" onClick={handleMarkAllRead}>
              全部已读
            </Button>
          )}
        </Space>
      </div>
      <Spin spinning={loading}>
        {notifications.length === 0 ? (
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description="暂无通知"
            style={{ padding: '24px 0' }}
          />
        ) : (
          <List
            style={{ maxHeight: 380, overflow: 'auto' }}
            dataSource={notifications}
            renderItem={(item) => (
              <List.Item
                style={{
                  padding: '10px 12px',
                  cursor: 'pointer',
                  background: item.is_read ? 'transparent' : '#f6ffed',
                  borderLeft: item.is_read ? 'none' : '3px solid #52c41a',
                  borderRadius: 6,
                  marginBottom: 4,
                }}
                onClick={() => handleClickItem(item)}
              >
                <List.Item.Meta
                  avatar={
                    <div style={{ position: 'relative' }}>
                      {!item.is_read && (
                        <Badge dot style={{ position: 'absolute', top: -2, right: -2 }} />
                      )}
                      <InfoCircleOutlined
                        style={{
                          fontSize: 20,
                          color: item.is_read ? '#d9d9d9' : '#1890ff',
                        }}
                      />
                    </div>
                  }
                  title={
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                      <Text
                        strong={!item.is_read}
                        style={{ fontSize: 13, maxWidth: 200 }}
                        ellipsis
                      >
                        {item.title}
                      </Text>
                      <Tag
                        color={TYPE_COLORS[item.notification_type] || 'default'}
                        style={{ borderRadius: 10, fontSize: 11, margin: 0 }}
                      >
                        {item.type_label}
                      </Tag>
                    </div>
                  }
                  description={
                    <div>
                      <Text
                        type="secondary"
                        style={{ fontSize: 12, display: 'block', maxWidth: 280, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}
                      >
                        {item.content}
                      </Text>
                      <div style={{ marginTop: 4 }}>
                        <Text type="secondary" style={{ fontSize: 11 }}>
                          {formatTime(item.created_at)}
                        </Text>
                      </div>
                    </div>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Spin>
      <div style={{
        textAlign: 'center', padding: '8px 0', borderTop: '1px solid #f0f0f0', marginTop: 8,
      }}>
        <Button type="link" size="small" onClick={() => setOpen(false)}>
          查看全部通知
        </Button>
      </div>
    </div>
  );

  return (
    <Popover
      content={content}
      trigger="click"
      open={open}
      onOpenChange={handleOpenChange}
      placement="bottomRight"
      overlayStyle={{ maxWidth: 400 }}
    >
      {/* 对齐设计稿 .icon-btn：32px 透明圆角、铃铛描边图标 + 右上红色圆点徽标 */}
      <button
        className="icon-btn"
        aria-label="通知中心"
        style={{
          width: 32, height: 32, border: 'none', background: 'transparent', borderRadius: 8,
          display: 'flex', alignItems: 'center', justifyContent: 'center', cursor: 'pointer',
          color: 'var(--text-secondary, #5A5A6E)', position: 'relative', transition: 'all 120ms',
        }}
        onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)'; e.currentTarget.style.color = 'var(--text-primary, #1A1A2E)'; }}
        onMouseLeave={(e) => { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.color = 'var(--text-secondary, #5A5A6E)'; }}
      >
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><path d="M6 8a6 6 0 0 1 12 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 0 0 3.4 0"/></svg>
        {unreadCount > 0 && (
          <span style={{ position: 'absolute', top: 6, right: 6, width: 8, height: 8, borderRadius: '50%', background: 'var(--status-error, #B91C1C)', border: '2px solid var(--bg-surface, #fff)', boxSizing: 'content-box' }} />
        )}
      </button>
    </Popover>
  );
}