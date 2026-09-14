'use client';

import { useState, useEffect } from 'react';
import { Card, Button, Input, Modal, Form, Select, Tag, Space, message, Upload, Popconfirm, Spin, Tooltip, Alert } from 'antd';
import { PlusOutlined, SearchOutlined, ThunderboltOutlined, UploadOutlined, EditOutlined, DeleteOutlined, DownloadOutlined, CloseOutlined, ReloadOutlined, ExportOutlined } from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { knowledgeApi, governanceApi } from '@/services/api';
import type { QAPair, KnowledgeItem, KnowledgeBase, PipelineRun } from '@/types';

const QA_TYPE_LABEL: Record<string, string> = { manual: '手动', auto: '自动', factual: '事实型', reasoning: '推理型', procedural: '流程型', graph_confirm: '图谱确认' };
const QA_STATUS_LABEL: Record<string, string> = { pending_review: '待审核', approved: '已审核', rejected: '已驳回', pending_deletion: '待删除' };
const PIPELINE_STATUS_LABEL: Record<string, string> = { pending: '排队中', running: '执行中', success: '已完成', failed: '失败' };
const PIPELINE_STEP_LABEL: Record<string, string> = { parse: '解析', clean: '清洗', extract: '抽取', generate_qa: 'QA生成', validate: '校验', build_graph: '图谱构建', done: '完成' };

// 低置信判定阈值默认值（挂载时以 governanceApi.getThresholds().low_confidence_threshold 覆盖；
// 读取失败时降级为本值，并在界面提示，不静默）
const LOW_CONF_THRESHOLD_FALLBACK = 0.7;

const qualityColor = (score?: number | null) => {
  if (score == null) return '#8C8C8C';
  if (score >= 0.8) return '#2D6A4F';
  if (score >= 0.6) return '#B7791F';
  return '#B91C1C';
};

const scoreText = (score?: number | null) => (score == null ? '—' : Number(score).toFixed(2));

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
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [qaTypeFilter, setQaTypeFilter] = useState<string | undefined>(undefined);
  // P1-06 知识加工确认工作台：低置信度 QA 快捷过滤（pending_review + quality_score < 阈值）
  const [lowConfidenceOnly, setLowConfidenceOnly] = useState(false);
  // P1-06 流水线进度（PipelineRun，接口未就绪时占位）
  const [pipelineRuns, setPipelineRuns] = useState<PipelineRun[]>([]);
  const [pipelineLoading, setPipelineLoading] = useState(false);
  const [pipelineApiReady, setPipelineApiReady] = useState<boolean | null>(null);
  const [form] = Form.useForm();
  const [editForm] = Form.useForm();
  const [newItemForm] = Form.useForm();
  const [generateForm] = Form.useForm();
  const [importForm] = Form.useForm();
  const [importFile, setImportFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [pageSize, setPageSize] = useState(10);
  const [currentPage, setCurrentPage] = useState(1);
  const [total, setTotal] = useState(0);
  const [generating, setGenerating] = useState(false);
  // 主从布局：右侧详情当前选中的问答对
  const [selectedQA, setSelectedQA] = useState<QAPair | null>(null);
  // 低置信判定阈值：来源治理阈值配置（governanceApi.getThresholds），读取失败降级默认值并提示
  const [lowConfThreshold, setLowConfThreshold] = useState<number>(LOW_CONF_THRESHOLD_FALLBACK);
  const [thresholdWarning, setThresholdWarning] = useState('');
  const router = useRouter();

  // 列表刷新后：若当前选中项已不在列表，则默认选中第一条
  useEffect(() => {
    setSelectedQA((cur) => {
      if (cur && qaPairs.some((q) => q.id === cur.id)) return cur;
      return qaPairs[0] ?? null;
    });
  }, [qaPairs]);

  useEffect(() => {
    loadItems();
    loadBases();
  }, []);

  // 阈值来源统一为治理阈值配置：low_confidence_threshold（读取失败降级默认值并提示，不静默）
  useEffect(() => {
    let active = true;
    governanceApi.getThresholds()
      .then((res) => {
        if (!active) return;
        const v = res.data?.data?.values?.low_confidence_threshold;
        if (typeof v === 'number') {
          setLowConfThreshold(v);
        } else {
          setLowConfThreshold(LOW_CONF_THRESHOLD_FALLBACK);
          setThresholdWarning(`阈值读取失败，已用默认值 ${LOW_CONF_THRESHOLD_FALLBACK}`);
        }
      })
      .catch(() => {
        if (!active) return;
        setLowConfThreshold(LOW_CONF_THRESHOLD_FALLBACK);
        setThresholdWarning(`阈值读取失败，已用默认值 ${LOW_CONF_THRESHOLD_FALLBACK}`);
      });
    return () => { active = false; };
  }, []);

  // 筛选条件变化时重新加载问答对（阈值解析后同步刷新，确保低置信过滤口径一致）
  useEffect(() => {
    loadQAPairs();
  }, [selectedBaseId, selectedItemId, statusFilter, qaTypeFilter, lowConfidenceOnly, currentPage, pageSize, lowConfThreshold]);

  const loadQAPairs = async (searchKeyword?: string) => {
    setLoading(true);
    try {
      const baseParams: any = { page: currentPage, page_size: pageSize };
      // 低置信工作台：pending_review + 质量分 < 阈值，按置信度升序（最需人工确认的排前面）
      if (lowConfidenceOnly) {
        baseParams.status = 'pending_review';
        baseParams.max_quality_score = lowConfThreshold;
        baseParams.sort = 'quality_score_asc';
      }
      if (statusFilter) baseParams.status = statusFilter;
      if (qaTypeFilter) baseParams.qa_type = qaTypeFilter;
      let res;
      if (searchKeyword && searchKeyword.trim()) {
        console.log('[QA列表-搜索] 发送请求:', { keyword: searchKeyword.trim(), params: baseParams });
        res = await knowledgeApi.searchQAPairs(searchKeyword.trim(), baseParams);
      } else {
        if (selectedBaseId) baseParams.kb_id = selectedBaseId;
        if (selectedItemId) baseParams.knowledge_id = selectedItemId;
        console.log('[QA列表-列表] 发送请求:', { params: baseParams });
        res = await knowledgeApi.listQAPairs(baseParams);
      }
      const items = res.data.data.items || [];
      const totalCount = res.data.data.total || 0;
      setQaPairs(items);
      setTotal(totalCount);
      console.log('[QA列表] 响应数据:', { 返回条数: items.length, total: totalCount, 低置信模式: lowConfidenceOnly, 状态分布: items.reduce((acc: Record<string, number>, item: any) => { acc[item.status] = (acc[item.status] || 0) + 1; return acc; }, {}) });
    } catch (err) {
      console.error('[QA列表] 加载失败:', err);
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

  // ==================== P1-06 流水线进度（PipelineRun） ====================
  const loadPipelineRuns = async () => {
    setPipelineLoading(true);
    try {
      const res = await knowledgeApi.listPipelineRuns({ page: 1, page_size: 10 });
      setPipelineRuns(res.data.data.items || []);
      setPipelineApiReady(true);
    } catch (err) {
      console.error('[流水线进度] 接口未就绪或加载失败:', err);
      // 接口未就绪时占位显示（不阻断 QA 工作台主功能）
      setPipelineApiReady(false);
      setPipelineRuns([]);
    } finally {
      setPipelineLoading(false);
    }
  };

  useEffect(() => {
    loadPipelineRuns();
  }, []);

  // ==================== 本页签收敛为只读列表 ====================
  // 确认 / 驳回等处置动作统一引导到治理域「加工确认」（/governance/processing-review），
  // 避免同一处置在多处入口分散维护。
  const goToGovernanceReview = () => router.push('/governance/processing-review');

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
    console.log('[QA搜索] 触发搜索:', { keyword, currentPage: 1 });
    setCurrentPage(1);
    loadQAPairs(keyword);
  };

  const handleStatusChange = (val: string | undefined) => {
    console.log('[QA筛选] 状态筛选变更:', { 旧值: statusFilter, 新值: val, 重置到第1页: true });
    setStatusFilter(val);
    setCurrentPage(1);
  };

  const handleQaTypeChange = (val: string | undefined) => {
    console.log('[QA筛选] 类型筛选变更:', { 旧值: qaTypeFilter, 新值: val, 重置到第1页: true });
    setQaTypeFilter(val);
    setCurrentPage(1);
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

  // 详情面板：解析关联知识条目 / 知识库名称
  const itemByQaId = (kid?: string) => items.find((i) => i.id === kid);
  const relatedItemTitle = itemByQaId(selectedQA?.knowledge_id)?.title || '-';
  const relatedKbName = (() => {
    const it = itemByQaId(selectedQA?.knowledge_id);
    if (!it?.kb_id) return '-';
    return bases.find((b) => b.id === it.kb_id)?.name || '-';
  })();

  const handleBaseChange = (val: string | undefined) => {
    setSelectedBaseId(val);
    setSelectedItemId(undefined);
    setCurrentPage(1);
  };

  const handleGenerate = async () => {
    try {
      const values = await generateForm.validateFields();
      if (!values.knowledge_id) {
        message.warning('请选择知识条目');
        return;
      }
      setGenerating(true);
      const res = await knowledgeApi.generateQAPairs(values.knowledge_id);
      message.success(res.data.message || '问答对生成成功');
      setGenerateModalOpen(false);
      generateForm.resetFields();
      loadQAPairs();
    } catch (err: any) {
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      }
    } finally {
      setGenerating(false);
    }
  };

  const handleBatchImport = async () => {
    try {
      const knowledgeId = importForm.getFieldValue('knowledge_id');
      if (!knowledgeId) {
        console.warn('[QA Excel导入] 未选择知识条目，取消导入');
        message.warning('请先选择知识条目');
        return;
      }
      if (!importFile) {
        console.warn('[QA Excel导入] 未选择文件，取消导入');
        message.warning('请上传 Excel 文件');
        return;
      }
      console.log('[QA Excel导入] 开始导入:', {
        knowledge_id: knowledgeId,
        filename: importFile.name,
        fileSize: importFile.size,
        fileSizeKB: (importFile.size / 1024).toFixed(1) + ' KB',
        fileType: importFile.type,
      });
      setImporting(true);
      const startTime = Date.now();
      const res = await knowledgeApi.batchUploadQAPairs(knowledgeId, importFile);
      const elapsed = Date.now() - startTime;
      console.log('[QA Excel导入] 导入响应:', {
        耗时ms: elapsed,
        status: res.status,
        message: res.data.message,
        imported_count: res.data.data?.imported_count,
        approval_request_id: res.data.data?.approval_request_id,
      });
      message.success(res.data.message || res.data.data?.message || '批量导入成功');
      setImportModalOpen(false);
      setImportFile(null);
      importForm.resetFields();
      loadQAPairs();
    } catch (err: any) {
      console.error('[QA Excel导入] 导入失败:', {
        status: err.response?.status,
        detail: err.response?.data?.detail,
        filename: importFile?.name,
        knowledge_id: importForm.getFieldValue('knowledge_id'),
      });
      if (err.response?.data?.detail) {
        message.error(err.response.data.detail);
      } else {
        message.error('导入失败，请检查文件格式');
      }
    } finally {
      setImporting(false);
    }
  };

  const handleFileUpload = (file: File) => {
    console.log('[QA Excel导入] 文件选择:', {
      filename: file.name,
      fileSize: file.size,
      fileSizeKB: (file.size / 1024).toFixed(1) + ' KB',
      fileType: file.type,
    });
    if (!file.name.toLowerCase().endsWith('.xlsx')) {
      console.warn('[QA Excel导入] 文件格式不支持:', file.name);
      message.warning('仅支持 .xlsx 格式的 Excel 文件');
      return false;
    }
    console.log('[QA Excel导入] 文件校验通过，已保存到待上传状态');
    setImportFile(file);
    return false;
  };

  const handleDownloadTemplate = async () => {
    console.log('[QA模板下载] 开始下载 Excel 导入模板');
    try {
      const startTime = Date.now();
      const res = await knowledgeApi.downloadQATemplate();
      const elapsed = Date.now() - startTime;
      console.log('[QA模板下载] 下载响应:', {
        耗时ms: elapsed,
        status: res.status,
        dataSize: res.data?.size || 'N/A',
        dataType: typeof res.data,
      });
      const blob = new Blob([res.data], {
        type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
      });
      const url = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = url;
      link.download = 'qa_pairs_template.xlsx';
      document.body.appendChild(link);
      link.click();
      document.body.removeChild(link);
      URL.revokeObjectURL(url);
      console.log('[QA模板下载] 下载完成，已触发浏览器保存');
    } catch (err: any) {
      console.error('[QA模板下载] 下载失败:', { status: err.response?.status, message: err.message });
      message.error('模板下载失败');
    }
  };

  return (
    <div style={{ overscrollBehavior: 'contain' }}>
      {/* 页签顶部：收敛为只读列表 + 快捷跳转，确认/驳回引导至治理域 */}
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
        <span style={{ fontSize: 'var(--text-base)', color: 'var(--text-secondary)' }}>
          本页签为只读列表 + 快捷跳转；确认 / 驳回等处置动作请前往治理域的「加工确认」统一处理。
        </span>
        <Button type="primary" icon={<ExportOutlined />} onClick={() => router.push('/governance/processing-review')}>
          前往治理确认
        </Button>
      </div>
      {thresholdWarning && (
        <Alert type="warning" showIcon style={{ marginBottom: 12 }} message={thresholdWarning} />
      )}

      {/* P1-06 知识加工流水线进度（PipelineRun 状态） */}
      <Card style={{ marginBottom: 16 }} size="small">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: pipelineRuns.length ? 8 : 0 }}>
          <Space>
            <span style={{ fontSize: 13, fontWeight: 600 }}>知识加工流水线进度</span>
            <Tag color="#2D6A4F" style={{ marginInlineEnd: 0 }}>清洗 → 去重 → QA 生成 → 图谱构建</Tag>
          </Space>
          <Button size="small" icon={<ReloadOutlined />} loading={pipelineLoading} onClick={loadPipelineRuns}>刷新</Button>
        </div>
        {pipelineApiReady === false ? (
          <div style={{ padding: '6px 0', color: 'var(--text-tertiary)', fontSize: 12 }}>
            流水线接口暂未就绪（占位）。接入后可在此查看 PipelineRun 的解析/清洗/抽取/QA生成/校验/图谱构建进度。
          </div>
        ) : pipelineLoading && pipelineRuns.length === 0 ? (
          <div style={{ padding: '6px 0' }}><Spin size="small" /> 加载中…</div>
        ) : pipelineRuns.length === 0 ? (
          <div style={{ padding: '6px 0', color: 'var(--text-tertiary)', fontSize: 12 }}>
            暂无流水线运行记录。可在知识条目上传后触发 run_pipeline_task 生成加工记录。
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
            {pipelineRuns.map((run) => (
              <div key={run.id} style={{ display: 'flex', alignItems: 'center', gap: 10, padding: '4px 0', borderBottom: '1px solid var(--border-default)', fontSize: 12 }}>
                <Tag style={{ marginInlineEnd: 0, minWidth: 46, textAlign: 'center' }}
                  color={run.status === 'success' ? '#2D6A4F' : run.status === 'failed' ? '#B91C1C' : run.status === 'running' ? '#1D4ED8' : '#8C8C8C'}>
                  {PIPELINE_STATUS_LABEL[run.status] || run.status}
                </Tag>
                <span style={{ color: 'var(--text-primary)', fontFamily: 'monospace' }}>{run.run_id}</span>
                <span style={{ color: 'var(--text-secondary)' }}>
                  步骤 {PIPELINE_STEP_LABEL[run.current_step || ''] || run.current_step || '-'} / {run.total_steps}
                </span>
                {run.status === 'running' && (
                  <span style={{ color: '#1D4ED8' }}>
                    {PIPELINE_STEP_LABEL[run.current_step || ''] || run.current_step || '排队中'}…
                  </span>
                )}
                {run.status === 'failed' && run.error && (
                  <Tooltip title={run.error}><span style={{ color: '#B91C1C', maxWidth: 300, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{run.error}</span></Tooltip>
                )}
                <span style={{ marginLeft: 'auto', color: 'var(--text-tertiary)' }}>
                  {run.finished_at ? new Date(run.finished_at).toLocaleString('zh-CN', { hour12: false }) : (run.created_at ? new Date(run.created_at).toLocaleString('zh-CN', { hour12: false }) : '')}
                </span>
              </div>
            ))}
          </div>
        )}
      </Card>

      <Card>
        <Space style={{ marginBottom: 12 }} wrap>
          <Button
            size="small"
            type={lowConfidenceOnly ? 'primary' : 'default'}
            icon={<CloseOutlined />}
            onClick={() => { setLowConfidenceOnly(!lowConfidenceOnly); setCurrentPage(1); }}
            title={`低置信度（quality_score < ${lowConfThreshold}）且待审核`}
          >
            低置信度待确认
          </Button>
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
            onChange={(val) => { setSelectedItemId(val); setCurrentPage(1); }}
            options={filteredItems.map(i => ({ label: i.title, value: i.id }))}
          />
          <Select
            placeholder="状态"
            allowClear
            style={{ width: 140 }}
            value={statusFilter}
            onChange={handleStatusChange}
            options={[
              { label: '待审核', value: 'pending_review' },
              { label: '已审核', value: 'approved' },
              { label: '已驳回', value: 'rejected' },
              { label: '待删除', value: 'pending_deletion' },
            ]}
          />
          <Select
            placeholder="类型"
            allowClear
            style={{ width: 140 }}
            value={qaTypeFilter}
            onChange={handleQaTypeChange}
            options={[
              { label: '自动生成', value: 'auto' },
              { label: '手动', value: 'manual' },
              { label: '事实型', value: 'factual' },
              { label: '推理型', value: 'reasoning' },
              { label: '流程型', value: 'procedural' },
            ]}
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
            <Button icon={<UploadOutlined />} onClick={() => { importForm.resetFields(); setImportModalOpen(true); }}>批量导入</Button>
            <Button icon={<ThunderboltOutlined />} onClick={() => { generateForm.resetFields(); setGenerateModalOpen(true); }}>智能生成</Button>
          </Space>
        </div>

        {/* 主从布局：左问答列表 + 右详情（对齐设计稿） */}
        <div style={{ display: 'flex', gap: 16, alignItems: 'flex-start' }}>
          {/* 左：问答对列表 */}
          <div style={{ width: '42%', flexShrink: 0, display: 'flex', flexDirection: 'column', gap: 12 }}>
            {loading ? (
              <div style={{ padding: 40, textAlign: 'center' }}><Spin /></div>
            ) : qaPairs.length === 0 ? (
              <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 13 }}>暂无问答对</div>
            ) : qaPairs.map((qa) => {
              const active = selectedQA?.id === qa.id;
              return (
                <div
                  key={qa.id}
                  onClick={() => setSelectedQA(qa)}
                  style={{ padding: 14, cursor: 'pointer', borderRadius: 'var(--radius-card)', border: '1px solid ' + (active ? 'var(--accent-primary-border)' : 'var(--border-default)'), borderLeft: '3px solid ' + (active ? 'var(--accent-primary)' : 'transparent'), background: active ? 'var(--accent-primary-soft)' : 'var(--bg-surface)', transition: 'background 120ms, border-color 120ms' }}
                >
                  <div style={{ fontSize: 13, fontWeight: 500, color: 'var(--text-primary)', marginBottom: 6, lineHeight: 1.55, display: '-webkit-box', WebkitLineClamp: 2, WebkitBoxOrient: 'vertical', overflow: 'hidden' }}>{qa.question}</div>
                  <div style={{ fontSize: 12, color: 'var(--text-tertiary)', marginBottom: 8, lineHeight: 1.6, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{qa.answer}</div>
                  <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                    <Tag style={{ marginInlineEnd: 0 }}>{QA_TYPE_LABEL[qa.qa_type] || qa.qa_type || '-'}</Tag>
                    <Tag style={{ marginInlineEnd: 0 }} color={qa.status === 'approved' ? '#2D6A4F' : qa.status === 'rejected' ? '#B91C1C' : '#B7791F'}>{QA_STATUS_LABEL[qa.status] || qa.status || '-'}</Tag>
                    <Tag style={{ marginInlineEnd: 0 }} color={qualityColor(qa.quality_score)} title="质量分/置信度">
                      置信度 {scoreText(qa.quality_score)}
                    </Tag>
                    {(qa.qa_type === 'graph_confirm' || (qa.quality_score != null && qa.quality_score < lowConfThreshold)) && (
                      <Tag style={{ marginInlineEnd: 0, marginLeft: 'auto' }} color="#B91C1C">需确认</Tag>
                    )}
                  </div>
                </div>
              );
            })}
            {/* 列表分页 */}
            {qaPairs.length > 0 && (
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
                <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>共 {total} 条记录，第 {currentPage} / {Math.max(1, Math.ceil(total / pageSize))} 页</span>
                <Space>
                  <Button size="small" disabled={currentPage <= 1} onClick={() => setCurrentPage((p) => p - 1)}>上一页</Button>
                  <Button size="small" disabled={currentPage >= Math.ceil(total / pageSize)} onClick={() => setCurrentPage((p) => p + 1)}>下一页</Button>
                  <Select size="small" style={{ width: 96 }} value={pageSize} onChange={(s) => { setPageSize(s); setCurrentPage(1); }} options={[{ label: '10 条/页', value: 10 }, { label: '20 条/页', value: 20 }, { label: '50 条/页', value: 50 }]} />
                </Space>
              </div>
            )}
          </div>

          {/* 右：问答详情 */}
          <div style={{ flex: 1, minWidth: 0, border: '1px solid var(--border-default)', borderRadius: 'var(--radius-card)', padding: 24, display: 'flex', flexDirection: 'column' }}>
            {selectedQA ? (
              <>
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 6 }}>问题</div>
                  <div style={{ fontSize: 16, fontWeight: 600, color: 'var(--text-primary)' }}>{selectedQA.question}</div>
                </div>
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 6 }}>答案</div>
                  <div style={{ fontSize: 13, color: 'var(--text-secondary)', lineHeight: 1.7, whiteSpace: 'pre-wrap' }}>{selectedQA.answer}</div>
                </div>
                {/* 关联知识 */}
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 8 }}>关联知识</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', padding: '8px 12px', border: '1px solid var(--border-default)', borderRadius: 8 }}>
                      <span style={{ fontSize: 13, color: 'var(--text-primary)', fontWeight: 500 }}>{relatedItemTitle}</span>
                      <span style={{ fontSize: 12, color: 'var(--text-tertiary)' }}>{relatedKbName}</span>
                    </div>
                  </div>
                </div>
                {/* P1-06 质量分/置信度 */}
                <div style={{ marginBottom: 20 }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary)', marginBottom: 8 }}>质量分 / 置信度</div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <Tag style={{ marginInlineEnd: 0 }} color={qualityColor(selectedQA.quality_score)}>
                      {scoreText(selectedQA.quality_score)} / 1.0
                    </Tag>
                    {selectedQA.quality_score != null && selectedQA.quality_score < lowConfThreshold && (
                      <Tag style={{ marginInlineEnd: 0 }} color="#B91C1C">低置信度（&lt; {lowConfThreshold}），需人工确认</Tag>
                    )}
                    {selectedQA.qa_type === 'graph_confirm' && (
                      <Tag style={{ marginInlineEnd: 0 }} color="#B7791F">图谱确认项（确认后写入知识图谱）</Tag>
                    )}
                  </div>
                </div>
                <div style={{ marginTop: 'auto', display: 'flex', gap: 8, justifyContent: 'flex-end', flexWrap: 'wrap', alignItems: 'center' }}>
                  {selectedQA.status === 'pending_review' && (
                    <>
                      <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)', marginRight: 'auto' }}>
                        确认 / 驳回请前往治理域处理
                      </span>
                      <Button type="primary" icon={<ExportOutlined />} onClick={goToGovernanceReview}>
                        前往治理确认
                      </Button>
                    </>
                  )}
                  <Button onClick={() => handleEdit(selectedQA)} icon={<EditOutlined />}>编辑</Button>
                  <Popconfirm title="确定删除此问答对？" onConfirm={() => handleDelete(selectedQA.id)}>
                    <Button danger icon={<DeleteOutlined />}>删除</Button>
                  </Popconfirm>
                </div>
              </>
            ) : (
              <div style={{ padding: 40, textAlign: 'center', color: 'var(--text-tertiary)', fontSize: 13 }}>请在左侧选择一条问答对查看详情</div>
            )}
          </div>
        </div>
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
      <Modal
        title="批量导入问答对"
        open={importModalOpen}
        onOk={handleBatchImport}
        confirmLoading={importing}
        onCancel={() => { setImportModalOpen(false); setImportFile(null); }}
        width={600}
        okText={importing ? '导入中…' : '确定导入'}
      >
        <Form form={importForm} layout="vertical">
          <Form.Item label="关联知识条目" name="knowledge_id" rules={[{ required: true, message: '请选择知识条目' }]}>
            <Select placeholder="选择知识条目" showSearch optionFilterProp="children">
              {items.map((item) => (
                <Select.Option key={item.id} value={item.id}>{item.title}</Select.Option>
              ))}
            </Select>
          </Form.Item>
        </Form>
        <div style={{ marginBottom: 12, padding: 12, background: '#fafafa', borderRadius: 6 }}>
          <div style={{ marginBottom: 8, display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <span style={{ fontSize: 13, color: '#666' }}>请先下载导入模板，按格式填写后上传</span>
            <Button type="link" icon={<DownloadOutlined />} onClick={handleDownloadTemplate} size="small">
              下载导入模板
            </Button>
          </div>
        </div>
        <Upload
          showUploadList
          maxCount={1}
          beforeUpload={handleFileUpload}
          accept=".xlsx"
          onRemove={() => { setImportFile(null); return true; }}
          fileList={importFile ? [{ uid: '-1', name: importFile.name, status: 'done' }] : []}
        >
          <Button icon={<UploadOutlined />}>选择 Excel 文件</Button>
        </Upload>
        <div style={{ marginTop: 8, color: '#999', fontSize: 12 }}>
          支持 .xlsx 格式，表头需包含 question 和 answer 列（qa_type 列可选）
        </div>
      </Modal>

      {/* 智能生成 Modal */}
      <Modal title="智能生成问答对" open={generateModalOpen} onOk={handleGenerate} confirmLoading={generating} onCancel={() => setGenerateModalOpen(false)} width={600} okText={generating ? '生成中…' : '确定'}>
        <Form form={generateForm} layout="vertical">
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
