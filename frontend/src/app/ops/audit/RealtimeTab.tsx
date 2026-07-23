'use client';
import React, { useEffect, useRef, useState, useCallback } from 'react';
import { Card, Row, Col, Button, Input, Tag, Badge, message, notification } from 'antd';
import { PauseCircleOutlined, PlayCircleOutlined, ClearOutlined } from '@ant-design/icons';
import { subscribeSSE } from '@/services/sse';

const API_BASE = process.env.NEXT_PUBLIC_API_URL || '';
const MAX_EVENTS = 200;

interface AuditEvent {
  id: string;
  user_id?: string;
  action: string;
  resource_type?: string;
  ip_address?: string;
  status?: number;
  duration_ms?: number;
  path?: string;
  method?: string;
  created_at?: string;
  _new?: boolean; // 标记新事件用于高亮
}

interface AlertEvent {
  id: string;
  rule_name?: string;
  severity: 'critical' | 'warning' | 'info';
  title: string;
  description?: string;
  created_at?: string;
}

const severityColor = (s?: string) => {
  if (s === 'critical') return 'red';
  if (s === 'warning') return 'orange';
  return 'blue';
};

const statusColor = (status?: number) => {
  if (!status) return 'default';
  if (status < 300) return 'green';
  if (status < 400) return 'blue';
  if (status < 500) return 'orange';
  return 'red';
};

export default function RealtimeTab() {
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [alerts, setAlerts] = useState<AlertEvent[]>([]);
  const [connectionStatus, setConnectionStatus] = useState<'connected' | 'disconnected' | 'error'>('disconnected');
  const [paused, setPaused] = useState(false);
  const [filter, setFilter] = useState('');
  const pausedRef = useRef(false);
  const filterRef = useRef('');

  // 同步 ref
  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);
  useEffect(() => {
    filterRef.current = filter;
  }, [filter]);

  // 添加事件（受暂停和过滤控制）
  const addEvent = useCallback((ev: AuditEvent) => {
    if (pausedRef.current) return;
    if (filterRef.current) {
      const f = filterRef.current.toLowerCase();
      const text = `${ev.action} ${ev.resource_type || ''} ${ev.ip_address || ''} ${ev.path || ''} ${ev.user_id || ''}`.toLowerCase();
      if (!text.includes(f)) return;
    }
    setEvents((prev) => {
      const next = [{ ...ev, _new: true }, ...prev];
      return next.slice(0, MAX_EVENTS);
    });
    // 3 秒后移除高亮
    setTimeout(() => {
      setEvents((prev) => prev.map((e) => (e.id === ev.id ? { ...e, _new: false } : e)));
    }, 3000);
  }, []);

  const addAlert = useCallback((al: AlertEvent) => {
    setAlerts((prev) => [al, ...prev].slice(0, 50));
    notification.error({
      message: al.title,
      description: al.description || al.rule_name || '',
      duration: 8,
    });
  }, []);

  useEffect(() => {
    const token = localStorage.getItem('access_token');
    if (!token) {
      message.error('未登录，无法订阅实时事件');
      return;
    }

    // 订阅审计事件流
    const unsubscribeAudit = subscribeSSE(
      `${API_BASE}/api/v1/ops/audit/stream`,
      token,
      (e) => {
        try {
          const data = JSON.parse(e.data);
          if (e.event === 'hello') {
            setConnectionStatus('connected');
          } else if (e.event === 'history' || e.event === 'audit') {
            addEvent({
              id: data.id || Math.random().toString(36),
              user_id: data.user_id,
              action: data.action,
              resource_type: data.resource_type,
              ip_address: data.ip_address,
              status: data.status,
              duration_ms: data.duration_ms,
              path: data.path,
              method: data.method,
              created_at: data.created_at,
            });
          }
        } catch {
          // 解析失败忽略
        }
      },
      (status, err) => {
        if (status === 'error') {
          setConnectionStatus('error');
        } else if (status === 'disconnected') {
          setConnectionStatus('disconnected');
        } else if (status === 'connected') {
          // hello 事件会设置 connected，这里不重复设置避免覆盖
        }
      },
    );

    // 订阅异常告警流
    const unsubscribeAlert = subscribeSSE(
      `${API_BASE}/api/v1/ops/audit/alerts/stream`,
      token,
      (e) => {
        try {
          const data = JSON.parse(e.data);
          if (e.event === 'alert') {
            addAlert({
              id: data.id || Math.random().toString(36),
              rule_name: data.rule_name,
              severity: data.severity || 'warning',
              title: data.title || '异常告警',
              description: data.description,
              created_at: data.created_at,
            });
          }
        } catch {
          // 忽略
        }
      },
    );

    return () => {
      unsubscribeAudit();
      unsubscribeAlert();
    };
  }, [addEvent, addAlert]);

  // 统计
  const lastMinuteCount = events.filter((e) => {
    if (!e.created_at) return false;
    return Date.now() - new Date(e.created_at).getTime() < 60000;
  }).length;
  const lastMinuteFailed = events.filter((e) => {
    if (!e.created_at) return false;
    if (Date.now() - new Date(e.created_at).getTime() >= 60000) return false;
    return (e.status || 0) >= 400;
  }).length;
  const pendingAlerts = alerts.length;

  const connectionBadge = (
    <Badge
      status={connectionStatus === 'connected' ? 'success' : connectionStatus === 'error' ? 'error' : 'warning'}
      text={connectionStatus === 'connected' ? '已连接' : connectionStatus === 'error' ? '连接错误' : '已断开'}
    />
  );

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}><Card><Card.Meta title="最近 1 分钟操作" description={<span style={{ fontSize: 24, fontWeight: 600 }}>{lastMinuteCount}</span>} /></Card></Col>
        <Col span={6}><Card><Card.Meta title="最近 1 分钟失败" description={<span style={{ fontSize: 24, fontWeight: 600, color: lastMinuteFailed > 0 ? '#ff4d4f' : undefined }}>{lastMinuteFailed}</span>} /></Card></Col>
        <Col span={6}><Card><Card.Meta title="待处理告警" description={<span style={{ fontSize: 24, fontWeight: 600, color: pendingAlerts > 0 ? '#fa8c16' : undefined }}>{pendingAlerts}</span>} /></Card></Col>
        <Col span={6}><Card><Card.Meta title="连接状态" description={connectionBadge} /></Card></Col>
      </Row>

      <Card
        title="实时审计事件流（Live Tail）"
        size="small"
        style={{ marginBottom: 16 }}
        extra={
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <Input
              placeholder="过滤关键词"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
              style={{ width: 200 }}
              allowClear
            />
            <Button
              icon={paused ? <PlayCircleOutlined /> : <PauseCircleOutlined />}
              onClick={() => setPaused(!paused)}
            >
              {paused ? '继续' : '暂停'}
            </Button>
            <Button icon={<ClearOutlined />} onClick={() => setEvents([])}>清空</Button>
          </div>
        }
      >
        <div style={{ maxHeight: 400, overflow: 'auto' }}>
          {events.length === 0 ? (
            <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>等待事件...</div>
          ) : (
            events.map((ev) => (
              <div
                key={ev.id}
                style={{
                  display: 'flex',
                  padding: '6px 12px',
                  borderBottom: '1px solid #f0f0f0',
                  fontSize: 13,
                  backgroundColor: ev._new ? '#e6f7ff' : 'transparent',
                  transition: 'background-color 0.5s',
                }}
              >
                <span style={{ width: 180, color: '#999' }}>{ev.created_at || '-'}</span>
                <span style={{ width: 100 }}>{ev.user_id ? ev.user_id.slice(0, 8) : '-'}</span>
                <span style={{ width: 100 }}><Tag>{ev.action}</Tag></span>
                <span style={{ width: 100 }}>{ev.resource_type || '-'}</span>
                <span style={{ width: 130 }}>{ev.ip_address || '-'}</span>
                <span style={{ width: 60 }}><Tag color={statusColor(ev.status)}>{ev.status || '-'}</Tag></span>
                <span style={{ width: 80 }}>{ev.duration_ms != null ? `${ev.duration_ms}ms` : '-'}</span>
                <span style={{ flex: 1, color: '#666', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {ev.method} {ev.path}
                </span>
              </div>
            ))
          )}
        </div>
      </Card>

      <Card title="实时异常告警" size="small">
        {alerts.length === 0 ? (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无告警</div>
        ) : (
          alerts.map((al) => (
            <div
              key={al.id}
              style={{
                display: 'flex',
                padding: '8px 12px',
                borderBottom: '1px solid #f0f0f0',
                alignItems: 'center',
              }}
            >
              <Tag color={severityColor(al.severity)}>{al.severity}</Tag>
              <span style={{ fontWeight: 600, marginRight: 12 }}>{al.title}</span>
              <span style={{ color: '#999', flex: 1 }}>{al.description || al.rule_name}</span>
              <span style={{ color: '#999' }}>{al.created_at || ''}</span>
            </div>
          ))
        )}
      </Card>
    </div>
  );
}
