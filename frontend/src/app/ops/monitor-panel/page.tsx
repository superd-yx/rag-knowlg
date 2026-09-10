'use client';
import React, { useState, useEffect } from 'react';
import { useRouter } from 'next/navigation';
import {
  Card, Row, Col, Statistic, Button, Space, message, Modal, Input, Select,
  Tag, Empty, Spin, Switch, Dropdown, Typography, Popconfirm, Progress,
} from 'antd';
import {
  DashboardOutlined, PlusOutlined, ReloadOutlined, EditOutlined,
  DeleteOutlined, SettingOutlined, FullscreenOutlined, MoreOutlined,
  ClockCircleOutlined, CloudServerOutlined, DatabaseOutlined,
  ApiOutlined, ThunderboltOutlined, CheckCircleOutlined, WarningOutlined,
  BarChartOutlined,
} from '@ant-design/icons';
import { Line } from '@ant-design/charts';
import { opsApi } from '@/services/api';
import dayjs from 'dayjs';

const { Text, Title } = Typography;

const WIDGET_TYPES = [
  { label: 'CPU 使用率', value: 'cpu', icon: <CloudServerOutlined /> },
  { label: '内存使用率', value: 'memory', icon: <DatabaseOutlined /> },
  { label: 'API 调用量', value: 'api_calls', icon: <ApiOutlined /> },
  { label: '请求延迟', value: 'latency', icon: <ClockCircleOutlined /> },
  { label: '错误率', value: 'error_rate', icon: <WarningOutlined /> },
  { label: '磁盘使用率', value: 'disk', icon: <DatabaseOutlined /> },
  { label: '服务健康', value: 'health', icon: <CheckCircleOutlined /> },
  { label: '请求吞吐', value: 'throughput', icon: <ThunderboltOutlined /> },
];

const WIDGET_LABELS: Record<string, string> = Object.fromEntries(
  WIDGET_TYPES.map((w) => [w.value, w.label])
);

const WIDGET_ICONS: Record<string, React.ReactNode> = Object.fromEntries(
  WIDGET_TYPES.map((w) => [w.value, w.icon])
);

// 模拟实时数据（实际生产环境从 Prometheus 查询）
const getMockWidgetData = (type: string) => {
  const now = Date.now();
  const data = [];
  for (let i = 0; i < 30; i++) {
    const t = new Date(now - (29 - i) * 60000).toISOString();
    switch (type) {
      case 'cpu':
        data.push({ time: t, value: Math.round((30 + Math.random() * 50) * 10) / 10 });
        break;
      case 'memory':
        data.push({ time: t, value: Math.round((40 + Math.random() * 35) * 10) / 10 });
        break;
      case 'api_calls':
        data.push({ time: t, value: Math.floor(50 + Math.random() * 200) });
        break;
      case 'latency':
        data.push({ time: t, value: Math.round((50 + Math.random() * 300) * 10) / 10 });
        break;
      case 'error_rate':
        data.push({ time: t, value: Math.round(Math.random() * 5 * 10) / 10 });
        break;
      case 'disk':
        data.push({ time: t, value: Math.round((45 + Math.random() * 10) * 10) / 10 });
        break;
      case 'throughput':
        data.push({ time: t, value: Math.floor(100 + Math.random() * 500) });
        break;
      case 'gpu':
        data.push({ time: t, value: Math.round((20 + Math.random() * 60) * 10) / 10 });
        break;
      default:
        data.push({ time: t, value: Math.floor(Math.random() * 100) });
    }
  }
  return data;
};

// 渲染小组件
const WidgetCard: React.FC<{
  type: string;
  onRemove?: () => void;
  onEdit?: () => void;
}> = ({ type, onRemove, onEdit }) => {
  const [data, setData] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (type === 'health') return;
    setLoading(true);
    const timer = setTimeout(() => {
      setData(getMockWidgetData(type));
      setLoading(false);
    }, 300);
    return () => clearTimeout(timer);
  }, [type]);

  const currentValue = data.length > 0 ? data[data.length - 1].value : 0;

  return (
    <Card
      size="small"
      style={{ height: '100%', borderRadius: 10 }}
      title={
        <Space>
          {WIDGET_ICONS[type]}
          <Text style={{ fontSize: 13 }}>{WIDGET_LABELS[type] || type}</Text>
        </Space>
      }
      extra={
        <Space size={0}>
          <Button type="text" size="small" icon={<EditOutlined />} onClick={onEdit} />
          <Popconfirm
            title="确定移除该组件？"
            onConfirm={onRemove}
            okText="确定"
            cancelText="取消"
          >
            <Button type="text" size="small" danger icon={<DeleteOutlined />} />
          </Popconfirm>
        </Space>
      }
    >
      {type === 'health' ? (
        <div style={{ padding: '8px 0' }}>
          <Row gutter={[8, 8]}>
            {['API Gateway', 'Chat Service', 'RAG Engine', 'Database'].map((svc) => (
              <Col span={12} key={svc}>
                <Space>
                  <Tag color="green" style={{ borderRadius: '50%', width: 8, height: 8, padding: 0 }} />
                  <Text style={{ fontSize: 12 }}>{svc}</Text>
                </Space>
              </Col>
            ))}
          </Row>
        </div>
      ) : (
        <Spin spinning={loading}>
          <div style={{ textAlign: 'center', marginBottom: 8 }}>
            <Text style={{ fontSize: 24, fontWeight: 600 }}>
              {currentValue}
              <Text style={{ fontSize: 12, color: '#999' }}>
                {type === 'api_calls' || type === 'throughput' ? ' req/min' : '%'}
              </Text>
            </Text>
          </div>
          {data.length > 0 && (
            <Line
              data={data.map((d: any) => ({ time: d.time?.slice(0, 16)?.replace('T', ' '), value: d.value }))}
              xField="time"
              yField="value"
              height={100}
              smooth
              xAxis={{ label: null, grid: null }}
              yAxis={{ label: null, grid: null }}
              tooltip={{ showMarkers: false }}
            />
          )}
        </Spin>
      )}
    </Card>
  );
};

export default function CustomMonitorPage() {
  const router = useRouter();
  const [panels, setPanels] = useState<any[]>([]);
  const [activePanel, setActivePanel] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [editingPanel, setEditingPanel] = useState<any>(null);
  const [panelName, setPanelName] = useState('');
  const [submitting, setSubmitting] = useState(false);

  // 新建组件
  const [widgetModalOpen, setWidgetModalOpen] = useState(false);
  const [selectedWidget, setSelectedWidget] = useState<string>('');

  // 编辑组件
  const [editWidgetModalOpen, setEditWidgetModalOpen] = useState(false);
  const [editingWidgetId, setEditingWidgetId] = useState<string>('');
  const [editingWidgetType, setEditingWidgetType] = useState<string>('');

  const loadPanels = async () => {
    setLoading(true);
    try {
      const res = await opsApi.getMonitorPanels();
      const data = res.data?.data || res.data || {};
      const items = data.items || [];
      setPanels(items);
      if (!activePanel && items.length > 0) {
        setActivePanel(items.find((p: any) => p.is_default) || items[0]);
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载面板失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadPanels();
  }, []);

  const handleCreatePanel = async () => {
    if (!panelName.trim()) return;
    setSubmitting(true);
    try {
      await opsApi.createMonitorPanel({
        name: panelName,
        layout: {},
        widgets: [],
        is_default: panels.length === 0,
      });
      message.success('面板创建成功');
      setModalOpen(false);
      setPanelName('');
      loadPanels();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '创建失败');
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeletePanel = async (id: string) => {
    try {
      await opsApi.deleteMonitorPanel(id);
      message.success('面板已删除');
      if (activePanel?.id === id) setActivePanel(null);
      loadPanels();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '删除失败');
    }
  };

  const handleAddWidget = async () => {
    if (!selectedWidget || !activePanel) return;
    const newWidget = { type: selectedWidget, id: `${selectedWidget}_${Date.now()}` };
    const newWidgets = [...(activePanel.widgets || []), newWidget];
    try {
      await opsApi.updateMonitorPanel(activePanel.id, { widgets: newWidgets });
      message.success('组件已添加');
      const updatedPanel = { ...activePanel, widgets: newWidgets };
      setActivePanel(updatedPanel);
      setPanels(panels.map(p => p.id === activePanel.id ? updatedPanel : p));
      setWidgetModalOpen(false);
      setSelectedWidget('');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '添加失败');
    }
  };

  const handleEditWidget = async () => {
    if (!editingWidgetType || !activePanel || !editingWidgetId) return;
    const newWidgets = (activePanel.widgets || []).map((w: any) =>
      w.id === editingWidgetId ? { ...w, type: editingWidgetType } : w
    );
    try {
      await opsApi.updateMonitorPanel(activePanel.id, { widgets: newWidgets });
      message.success('组件已更新');
      const updatedPanel = { ...activePanel, widgets: newWidgets };
      setActivePanel(updatedPanel);
      setPanels(panels.map(p => p.id === activePanel.id ? updatedPanel : p));
      setEditWidgetModalOpen(false);
      setEditingWidgetId('');
      setEditingWidgetType('');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '更新失败');
    }
  };

  const handleRemoveWidget = async (widgetId: string) => {
    if (!activePanel) return;
    const newWidgets = (activePanel.widgets || []).filter((w: any) => w.id !== widgetId);
    try {
      await opsApi.updateMonitorPanel(activePanel.id, { widgets: newWidgets });
      message.success('组件已移除');
      const updatedPanel = { ...activePanel, widgets: newWidgets };
      setActivePanel(updatedPanel);
      setPanels(panels.map(p => p.id === activePanel.id ? updatedPanel : p));
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '移除失败');
    }
  };

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>
          <DashboardOutlined style={{ marginRight: 8 }} />
          自定义监控面板
        </h1>
        <Space>
          <Button icon={<BarChartOutlined />} onClick={() => router.push('/analytics?tab=custom')}>
            前往业务自定义看板
          </Button>
          <Button icon={<ReloadOutlined />} onClick={loadPanels} loading={loading}>
            刷新
          </Button>
          <Button type="primary" icon={<PlusOutlined />} onClick={() => { setPanelName(''); setModalOpen(true); }}>
            新建面板
          </Button>
        </Space>
      </div>

      <Spin spinning={loading}>
        {panels.length === 0 && !loading ? (
          <Card style={{ textAlign: 'center', padding: '60px 0', borderRadius: 14 }}>
            <Empty description="暂无自定义监控面板，点击新建面板开始配置">
              <Button type="primary" icon={<PlusOutlined />} onClick={() => { setPanelName(''); setModalOpen(true); }}>
                新建面板
              </Button>
            </Empty>
          </Card>
        ) : (
          <div>
            {/* 面板切换 Tabs */}
            <Card size="small" style={{ marginBottom: 16, borderRadius: 10 }}>
              <Space wrap>
                {panels.map((p) => (
                  <Tag
                    key={p.id}
                    color={activePanel?.id === p.id ? 'blue' : 'default'}
                    style={{ cursor: 'pointer', padding: '4px 12px', borderRadius: 6 }}
                    onClick={() => setActivePanel(p)}
                    closable={panels.length > 1}
                    onClose={(e) => {
                      e.preventDefault();
                      handleDeletePanel(p.id);
                    }}
                  >
                    {p.name}
                  </Tag>
                ))}
              </Space>
            </Card>

            {/* 组件网格 */}
            {activePanel && (
              <div>
                <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'flex-end' }}>
                  <Button
                    type="dashed"
                    icon={<PlusOutlined />}
                    onClick={() => { setSelectedWidget(''); setWidgetModalOpen(true); }}
                  >
                    添加组件
                  </Button>
                </div>
                {(activePanel.widgets || []).length === 0 ? (
                  <Card style={{ textAlign: 'center', padding: '40px 0', borderRadius: 14 }}>
                    <Empty description="面板中没有组件，点击添加组件开始配置">
                      <Button
                        type="dashed"
                        icon={<PlusOutlined />}
                        onClick={() => { setSelectedWidget(''); setWidgetModalOpen(true); }}
                      >
                        添加组件
                      </Button>
                    </Empty>
                  </Card>
                ) : (
                  <Row gutter={[16, 16]}>
                    {(activePanel.widgets || []).map((w: any) => (
                      <Col key={w.id} xs={24} sm={12} lg={8} xl={6}>
                        <WidgetCard
                          type={w.type}
                          onRemove={() => handleRemoveWidget(w.id)}
                          onEdit={() => {
                            setEditingWidgetId(w.id);
                            setEditingWidgetType(w.type);
                            setEditWidgetModalOpen(true);
                          }}
                        />
                      </Col>
                    ))}
                  </Row>
                )}
              </div>
            )}
          </div>
        )}
      </Spin>

      {/* 新建面板 Modal */}
      <Modal
        title="新建监控面板"
        open={modalOpen}
        onCancel={() => setModalOpen(false)}
        onOk={handleCreatePanel}
        confirmLoading={submitting}
      >
        <Input
          placeholder="面板名称"
          value={panelName}
          onChange={(e) => setPanelName(e.target.value)}
          onPressEnter={handleCreatePanel}
        />
      </Modal>

      {/* 添加组件 Modal */}
      <Modal
        title="添加监控组件"
        open={widgetModalOpen}
        onCancel={() => setWidgetModalOpen(false)}
        onOk={handleAddWidget}
        okButtonProps={{ disabled: !selectedWidget }}
      >
        <Select
          style={{ width: '100%' }}
          placeholder="选择组件类型"
          value={selectedWidget || undefined}
          onChange={setSelectedWidget}
          options={WIDGET_TYPES.map((w) => ({
            label: (
              <Space>
                {w.icon}
                <Text>{w.label}</Text>
              </Space>
            ),
            value: w.value,
          }))}
        />
      </Modal>

      {/* 编辑组件 Modal */}
      <Modal
        title="编辑监控组件"
        open={editWidgetModalOpen}
        onCancel={() => { setEditWidgetModalOpen(false); setEditingWidgetId(''); setEditingWidgetType(''); }}
        onOk={handleEditWidget}
      >
        <Select
          style={{ width: '100%' }}
          placeholder="选择组件类型"
          value={editingWidgetType || undefined}
          onChange={setEditingWidgetType}
          options={WIDGET_TYPES.map((w) => ({
            label: (
              <Space>
                {w.icon}
                <Text>{w.label}</Text>
              </Space>
            ),
            value: w.value,
          }))}
        />
      </Modal>
    </div>
  );
}
