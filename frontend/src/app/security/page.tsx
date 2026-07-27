'use client';
import React, { useState } from 'react';
import { Card, Button, Tag, Descriptions, Table, Modal, message } from 'antd';
import { KeyOutlined, SafetyCertificateOutlined, LockOutlined } from '@ant-design/icons';
import { useAuthStore } from '@/stores';
import { authApi } from '@/services/api';
import { nowBeijing } from '@/lib/time';

/**
 * 安全设置页（Task 19.6）
 * 占位实现：展示密码强度、MFA 状态、会话列表，提供修改密码与 MFA 启用入口。
 */
export default function SecurityPage() {
  const { user } = useAuthStore();
  const [mfaLoading, setMfaLoading] = useState(false);
  const [mfaModalOpen, setMfaModalOpen] = useState(false);
  const [mfaData, setMfaData] = useState<any>(null);

  const handleMfaSetup = async () => {
    setMfaLoading(true);
    try {
      const res = await authApi.mfaSetup();
      setMfaData(res.data?.data);
      setMfaModalOpen(true);
    } catch (err: any) {
      message.error(err.response?.data?.detail || 'MFA 启用功能暂不可用');
    } finally {
      setMfaLoading(false);
    }
  };

  // 占位会话列表
  const sessions = [
    { key: '1', device: '当前浏览器', ip: '127.0.0.1', lastActive: nowBeijing().format('YYYY-MM-DD HH:mm:ss'), current: true },
  ];

  return (
    <div>
      <h1 style={{ fontSize: 20, fontWeight: 600, marginBottom: 24 }}>安全设置</h1>

      <Card title={<><SafetyCertificateOutlined /> 账户安全</>} style={{ marginBottom: 16 }}>
        <Descriptions column={1}>
          <Descriptions.Item label="账户">{user?.username || '-'}</Descriptions.Item>
          <Descriptions.Item label="密码强度">
            <Tag color="orange">已设置</Tag>
            <Button type="link" size="small" icon={<KeyOutlined />} onClick={() => message.info('请在右上角用户菜单中修改密码')}>
              修改密码
            </Button>
          </Descriptions.Item>
          <Descriptions.Item label="多因素认证 (MFA)">
            <Tag color="default">未启用</Tag>
            <Button type="link" size="small" icon={<LockOutlined />} loading={mfaLoading} onClick={handleMfaSetup}>
              启用 MFA
            </Button>
          </Descriptions.Item>
        </Descriptions>
      </Card>

      <Card title="登录会话">
        <Table
          dataSource={sessions}
          rowKey="key"
          pagination={false}
          size="small"
          columns={[
            { title: '设备', dataIndex: 'device', key: 'device' },
            { title: 'IP 地址', dataIndex: 'ip', key: 'ip' },
            { title: '最后活跃时间', dataIndex: 'lastActive', key: 'lastActive' },
            { title: '状态', key: 'current', render: (_: any, r: any) => r.current ? <Tag color="green">当前</Tag> : <Tag>历史</Tag> },
          ]}
        />
      </Card>

      <Modal title="启用 MFA" open={mfaModalOpen} onCancel={() => setMfaModalOpen(false)} footer={null}>
        {mfaData ? (
          <div>
            <p>请使用认证应用扫描以下内容完成 MFA 绑定：</p>
            <pre style={{ background: '#fafafa', padding: 12, borderRadius: 4 }}>{JSON.stringify(mfaData, null, 2)}</pre>
          </div>
        ) : (
          <div style={{ textAlign: 'center', padding: 24, color: '#999' }}>加载中…</div>
        )}
      </Modal>
    </div>
  );
}
