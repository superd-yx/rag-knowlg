'use client';
import React, { useState, useEffect } from 'react';
import { Card, Table, Button, Modal, Form, Input, Upload, Select, Tag, Space, message, Tabs } from 'antd';
import { PlusOutlined, UploadOutlined, SearchOutlined, DeleteOutlined, EditOutlined } from '@ant-design/icons';
import { knowledgeApi } from '@/services/api';
import { KnowledgeBase, KnowledgeItem } from '@/types';

export default function KnowledgePage() {
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [selectedBase, setSelectedBase] = useState<string | null>(null);
  const [searchKeyword, setSearchKeyword] = useState('');
  const [form] = Form.useForm();

  useEffect(() => {
    loadBases();
    loadItems();
  }, []);

  const loadBases = async () => {
    try {
      const res = await knowledgeApi.listBases();
      setBases(res.data.data.items || []);
    } catch {}
  };

  const loadItems = async (kbId?: string) => {
    setLoading(true);
    try {
      const res = await knowledgeApi.listItems({ kb_id: kbId, page_size: 50 });
      setItems(res.data.data.items || []);
    } catch {} finally {
      setLoading(false);
    }
  };

  const handleCreateBase = async () => {
    try {
      const values = await form.validateFields();
      await knowledgeApi.createBase(values);
      message.success('知识库创建成功');
      setCreateModalOpen(false);
      form.resetFields();
      loadBases();
    } catch {}
  };

  const handleUpload = async (file: File) => {
    if (!selectedBase) {
      message.warning('请先选择知识库');
      return;
    }
    try {
      const res = await knowledgeApi.uploadDocument(selectedBase, file);
      message.success(`上传成功，切片数: ${res.data.data.chunk_count}`);
      setUploadModalOpen(false);
      loadBases();
      loadItems(selectedBase);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '上传失败');
    }
  };

  const handleDeleteItem = async (id: string) => {
    try {
      await knowledgeApi.deleteItem(id);
      message.success('删除成功');
      loadItems();
    } catch {}
  };

  const handleSearch = async () => {
    if (!searchKeyword) {
      loadItems();
      return;
    }
    try {
      const res = await knowledgeApi.search(searchKeyword);
      setItems(res.data.data.items || []);
    } catch {}
  };

  const statusColor: Record<string, string> = {
    draft: 'default', pending_review: 'processing', approved: 'success', rejected: 'error', archived: 'warning',
  };

  const columns = [
    { title: '标题', dataIndex: 'title', key: 'title', ellipsis: true },
    { title: '类型', dataIndex: 'content_type', key: 'content_type', width: 100 },
    { title: '文件类型', dataIndex: 'file_type', key: 'file_type', width: 80 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: string) => <Tag color={statusColor[s] || 'default'}>{s}</Tag> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 60 },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180,
      render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
    { title: '操作', key: 'actions', width: 120,
      render: (_: any, record: KnowledgeItem) => (
        <Space>
          <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑" />
          <Button type="text" size="small" danger icon={<DeleteOutlined />} onClick={() => handleDeleteItem(record.id)} aria-label="删除" />
        </Space>
      ),
    },
  ];

  return (
    <div>
      <Tabs defaultActiveKey="items">
        <Tabs.TabPane tab="知识条目" key="items">
          <Card>
            <Space style={{ marginBottom: 16 }}>
              <Select
                placeholder="选择知识库筛选…"
                allowClear
                style={{ width: 200 }}
                onChange={(val) => { setSelectedBase(val); loadItems(val); }}
                options={bases.map((b) => ({ label: b.name, value: b.id }))}
              />
              <Input.Search
                placeholder="搜索知识…"
                value={searchKeyword}
                onChange={(e) => setSearchKeyword(e.target.value)}
                onSearch={handleSearch}
                style={{ width: 300 }}
              />
              <Button type="primary" icon={<UploadOutlined />} onClick={() => setUploadModalOpen(true)}>
                上传文档
              </Button>
            </Space>
            <Table columns={columns} dataSource={items} rowKey="id" loading={loading}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 条` }} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识库管理" key="bases">
          <Card extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>新建知识库</Button>}>
            <Table
              dataSource={bases}
              rowKey="id"
              columns={[
                { title: '名称', dataIndex: 'name', key: 'name' },
                { title: '分类', dataIndex: 'category', key: 'category' },
                { title: '文档数', dataIndex: 'doc_count', key: 'doc_count' },
                { title: '切片数', dataIndex: 'chunk_count', key: 'chunk_count' },
                { title: '状态', dataIndex: 'status', key: 'status',
                  render: (s: string) => <Tag color={s === 'active' ? 'green' : 'default'}>{s}</Tag> },
                { title: '创建时间', dataIndex: 'created_at', key: 'created_at',
                  render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
              ]}
            />
          </Card>
        </Tabs.TabPane>
      </Tabs>

      <Modal title="新建知识库" open={createModalOpen} onOk={handleCreateBase} onCancel={() => setCreateModalOpen(false)} styles={{ body: { overscrollBehavior: 'contain' } }}>
        <Form form={form} layout="vertical">
          <Form.Item name="name" label="名称" rules={[{ required: true }]}>
            <Input placeholder="知识库名称" />
          </Form.Item>
          <Form.Item name="description" label="描述">
            <Input.TextArea rows={3} />
          </Form.Item>
          <Form.Item name="category" label="分类">
            <Select options={[
              { label: '标准作业程序(SOP)', value: 'sop' },
              { label: '技术规格书', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
              { label: '通用知识', value: 'general' },
            ]} />
          </Form.Item>
          <Form.Item name="chunk_strategy" label="切片策略" initialValue="default">
            <Select options={[
              { label: '默认', value: 'default' },
              { label: 'SOP专用', value: 'sop' },
              { label: '技术规格', value: 'technical_spec' },
              { label: '法规标准', value: 'regulation' },
            ]} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="上传文档" open={uploadModalOpen} onCancel={() => setUploadModalOpen(false)} footer={null} styles={{ body: { overscrollBehavior: 'contain' } }}>
        <Form.Item label="目标知识库" required>
          <Select
            placeholder="选择知识库"
            style={{ width: '100%' }}
            onChange={(val) => setSelectedBase(val)}
            options={bases.map((b) => ({ label: b.name, value: b.id }))}
          />
        </Form.Item>
        <Upload.Dragger
          accept=".pdf,.docx,.doc,.xlsx,.xls,.txt,.csv,.png,.jpg,.jpeg"
          beforeUpload={(file) => { handleUpload(file); return false; }}
          showUploadList={false}
        >
          <p><UploadOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
          <p>点击或拖拽文件到此区域上传</p>
          <p style={{ color: '#999' }}>支持 PDF, Word, Excel, TXT, 图片等格式</p>
        </Upload.Dragger>
      </Modal>
    </div>
  );
}