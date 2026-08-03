'use client';
import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { Card, Table, Button, Tag, Space, message, Modal, Input, Tabs, Steps, Spin, Typography, Select, DatePicker, Row, Col, Statistic, Badge, Popover, List, Empty } from 'antd';
import { CheckOutlined, CloseOutlined, BellOutlined, EyeOutlined, ClockCircleOutlined, CheckCircleOutlined, CloseCircleOutlined, FileSearchOutlined } from '@ant-design/icons';
import dynamic from 'next/dynamic';
import { approvalApi, analyticsApi, knowledgeApi } from '@/services/api';
import { ApprovalRequest, VersionDiff, QAPair, ApprovalNotification, ApprovalStats } from '@/types';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import ApprovalTable from '@/components/approval/ApprovalTable';
import ApproveModal, { KnowledgeItemPreview, QaDeletionPreview } from '@/components/approval/ApproveModal';
import { fmtTime } from '@/lib/time';

const FilePreview = dynamic(() => import('@/components/knowledge/FilePreview'), { ssr: false, loading: () => <Spin size="small" /> });
const { Paragraph, Text } = Typography;
const { RangePicker } = DatePicker;

export default function ApprovalPage() {
  const [pending, setPending] = useState<ApprovalRequest[]>([]);
  const [history, setHistory] = useState<ApprovalRequest[]>([]);
  const [mySubmissions, setMySubmissions] = useState<ApprovalRequest[]>([]);
  const [loading, setLoading] = useState(false);
  const [comment, setComment] = useState('');
  const [modalOpen, setModalOpen] = useState(false);
  const [currentAction, setCurrentAction] = useState<'approve' | 'reject' | null>(null);
  const [currentId, setCurrentId] = useState<string | null>(null);
  const [currentRequest, setCurrentRequest] = useState<ApprovalRequest | null>(null);
  const [approveDiffData, setApproveDiffData] = useState<VersionDiff | null>(null);
  const [approveDiffLoading, setApproveDiffLoading] = useState(false);
  const [qaPairsList, setQaPairsList] = useState<QAPair[]>([]);
  const [qaPairsLoading, setQaPairsLoading] = useState(false);
  const [itemPreview, setItemPreview] = useState<KnowledgeItemPreview | null>(null);
  const [itemLoading, setItemLoading] = useState(false);
  const [qaDeletionPreview, setQaDeletionPreview] = useState<QaDeletionPreview | null>(null);
  const [qaDeletionLoading, setQaDeletionLoading] = useState(false);
  const [previewModalOpen, setPreviewModalOpen] = useState(false);
  const [previewItem, setPreviewItem] = useState<KnowledgeItemPreview | null>(null);
  const [previewLoading, setPreviewLoading] = useState(false);
  const [activeTab, setActiveTab] = useState('pending');

  // Filters
  const [filterType, setFilterType] = useState<string | undefined>(undefined);
  const [filterKeyword, setFilterKeyword] = useState('');
  const [filterDateRange, setFilterDateRange] = useState<[any, any] | null>(null);

  // Stats
  const [stats, setStats] = useState<ApprovalStats | null>(null);
  const [statsLoading, setStatsLoading] = useState(false);

  // Notifications
  const [notifications, setNotifications] = useState<ApprovalNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [notifLoading, setNotifLoading] = useState(false);

  // History detail (read-only modal)
  const [historyDetailOpen, setHistoryDetailOpen] = useState(false);

  const filterParams = useMemo(() => ({
    request_type: filterType,
    keyword: filterKeyword || undefined,
    start_date: filterDateRange?.[0]?.format('YYYY-MM-DD'),
    end_date: filterDateRange?.[1]?.format('YYYY-MM-DD'),
  }), [filterType, filterKeyword, filterDateRange]);

  const loadData = useCallback((tab?: string) => {
    const t = tab || activeTab;
    if (t === 'pending') loadPending();
    else if (t === 'history') loadHistory();
    else if (t === 'my_submissions') loadMySubmissions();
    else if (t === 'stats') loadStats();
  }, [activeTab, filterParams]);

  useEffect(() => {
    loadPending();
    loadHistory();
    loadNotifications();
  }, []);

  useEffect(() => {
    if (activeTab === 'stats') loadStats();
    else loadData(activeTab);
  }, [filterParams, activeTab]);

  const loadPending = async () => {
    setLoading(true);
    try {
      const res = await approvalApi.listPending(filterParams);
      setPending(res.data.data.items || []);
    } catch {} finally { setLoading(false); }
  };

  const loadHistory = async () => {
    try {
      const res = await approvalApi.listHistory(filterParams);
      setHistory(res.data.data.items || []);
    } catch {}
  };

  const loadMySubmissions = async () => {
    setLoading(true);
    try {
      const res = await approvalApi.listPending({ ...filterParams, scope: 'my_submissions' });
      setMySubmissions(res.data.data.items || []);
    } catch {} finally { setLoading(false); }
  };

  const loadStats = async () => {
    setStatsLoading(true);
    try {
      const res = await approvalApi.getStats();
      setStats(res.data.data);
    } catch {} finally { setStatsLoading(false); }
  };

  const loadNotifications = async () => {
    setNotifLoading(true);
    try {
      const res = await approvalApi.listNotifications({ page_size: 20 });
      setNotifications(res.data.data.items || []);
      setUnreadCount(res.data.data.unread_count || 0);
    } catch {} finally { setNotifLoading(false); }
  };

  const handleMarkNotifRead = async (id: string) => {
    try {
      await approvalApi.markNotificationRead(id);
      loadNotifications();
    } catch {}
  };

  const handleMarkAllRead = async () => {
    try {
      await approvalApi.markAllNotificationsRead();
      loadNotifications();
    } catch {}
  };

  const loadApproveDiff = async (req: ApprovalRequest) => {
    setApproveDiffData(null);
    setApproveDiffLoading(true);
    try {
      const versionsRes = await knowledgeApi.listVersions(req.knowledge_id);
      const versionsList = versionsRes.data.data.items || [];
      if (versionsList.length >= 2) {
        const current = versionsList[0];
        const prev = versionsList[1];
        const diffRes = await knowledgeApi.getDiff(req.knowledge_id, String(prev.version), String(current.version));
        setApproveDiffData(diffRes.data.data);
      }
    } catch {} finally { setApproveDiffLoading(false); }
  };

  const loadQaPairs = async (req: ApprovalRequest) => {
    setQaPairsList([]);
    setQaPairsLoading(true);
    try {
      const res = await approvalApi.listRequestQAPairs(req.id);
      setQaPairsList(res.data.data.items || []);
    } catch {} finally { setQaPairsLoading(false); }
  };

  const loadItemPreview = async (req: ApprovalRequest) => {
    setItemPreview(null);
    setItemLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      setItemPreview(res.data.data);
    } catch {} finally { setItemLoading(false); }
  };

  const loadQaDeletionPreview = async (req: ApprovalRequest) => {
    setQaDeletionPreview(null);
    setQaDeletionLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      const data = res.data.data;
      if (data && data.request_type === 'qa_deletion') {
        setQaDeletionPreview(data);
      }
    } catch {} finally { setQaDeletionLoading(false); }
  };

  const handlePreviewFile = async (req: ApprovalRequest) => {
    setPreviewModalOpen(true);
    setPreviewItem(null);
    setQaDeletionPreview(null);
    setPreviewLoading(true);
    try {
      const res = await approvalApi.getRequestItem(req.id);
      const data = res.data.data;
      if (data && (data.request_type === 'qa_deletion' || data.request_type === 'qa_pairs')) {
        setQaDeletionPreview(data);
      } else {
        setPreviewItem(data);
      }
    } catch {} finally { setPreviewLoading(false); }
  };

  const handleAction = (record: ApprovalRequest, action: 'approve' | 'reject') => {
    setCurrentId(record.id);
    setCurrentRequest(record);
    setCurrentAction(action);
    setComment('');
    setApproveDiffData(null);
    setQaPairsList([]);
    setItemPreview(null);
    setQaDeletionPreview(null);
    setModalOpen(true);
    if (record.request_type === 'qa_pairs') {
      loadQaPairs(record);
    } else if (record.request_type === 'qa_deletion') {
      loadQaDeletionPreview(record);
    } else if (record.request_type === 'document_access') {
      // document_access: also load item preview for document content
      loadItemPreview(record);
    } else {
      loadItemPreview(record);
      loadApproveDiff(record);
    }
  };

  const handleHistoryDetail = (record: ApprovalRequest) => {
    setCurrentRequest(record);
    setCurrentAction(null);
    setHistoryDetailOpen(true);
    setApproveDiffData(null);
    setQaPairsList([]);
    setItemPreview(null);
    setQaDeletionPreview(null);
    if (record.request_type === 'qa_pairs') {
      loadQaPairs(record);
    } else if (record.request_type === 'qa_deletion') {
      loadQaDeletionPreview(record);
    } else if (record.request_type !== 'document_access') {
      loadItemPreview(record);
      loadApproveDiff(record);
    } else {
      loadItemPreview(record);
    }
  };

  const handleWithdraw = (record: ApprovalRequest) => {
    Modal.confirm({
      title: '确认撤回',
      content: `确定要撤回审批电子流 ${record.ticket_id || record.id} 吗？撤回后该审批将终止。`,
      okText: '确认撤回',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.withdraw(record.id);
          message.success('审批已撤回');
          loadPending();
          loadHistory();
          loadMySubmissions();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '撤回失败');
        }
      },
    });
  };

  const confirmAction = async () => {
    if (!currentId || !currentAction) return;
    try {
      if (currentAction === 'approve') {
        await approvalApi.approve(currentId, comment);
        message.success('审批已通过');
      } else {
        await approvalApi.reject(currentId, comment);
        message.success('审批已驳回');
      }
      try {
        analyticsApi.trackEvent({ event_type: 'approval_action', event_data: { request_id: currentId, action: currentAction } });
      } catch {}
      setModalOpen(false);
      loadPending();
      loadHistory();
      loadMySubmissions();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '操作失败');
    }
  };

  const stepsItems = useMemo(() => {
    if (!currentRequest) return [];
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) return [{ title: '审批' }];
    return ws.map((s: any) => {
      let description = '';
      const approvers = s.approvers || [];
      if (approvers.length > 0) {
        const names = approvers.map((a: any) => `${a.name}（${a.employee_no || a.id.slice(0, 8)}）`).join('、');
        description = `审批人：${names}`;
      } else if (s.role) {
        description = `按角色 ${s.role}`;
      } else if (s.type === 'auto') {
        description = '系统自动审核';
      }
      return { title: s?.name || '审批步骤', description };
    });
  }, [currentRequest]);

  const currentStepIndex = useMemo(() => {
    if (!currentRequest) return 0;
    const ws = currentRequest.workflow_steps || [];
    if (ws.length === 0) return 0;
    return Math.min(currentRequest.current_step, ws.length - 1);
  }, [currentRequest]);

  const typeOptions = [
    { label: '全部类型', value: undefined },
    { label: '知识条目', value: 'knowledge_item' },
    { label: 'QA对批量', value: 'qa_pairs' },
    { label: 'QA对删除', value: 'qa_deletion' },
    { label: '文档访问', value: 'document_access' },
    { label: '知识条目删除', value: 'knowledge_deletion' },
  ];

  const filterBar = (
    <Space wrap style={{ marginBottom: 16 }}>
      <Select
        placeholder="审批类型"
        allowClear
        style={{ width: 150 }}
        value={filterType}
        onChange={setFilterType}
        options={typeOptions}
      />
      <Input
        placeholder="搜索知识条目"
        allowClear
        style={{ width: 200 }}
        value={filterKeyword}
        onChange={(e) => setFilterKeyword(e.target.value)}
        onPressEnter={() => loadData(activeTab)}
      />
      <RangePicker
        value={filterDateRange}
        onChange={(dates) => setFilterDateRange(dates as [any, any] | null)}
      />
    </Space>
  );

  const notifContent = (
    <div style={{ width: 350, maxHeight: 400, overflow: 'auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
        <Text strong>通知</Text>
        {unreadCount > 0 && (
          <Button type="link" size="small" onClick={handleMarkAllRead}>全部已读</Button>
        )}
      </div>
      {notifLoading ? (
        <div style={{ textAlign: 'center', padding: 20 }}><Spin /></div>
      ) : notifications.length === 0 ? (
        <Empty description="暂无通知" image={Empty.PRESENTED_IMAGE_SIMPLE} />
      ) : (
        <List
          size="small"
          dataSource={notifications}
          renderItem={(n) => (
            <List.Item
              style={{ background: n.is_read ? 'transparent' : '#f0f5ff', cursor: 'pointer', padding: '8px 12px' }}
              onClick={() => !n.is_read && handleMarkNotifRead(n.id)}
            >
              <List.Item.Meta
                title={<Text style={{ fontSize: 13, fontWeight: n.is_read ? 'normal' : 'bold' }}>{n.title}</Text>}
                description={
                  <div>
                    <div style={{ fontSize: 12, color: '#666' }}>{n.content}</div>
                    <div style={{ fontSize: 11, color: '#999', marginTop: 2 }}>{fmtTime(n.created_at)}</div>
                  </div>
                }
              />
            </List.Item>
          )}
        />
      )}
    </div>
  );

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 16 }}>
        <Popover content={notifContent} trigger="click" placement="bottomRight" onOpenChange={(open) => open && loadNotifications()}>
          <Badge count={unreadCount} size="small">
            <Button shape="circle" icon={<BellOutlined />} />
          </Badge>
        </Popover>
      </div>

      <Tabs activeKey={activeTab} onChange={setActiveTab}>
        <Tabs.TabPane tab={`待审批 (${pending.length})`} key="pending">
          <Card>
            {filterBar}
            <ApprovalTable dataSource={pending} loading={loading} showActions onAction={handleAction} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab={`我的提交 (${mySubmissions.length})`} key="my_submissions">
          <Card>
            {filterBar}
            <ApprovalTable dataSource={mySubmissions} loading={loading} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="审批历史" key="history">
          <Card>
            {filterBar}
            <ApprovalTable dataSource={history} onPreview={handlePreviewFile} onWithdraw={handleWithdraw} onRowClick={handleHistoryDetail} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="统计概览" key="stats">
          <Card loading={statsLoading}>
            {stats && (
              <>
                <Row gutter={24} style={{ marginBottom: 24 }}>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="待审批"
                        value={stats.total_pending}
                        prefix={<ClockCircleOutlined style={{ color: '#1677ff' }} />}
                        valueStyle={{ color: '#1677ff' }}
                      />
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="已通过"
                        value={stats.total_approved}
                        prefix={<CheckCircleOutlined style={{ color: '#52c41a' }} />}
                        valueStyle={{ color: '#52c41a' }}
                      />
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="已驳回"
                        value={stats.total_rejected}
                        prefix={<CloseCircleOutlined style={{ color: '#ff4d4f' }} />}
                        valueStyle={{ color: '#ff4d4f' }}
                      />
                    </Card>
                  </Col>
                  <Col span={6}>
                    <Card size="small">
                      <Statistic
                        title="今日新增待审批"
                        value={stats.today_pending}
                        prefix={<FileSearchOutlined />}
                      />
                    </Card>
                  </Col>
                </Row>
                <Row gutter={24} style={{ marginBottom: 24 }}>
                  <Col span={8}>
                    <Card size="small" title="平均处理时长">
                      <Statistic value={stats.avg_processing_hours} suffix="小时" />
                    </Card>
                  </Col>
                  <Col span={16}>
                    <Card size="small" title="待审批按类型分布">
                      {Object.entries(stats.pending_by_type).length > 0 ? (
                        <Space wrap>
                          {Object.entries(stats.pending_by_type).map(([type, count]) => (
                            <Tag key={type} color="blue">
                              {type}: {count}
                            </Tag>
                          ))}
                        </Space>
                      ) : (
                        <Text type="secondary">暂无数据</Text>
                      )}
                    </Card>
                  </Col>
                </Row>
                <Card size="small" title="审批总量按类型分布">
                  {Object.entries(stats.type_counts).length > 0 ? (
                    <Row gutter={16}>
                      {Object.entries(stats.type_counts).map(([type, count]) => (
                        <Col key={type} span={4}>
                          <Statistic title={type} value={count} />
                        </Col>
                      ))}
                    </Row>
                  ) : (
                    <Text type="secondary">暂无数据</Text>
                  )}
                </Card>
              </>
            )}
          </Card>
        </Tabs.TabPane>
      </Tabs>

      <ApproveModal
        open={modalOpen}
        action={currentAction}
        request={currentRequest}
        comment={comment}
        onCommentChange={setComment}
        onOk={confirmAction}
        onCancel={() => setModalOpen(false)}
        diffData={approveDiffData}
        diffLoading={approveDiffLoading}
        stepsItems={stepsItems}
        currentStepIndex={currentStepIndex}
        qaPairs={qaPairsList}
        qaPairsLoading={qaPairsLoading}
        itemData={itemPreview}
        itemLoading={itemLoading}
        qaDeletionData={qaDeletionPreview}
        qaDeletionLoading={qaDeletionLoading}
        onSuccess={() => {
          setModalOpen(false);
          loadPending();
          loadHistory();
          loadMySubmissions();
        }}
      />

      {/* History detail modal (read-only) */}
      <ApproveModal
        open={historyDetailOpen}
        action={null}
        request={currentRequest}
        comment=""
        onCommentChange={() => {}}
        onOk={() => setHistoryDetailOpen(false)}
        onCancel={() => setHistoryDetailOpen(false)}
        diffData={approveDiffData}
        diffLoading={approveDiffLoading}
        stepsItems={stepsItems}
        currentStepIndex={currentStepIndex}
        qaPairs={qaPairsList}
        qaPairsLoading={qaPairsLoading}
        itemData={itemPreview}
        itemLoading={itemLoading}
        qaDeletionData={qaDeletionPreview}
        qaDeletionLoading={qaDeletionLoading}
        readOnly
      />

      <Modal
        title={qaDeletionPreview ? (qaDeletionPreview.request_type === 'qa_deletion' ? '待删除 QA 对预览' : '待审批 QA 对预览') : '文件预览'}
        open={previewModalOpen}
        onCancel={() => { setPreviewModalOpen(false); setPreviewItem(null); setQaDeletionPreview(null); }}
        footer={null}
        width={900}
        styles={{ body: { maxHeight: '75vh', overflow: 'auto' } }}
      >
        {previewLoading ? (
          <div style={{ textAlign: 'center', padding: 40 }}><Spin tip="加载中…" /></div>
        ) : qaDeletionPreview ? (
          <div>
            <div style={{ marginBottom: 16, padding: 12, background: '#fafafa', borderRadius: 4, border: '1px solid #f0f0f0' }}>
              <div style={{ marginBottom: 8, color: '#666', fontSize: 13, fontWeight: 500 }}>
                所属知识条目（仅供参考，不会被删除）：
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
                <span style={{ fontWeight: 500 }}>{qaDeletionPreview.knowledge_item.title}</span>
                {qaDeletionPreview.knowledge_item.file_type && <Tag>{qaDeletionPreview.knowledge_item.file_type}</Tag>}
                <Tag color="blue">v{qaDeletionPreview.knowledge_item.version}</Tag>
                {qaDeletionPreview.knowledge_item.kb_name && <Tag color="geekblue">{qaDeletionPreview.knowledge_item.kb_name}</Tag>}
              </div>
            </div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
              {qaDeletionPreview.request_type === 'qa_deletion' ? '待删除' : '待审批'} QA 对（共 {qaDeletionPreview.qa_count} 条）：
            </div>
            {qaDeletionPreview.qa_pairs.length > 0 ? (
              <div>
                {qaDeletionPreview.qa_pairs.map((qa, idx) => {
                  const isDeletion = qaDeletionPreview.request_type === 'qa_deletion';
                  return (
                    <div key={qa.id} style={{
                      marginBottom: 12, padding: 12,
                      background: isDeletion ? '#fffbe6' : '#f6ffed',
                      borderRadius: 4,
                      border: `1px solid ${isDeletion ? '#ffe58f' : '#b7eb8f'}`,
                    }}>
                      <div style={{ marginBottom: 4 }}>
                        <Tag color={isDeletion ? 'red' : 'green'}>{isDeletion ? '删除' : '审批'}</Tag>
                        <Text strong>Q{idx + 1}: {qa.question}</Text>
                      </div>
                      <div style={{ color: '#666', fontSize: 13, whiteSpace: 'pre-wrap' }}>
                        <Text type="secondary">A:</Text> {qa.answer}
                      </div>
                      <div style={{ marginTop: 4, fontSize: 11, color: '#999' }}>
                        类型: {qa.qa_type || '-'} · 质量分: {qa.quality_score?.toFixed(2) ?? '-'} · 创建: {fmtTime(qa.created_at)}
                      </div>
                    </div>
                  );
                })}
              </div>
            ) : (
              <div style={{ color: '#999', padding: 16, background: '#fafafa', borderRadius: 4 }}>
                暂无{qaDeletionPreview.request_type === 'qa_deletion' ? '待删除' : '待审批'}的 QA 对
              </div>
            )}
          </div>
        ) : previewItem ? (
          <div>
            <div style={{ marginBottom: 12, display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
              <span style={{ fontWeight: 500 }}>{previewItem.title}</span>
              {previewItem.file_type && <Tag>{previewItem.file_type}</Tag>}
              <Tag color="blue">v{previewItem.version}</Tag>
              {previewItem.file_size && <span style={{ color: '#999', fontSize: 12 }}>({(previewItem.file_size / 1024).toFixed(1)} KB)</span>}
            </div>
            {previewItem.file_url ? (
              <FilePreview fileUrl={previewItem.file_url} fileType={previewItem.file_type} fileName={previewItem.title} content={previewItem.content} />
            ) : (
              <div style={{ padding: 16, background: '#fafafa', borderRadius: 4 }}>
                <Paragraph style={{ whiteSpace: 'pre-wrap' }}>{previewItem.content || '(无内容)'}</Paragraph>
              </div>
            )}
          </div>
        ) : (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>暂无内容</div>
        )}
      </Modal>
    </div>
  );
}
