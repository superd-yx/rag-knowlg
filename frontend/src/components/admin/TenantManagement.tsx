'use client';
import React, { useState, useEffect, useCallback } from 'react';
import {
  Card, Table, Button, Modal, Form, Input, Select, Tag, Space, message,
  Drawer, Popconfirm, InputNumber, Descriptions, Typography, Empty, Row, Col, Statistic, Divider, Tabs,
} from 'antd';
import {
  PlusOutlined, DeleteOutlined, EditOutlined, SearchOutlined,
  TeamOutlined, BarChartOutlined, UserAddOutlined, ApartmentOutlined, SettingOutlined, DashboardOutlined,
} from '@ant-design/icons';
import { adminApi } from '@/services/api';
import { fmtDateTime } from '@/lib/time';
import TenantConfigPanel from '@/components/admin/TenantConfigPanel';
import TenantQuotaPanel from '@/components/admin/TenantQuotaPanel';

const { Text } = Typography;

interface TenantItem {
  id: string;
  name: string;
  code: string;
  status: string;
  config?: Record<string, any>;
  semantic_cache_threshold?: number | null;
  user_count: number;
  knowledge_base_count: number;
  created_at?: string;
}

export default function TenantManagement() {
  const [tenants, setTenants] = useState<TenantItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [filterStatus, setFilterStatus] = useState<string | undefined>();
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [total, setTotal] = useState(0);

  // 新建/编辑
  const [modalOpen, setModalOpen] = useState(false);
  const [editingTenant, setEditingTenant] = useState<TenantItem | null>(null);
  const [saving, setSaving] = useState(false);
  const [form] = Form.useForm();

  // 成员管理
  const [memberTenant, setMemberTenant] = useState<TenantItem | null>(null);
  const [memberUsers, setMemberUsers] = useState<any[]>([]);
  const [memberLoading, setMemberLoading] = useState(false);
  const [memberPage, setMemberPage] = useState(1);
  const [memberTotal, setMemberTotal] = useState(0);
  const [assignOpen, setAssignOpen] = useState(false);
  const [candidateUsers, setCandidateUsers] = useState<any[]>([]);
  const [assignForm] = Form.useForm();
  const [assigning, setAssigning] = useState(false);

  // 详情抽屉
  const [detailTenant, setDetailTenant] = useState<TenantItem | null>(null);
  const [detailStats, setDetailStats] = useState<any>(null);
  const [statsLoading, setStatsLoading] = useState(false);

  const loadTenants = useCallback(async (p?: number, ps?: number) => {
    setLoading(true);
    try {
      const res = await adminApi.listTenants({
        page: p ?? page,
        page_size: ps ?? pageSize,
        keyword: keyword || undefined,
        status: filterStatus || undefined,
      });
      const data = res.data.data;
      setTenants(data.items || []);
      setTotal(data.total || 0);
      setPage(data.page || 1);
      setPageSize(data.page_size || 20);
    } catch {
      message.error('加载租户列表失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, keyword, filterStatus]);

  useEffect(() => {
    loadTenants();
  }, [loadTenants]);

  const handleSearch = () => {
    setPage(1);
    loadTenants(1);
  };

  const handleCreate = () => {
    setEditingTenant(null);
    form.resetFields();
    setModalOpen(true);
  };

  const handleEdit = (t: TenantItem) => {
    setEditingTenant(t);
    form.setFieldsValue({
      name: t.name,
      code: t.code,
      status: t.status,
      semantic_cache_threshold: t.semantic_cache_threshold ?? undefined,
    });
    setModalOpen(true);
  };

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      const payload: any = {
        name: values.name,
        code: values.code,
        status: values.status,
        semantic_cache_threshold: values.semantic_cache_threshold ?? null,
      };
      if (editingTenant) {
        await adminApi.updateTenant(editingTenant.id, payload);
        message.success('租户更新成功');
      } else {
        await adminApi.createTenant(payload);
        message.success('租户创建成功');
      }
      setModalOpen(false);
      loadTenants();
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async (t: TenantItem) => {
    try {
      const res = await adminApi.deleteTenant(t.id);
      message.success(res.data?.message || '操作成功');
      loadTenants();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    }
  };

  // ============ 成员管理 ============
  const openMembers = async (t: TenantItem) => {
    setMemberTenant(t);
    setMemberPage(1);
    setMemberLoading(true);
    try {
      const res = await adminApi.listTenantUsers(t.id, { page: 1, page_size: 20 });
      const data = res.data.data;
      setMemberUsers(data.items || []);
      setMemberTotal(data.total || 0);
    } catch {
      message.error('加载成员失败');
    } finally {
      setMemberLoading(false);
    }
  };

  const loadMembers = async (t: TenantItem, p: number) => {
    setMemberLoading(true);
    try {
      const res = await adminApi.listTenantUsers(t.id, { page: p, page_size: 20 });
      const data = res.data.data;
      setMemberUsers(data.items || []);
      setMemberTotal(data.total || 0);
      setMemberPage(p);
    } catch {
      message.error('加载成员失败');
    } finally {
      setMemberLoading(false);
    }
  };

  const handleRemoveMember = async (userId: string) => {
    if (!memberTenant) return;
    try {
      await adminApi.removeTenantUser(memberTenant.id, userId);
      message.success('已移出租户');
      loadMembers(memberTenant, memberPage);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '操作失败');
    }
  };

  const openAssign = async () => {
    setAssignOpen(true);
    assignForm.resetFields();
    try {
      const res = await adminApi.listUsers({ page: 1, page_size: 100 });
      const users = res.data.data?.items || [];
      setCandidateUsers(users.map((u: any) => ({ label: `${u.display_name || u.username} (${u.username})`, value: u.id })));
    } catch {}
  };

  const handleAssign = async () => {
    if (!memberTenant) return;
    try {
      const values = await assignForm.validateFields();
      setAssigning(true);
      const ids = Array.isArray(values.user_ids) ? values.user_ids : [values.user_ids];
      await adminApi.assignTenantUsers(memberTenant.id, { user_ids: ids });
      message.success('分配成功');
      setAssignOpen(false);
      loadMembers(memberTenant, memberPage);
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '分配失败');
    } finally {
      setAssigning(false);
    }
  };

  // ============ 详情抽屉 ============
  const openDetail = async (t: TenantItem) => {
    setDetailTenant(t);
    setDetailStats(null);
    setStatsLoading(true);
    try {
      const res = await adminApi.getTenantStats(t.id);
      setDetailStats(res.data.data);
    } catch {
      message.error('加载统计失败');
    } finally {
      setStatsLoading(false);
    }
  };

  // ============ 统计卡片 ============
  const statCards = [
    { title: '总租户数', value: total, icon: <ApartmentOutlined />, color: '#4B3FE3' },
    { title: '启用中', value: tenants.filter((t) => t.status === 'active').length, icon: <DashboardOutlined />, color: '#1DC981' },
    { title: '已停用', value: tenants.filter((t) => t.status === 'disabled').length, icon: <BarChartOutlined />, color: '#faad14' },
  ];

  const columns: any[] = [
    { title: '租户名称', dataIndex: 'name', key: 'name', render: (v: string, r: TenantItem) => (
      <Space>
        <ApartmentOutlined style={{ color: '#4B3FE3' }} />
        <Text strong>{v}</Text>
        {r.status === 'disabled' && <Tag color="default">已停用</Tag>}
      </Space>
    )},
    { title: '编码', dataIndex: 'code', key: 'code', width: 120, render: (v: string) => <Text code>{v}</Text> },
    { title: '状态', dataIndex: 'status', key: 'status', width: 90, render: (s: string) => (
      <Tag color={s === 'active' ? 'green' : 'default'}>{s === 'active' ? '启用' : '停用'}</Tag>
    )},
    { title: '成员数', dataIndex: 'user_count', key: 'user_count', width: 90 },
    { title: '知识库数', dataIndex: 'knowledge_base_count', key: 'knowledge_base_count', width: 100 },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 170,
      render: (v: string) => v ? fmtDateTime(v) : '-' },
    { title: '操作', key: 'actions', width: 300,
      render: (_: any, record: TenantItem) => (
        <Space size="small">
          <Button type="link" size="small" icon={<DashboardOutlined />} onClick={() => openDetail(record)}>详情</Button>
          <Button type="link" size="small" icon={<TeamOutlined />} onClick={() => openMembers(record)}>成员</Button>
          <Button type="link" size="small" icon={<EditOutlined />} onClick={() => handleEdit(record)}>编辑</Button>
          <Popconfirm
            title={record.user_count > 0 ? '该租户存在用户，将改为停用状态' : '确定删除该租户？'}
            onConfirm={() => handleDelete(record)}
          >
            <Button type="link" size="small" danger icon={<DeleteOutlined />}>删除</Button>
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div>
      {/* 页头：标题 + 副标题 + 新建租户（对齐用户管理 settings-page-header） */}
      <div className="settings-page-header">
        <div>
          <h1 className="settings-page-title">租户管理</h1>
          <p className="settings-page-subtitle">租户详情与资源配额</p>
        </div>
        <div className="page-actions">
          <Button type="primary" icon={<PlusOutlined />} onClick={handleCreate}>新建租户</Button>
        </div>
      </div>

      {/* 统计概览卡片 */}
      <Row gutter={16} style={{ marginBottom: 16 }}>
        {statCards.map((s) => (
          <Col span={8} key={s.title}>
            <Card size="small">
              <Statistic
                title={<Space size={6}><span style={{ color: s.color }}>{s.icon}</span>{s.title}</Space>}
                value={s.value}
                valueStyle={{ color: '#171717', fontWeight: 600 }}
              />
            </Card>
          </Col>
        ))}
      </Row>

      <Card>
        <div style={{ marginBottom: 16, display: 'flex', gap: 12 }}>
          <Input
            allowClear
            placeholder="搜索租户名称/编码"
            style={{ width: 260 }}
            prefix={<SearchOutlined />}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onPressEnter={handleSearch}
          />
          <Select
            allowClear
            placeholder="状态筛选"
            style={{ width: 130 }}
            value={filterStatus}
            onChange={(v) => { setFilterStatus(v); setPage(1); }}
            options={[
              { label: '启用', value: 'active' },
              { label: '停用', value: 'disabled' },
            ]}
          />
          <Button type="primary" onClick={handleSearch}>搜索</Button>
        </div>
        <Table
          columns={columns}
          dataSource={tenants}
          rowKey="id"
          loading={loading}
          pagination={{
            current: page,
            pageSize,
            total,
            showSizeChanger: true,
            pageSizeOptions: ['10', '20', '50'],
            onChange: (p, ps) => loadTenants(p, ps),
            showTotal: (t) => `共 ${t} 个租户`,
          }}
          scroll={{ x: 1100 }}
        />
      </Card>

      {/* 新建/编辑租户 */}
      <Modal
        title={editingTenant ? '编辑租户' : '新建租户'}
        open={modalOpen}
        onOk={handleSave}
        onCancel={() => setModalOpen(false)}
        confirmLoading={saving}
        okText="保存"
      >
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="租户名称" rules={[{ required: true, message: '请输入租户名称' }]}>
            <Input placeholder="如：XX 集团有限公司" />
          </Form.Item>
          <Form.Item name="code" label="租户编码" rules={[{ required: true, message: '请输入租户编码' }]}>
            <Input placeholder="如：xxgroup（唯一，创建后不可修改）" disabled={!!editingTenant} />
          </Form.Item>
          <Form.Item name="status" label="状态" initialValue="active">
            <Select options={[
              { label: '启用', value: 'active' },
              { label: '停用', value: 'disabled' },
            ]} />
          </Form.Item>
          <Form.Item
            name="semantic_cache_threshold"
            label="语义缓存相似度阈值"
            extra="租户级语义缓存阈值（0.0~1.0），留空使用全局默认值"
          >
            <InputNumber min={0} max={1} step={0.01} style={{ width: '100%' }} placeholder="留空使用全局默认" />
          </Form.Item>
        </Form>
      </Modal>

      {/* 详情抽屉：概览 / 配置 / 配额 */}
      <Drawer
        title={
          <Space>
            <ApartmentOutlined style={{ color: '#4B3FE3' }} />
            <span>{detailTenant?.name}</span>
            {detailTenant?.status === 'disabled' && <Tag color="default">已停用</Tag>}
          </Space>
        }
        open={!!detailTenant}
        onClose={() => setDetailTenant(null)}
        width={720}
      >
        {detailTenant && (
          <Tabs
            defaultActiveKey="overview"
            items={[
              {
                key: 'overview',
                label: <span><BarChartOutlined /> 概览</span>,
                children: (
                  <div>
                    <Descriptions column={1} bordered size="small" style={{ marginBottom: 16 }}>
                      <Descriptions.Item label="租户编码"><Text code>{detailTenant.code}</Text></Descriptions.Item>
                      <Descriptions.Item label="创建时间">{detailTenant.created_at ? fmtDateTime(detailTenant.created_at) : '-'}</Descriptions.Item>
                      <Descriptions.Item label="语义缓存阈值">
                        {detailTenant.semantic_cache_threshold != null ? detailTenant.semantic_cache_threshold.toFixed(2) : <Text type="secondary">全局默认</Text>}
                      </Descriptions.Item>
                    </Descriptions>
                    <Divider orientation="left" style={{ fontSize: 13, color: '#4B3FE3', fontWeight: 600 }}>数据规模</Divider>
                    {statsLoading ? <Empty description="加载中..." /> : detailStats ? (
                      <Row gutter={[16, 16]}>
                        <Col span={8}><Card size="small"><Statistic title="用户数" value={detailStats.user_count} /></Card></Col>
                        <Col span={8}><Card size="small"><Statistic title="知识库" value={detailStats.knowledge_base_count} /></Card></Col>
                        <Col span={8}><Card size="small"><Statistic title="知识条目" value={detailStats.knowledge_item_count} /></Card></Col>
                        <Col span={8}><Card size="small"><Statistic title="技能" value={detailStats.skill_count} /></Card></Col>
                        <Col span={8}><Card size="small"><Statistic title="审批" value={detailStats.approval_count} /></Card></Col>
                      </Row>
                    ) : null}
                  </div>
                ),
              },
              {
                key: 'config',
                label: <span><SettingOutlined /> 配置</span>,
                children: <TenantConfigPanel tenantId={detailTenant.id} tenantName={detailTenant.name} />,
              },
              {
                key: 'quota',
                label: <span><DashboardOutlined /> 配额</span>,
                children: <TenantQuotaPanel tenantId={detailTenant.id} tenantName={detailTenant.name} editable />,
              },
            ]}
          />
        )}
      </Drawer>

      {/* 成员管理 Drawer */}
      <Drawer
        title={`成员管理 - ${memberTenant?.name || ''}`}
        open={!!memberTenant}
        onClose={() => setMemberTenant(null)}
        width={640}
      >
        <div style={{ marginBottom: 16, textAlign: 'right' }}>
          <Button type="primary" icon={<UserAddOutlined />} onClick={openAssign}>添加成员</Button>
        </div>
        <Table
          columns={[
            { title: '用户名', dataIndex: 'username', key: 'username' },
            { title: '显示名称', dataIndex: 'display_name', key: 'display_name', render: (v: string) => v || '-' },
            { title: '角色', dataIndex: 'role', key: 'role', render: (v: string) => <Tag>{v}</Tag> },
            { title: '状态', dataIndex: 'status', key: 'status', width: 90,
              render: (v: string) => <Tag color={v === 'active' ? 'green' : 'red'}>{v === 'active' ? '活跃' : '禁用'}</Tag> },
            { title: '操作', key: 'actions', width: 90,
              render: (_: any, record: any) => (
                <Popconfirm title="确定将该用户移出租户？" onConfirm={() => handleRemoveMember(record.id)}>
                  <Button type="link" size="small" danger>移出</Button>
                </Popconfirm>
              ),
            },
          ]}
          dataSource={memberUsers}
          rowKey="id"
          loading={memberLoading}
          size="small"
          pagination={{
            current: memberPage,
            pageSize: 20,
            total: memberTotal,
            onChange: (p) => memberTenant && loadMembers(memberTenant, p),
          }}
        />
      </Drawer>

      {/* 分配成员 Modal */}
      <Modal
        title={`添加成员 - ${memberTenant?.name || ''}`}
        open={assignOpen}
        onOk={handleAssign}
        onCancel={() => setAssignOpen(false)}
        confirmLoading={assigning}
        okText="分配"
      >
        <Form form={assignForm} layout="vertical">
          <Form.Item name="user_ids" label="选择用户" rules={[{ required: true, message: '请选择用户' }]}>
            <Select
              mode="multiple"
              showSearch
              placeholder="搜索并选择用户"
              filterOption={false}
              onSearch={async (kw) => {
                try {
                  const res = await adminApi.listUsers({ page: 1, page_size: 100, keyword: kw || undefined });
                  const users = res.data.data?.items || [];
                  setCandidateUsers(users.map((u: any) => ({ label: `${u.display_name || u.username} (${u.username})`, value: u.id })));
                } catch {}
              }}
              options={candidateUsers}
              optionFilterProp="label"
            />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}