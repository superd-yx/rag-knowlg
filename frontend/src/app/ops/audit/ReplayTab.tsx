'use client';
import React, { useEffect, useState, useCallback, memo } from 'react';
import {
  Card, Row, Col, Tabs, Table, Button, Select, DatePicker, Timeline, Tag, Drawer, Empty, message,
  Descriptions, Typography, Slider, Space, Tooltip,
} from 'antd';
import {
  ReloadOutlined, SearchOutlined, ClockCircleOutlined,
  StepBackwardOutlined, CaretRightOutlined, PauseOutlined, StepForwardOutlined,
} from '@ant-design/icons';
import dayjs from 'dayjs';
import { fmtTime } from '@/lib/time';
import { opsApi } from '@/services/api';

const { RangePicker } = DatePicker;
const { Text, Paragraph } = Typography;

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
  before_value?: any;
  after_value?: any;
}

// Task 3.2: before/after JSON diff 高亮组件（逐 key 比较）
// + (新增, 绿色) / - (删除, 红色删除线) / * (修改, 橙色) / 未变化(灰色)
const DiffView = memo(function DiffView({ before, after }: { before?: any; after?: any }) {
  if (!before && !after) {
    return <Empty description="无 diff 数据（POST 创建或 GET 查询不记录 diff）" image={Empty.PRESENTED_IMAGE_SIMPLE} />;
  }

  const toObj = (v: any): Record<string, any> => {
    if (v && typeof v === 'object' && !Array.isArray(v)) return v as Record<string, any>;
    return {};
  };
  const beforeObj = toObj(before);
  const afterObj = toObj(after);
  const allKeys = Array.from(new Set([...Object.keys(beforeObj), ...Object.keys(afterObj)]));

  if (allKeys.length === 0) {
    return (
      <Paragraph type="secondary" style={{ fontSize: 12 }}>
        before: {JSON.stringify(before)} | after: {JSON.stringify(after)}
      </Paragraph>
    );
  }

  return (
    <div style={{ background: '#fafafa', padding: 12, borderRadius: 4, fontFamily: 'monospace' }}>
      {allKeys.map((key) => {
        const inBefore = key in beforeObj;
        const inAfter = key in afterObj;
        const bVal = JSON.stringify(beforeObj[key]);
        const aVal = JSON.stringify(afterObj[key]);

        if (inBefore && !inAfter) {
          return (
            <div key={key} style={{ fontSize: 12, lineHeight: '20px' }}>
              <span style={{ color: '#f5222d', fontWeight: 'bold' }}>- </span>
              <span style={{ color: '#999' }}>{key}: </span>
              <span style={{ color: '#f5222d', textDecoration: 'line-through' }}>{bVal}</span>
            </div>
          );
        }
        if (!inBefore && inAfter) {
          return (
            <div key={key} style={{ fontSize: 12, lineHeight: '20px' }}>
              <span style={{ color: '#52c41a', fontWeight: 'bold' }}>+ </span>
              <span style={{ color: '#999' }}>{key}: </span>
              <span style={{ color: '#52c41a' }}>{aVal}</span>
            </div>
          );
        }
        if (bVal !== aVal) {
          return (
            <div key={key} style={{ fontSize: 12, lineHeight: '20px' }}>
              <span style={{ color: '#faad14', fontWeight: 'bold' }}>* </span>
              <span style={{ color: '#999' }}>{key}: </span>
              <span style={{ color: '#f5222d', textDecoration: 'line-through' }}>{bVal}</span>
              <span style={{ margin: '0 4px', color: '#999' }}>→</span>
              <span style={{ color: '#52c41a' }}>{aVal}</span>
            </div>
          );
        }
        return (
          <div key={key} style={{ fontSize: 12, lineHeight: '20px', color: '#bbb' }}>
            <span>  </span>
            <span>{key}: {bVal}</span>
          </div>
        );
      })}
    </div>
  );
});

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

  // 播放控制：当前高亮索引 / 是否播放 / 播放速度（每秒步数）
  const [playIndex, setPlayIndex] = useState(-1);
  const [isPlaying, setIsPlaying] = useState(false);
  const [playSpeed, setPlaySpeed] = useState(1);

  const fetchUsers = useCallback(async () => {
    try {
      const res = await opsApi.getReplayActiveUsers({ limit: 200 });
      setUsers(res.data.data.items || []);
    } catch {
      // 静默
    }
  }, []);

  const fetchSessions = useCallback(async () => {
    setSessionsLoading(true);
    try {
      // 默认时间范围：最近 30 天
      const range = timeRange || [dayjs().subtract(30, 'day'), dayjs()] as [dayjs.Dayjs, dayjs.Dayjs];
      const params: any = {
        start_time: range[0].toISOString(),
        end_time: range[1].toISOString(),
      };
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
      // 进入会话 Tab 时，默认填充最近 30 天时间范围
      if (!timeRange) {
        setTimeRange([dayjs().subtract(30, 'day'), dayjs()]);
      }
      fetchSessions();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode]);

  // 新数据加载时重置播放位置
  useEffect(() => {
    setPlayIndex(-1);
    setIsPlaying(false);
  }, [replayItems]);

  // 播放推进：按速度每秒前进一步，到末尾自动停止
  useEffect(() => {
    if (!isPlaying || replayItems.length === 0) return;
    const id = setInterval(() => {
      setPlayIndex((prev) => {
        const next = prev + 1;
        if (next >= replayItems.length) {
          setIsPlaying(false);
          return replayItems.length - 1;
        }
        return next;
      });
    }, Math.max(200, Math.round(1000 / playSpeed)));
    return () => clearInterval(id);
  }, [isPlaying, playSpeed, replayItems]);

  const togglePlay = () => {
    if (replayItems.length === 0) {
      message.warning('请先查询回放数据');
      return;
    }
    if (!isPlaying) {
      // 从末尾继续时回到起点
      if (playIndex >= replayItems.length - 1) setPlayIndex(-1);
      setIsPlaying(true);
    } else {
      setIsPlaying(false);
    }
  };

  const stepPlay = (dir: 1 | -1) => {
    setIsPlaying(false);
    setPlayIndex((prev) => {
      const next = prev + dir;
      if (next < 0) return replayItems.length > 0 ? 0 : -1;
      if (next >= replayItems.length) return replayItems.length - 1;
      return next;
    });
  };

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

  const onQueryRecent = async () => {
    setLoading(true);
    setSelectedSession(null);
    try {
      const params: any = { limit: 500 };
      if (timeRange) {
        params.start_time = timeRange[0].toISOString();
        params.end_time = timeRange[1].toISOString();
      }
      const res = await opsApi.getReplayRecent(params);
      setReplayItems(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载最近操作失败');
    } finally {
      setLoading(false);
    }
  };

  const onQueryBySession = async (session: any) => {
    setSelectedSession(session);
    setLoading(true);
    try {
      const params: any = {
        ip: session.ip_address,
        user_agent: session.user_agent,
      };
      if (session.first_op) params.start_time = session.first_op;
      if (session.last_op) params.end_time = session.last_op;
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
      time: fmtTime(i.created_at, 'HH:mm:ss'),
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
                          placeholder="选择用户（最近 30 天有操作）"
                          style={{ width: '100%' }}
                          optionFilterProp="label"
                          options={users.map((u) => ({
                            label: `${u.display_name || u.username || u.user_id?.slice(0, 8)}（${u.op_count || 0} 次）`,
                            value: u.user_id,
                          }))}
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
                      <Button type="primary" icon={<SearchOutlined />} onClick={onQueryByUser} loading={loading} block style={{ marginBottom: 8 }}>
                        查询回放
                      </Button>
                      <Button icon={<ClockCircleOutlined />} onClick={onQueryRecent} loading={loading} block>
                        最近操作（500 条）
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
                        rowKey={(r) => `${r.ip_address}_${r.user_agent}`.slice(0, 64)}
                        dataSource={sessions}
                        loading={sessionsLoading}
                        pagination={{ pageSize: 10, size: 'small', showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`, pageSizeOptions: ['10', '20', '50'] }}
                        onRow={(r) => ({ onClick: () => onQueryBySession(r), style: { cursor: 'pointer' } })}
                        columns={[
                          { title: 'IP', dataIndex: 'ip_address', key: 'ip_address', width: 110 },
                          { title: '操作数', dataIndex: 'op_count', key: 'op_count', width: 60 },
                          { title: '用户数', dataIndex: 'user_count', key: 'user_count', width: 60 },
                          {
                            title: '起止时间',
                            key: 'time',
                            render: (_, r) => (
                              <span style={{ fontSize: 11 }}>
                                {r.first_op ? fmtTime(r.first_op, 'MM-DD HH:mm') : '-'} ~ {r.last_op ? fmtTime(r.last_op, 'HH:mm') : '-'}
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
                当前会话：{selectedSession.ip_address}（{selectedSession.op_count || 0} 操作，{selectedSession.user_count || 0} 用户）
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

                {/* 播放控制条：⏮ ▶/⏸ ⏭ + 速度 + 进度条（对齐设计稿 .replay-control） */}
                <div className="replay-control" style={{ marginBottom: 16 }}>
                  <Space size="small">
                    <Tooltip title="上一步">
                      <Button
                        size="small" icon={<StepBackwardOutlined />}
                        onClick={() => stepPlay(-1)}
                        disabled={replayItems.length === 0}
                        aria-label="上一步"
                      />
                    </Tooltip>
                    <Tooltip title={isPlaying ? '暂停' : '播放'}>
                      <Button
                        size="small" type="primary"
                        icon={isPlaying ? <PauseOutlined /> : <CaretRightOutlined />}
                        onClick={togglePlay}
                        disabled={replayItems.length === 0}
                        aria-label={isPlaying ? '暂停' : '播放'}
                      />
                    </Tooltip>
                    <Tooltip title="下一步">
                      <Button
                        size="small" icon={<StepForwardOutlined />}
                        onClick={() => stepPlay(1)}
                        disabled={replayItems.length === 0}
                        aria-label="下一步"
                      />
                    </Tooltip>
                  </Space>
                  <Select
                    className="replay-speed"
                    size="small"
                    bordered={false}
                    style={{ width: 70 }}
                    value={playSpeed}
                    onChange={setPlaySpeed}
                    options={[
                      { label: '1x', value: 1 },
                      { label: '2x', value: 2 },
                      { label: '4x', value: 4 },
                    ]}
                    aria-label="播放速度"
                  />
                  <div className="replay-progress" style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                    <Slider
                      style={{ margin: '0 4px', flex: 1 }}
                      min={0}
                      max={Math.max(0, replayItems.length - 1)}
                      value={Math.max(0, playIndex)}
                      onChange={(v) => { setIsPlaying(false); setPlayIndex(v); }}
                      tooltip={{ formatter: (v) => `${v + 1} / ${replayItems.length}` }}
                      aria-label="回放进度"
                    />
                    <Text type="secondary" className="replay-time" style={{ width: 150, textAlign: 'right' }}>
                      第 {Math.max(0, playIndex) + 1} / {replayItems.length} 条
                      {playIndex >= 0 && replayItems[playIndex] ? ` · ${fmtTime(replayItems[playIndex].created_at, 'HH:mm:ss')}` : ''}
                    </Text>
                  </div>
                </div>

                <div style={{ maxHeight: 500, overflow: 'auto' }}>
                  <Timeline
                    items={replayItems.map((item, idx) => {
                      const isActive = idx === playIndex;
                      return {
                        key: idx,
                        color: isActive ? '#1677ff' : (statusColor(item.status) === 'green' ? 'green' : statusColor(item.status) === 'red' ? 'red' : 'blue'),
                        children: (
                          <div
                            style={{
                              cursor: 'pointer', padding: 4, borderRadius: 4,
                              background: isActive ? '#e6f4ff' : undefined,
                              borderLeft: isActive ? '3px solid #1677ff' : '3px solid transparent',
                            }}
                            onClick={() => { setPlayIndex(idx); setIsPlaying(false); showDetail(item); }}
                          >
                            <span style={{ color: '#999', marginRight: 8 }}>
                              {fmtTime(item.created_at)}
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
                      };
                    })}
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
        width={640}
      >
        {currentDetail && (
          <div>
            <Descriptions column={1} size="small" bordered>
              <Descriptions.Item label="时间">{currentDetail.created_at}</Descriptions.Item>
              <Descriptions.Item label="操作"><Tag>{currentDetail.action}</Tag></Descriptions.Item>
              <Descriptions.Item label="资源类型">{currentDetail.resource_type || '-'}</Descriptions.Item>
              <Descriptions.Item label="资源 ID">{currentDetail.resource_id || '-'}</Descriptions.Item>
              <Descriptions.Item label="方法">{currentDetail.method || '-'}</Descriptions.Item>
              <Descriptions.Item label="路径">{currentDetail.path || '-'}</Descriptions.Item>
              <Descriptions.Item label="状态"><Tag color={statusColor(currentDetail.status)}>{currentDetail.status || '-'}</Tag></Descriptions.Item>
              <Descriptions.Item label="耗时">{currentDetail.duration_ms ?? '-'} ms</Descriptions.Item>
            </Descriptions>

            {/* Task 3.2: before/after diff 展示 */}
            <div style={{ marginTop: 16 }}>
              <p><strong>字段 diff（before → after）：</strong></p>
              <DiffView before={currentDetail.before_value} after={currentDetail.after_value} />
            </div>

            <div style={{ marginTop: 16 }}>
              <p><strong>before_value（JSON）：</strong></p>
              <Text copyable code style={{ display: 'block', wordBreak: 'break-all', whiteSpace: 'pre-wrap', background: '#fff1f0', padding: 8, borderRadius: 4, maxHeight: 200, overflow: 'auto' }}>
                {currentDetail.before_value ? JSON.stringify(currentDetail.before_value, null, 2) : 'null'}
              </Text>
            </div>

            <div style={{ marginTop: 16 }}>
              <p><strong>after_value（JSON）：</strong></p>
              <Text copyable code style={{ display: 'block', wordBreak: 'break-all', whiteSpace: 'pre-wrap', background: '#f6ffed', padding: 8, borderRadius: 4, maxHeight: 200, overflow: 'auto' }}>
                {currentDetail.after_value ? JSON.stringify(currentDetail.after_value, null, 2) : 'null'}
              </Text>
            </div>

            <div style={{ marginTop: 16 }}>
              <p><strong>详情（JSON）：</strong></p>
              <pre style={{ background: '#f5f5f5', padding: 12, borderRadius: 4, overflow: 'auto', maxHeight: 400 }}>
                {JSON.stringify(currentDetail.detail, null, 2)}
              </pre>
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
