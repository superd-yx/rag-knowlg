'use client';
import React, { useState, useEffect } from 'react';
import { Card, Row, Col, Statistic, Tag, Space, Descriptions, Divider, Empty } from 'antd';
import { ApartmentOutlined, UserOutlined, BookOutlined, DatabaseOutlined } from '@ant-design/icons';
import { useAuthStore } from '@/stores';
import { adminApi } from '@/services/api';
import TenantConfigPanel from '@/components/admin/TenantConfigPanel';
import TenantQuotaPanel from '@/components/admin/TenantQuotaPanel';
import TenantMembersPanel from '@/components/admin/TenantMembersPanel';

/**
 * 租户管理员自服务面板
 * 仅对 role === tenant_admin 生效；限定到当前租户：本租户配置、配额、成员管理。
 * 数据访问由后端租户作用域校验（_get_tenant_scope）强制保证隔离。
 */
export default function TenantAdminSelfDashboard() {
  const { user, currentTenantId } = useAuthStore();
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  // 使用当前选中的租户（切换租户后面板操作选中租户），无切换时回退主租户
  const tenantId = (currentTenantId ?? (user as any)?.tenant_id) as string | undefined;

  useEffect(() => {
    if (!tenantId) return;
    setLoading(true);
    adminApi.getTenantStats(tenantId)
      .then((res) => setStats(res.data?.data || null))
      .catch(() => setStats(null))
      .finally(() => setLoading(false));
  }, [tenantId]);

  if (!tenantId) {
    return (
      <Card>
        <Empty description="当前账号未关联租户，请先由系统管理员将您分配到租户" />
      </Card>
    );
  }

  return (
    <div>
      {/* 页头：标题 + 副标题（对齐用户管理 settings-page-header） */}
      <div className="settings-page-header">
        <div>
          <h1 className="settings-page-title">租户管理</h1>
          <p className="settings-page-subtitle">本租户详情与资源配额</p>
        </div>
      </div>

      <Card style={{ marginBottom: 16 }}>
        <Space>
          <ApartmentOutlined style={{ color: '#4B3FE3', fontSize: 18 }} />
          <span style={{ fontWeight: 600, fontSize: 16 }}>{(user as any)?.tenant_name || '本租户'}</span>
          {(user as any)?.tenant_code && <Tag color="blue">{(user as any)?.tenant_code}</Tag>}
          <Tag color="purple">租户管理员</Tag>
        </Space>
        <div style={{ marginTop: 16 }}>
          <Row gutter={[16, 16]}>
            <Col span={6}><Card size="small"><Statistic title="本租户用户" value={stats?.user_count ?? 0} prefix={<UserOutlined style={{ color: '#4B3FE3' }} />} loading={loading} /></Card></Col>
            <Col span={6}><Card size="small"><Statistic title="知识库" value={stats?.knowledge_base_count ?? 0} prefix={<BookOutlined style={{ color: '#1DC981' }} />} loading={loading} /></Card></Col>
            <Col span={6}><Card size="small"><Statistic title="知识条目" value={stats?.knowledge_item_count ?? 0} prefix={<DatabaseOutlined style={{ color: '#faad14' }} />} loading={loading} /></Card></Col>
            <Col span={6}><Card size="small"><Statistic title="技能" value={stats?.skill_count ?? 0} prefix={<ApartmentOutlined style={{ color: '#722ed1' }} />} loading={loading} /></Card></Col>
          </Row>
        </div>
      </Card>

      <Row gutter={[16, 16]}>
        <Col span={12}>
          <Card title="成员管理" size="small">
            <TenantMembersPanel tenantId={tenantId} />
          </Card>
        </Col>
        <Col span={12}>
          <Card title="租户配置" size="small" style={{ marginBottom: 16 }}>
            <TenantConfigPanel tenantId={tenantId} tenantName={(user as any)?.tenant_name} />
          </Card>
          <Card title="资源配额" size="small">
            <TenantQuotaPanel tenantId={tenantId} tenantName={(user as any)?.tenant_name} />
          </Card>
        </Col>
      </Row>
      <Divider />
      <Descriptions column={1} size="small" style={{ marginTop: 8 }}>
        <Descriptions.Item label="说明">
          租户管理员可管理本租户的成员、配置与查看资源配额。所有操作已被后端隔离在当前租户内，无法跨租户访问。
        </Descriptions.Item>
      </Descriptions>
    </div>
  );
}