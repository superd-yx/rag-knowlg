'use client';
import React, { useEffect, useState } from 'react';
import { Select, Spin, Divider, Button, Modal, Form, Input, message } from 'antd';
import { KeyOutlined } from '@ant-design/icons';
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
  // 下拉展开态（用于旋转 caret）
  const [open, setOpen] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    authApi.getMyTenants()
      .then((res) => {
        if (!active) return;
        const items = (res.data?.data || []).map((t: any) => ({ label: t.name || t.code, value: t.id }));
        setTenants(items);
        // 校验兜底：当前选中租户不在可访问列表中时，回退到第一个租户并清理过期缓存，
        // 避免出现"租户丢失 / 选择器无选项"（过期 current_tenant_id 会使后续请求全部 400）。
        const cur = useAuthStore.getState().currentTenantId;
        if (cur && !items.some((t) => t.value === cur)) {
          setCurrentTenantId(items[0]?.value ?? null);
        } else if (!cur && items.length > 0) {
          // 首次登录未选中租户：落到第一个可访问租户，保证数据按租户加载
          setCurrentTenantId(items[0].value);
        }
      })
      .catch(() => {
        // 拉取失败（如临时限流 429）：不破坏当前已加载的租户列表；
        // 若确有已选中租户则保留，避免把选项误清为空。
        if (active && !useAuthStore.getState().currentTenantId) {
          setCurrentTenantId(tenants[0]?.value ?? null);
        }
      })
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
    <>
      {/* 租户切换器：对齐设计稿 .ts-trigger —— 默认透明底/透明边框，悬浮显示 --bg-hover，
          前置 16px 楼盘 building 图标(accent-primary)，后缀 caret 展开时旋转 180°，整体无显式边框 */}
      <span
        className="topbar-tenant-select"
        onMouseEnter={(e) => { e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)'; e.currentTarget.style.borderColor = 'var(--border-default, #E8E6E1)'; }}
        onMouseLeave={(e) => { if (!open) { e.currentTarget.style.background = 'transparent'; e.currentTarget.style.borderColor = 'transparent'; } }}
        style={{ display: 'inline-flex', alignItems: 'center', gap: 8, width: 180, padding: '4px 10px', height: 36, borderRadius: 8, background: 'transparent', border: '1px solid transparent', cursor: 'pointer', transition: 'background 120ms, border-color 120ms' }}
      >
        {/* 设计稿楼盘 building 图标 */}
        <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="var(--accent-primary, #2D3B5E)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0 }}><path d="M3 21h18M5 21V7l8-4v18M19 21V11l-6-4"/><path d="M9 9v.01M9 12v.01M9 15v.01M9 18v.01"/></svg>
        <Select
          style={{ flex: 1, minWidth: 0, fontSize: 13, color: 'var(--text-primary, #1A1A2E)', background: 'transparent' }}
          variant="borderless"
          placeholder="选择租户"
          value={selected}
          onChange={handleChange}
          open={open}
          onDropdownVisibleChange={setOpen}
          loading={loading}
          options={tenants}
          showSearch
          optionFilterProp="label"
          popupMatchSelectWidth={false}
          popupClassName="topbar-tenant-popup"
          notFoundContent={loading ? <Spin size="small" /> : '暂无可用租户'}
          aria-label="切换租户"
          dropdownRender={(menu) => (
            <>
              {/* 下拉选中/悬浮项高亮为 --bg-active(232,234,240)，对齐设计稿 */}
              <style>{`.topbar-tenant-popup .ant-select-item-option-selected, .topbar-tenant-popup .ant-select-item-option-active { background-color: var(--bg-active, #E8EAF0) !important; }`}</style>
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
        {/* 展开旋转 180° 的 caret */}
        <svg className="ts-caret" width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" style={{ flexShrink: 0, transform: open ? 'rotate(180deg)' : 'none', transition: 'transform 150ms', color: 'var(--text-secondary, #5A5A6E)' }}><path d="m6 9 6 6 6-6"/></svg>
      </span>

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
    </>
  );
}