'use client';
import React, { useEffect, useState } from 'react';
import { Select, Spin, Space, Divider, Button, Modal, Form, Input, message } from 'antd';
import { ApartmentOutlined, KeyOutlined } from '@ant-design/icons';
import { useAuthStore } from '@/stores';
import { authApi, adminApi } from '@/services/api';

/**
 * 平台级租户切换器（长驻）
 * 数据源：当前用户可访问的租户（/auth/me/tenants）。切换后整页刷新使数据按选中租户加载。
 * 单租户用户也会显示并默认选中该租户；首次登录无租户权限时回落默认租户。
 * 下拉底部提供"申请其他租户权限"（走审批工作台，由目标租户租户管理员审批）。
 */
export default function TenantSwitcher() {
  const { currentTenantId, setCurrentTenantId } = useAuthStore();
  const [tenants, setTenants] = useState<{ label: string; value: string }[]>([]);
  const [loading, setLoading] = useState(true);
  // 申请 Modal
  const [applyOpen, setApplyOpen] = useState(false);
  const [applyOptions, setApplyOptions] = useState<{ label: string; value: string }[]>([]);
  const [applyForm] = Form.useForm();
  const [applying, setApplying] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    authApi.getMyTenants()
      .then((res) => {
        if (!active) return;
        const items = res.data?.data || [];
        setTenants(items.map((t: any) => ({ label: t.name || t.code, value: t.id })));
      })
      .catch(() => { /* 拉取失败静默 */ })
      .finally(() => active && setLoading(false));
    return () => { active = false; };
  }, []);

  const handleChange = (val?: string) => {
    if (!val) return;
    setCurrentTenantId(val);
    window.location.reload(); // 整页刷新，保证所有页面以选中租户重载
  };

  const openApply = async () => {
    setApplyOpen(true);
    applyForm.resetFields();
    try {
      const res = await authApi.getTenantOptions();
      const all = (res.data?.data || []) as Array<{ id: string; name: string; accessible: boolean }>;
      setApplyOptions(all.filter((t) => !t.accessible).map((t) => ({ label: t.name, value: t.id })));
    } catch {} /* 忽略 */
  };

  const handleApply = async () => {
    try {
      const values = await applyForm.validateFields();
      setApplying(true);
      await adminApi.applyTenantAccess(values.tenant_id, values.reason);
      setApplyOpen(false);
      applyForm.resetFields();
      message.success('租户申请已提交，等待该租户管理员审批');
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '申请提交失败');
    } finally {
      setApplying(false);
    }
  };

  const selected = currentTenantId ?? tenants[0]?.value;

  return (
    <Space size={6}>
      <ApartmentOutlined style={{ color: '#4B3FE3' }} />
      <Select
        style={{ width: 190 }}
        placeholder="选择租户"
        value={selected}
        onChange={handleChange}
        loading={loading}
        options={tenants}
        showSearch
        optionFilterProp="label"
        popupMatchSelectWidth={false}
        notFoundContent={loading ? <Spin size="small" /> : '暂无可用租户'}
        aria-label="切换租户"
        dropdownRender={(menu) => (
          <>
            {menu}
            <Divider style={{ margin: '8px 0' }} />
            <div style={{ padding: '0 8px 6px' }}>
              <Button
                type="link"
                size="small"
                icon={<KeyOutlined />}
                style={{ padding: 0 }}
                onClick={openApply}
              >
                申请其他租户权限
              </Button>
            </div>
          </>
        )}
      />

      <Modal
        title="申请租户访问权限"
        open={applyOpen}
        onOk={handleApply}
        onCancel={() => setApplyOpen(false)}
        confirmLoading={applying}
        okText="提交申请"
      >
        <Form form={applyForm} layout="vertical" style={{ marginTop: 12 }}>
          <Form.Item name="tenant_id" label="选择要申请的租户" rules={[{ required: true, message: '请选择租户' }]}>
            <Select placeholder="选择租户" options={applyOptions} optionFilterProp="label" showSearch
              notFoundContent={applyOptions.length === 0 ? '暂无其他可申请的租户' : undefined} />
          </Form.Item>
          <Form.Item name="reason" label="申请理由">
            <Input.TextArea rows={3} placeholder="填写申请理由，供该租户管理员审批参考（可选）" />
          </Form.Item>
        </Form>
      </Modal>
    </Space>
  );
}