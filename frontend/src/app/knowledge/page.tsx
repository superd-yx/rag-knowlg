'use client';
import React, { useState, useEffect, useMemo } from 'react';
import { Card, Table, Button, Modal, Form, Input, Upload, Select, Tag, Space, message, Tabs } from 'antd';
import { PlusOutlined, UploadOutlined, SearchOutlined, DeleteOutlined, EditOutlined } from '@ant-design/icons';
import { knowledgeApi } from '@/services/api';
import { KnowledgeBase, KnowledgeItem } from '@/types';
import QAPairsTab from './qa-pairs-tab';

export default function KnowledgePage() {
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [selectedBase, setSelectedBase] = useState<string | null>(null);
  const [searchKeyword, setSearchKeyword] = useState('');
  const [baseSearchKeyword, setBaseSearchKeyword] = useState('');
  const [form] = Form.useForm();
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<KnowledgeItem | null>(null);
  const [editForm] = Form.useForm();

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
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      } else if (err.errorFields) {
        // form validation error, ignore
      } else {
        message.error('操作失败');
      }
    }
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
    } catch (err: any) {
      message.error(err.response?.data?.detail || '删除失败');
    }
  };

  const handleEdit = (record: KnowledgeItem) => {
    setEditingItem(record);
    editForm.setFieldsValue({
      title: record.title,
      content: record.content,
    });
    setEditModalOpen(true);
  };

  const handleEditSubmit = async () => {
    if (!editingItem) return;
    try {
      const values = await editForm.validateFields();
      await knowledgeApi.updateItem(editingItem.id, values);
      message.success('更新成功');
      setEditModalOpen(false);
      setEditingItem(null);
      loadItems();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const filteredItems = useMemo(() => {
    if (!searchKeyword.trim()) return items;
    const kw = searchKeyword.trim().toLowerCase();
    return items.filter((item) =>
      (item.title || '').toLowerCase().includes(kw) ||
      (item.content || '').toLowerCase().includes(kw) ||
      (item.id || '').toLowerCase().includes(kw)
    );
  }, [items, searchKeyword]);

  const filteredBases = useMemo(() => {
    if (!baseSearchKeyword.trim()) return bases;
    const kw = baseSearchKeyword.trim().toLowerCase();
    return bases.filter((b) =>
      (b.name || '').toLowerCase().includes(kw) ||
      (b.description || '').toLowerCase().includes(kw) ||
      (b.category || '').toLowerCase().includes(kw)
    );
  }, [bases, baseSearchKeyword]);

  const statusColor: Record<string, string> = {
    draft: 'default', pending_review: 'processing', approved: 'success', rejected: 'error', archived: 'warning',
  };

  const columns = [
    { title: '知识条目ID', dataIndex: 'id', key: 'id', width: 120, ellipsis: true, render: (id: string) => id ? id.substring(0, 8) + '...' : '-' },
    { title: '知识条目名称', dataIndex: 'title', key: 'title', ellipsis: true },
    { title: '类型', dataIndex: 'content_type', key: 'content_type', width: 100 },
    { title: '文件类型', dataIndex: 'file_type', key: 'file_type', width: 80 },
    { title: '状态', dataIndex: 'status', key: 'status', width: 100,
      render: (s: string) => <Tag color={statusColor[s] || 'default'}>{s}</Tag> },
    { title: '版本', dataIndex: 'version', key: 'version', width: 60 },
    { title: '创建者', dataIndex: 'created_by_name', key: 'created_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '最后修改人', dataIndex: 'updated_by_name', key: 'updated_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '审批人', dataIndex: 'approved_by_name', key: 'approved_by_name', width: 140, render: (text: string) => text || '-' },
    { title: '创建时间', dataIndex: 'created_at', key: 'created_at', width: 180,
      render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
    { title: '最后修改时间', dataIndex: 'updated_at', key: 'updated_at', width: 180,
      render: (text: string) => text ? new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(text)) : '-' },
    { title: '操作', key: 'actions', width: 120,
      render: (_: any, record: KnowledgeItem) => (
        <Space>
          <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑" onClick={() => handleEdit(record)} />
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
                prefix={<SearchOutlined />}
                style={{ width: 300 }}
              />
              <Button type="primary" icon={<UploadOutlined />} onClick={() => setUploadModalOpen(true)}>
                上传文档
              </Button>
            </Space>
            <Table columns={columns} dataSource={filteredItems} rowKey="id" loading={loading}
              pagination={{ pageSize: 20, showTotal: (t) => `共 ${t} 条` }} />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识库管理" key="bases">
          <Card extra={<Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>新建知识库</Button>}>
            <Space style={{ marginBottom: 16 }}>
              <Input.Search
                placeholder="搜索知识库…"
                value={baseSearchKeyword}
                onChange={(e) => setBaseSearchKeyword(e.target.value)}
                prefix={<SearchOutlined />}
                style={{ width: 300 }}
              />
            </Space>
            <Table
              dataSource={filteredBases}
              rowKey="id"
              columns={[
                { title: '名称', dataIndex: 'name', key: 'name' },
                { title: '分类', dataIndex: 'category', key: 'category' },
                { title: '文档数', dataIndex: 'doc_count', key: 'doc_count' },
                { title: '切片数', dataIndex: 'chunk_count', key: 'chunk_count' },
                { title: '状态', dataIndex: 'status', key: 'status',
                  render: (s: string) => <Tag color={s === 'active' ? 'green' : 'default'}>{s}</Tag> },
                { title: '创建者', dataIndex: 'created_by_name', key: 'created_by_name', width: 140, render: (text: string) => text || '-' },
                { title: '创建时间', dataIndex: 'created_at', key: 'created_at',
                  render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
              ]}
            />
          </Card>
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识问答对" key="qa">
          <QAPairsTab />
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
        <Form layout="vertical">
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
        </Form>
      </Modal>

      <Modal title="编辑知识条目" open={editModalOpen} onOk={handleEditSubmit} onCancel={() => { setEditModalOpen(false); setEditingItem(null); }} width={600}>
        <Form form={editForm} layout="vertical">
          <Form.Item label="标题" name="title" rules={[{ required: true, message: '请输入标题' }]}>
            <Input placeholder="知识条目标题" />
          </Form.Item>
          <Form.Item label="内容" name="content">
            <Input.TextArea rows={8} placeholder="知识条目内容" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}