'use client';
import React, { useEffect, useState, useCallback } from 'react';
import {
  Card, Row, Col, Tabs, Table, Button, Select, DatePicker, Timeline, Tag, Drawer, Empty, message,
} from 'antd';
import { ReloadOutlined, SearchOutlined } from '@ant-design/icons';
import dayjs from 'dayjs';
import { opsApi, adminApi } from '@/services/api';

const { RangePicker } = DatePicker;

const statusColor = (status?: number) => {
  if (!status) return 'default';
  if (status < 300) return 'green';
  if (status < 400) return 'blue';
  if (status < 500) return 'orange';
  return 'red';
};

interface ReplayItem {
  created_at: string;
  action: string;
  resource_type?: string;
  resource_id?: string;
  path?: string;
  method?: string;
  status?: number;
  duration_ms?: number;
  detail?: any;
}

export default function ReplayTab() {
  const [mode, setMode] = useState<'user' | 'session'>('user');
  const [users, setUsers] = useState<any[]>([]);
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);
  const [timeRange, setTimeRange] = useState<[dayjs.Dayjs, dayjs.Dayjs] | null>(null);
  const [replayItems, setReplayItems] = useState<ReplayItem[]>([]);
  const [loading, setLoading] = useState(false);

  // 会话模式
  const [sessions, setSessions] = useState<any[]>([]);
  const [sessionsLoading, setSessionsLoading] = useState(false);
  const [selectedSession, setSelectedSession] = useState<any | null>(null);
  const [detailOpen, setDetailOpen] = useState(false);
  const [currentDetail, setCurrentDetail] = useState<any>(null);

  const fetchUsers = useCallback(async () => {
    try {
      const res = await adminApi.getSimpleUsers({ limit: 500 });
      setUsers(res.data.data.items || []);
    } catch {
      // 静默
    }
  }, []);

  const fetchSessions = useCallback(async () => {
    setSessionsLoading(true);
    try {
      const params: any = {};
      if (timeRange) {
        params.start_time = timeRange[0].toISOString();
        params.end_time = timeRange[1].toISOString();
      }
      const res = await opsApi.getReplaySessions(params);
      setSessions(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载会话失败');
    } finally {
      setSessionsLoading(false);
    }
  }, [timeRange]);

  useEffect(() => {
    fetchUsers();
  }, []);

  useEffect(() => {
    if (mode === 'session') {
      fetchSessions();
    }
  }, [mode]);

  const onQueryByUser = async () => {
    if (!selectedUserId) {
      message.warning('请选择用户');
      return;
    }
    setLoading(true);
    try {
      const params: any = {};
      if (timeRange) {
        params.start_time = timeRange[0].toISOString();
        params.end_time = timeRange[1].toISOString();
      }
      const res = await opsApi.getReplayByUser(selectedUserId, params);
      setReplayItems(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载回放失败');
    } finally {
      setLoading(false);
    }
  };

  const onQueryBySession = async (session: any) => {
    setSelectedSession(session);
    setLoading(true);
    try {
      const params: any = {
        ip: session.ip,
        user_agent: session.user_agent,
      };
      if (session.start_time) params.start_time = session.start_time;
      if (session.end_time) params.end_time = session.end_time;
      const res = await opsApi.getReplayByIpUa(params);
      setReplayItems(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载回放失败');
    } finally {
      setLoading(false);
    }
  };

  const showDetail = (item: ReplayItem) => {
    setCurrentDetail(item);
    setDetailOpen(true);
  };

  // path 流转图数据
  const pathChartData = replayItems
    .filter((i) => i.path)
    .map((i, idx) => ({
      time: dayjs(i.created_at).format('HH:mm:ss'),
      path: i.path,
      index: idx,
      method: i.method || '',
    }));

  return (
    <div>
      <Row gutter={16}>
        <Col span={8}>
          <Card size="small">
            <Tabs
              activeKey={mode}
              onChange={(k) => setMode(k as 'user' | 'session')}
              size="small"
              items={[
                {
                  key: 'user',
                  label: '按用户',
                  children: (
                    <div>
                      <div style={{ marginBottom: 8 }}>
                        <Select
                          showSearch
                          placeholder="选择用户"
                          style={{ width: '100%' }}
                          optionFilterProp="label"
                          options={users.map((u) => ({ label: u.display_name || u.username, value: u.id }))}
                          onChange={(v) => setSelectedUserId(v)}
                          value={selectedUserId}
                          allowClear
                        />
                      </div>
                      <div style={{ marginBottom: 8 }}>
                        <RangePicker
                          showTime
                          style={{ width: '100%' }}
                          value={timeRange as any}
                          onChange={(v) => setTimeRange(v as any)}
                        />
                      </div>
                      <Button type="primary" icon={<SearchOutlined />} onClick={onQueryByUser} loading={loading} block>
                        查询回放
                      </Button>
                    </div>
                  ),
                },
                {
                  key: 'session',
                  label: '按会话',
                  children: (
                    <div>
                      <div style={{ marginBottom: 8 }}>
                        <RangePicker
                          showTime
                          style={{ width: '100%' }}
                          value={timeRange as any}
                          onChange={(v) => { setTimeRange(v as any); setTimeout(fetchSessions, 0); }}
                        />
                      </div>
                      <Button icon={<ReloadOutlined />} onClick={fetchSessions} loading={sessionsLoading} block style={{ marginBottom: 8 }}>
                        刷新会话
                      </Button>
                      <Table
                        size="small"
                        rowKey={(r) => `${r.ip}_${r.user_agent}`.slice(0, 64)}
                        dataSource={sessions}
                        loading={sessionsLoading}
                        pagination={{ pageSize: 10, size: 'small' }}
                        onRow={(r) => ({ onClick: () => onQueryBySession(r), style: { cursor: 'pointer' } })}
                        columns={[
                          { title: 'IP', dataIndex: 'ip', key: 'ip', width: 110 },
                          { title: '操作数', dataIndex: 'count', key: 'count', width: 60 },
                          {
                            title: '起止时间',
                            key: 'time',
                            render: (_, r) => (
                              <span style={{ fontSize: 11 }}>
                                {r.start_time ? dayjs(r.start_time).format('MM-DD HH:mm') : '-'} ~ {r.end_time ? dayjs(r.end_time).format('HH:mm') : '-'}
                              </span>
                            ),
                          },
                        ]}
                      />
                    </div>
                  ),
                },
              ]}
            />
            {selectedSession && mode === 'session' && (
              <div style={{ marginTop: 8, padding: 8, background: '#f5f5f5', fontSize: 12 }}>
                当前会话：{selectedSession.ip}（{selectedSession.count || 0} 操作）
                <br />UA：{selectedSession.user_agent?.slice(0, 60) || '-'}
              </div>
            )}
          </Card>
        </Col>
        <Col span={16}>
          <Card
            title="操作时间轴"
            size="small"
            extra={replayItems.length > 0 ? <Tag>{replayItems.length} 条操作</Tag> : null}
          >
            {replayItems.length === 0 ? (
              <Empty description="请选择用户或会话后查询" />
            ) : (
              <>
                <div style={{ maxHeight: 200, overflow: 'auto', marginBottom: 16, padding: 8, background: '#fafafa' }}>
                  <strong>操作路径流转：</strong>
                  <div style={{ marginTop: 8 }}>
                    {pathChartData.slice(0, 50).map((p, idx) => (
                      <Tag key={idx} style={{ marginBottom: 4 }}>
                        <span style={{ color: '#999', fontSize: 11 }}>{p.time}</span>
                        <span style={{ marginLeft: 6 }}>{p.method}</span>
                        <span style={{ marginLeft: 4, color: '#1890ff' }}>{p.path}</span>
                      </Tag>
                    ))}
                  </div>
                </div>
                <div style={{ maxHeight: 500, overflow: 'auto' }}>
                  <Timeline
                    items={replayItems.map((item, idx) => ({
                      key: idx,
                      color: statusColor(item.status) === 'green' ? 'green' : statusColor(item.status) === 'red' ? 'red' : 'blue',
                      children: (
                        <div
                          style={{ cursor: 'pointer', padding: 4 }}
                          onClick={() => showDetail(item)}
                        >
                          <span style={{ color: '#999', marginRight: 8 }}>
                            {dayjs(item.created_at).format('YYYY-MM-DD HH:mm:ss')}
                          </span>
                          <Tag style={{ marginRight: 4 }}>{item.action}</Tag>
                          {item.resource_type && <Tag color="blue">{item.resource_type}</Tag>}
                          <Tag color={statusColor(item.status)}>{item.status || '-'}</Tag>
                          {item.duration_ms != null && (
                            <span style={{ color: '#999', marginLeft: 8, fontSize: 12 }}>{item.duration_ms}ms</span>
                          )}
                          <div style={{ color: '#666', fontSize: 12, marginTop: 2 }}>
                            {item.method} {item.path}
                          </div>
                        </div>
                      ),
                    }))}
                  />
                </div>
              </>
            )}
          </Card>
        </Col>
      </Row>

      <Drawer
        title="操作详情"
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        width={560}
      >
        {currentDetail && (
          <div>
            <p><strong>时间：</strong>{currentDetail.created_at}</p>
            <p><strong>操作：</strong><Tag>{currentDetail.action}</Tag></p>
            <p><strong>资源类型：</strong>{currentDetail.resource_type || '-'}</p>
            <p><strong>资源 ID：</strong>{currentDetail.resource_id || '-'}</p>
            <p><strong>方法：</strong>{currentDetail.method || '-'}</p>
            <p><strong>路径：</strong>{currentDetail.path || '-'}</p>
            <p><strong>状态：</strong><Tag color={statusColor(currentDetail.status)}>{currentDetail.status || '-'}</Tag></p>
            <p><strong>耗时：</strong>{currentDetail.duration_ms ?? '-'} ms</p>
            <p><strong>详情（JSON）：</strong></p>
            <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 400 }}>
              {JSON.stringify(currentDetail.detail, null, 2)}
            </pre>
          </div>
        )}
      </Drawer>
    </div>
  );
}
