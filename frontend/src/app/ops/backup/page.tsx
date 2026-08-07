'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Space, message, Tag, Modal, Typography } from 'antd';
import { SaveOutlined, ReloadOutlined, CloudUploadOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const { Text } = Typography;

export default function BackupPage() {
  const [backups, setBackups] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [triggering, setTriggering] = useState(false);

  const loadBackups = async () => {
    setLoading(true);
    try {
      const res = await opsApi.getBackups();
      const data = res.data?.data || res.data || {};
      setBackups(data.items || []);
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载备份列表失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadBackups();
  }, []);

  const handleTriggerBackup = async () => {
    setTriggering(true);
    try {
      await opsApi.triggerBackup();
      message.success('备份任务已触发');
      loadBackups();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '触发备份失败');
    } finally {
      setTriggering(false);
    }
  };

  const columns = [
    {
      title: '备份文件',
      dataIndex: 'name',
      key: 'name',
      render: (v: string) => <Text code>{v}</Text>,
    },
    {
      title: '大小',
      dataIndex: 'size_display',
      key: 'size_display',
      width: 120,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 200,
      render: (v: string) => v ? new Date(v).toLocaleString() : '-',
    },
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_: any, record: any) => (
        <Button type="link" size="small" icon={<CloudUploadOutlined />}>
          恢复
        </Button>
      ),
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>
          <SaveOutlined style={{ marginRight: 8 }} />
          备份管理
        </h1>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={loadBackups} loading={loading}>
            刷新
          </Button>
          <Button
            type="primary"
            icon={<SaveOutlined />}
            onClick={handleTriggerBackup}
            loading={triggering}
          >
            手动备份
          </Button>
        </Space>
      </div>

      <Card style={{ borderRadius: 12 }}>
        <Table
          columns={columns}
          dataSource={backups}
          rowKey="name"
          loading={loading}
          size="small"
          pagination={false}
          locale={{ emptyText: '暂无备份记录，点击"手动备份"创建第一个备份' }}
        />
      </Card>
    </div>
  );
}