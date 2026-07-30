'use client';

import { useState, useEffect } from 'react';
import { Card, Table, Button, Input, Modal, Form, Select, Tag, Space, message, Upload, Popconfirm } from 'antd';
import { PlusOutlined, SearchOutlined, ThunderboltOutlined, UploadOutlined, EditOutlined, DeleteOutlined } from '@ant-design/icons';
import { knowledgeApi } from '@/services/api';
import type { QAPair, KnowledgeItem, KnowledgeBase } from '@/types';
import type { ColumnsType } from 'antd/es/table';

export default function QAPairsTab() {
  const [qaPairs, setQaPairs] = useState<QAPair[]>([]);
  const [loading, setLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [importModalOpen, setImportModalOpen] = useState(false);
  const [generateModalOpen, setGenerateModalOpen] = useState(false);
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingQA, setEditingQA] = useState<QAPair | null>(null);
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [newItemModalOpen, setNewItemModalOpen] = useState(false);
  const [newItemLoading, setNewItemLoading] = useState(false);
  const [selectedRowKeys, setSelectedRowKeys] = useState<string[]>([]);
  const [selectedBaseId, setSelectedBaseId] = useState<string | undefined>(undefined);
  const [selectedItemId, setSelectedItemId] = useState<string | undefined>(undefined);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();
  const [newItemForm] = Form.useForm();
  const [importText, setImportText] = useState('');
  const [pageSize, setPageSize] = useState(10);

  useEffect(() => {
    loadQAPairs();
    loadItems();
    loadBases();
  }, []);

  const loadQAPairs = async (searchKeyword?: string) => {
    setLoading(true);
    try {
      let res;
      if (searchKeyword && searchKeyword.trim()) {
        res = await knowledgeApi.searchQAPairs(searchKeyword.trim());
      } else {
        const params: any = { page_size: 50 };
        if (selectedBaseId) params.kb_id = selectedBaseId;
        if (selectedItemId) params.knowledge_id = selectedItemId;
        res = await knowledgeApi.listQAPairs(params);
      }
      setQaPairs(res.data.data.items || []);
    } catch (err) {
      console.error('Failed to load QA pairs:', err);
    } finally {
      setLoading(false);
    }
  };

  const loadItems = async () => {
    try {
      // 仅加载已审核入库的知识条目（pending/failed 状态无完整切片内容，无法用于关联/生成 QA 对）
      const res = await knowledgeApi.listItems({ page_size: 100, status: 'approved' });
      setItems(res.data.data.items || []);
    } catch (err) {
      console.error('Failed to load items:', err);
    }
  };

  const loadBases = async () => {
    try {
      const res = await knowledgeApi.listBases();
      setBases(res.data.data.items || []);
    } catch (err) {
      console.error('Failed to load bases:', err);
    }
  };

  const handleCreateNewItem = async () => {
    try {
      const values = await newItemForm.validateFields();
      setNewItemLoading(true);
      const res = await knowledgeApi.createItem({
        kb_id: values.kb_id,
        title: values.title,
        content: values.content || '',
      });
      const newId = res.data.data.id;
      message.success('知识条目创建成功');
      await loadItems();
      form.setFieldValue('knowledge_id', newId);
      setNewItemModalOpen(false);
      newItemForm.resetFields();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    } finally {
      setNewItemLoading(false);
    }
  };

  const openNewItemModal = () => {
    newItemForm.resetFields();
    loadBases();
    setNewItemModalOpen(true);
  };

  const handleSearch = () => {
    loadQAPairs(keyword);
  };

  const handleAdd = async () => {
    try {
      const values = await form.validateFields();
      await knowledgeApi.createQAPair(values);
      message.success('问答对创建成功');
      setAddModalOpen(false);
      form.resetFields();
      loadQAPairs(keyword);
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleEdit = (record: QAPair) => {
    setEditingQA(record);
    editForm.setFieldsValue({
      question: record.question,
      answer: record.answer,
      qa_type: record.qa_type,
      status: record.status,
    });
    setEditModalOpen(true);
  };

  const handleEditSubmit = async () => {
    if (!editingQA) return;
    try {
      const values = await editForm.validateFields();
      await knowledgeApi.updateQAPair(editingQA.id, values);
      message.success('问答对更新成功');
      setEditModalOpen(false);
      loadQAPairs(keyword);
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await knowledgeApi.deleteQAPair(id);
      message.success('问答对删除成功');
      setSelectedRowKeys(prev => prev.filter(k => k !== id));
      loadQAPairs(keyword);
    } catch (err) {
      message.error('删除失败');
    }
  };

  const handleBatchDelete = async () => {
    try {
      await knowledgeApi.batchDeleteQAPairs(selectedRowKeys);
      message.success(`成功删除 ${selectedRowKeys.length} 个问答对`);
      setSelectedRowKeys([]);
      loadQAPairs(keyword);
    } catch (err) {
      message.error('批量删除失败');
    }
  };

  const filteredItems = selectedBaseId
    ? items.filter(item => item.kb_id === selectedBaseId)
    : items;

  const handleBaseChange = (val: string | undefined) => {
    setSelectedBaseId(val);
    setSelectedItemId(undefined);
  };

  const handleGenerate = async () => {
    try {
      const values = await form.validateFields();
      if (!values.knowledge_id) {
        message.warning('请选择知识条目');
        return;
      }
      const res = await knowledgeApi.generateQAPairs(values.knowledge_id);
      message.success(res.data.message || '问答对生成成功');
      setGenerateModalOpen(false);
      form.resetFields();
      loadQAPairs();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleBatchImport = async () => {
    try {
      if (!importText.trim()) {
        message.warning('请输入问答对内容');
        return;
      }
      const pairs: any[] = [];
      // 始终以表单中选中的知识条目作为默认值，避免 JSON 解析成功但未取到 knowledge_id 时丢失
      let knowledgeId = form.getFieldValue('knowledge_id') || '';

      // Try to parse as JSON first
      try {
        const jsonData = JSON.parse(importText);
        if (jsonData && typeof jsonData === 'object' && !Array.isArray(jsonData)) {
          if (jsonData.knowledge_id) {
            knowledgeId = jsonData.knowledge_id;
          }
          if (jsonData.pairs && Array.isArray(jsonData.pairs)) {
            // 标准格式: {"knowledge_id":"xxx","pairs":[...]}
            pairs.push(...jsonData.pairs);
          } else {
            // 扁平格式: {"问题1":"答案1","问题2":"答案2"}
            for (const [q, a] of Object.entries(jsonData)) {
              if (q === 'knowledge_id') continue;
              if (q && a !== undefined && a !== null) {
                pairs.push({ question: String(q), answer: String(a) });
              }
            }
          }
        } else if (Array.isArray(jsonData)) {
          // 数组格式: [{"question":"...","answer":"..."}, ...]
          for (const item of jsonData) {
            if (item && item.question !== undefined && item.answer !== undefined) {
              pairs.push({ question: String(item.question), answer: String(item.answer) });
            }
          }
        }
      } catch {
        // Parse as TSV: question\tanswer per line
        const lines = importText.trim().split('\n').filter(l => l.trim());
        for (const line of lines) {
          const parts = line.split('\t');
          if (parts.length >= 2) {
            pairs.push({ question: parts[0].trim(), answer: parts[1].trim() });
          }
        }
      }

      if (!knowledgeId) {
        message.warning('请先选择知识条目');
        return;
      }
      if (pairs.length === 0) {
        message.warning('未解析到有效的问答对，请使用JSON或每行"问题\\t答案"格式');
        return;
      }

      const res = await knowledgeApi.batchImportQAPairs({ knowledge_id: knowledgeId, pairs });
      message.success(res.data.message || '批量导入成功');
      setImportModalOpen(false);
      setImportText('');
      form.resetFields();
      loadQAPairs();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleFileUpload = (file: File) => {
    const reader = new FileReader();
    reader.onload = (e) => {
      setImportText(e.target?.result as string);
    };
    reader.readAsText(file);
    return false;
  };

  const columns: ColumnsType<QAPair> = [
    {
      title: '问题',
      dataIndex: 'question',
      key: 'question',
      ellipsis: true,
      width: 300,
    },
    {
      title: '答案',
      dataIndex: 'answer',
      key: 'answer',
      ellipsis: true,
      width: 350,
    },
    {
      title: '类型',
      dataIndex: 'qa_type',
      key: 'qa_type',
      width: 100,
      render: (text: string) => {
        if (text === 'manual') return <Tag>手动</Tag>;
        if (text === 'auto') return <Tag color="blue">自动</Tag>;
        return text ? <Tag>{text}</Tag> : '-';
      },
    },
    {
      title: '状态',
      dataIndex: 'status',
      key: 'status',
      width: 100,
      render: (text: string) => {
        if (text === 'pending_review') return <Tag color="orange">待审核</Tag>;
        if (text === 'approved') return <Tag color="green">已审核</Tag>;
        if (text === 'rejected') return <Tag color="red">已驳回</Tag>;
        return <Tag>{text}</Tag>;
      },
    },
    {
      title: '被问次数',
      dataIndex: 'ask_count',
      key: 'ask_count',
      width: 100,
      sorter: (a, b) => a.ask_count - b.ask_count,
      render: (count: number) => <span style={{ fontVariantNumeric: 'tabular-nums', fontWeight: count > 5 ? 'bold' : 'normal', color: count > 5 ? '#1677ff' : undefined }}>{count || 0}</span>,
    },
    {
      title: '创建时间',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (text: string) => new Intl.DateTimeFormat('zh-CN', { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' }).format(new Date(text)),
    },
    {
      title: '操作',
      key: 'actions',
      width: 120,
      render: (_: any, record: QAPair) => (
        <Space>
          <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑问答对" onClick={() => handleEdit(record)} />
          <Popconfirm title="确定删除此问答对？" onConfirm={() => handleDelete(record.id)}>
            <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="删除问答对" />
          </Popconfirm>
        </Space>
      ),
    },
  ];

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      <Card>
        <Space style={{ marginBottom: 12 }} wrap>
          <Select
            placeholder="选择知识库"
            allowClear
            style={{ width: 200 }}
            value={selectedBaseId}
            onChange={handleBaseChange}
            options={bases.map(b => ({ label: b.name, value: b.id }))}
          />
          <Select
            placeholder="选择知识条目"
            allowClear
            style={{ width: 200 }}
            value={selectedItemId}
            onChange={(val) => { setSelectedItemId(val); }}
            options={filteredItems.map(i => ({ label: i.title, value: i.id }))}
          />
        </Space>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 16, flexWrap: 'wrap', gap: 8 }}>
          <Space>
            <Input
              placeholder="搜索问答对"
              value={keyword}
              onChange={(e) => setKeyword(e.target.value)}
              onPressEnter={handleSearch}
              style={{ width: 250 }}
              prefix={<SearchOutlined />}
              allowClear
            />
            <Button onClick={handleSearch}>搜索</Button>
          </Space>
          <Space wrap>
            {selectedRowKeys.length > 0 && (
              <Popconfirm title={`确定删除选中的 ${selectedRowKeys.length} 个问答对？`} onConfirm={handleBatchDelete}>
                <Button danger>批量删除 ({selectedRowKeys.length})</Button>
              </Popconfirm>
            )}
            <Button type="primary" icon={<PlusOutlined />} onClick={() => { form.resetFields(); setAddModalOpen(true); }}>新增问答对</Button>
            <Button icon={<UploadOutlined />} onClick={() => { form.resetFields(); setImportModalOpen(true); }}>批量导入</Button>
            <Button icon={<ThunderboltOutlined />} onClick={() => { form.resetFields(); setGenerateModalOpen(true); }}>智能生成</Button>
          </Space>
        </div>

        <Table
          columns={columns}
          dataSource={qaPairs}
          rowKey="id"
          loading={loading}
          rowSelection={{
            selectedRowKeys,
            onChange: (keys) => setSelectedRowKeys(keys as string[]),
          }}
          pagination={{
            pageSize: pageSize,
            showSizeChanger: true,
            pageSizeOptions: ['10', '20', '50', '100'],
            showTotal: (total) => `共 ${total} 条`,
            onShowSizeChange: (_current, size) => setPageSize(size),
            onChange: (_page, size) => setPageSize(size),
          }}
          scroll={{ x: 1200 }}
        />
      </Card>

      {/* 新增问答对 Modal */}
      <Modal title="新增问答对" open={addModalOpen} onOk={handleAdd} onCancel={() => setAddModalOpen(false)} width={600}>
        <Form form={form} layout="vertical">
          <Form.Item label="关联知识条目" required style={{ marginBottom: 0 }}>
            <Space.Compact style={{ width: '100%' }}>
              <Form.Item name="knowledge_id" rules={[{ required: true, message: '请选择知识条目' }]} style={{ flex: 1, marginRight: 0 }}>
                <Select placeholder="选择知识条目" showSearch optionFilterProp="children">
                  {items.map((item) => (
                    <Select.Option key={item.id} value={item.id}>{item.title}</Select.Option>
                  ))}
                </Select>
              </Form.Item>
              <Button icon={<PlusOutlined />} onClick={openNewItemModal} title="新增知识条目" />
            </Space.Compact>
          </Form.Item>
          <Form.Item label="问题" name="question" rules={[{ required: true, message: '请输入问题' }]} style={{ marginTop: 16 }}>
            <Input.TextArea rows={2} placeholder="请输入问题" />
          </Form.Item>
          <Form.Item label="答案" name="answer" rules={[{ required: true, message: '请输入答案' }]}>
            <Input.TextArea rows={4} placeholder="请输入答案" />
          </Form.Item>
          <Form.Item label="类型" name="qa_type">
            <Select placeholder="选择类型" allowClear>
              <Select.Option value="factual">事实型</Select.Option>
              <Select.Option value="reasoning">推理型</Select.Option>
              <Select.Option value="procedural">流程型</Select.Option>
              <Select.Option value="manual">手动</Select.Option>
            </Select>
          </Form.Item>
        </Form>
      </Modal>

      {/* 批量导入 Modal */}
      <Modal title="批量导入问答对" open={importModalOpen} onOk={handleBatchImport} onCancel={() => setImportModalOpen(false)} width={700}>
        <Form form={form} layout="vertical">
          <Form.Item label="关联知识条目" name="knowledge_id" rules={[{ required: true, message: '请选择知识条目' }]}>
            <Select placeholder="选择知识条目" showSearch optionFilterProp="children">
              {items.map((item) => (
                <Select.Option key={item.id} value={item.id}>{item.title}</Select.Option>
              ))}
            </Select>
          </Form.Item>
        </Form>
        <div style={{ marginBottom: 8 }}>
          <Upload showUploadList={false} beforeUpload={handleFileUpload} accept=".json,.csv,.txt">
            <Button icon={<UploadOutlined />}>上传文件</Button>
          </Upload>
          <span style={{ marginLeft: 8, color: '#999', fontSize: 12 }}>支持 JSON 或每行"问题\\t答案"格式</span>
        </div>
        <Input.TextArea
          rows={10}
          placeholder={'JSON格式:\n{"knowledge_id":"xxx","pairs":[{"question":"...","answer":"..."}]}\n\n或每行格式:\n问题1\\t答案1\n问题2\\t答案2'}
          value={importText}
          onChange={(e) => setImportText(e.target.value)}
        />
      </Modal>

      {/* 智能生成 Modal */}
      <Modal title="智能生成问答对" open={generateModalOpen} onOk={handleGenerate} onCancel={() => setGenerateModalOpen(false)} width={600}>
        <Form form={form} layout="vertical">
          <Form.Item label="选择知识条目" name="knowledge_id" rules={[{ required: true, message: '请选择知识条目' }]}>
            <Select placeholder="选择知识条目" showSearch optionFilterProp="children">
              {items.map((item) => (
                <Select.Option key={item.id} value={item.id}>{item.title}</Select.Option>
              ))}
            </Select>
          </Form.Item>
          <div style={{ color: '#999', fontSize: 13 }}>
            系统将自动解析该知识条目的文档切片内容，生成高质量问答对。生成后可在列表中查看和编辑。
          </div>
        </Form>
      </Modal>

      {/* 编辑问答对 Modal */}
      <Modal title="编辑问答对" open={editModalOpen} onOk={handleEditSubmit} onCancel={() => setEditModalOpen(false)} width={600}>
        <Form form={editForm} layout="vertical">
          <Form.Item label="问题" name="question" rules={[{ required: true, message: '请输入问题' }]}>
            <Input.TextArea rows={2} />
          </Form.Item>
          <Form.Item label="答案" name="answer" rules={[{ required: true, message: '请输入答案' }]}>
            <Input.TextArea rows={4} />
          </Form.Item>
          <Form.Item label="类型" name="qa_type">
            <Select allowClear>
              <Select.Option value="factual">事实型</Select.Option>
              <Select.Option value="reasoning">推理型</Select.Option>
              <Select.Option value="procedural">流程型</Select.Option>
              <Select.Option value="manual">手动</Select.Option>
            </Select>
          </Form.Item>
          <Form.Item label="状态" name="status">
            <Select>
              <Select.Option value="approved">已通过</Select.Option>
              <Select.Option value="pending_review">待审核</Select.Option>
              <Select.Option value="rejected">已驳回</Select.Option>
            </Select>
          </Form.Item>
        </Form>
      </Modal>

      {/* 新增知识条目 Modal */}
      <Modal
        title="新增知识条目"
        open={newItemModalOpen}
        onOk={handleCreateNewItem}
        confirmLoading={newItemLoading}
        onCancel={() => setNewItemModalOpen(false)}
        width={500}
      >
        <Form form={newItemForm} layout="vertical">
          <Form.Item label="所属知识库" name="kb_id" rules={[{ required: true, message: '请选择知识库' }]}>
            <Select placeholder="选择知识库" showSearch optionFilterProp="children">
              {bases.map((base) => (
                <Select.Option key={base.id} value={base.id}>{base.name}</Select.Option>
              ))}
            </Select>
          </Form.Item>
          <Form.Item label="标题" name="title" rules={[{ required: true, message: '请输入知识条目标题' }]}>
            <Input placeholder="请输入知识条目标题" />
          </Form.Item>
          <Form.Item label="内容" name="content">
            <Input.TextArea rows={4} placeholder="请输入知识条目内容（选填）" />
          </Form.Item>
        </Form>
      </Modal>
    </div>
  );
}
