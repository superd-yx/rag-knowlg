'use client';
import React, { useState, useEffect, useMemo } from 'react';
import { Card, Table, Button, Modal, Form, Input, Upload, Select, Tag, Space, message, Tabs, Drawer, Switch, Progress, Alert } from 'antd';
import { PlusOutlined, UploadOutlined, SearchOutlined, DeleteOutlined, EditOutlined, HistoryOutlined, ExclamationCircleOutlined, SettingOutlined, FolderOpenOutlined, InboxOutlined } from '@ant-design/icons';
import { knowledgeApi, analyticsApi, approvalApi, API_BASE } from '@/services/api';
import { KnowledgeBase, KnowledgeItem, KnowledgeVersion, VersionDiff, CLASSIFICATION_LABELS } from '@/types';
import VersionDiffViewer from '@/components/knowledge/VersionDiffViewer';
import KnowledgeTable from '@/components/knowledge/KnowledgeTable';
import VersionDrawer from '@/components/knowledge/VersionDrawer';
import KbManageDrawer from '@/components/knowledge/KbManageDrawer';
import QAPairsTab from './qa-pairs-tab';

export default function KnowledgePage() {
  const [bases, setBases] = useState<KnowledgeBase[]>([]);
  const [items, setItems] = useState<KnowledgeItem[]>([]);
  const [loading, setLoading] = useState(false);
  const [createModalOpen, setCreateModalOpen] = useState(false);
  const [uploadModalOpen, setUploadModalOpen] = useState(false);
  const [selectedBase, setSelectedBase] = useState<string | null>(null);
  const [searchKeyword, setSearchKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState<string | null>(null);
  const [baseSearchKeyword, setBaseSearchKeyword] = useState('');
  const [form] = Form.useForm();
  const [editModalOpen, setEditModalOpen] = useState(false);
  const [editingItem, setEditingItem] = useState<KnowledgeItem | null>(null);
  const [editForm] = Form.useForm();
  // Task 13.6: 版本历史抽屉相关状态
  const [versionDrawerOpen, setVersionDrawerOpen] = useState(false);
  const [versionItem, setVersionItem] = useState<KnowledgeItem | null>(null);
  const [versions, setVersions] = useState<KnowledgeVersion[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [diffModalOpen, setDiffModalOpen] = useState(false);
  const [diffData, setDiffData] = useState<VersionDiff | null>(null);
  const [diffLoading, setDiffLoading] = useState(false);
  const [diffTitle, setDiffTitle] = useState('');
  // 模块 A：上传文档时密级选择 + KB 管理抽屉
  const [uploadClassification, setUploadClassification] = useState<string>('internal');
  const [kbManageOpen, setKbManageOpen] = useState(false);
  const [managingKb, setManagingKb] = useState<KnowledgeBase | null>(null);
  // B7: 批量上传
  const [batchUploadModalOpen, setBatchUploadModalOpen] = useState(false);
  const [batchUploadBase, setBatchUploadBase] = useState<string | null>(null);
  const [batchUploadClassification, setBatchUploadClassification] = useState<string>('internal');
  const [batchUploadAutoApprove, setBatchUploadAutoApprove] = useState(false);
  const [batchUploading, setBatchUploading] = useState(false);
  const [batchUploadFileList, setBatchUploadFileList] = useState<File[]>([]);
  const [batchUploadProgress, setBatchUploadProgress] = useState<{ done: number; total: number; success: number; failed: number; errors: string[] }>({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
  // B12: 驳回重新上传弹窗
  const [reuploadModalOpen, setReuploadModalOpen] = useState(false);
  const [reuploadItem, setReuploadItem] = useState<KnowledgeItem | null>(null);
  const [reuploadFile, setReuploadFile] = useState<File | null>(null);
  const [reuploadClassification, setReuploadClassification] = useState<string>('internal');
  const [reuploading, setReuploading] = useState(false);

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

  const [editBaseModalOpen, setEditBaseModalOpen] = useState(false);
  const [editingBase, setEditingBase] = useState<KnowledgeBase | null>(null);
  const [editBaseForm] = Form.useForm();

  const handleEditBase = (record: KnowledgeBase) => {
    setEditingBase(record);
    editBaseForm.setFieldsValue({
      name: record.name,
      description: record.description,
      category: record.category,
      chunk_strategy: record.chunk_strategy,
    });
    setEditBaseModalOpen(true);
  };

  const handleEditBaseSubmit = async () => {
    if (!editingBase) return;
    try {
      const values = await editBaseForm.validateFields();
      await knowledgeApi.updateBase(editingBase.id, values);
      message.success('更新成功');
      setEditBaseModalOpen(false);
      setEditingBase(null);
      loadBases();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  const handleDeleteBase = (record: KnowledgeBase) => {
    Modal.confirm({
      title: '确认删除',
      icon: <ExclamationCircleOutlined />,
      content: `确定要删除知识库"${record.name}"吗？该操作不可恢复。`,
      okText: '确认删除',
      okType: 'danger',
      cancelText: '取消',
      onOk: async () => {
        try {
          await knowledgeApi.deleteBase(record.id);
          message.success('删除成功');
          loadBases();
          loadItems();
        } catch (err: any) {
          message.error(err.response?.data?.detail || '删除失败');
        }
      },
    });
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
      const res = await knowledgeApi.uploadDocument(selectedBase, file, uploadClassification);
      const data = res.data?.data || {};
      if (data.is_overwrite) {
        message.success(`已覆盖同名文件并创建新版本 v${data.new_version}，正在异步解析`);
      } else {
        message.success('文档已上传，正在异步解析');
      }
      // 埋点：上传文档
      try {
        analyticsApi.trackEvent({ event_type: 'knowledge_upload', event_data: { base_id: selectedBase } });
      } catch {}
      setUploadModalOpen(false);
      loadBases();
      loadItems(selectedBase);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '上传失败');
    }
  };

  // B7: 批量上传处理——前端自动按 50 个/批分片，串行调用 upload-batch 接口
  const handleBatchUpload = async () => {
    if (!batchUploadBase) {
      message.warning('请先选择目标知识库');
      return;
    }
    if (batchUploadFileList.length === 0) {
      message.warning('请先选择文件');
      return;
    }
    setBatchUploading(true);
    const BATCH_SIZE = 50; // 后端限制单次最多 50 个文件
    const total = batchUploadFileList.length;
    const batches: File[][] = [];
    for (let i = 0; i < total; i += BATCH_SIZE) {
      batches.push(batchUploadFileList.slice(i, i + BATCH_SIZE));
    }
    let success = 0;
    let failed = 0;
    const errors: string[] = [];
    for (let i = 0; i < batches.length; i++) {
      const batch = batches[i];
      try {
        const res = await knowledgeApi.uploadDocumentsBatch(batchUploadBase, batch, {
          classification: batchUploadClassification,
          autoApprove: batchUploadAutoApprove,
        });
        const data = res.data?.data || {};
        success += data.success_count || batch.length;
        if (data.failed_count) {
          failed += data.failed_count;
        }
        if (data.errors && Array.isArray(data.errors)) {
          errors.push(...data.errors);
        }
      } catch (err: any) {
        failed += batch.length;
        errors.push(`第 ${i + 1} 批上传失败: ${err.response?.data?.detail || err.message}`);
      }
      setBatchUploadProgress({ done: i + 1, total: batches.length, success, failed, errors });
    }
    setBatchUploading(false);
    if (failed === 0) {
      message.success(`批量上传完成：${success} 个文件已提交，正在异步解析`);
    } else if (success === 0) {
      message.error(`批量上传失败：${failed} 个文件上传失败`);
    } else {
      message.warning(`批量上传部分成功：成功 ${success} 个，失败 ${failed} 个`);
    }
    // 刷新列表
    loadBases();
    loadItems(batchUploadBase);
    if (failed === 0) {
      setBatchUploadModalOpen(false);
      setBatchUploadFileList([]);
      setBatchUploadProgress({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
    }
  };

  const openBatchUploadModal = () => {
    // 自动选中当前筛选的知识库
    setBatchUploadBase(selectedBase);
    setBatchUploadFileList([]);
    setBatchUploadProgress({ done: 0, total: 0, success: 0, failed: 0, errors: [] });
    // 自动取该 KB 的 default_classification 作为默认密级
    if (selectedBase) {
      const kb = bases.find((b) => b.id === selectedBase);
      setBatchUploadClassification(kb?.default_classification || 'internal');
    }
    setBatchUploadModalOpen(true);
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

  const handleDownload = async (record: KnowledgeItem) => {
    try {
      const token = localStorage.getItem('access_token');
      const response = await fetch(`${API_BASE}/api/v1/knowledge/items/${record.id}/file`, {
        headers: { Authorization: `Bearer ${token}` },
      });
      if (response.status === 403) {
        const errData = await response.json().catch(() => ({}));
        const detail = errData.detail;
        if (detail && typeof detail === 'object' && detail.need_approval) {
          Modal.confirm({
            title: '需要审批才能下载',
            content: `该文档密级为${CLASSIFICATION_LABELS[detail.classification as keyof typeof CLASSIFICATION_LABELS] || detail.classification}，需要发起访问审批才能下载。是否现在发起审批？`,
            okText: '发起审批',
            cancelText: '取消',
            onOk: async () => {
              try {
                await knowledgeApi.requestDocumentAccess(record.id, 'download');
                message.success('访问审批已发起，请等待审批通过后下载');
              } catch (err: any) {
                message.error(err.response?.data?.detail || '发起审批失败');
              }
            },
          });
          return;
        }
        message.error(detail?.message || (typeof detail === 'string' ? detail : '没有下载权限'));
        return;
      }
      if (!response.ok) {
        const errData = await response.json().catch(() => ({}));
        const detail = errData.detail;
        const errMsg = typeof detail === 'string' ? detail : (detail?.message || `下载失败 (HTTP ${response.status})`);
        message.error(errMsg);
        return;
      }
      const blob = await response.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const fileName = record.title || record.id;
      const fileType = record.file_type || '';
      a.download = fileType ? `${fileName}.${fileType}` : fileName;
      document.body.appendChild(a);
      a.click();
      document.body.removeChild(a);
      window.URL.revokeObjectURL(url);
    } catch (err) {
      message.error('下载失败');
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

  // 驳回后修改并重新提交审批：先更新内容，再提交审批
  const handleEditAndResubmit = async () => {
    if (!editingItem) return;
    try {
      const values = await editForm.validateFields();
      await knowledgeApi.updateItem(editingItem.id, values);
      await approvalApi.submitForApproval(editingItem.id);
      message.success('已修改并重新提交审批');
      setEditModalOpen(false);
      setEditingItem(null);
      loadItems();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    }
  };

  // 直接重新提交审批（不修改内容）
  const handleResubmit = async (record: KnowledgeItem) => {
    Modal.confirm({
      title: '重新提交审批',
      icon: <ExclamationCircleOutlined />,
      content: `确定将「${record.title}」重新提交审批吗？`,
      okText: '确定',
      cancelText: '取消',
      onOk: async () => {
        try {
          await approvalApi.submitForApproval(record.id);
          message.success('已重新提交审批');
          loadItems();
        } catch (err: any) {
          if (err.response?.data?.detail) {
            message.error(err.response.data.detail);
          }
        }
      },
    });
  };

  // B12: 驳回重新上传
  const openReuploadModal = (record: KnowledgeItem) => {
    setReuploadItem(record);
    setReuploadFile(null);
    setReuploadClassification(record.classification || 'internal');
    setReuploadModalOpen(true);
  };

  const handleReupload = async () => {
    if (!reuploadItem || !reuploadFile) {
      message.warning('请先选择要上传的文件');
      return;
    }
    setReuploading(true);
    try {
      const res = await knowledgeApi.reuploadItem(reuploadItem.id, reuploadFile, reuploadClassification);
      message.success(res.data?.message || '文档已重新上传，正在异步解析并重新进入审批流程');
      setReuploadModalOpen(false);
      setReuploadItem(null);
      setReuploadFile(null);
      loadItems();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重新上传失败');
    } finally {
      setReuploading(false);
    }
  };

  // Task 13.6: 版本历史
  const handleViewVersions = async (record: KnowledgeItem) => {
    setVersionItem(record);
    setVersionDrawerOpen(true);
    setVersionsLoading(true);
    try {
      const res = await knowledgeApi.listVersions(record.id);
      setVersions(res.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载版本历史失败');
      setVersions([]);
    } finally {
      setVersionsLoading(false);
    }
  };

  const handleViewDiff = async (record: KnowledgeItem, version: KnowledgeVersion) => {
    // 对比：指定版本 -> 当前版本
    setDiffModalOpen(true);
    setDiffLoading(true);
    setDiffTitle(`版本差异：v${version.version} → 当前(v${record.version})`);
    setDiffData(null);
    try {
      const res = await knowledgeApi.getDiff(record.id, String(version.version), 'current');
      setDiffData(res.data.data);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载差异失败');
    } finally {
      setDiffLoading(false);
    }
  };

  const handleRollback = async (record: KnowledgeItem, version: KnowledgeVersion) => {
    try {
      await knowledgeApi.rollback(record.id, version.version);
      message.success(`已回滚到版本 ${version.version}`);
      // 刷新版本列表与条目列表
      handleViewVersions(record);
      loadItems();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '回滚失败');
    }
  };

  const filteredItems = useMemo(() => {
    let result = items;
    // 状态筛选
    if (statusFilter) {
      result = result.filter((item) => item.status === statusFilter);
    }
    // 关键词搜索
    if (searchKeyword.trim()) {
      const kw = searchKeyword.trim().toLowerCase();
      result = result.filter((item) =>
        (item.title || '').toLowerCase().includes(kw) ||
        (item.content || '').toLowerCase().includes(kw) ||
        (item.id || '').toLowerCase().includes(kw)
      );
    }
    return result;
  }, [items, searchKeyword, statusFilter]);

  const filteredBases = useMemo(() => {
    if (!baseSearchKeyword.trim()) return bases;
    const kw = baseSearchKeyword.trim().toLowerCase();
    return bases.filter((b) =>
      (b.name || '').toLowerCase().includes(kw) ||
      (b.description || '').toLowerCase().includes(kw) ||
      (b.category || '').toLowerCase().includes(kw)
    );
  }, [bases, baseSearchKeyword]);

  return (
    <div>
      <Tabs defaultActiveKey="items">
        <Tabs.TabPane tab="知识条目" key="items">
          <KnowledgeTable
            items={filteredItems}
            loading={loading}
            bases={bases}
            selectedBase={selectedBase}
            searchKeyword={searchKeyword}
            statusFilter={statusFilter}
            onBaseChange={(val) => { setSelectedBase(val); loadItems(val); }}
            onSearchChange={setSearchKeyword}
            onStatusFilterChange={setStatusFilter}
            onUploadClick={() => setUploadModalOpen(true)}
            onBatchUploadClick={openBatchUploadModal}
            onEdit={handleEdit}
            onViewVersions={handleViewVersions}
            onDelete={handleDeleteItem}
            onDownload={handleDownload}
            onResubmit={handleResubmit}
            onReupload={openReuploadModal}
          />
        </Tabs.TabPane>
        <Tabs.TabPane tab="知识库管理" key="bases">
          <Card>
            <div style={{ marginBottom: 16, display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12 }}>
              <Input.Search
                placeholder="搜索知识库…"
                value={baseSearchKeyword}
                onChange={(e) => setBaseSearchKeyword(e.target.value)}
                prefix={<SearchOutlined />}
                style={{ width: 300 }}
              />
              <Button type="primary" icon={<PlusOutlined />} onClick={() => setCreateModalOpen(true)}>新建知识库</Button>
            </div>
            <Table
              dataSource={filteredBases}
              rowKey="id"
              columns={[
                { title: '知识库ID', dataIndex: 'id', key: 'id', width: 280, ellipsis: true, render: (id: string) => id || '-' },
                { title: '名称', dataIndex: 'name', key: 'name' },
                { title: '分类', dataIndex: 'category', key: 'category' },
                { title: '默认密级', dataIndex: 'default_classification', key: 'default_classification', width: 100,
                  render: (c: string) => c ? <Tag color={c === 'secret' ? 'red' : c === 'confidential' ? 'orange' : c === 'public' ? 'green' : 'blue'}>{CLASSIFICATION_LABELS[c as keyof typeof CLASSIFICATION_LABELS] || c}</Tag> : <Tag color="blue">内部公开</Tag>,
                },
                { title: '文档数', dataIndex: 'doc_count', key: 'doc_count' },
                { title: '切片数', dataIndex: 'chunk_count', key: 'chunk_count' },
                { title: '状态', dataIndex: 'status', key: 'status',
                  render: (s: string) => <Tag color={s === 'active' ? 'green' : 'default'}>{s}</Tag> },
                { title: '创建者', dataIndex: 'created_by_name', key: 'created_by_name', width: 140, render: (text: string) => text || '-' },
                { title: '创建时间', dataIndex: 'created_at', key: 'created_at',
                  render: (t: string) => new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(t)) },
                { title: '操作', key: 'actions', width: 160,
                  render: (_: any, record: KnowledgeBase) => (
                    <Space>
                      <Button type="text" size="small" icon={<SettingOutlined />} aria-label="管理" title="成员与密级策略" onClick={() => { setManagingKb(record); setKbManageOpen(true); }} />
                      <Button type="text" size="small" icon={<EditOutlined />} aria-label="编辑" onClick={() => handleEditBase(record)} />
                      <Button type="text" size="small" danger icon={<DeleteOutlined />} aria-label="删除" onClick={() => handleDeleteBase(record)} />
                    </Space>
                  ),
                },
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
          <Form.Item name="default_classification" label="默认密级" initialValue="internal" tooltip="新建条目未指定密级时取此默认值；可在管理抽屉中修改">
            <Select options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))} />
          </Form.Item>
        </Form>
      </Modal>

      <Modal title="编辑知识库" open={editBaseModalOpen} onOk={handleEditBaseSubmit} onCancel={() => { setEditBaseModalOpen(false); setEditingBase(null); }}>
        <Form form={editBaseForm} layout="vertical">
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
          <Form.Item name="chunk_strategy" label="切片策略">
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
              onChange={(val) => {
                setSelectedBase(val);
                // 自动取该 KB 的 default_classification 作为默认密级
                const kb = bases.find((b) => b.id === val);
                setUploadClassification(kb?.default_classification || 'internal');
              }}
              options={bases.map((b) => ({ label: b.name, value: b.id }))}
            />
          </Form.Item>
          <Form.Item label="密级" required tooltip="机密/绝密文档需走访问审批或 stricter 审批流程">
            <Select
              value={uploadClassification}
              onChange={setUploadClassification}
              options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))}
            />
          </Form.Item>
          <Upload.Dragger
            accept=".pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt,.txt,.csv,.png,.jpg,.jpeg"
            beforeUpload={(file) => { handleUpload(file); return false; }}
            showUploadList={false}
          >
            <p><UploadOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
            <p>点击或拖拽文件到此区域上传</p>
            <p style={{ color: '#999' }}>支持 PDF, Word, Excel, TXT, 图片等格式</p>
          </Upload.Dragger>
        </Form>
      </Modal>

      {/* B7: 批量上传 Modal */}
      <Modal
        title="批量上传文档"
        open={batchUploadModalOpen}
        onCancel={() => { if (!batchUploading) setBatchUploadModalOpen(false); }}
        footer={
          <Space>
            <Button onClick={() => setBatchUploadModalOpen(false)} disabled={batchUploading}>取消</Button>
            <Button type="primary" onClick={handleBatchUpload} loading={batchUploading} disabled={batchUploadFileList.length === 0}>
              开始上传 ({batchUploadFileList.length} 个文件)
            </Button>
          </Space>
        }
        width={640}
        styles={{ body: { overscrollBehavior: 'contain' } }}
      >
        <Form layout="vertical">
          <Form.Item label="目标知识库" required>
            <Select
              placeholder="选择知识库"
              style={{ width: '100%' }}
              value={batchUploadBase ?? undefined}
              onChange={(val) => {
                setBatchUploadBase(val);
                const kb = bases.find((b) => b.id === val);
                setBatchUploadClassification(kb?.default_classification || 'internal');
              }}
              options={bases.map((b) => ({ label: b.name, value: b.id }))}
            />
          </Form.Item>
          <Form.Item label="密级" required tooltip="机密/绝密文档需走访问审批或 stricter 审批流程">
            <Select
              value={batchUploadClassification}
              onChange={setBatchUploadClassification}
              options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))}
            />
          </Form.Item>
          <Form.Item label="跳过自动审批" tooltip="勾选后不自动创建审批工单，后续可在审批工作台统一提交">
            <Switch checked={batchUploadAutoApprove} onChange={setBatchUploadAutoApprove} />
          </Form.Item>
          <Form.Item label="选择文件" required>
            <Upload.Dragger
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt"
              multiple
              beforeUpload={(file) => {
                setBatchUploadFileList((prev) => [...prev, file]);
                return false;
              }}
              onRemove={(file) => {
                setBatchUploadFileList((prev) => prev.filter((f) => f.name !== file.name || f.size !== file.size));
              }}
              fileList={batchUploadFileList.map((f, i) => ({ uid: String(i), name: f.name, size: f.size }))}
            >
              <p><InboxOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
              <p>点击或拖拽文件到此区域（支持多选）</p>
              <p style={{ color: '#999', fontSize: 12 }}>
                支持 TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单文件最大 10MB
              </p>
              <p style={{ color: '#999', fontSize: 12 }}>
                单次最多 50 个文件/批，超过将自动分批上传
              </p>
            </Upload.Dragger>
          </Form.Item>
          {batchUploadProgress.total > 0 && (
            <Alert
              type={batchUploadProgress.failed > 0 ? (batchUploadProgress.success > 0 ? 'warning' : 'error') : 'success'}
              showIcon
              message={
                <Space direction="vertical" style={{ width: '100%' }}>
                  <span>
                    进度：{batchUploadProgress.done}/{batchUploadProgress.total} 批，
                    成功 {batchUploadProgress.success} 个，失败 {batchUploadProgress.failed} 个
                  </span>
                  <Progress
                    percent={Math.round((batchUploadProgress.done / batchUploadProgress.total) * 100)}
                    status={batchUploadProgress.failed > 0 ? 'exception' : 'active'}
                    size="small"
                  />
                  {batchUploadProgress.errors.length > 0 && (
                    <ul style={{ margin: 0, paddingLeft: 20, fontSize: 12, color: '#999' }}>
                      {batchUploadProgress.errors.slice(-5).map((e, i) => (<li key={i}>{e}</li>))}
                    </ul>
                  )}
                </Space>
              }
            />
          )}
        </Form>
      </Modal>

      <Modal
        title="编辑知识条目"
        open={editModalOpen}
        onOk={handleEditSubmit}
        onCancel={() => { setEditModalOpen(false); setEditingItem(null); }}
        width={600}
        footer={
          <Space>
            <Button onClick={() => { setEditModalOpen(false); setEditingItem(null); }}>取消</Button>
            <Button type="primary" onClick={handleEditSubmit}>保存</Button>
            {editingItem?.status === 'rejected' && (
              <Button type="primary" style={{ background: '#52c41a', borderColor: '#52c41a' }} onClick={handleEditAndResubmit}>
                保存并重新提交审批
              </Button>
            )}
          </Space>
        }
      >
        {editingItem?.status === 'rejected' && (
          <Alert
            type="warning"
            showIcon
            message="该知识条目已被驳回"
            description="修改内容后可点击「保存并重新提交审批」重新进入审批流程。"
            style={{ marginBottom: 16 }}
          />
        )}
        <Form form={editForm} layout="vertical">
          <Form.Item label="标题" name="title" rules={[{ required: true, message: '请输入标题' }]}>
            <Input placeholder="知识条目标题" />
          </Form.Item>
          <Form.Item label="内容" name="content">
            <Input.TextArea rows={8} placeholder="知识条目内容" />
          </Form.Item>
        </Form>
      </Modal>

      {/* B12: 驳回重新上传 Modal */}
      <Modal
        title="重新上传文档"
        open={reuploadModalOpen}
        onCancel={() => { if (!reuploading) { setReuploadModalOpen(false); setReuploadItem(null); setReuploadFile(null); } }}
        footer={
          <Space>
            <Button onClick={() => { setReuploadModalOpen(false); setReuploadItem(null); setReuploadFile(null); }} disabled={reuploading}>取消</Button>
            <Button type="primary" onClick={handleReupload} loading={reuploading} disabled={!reuploadFile}>
              上传并重新提交审批
            </Button>
          </Space>
        }
        width={520}
        styles={{ body: { overscrollBehavior: 'contain' } }}
      >
        {reuploadItem?.status === 'rejected' && (
          <Alert
            type="warning"
            showIcon
            message="该知识条目已被驳回"
            description="上传新文件将替换原文档，创建新版本并重新进入审批流程。原文件将保存为历史版本快照。"
            style={{ marginBottom: 16 }}
          />
        )}
        <Form layout="vertical">
          <Form.Item label="当前知识条目" required>
            <Input value={reuploadItem?.title || ''} disabled />
          </Form.Item>
          <Form.Item label="当前版本" required>
            <Input value={`v${reuploadItem?.version || 0}`} disabled />
          </Form.Item>
          <Form.Item label="密级" required tooltip="机密/绝密文档需走访问审批或 stricter 审批流程">
            <Select
              value={reuploadClassification}
              onChange={setReuploadClassification}
              options={Object.entries(CLASSIFICATION_LABELS).map(([v, label]) => ({ value: v, label }))}
            />
          </Form.Item>
          <Form.Item label="选择新文件" required>
            <Upload.Dragger
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls"
              beforeUpload={(file) => { setReuploadFile(file); return false; }}
              onRemove={() => setReuploadFile(null)}
              fileList={reuploadFile ? [{ uid: '0', name: reuploadFile.name, size: reuploadFile.size }] : []}
            >
              <p><UploadOutlined style={{ fontSize: 48, color: '#1677ff' }} /></p>
              <p>点击或拖拽文件到此区域</p>
              <p style={{ color: '#999', fontSize: 12 }}>
                支持 TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单文件最大 10MB
              </p>
            </Upload.Dragger>
          </Form.Item>
        </Form>
      </Modal>

      {/* Task 13.6: 版本历史抽屉 */}
      <VersionDrawer
        open={versionDrawerOpen}
        item={versionItem}
        versions={versions}
        loading={versionsLoading}
        onClose={() => { setVersionDrawerOpen(false); setVersionItem(null); setVersions([]); }}
        onViewDiff={handleViewDiff}
        onRollback={handleRollback}
      />

      {/* 模块 A：知识库管理抽屉（成员管理 + 密级策略） */}
      <KbManageDrawer
        open={kbManageOpen}
        kb={managingKb}
        onClose={() => { setKbManageOpen(false); setManagingKb(null); }}
        onUpdated={() => loadBases()}
      />

      {/* Task 14.2 / 14.3: 版本差异展示 Modal */}
      <Modal
        title={diffTitle}
        open={diffModalOpen}
        onCancel={() => { setDiffModalOpen(false); setDiffData(null); }}
        footer={null}
        width={900}
        styles={{ body: { maxHeight: '70vh', overflow: 'auto', overscrollBehavior: 'contain' } }}
      >
        {diffLoading ? (
          <div style={{ textAlign: 'center', padding: 40, color: '#999' }}>加载中…</div>
        ) : diffData ? (
          <div>
            <div style={{ marginBottom: 8, color: '#666', fontSize: 13 }}>
              从 <Tag color="blue">v{diffData.from_version}</Tag> 到 <Tag color="green">v{diffData.to_version}</Tag> 的差异：
            </div>
            <VersionDiffViewer
              fromContent={diffData.from_content}
              toContent={diffData.to_content}
              diffLines={diffData.diff}
            />
          </div>
        ) : (
          <div style={{ color: '#999', padding: 16 }}>无差异</div>
        )}
      </Modal>
    </div>
  );
}