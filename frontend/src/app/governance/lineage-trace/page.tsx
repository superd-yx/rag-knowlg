'use client';
import React, { useState, useEffect, useCallback } from 'react';
import {
  Card, Table, Input, Select, Button, Space, Tag, Drawer, Typography, Spin, Empty, message, Row, Col, Alert,
} from 'antd';
import { SearchOutlined, ReloadOutlined, ApartmentOutlined, WarningOutlined, RobotOutlined, AuditOutlined } from '@ant-design/icons';
import { governanceApi } from '@/services/api';
import type { GovernancePipelineRun, GovernancePipelineStep, LowConfidenceItem } from '@/types';
import { fmtTime } from '@/lib/time';
import PipelineFlowDiagram from '@/components/governance/PipelineFlowDiagram';

const { Text, Paragraph } = Typography;

/** 阶段中文标签（与 PipelineFlowDiagram STAGES 对齐） */
const STAGE_LABELS: Record<string, string> = {
  parse: '解析', clean: '清洗', extract: '抽取',
  generate_qa: 'QA 生成', validate: '校验', build_graph: '图谱', publish: '发布',
};

const RUN_STATUS_COLORS: Record<string, string> = {
  pending: 'default', running: 'processing', success: 'success', failed: 'error',
};
const RUN_STATUS_LABELS: Record<string, string> = {
  pending: '排队中', running: '运行中', success: '成功', failed: '失败',
};

function shortHash(h?: string | null): string {
  if (!h) return '-';
  return `${h.slice(0, 12)}…`;
}

/**
 * 治理链路运维视图（P1-16 Task 12.2）
 *
 * PipelineRun 列表 + 详情流程图（PipelineFlowDiagram）+ 节点下钻
 * （原始→清洗后哈希比对 / 质量分 / 错误诊断）。
 * 目标：任一批次 ≤30 秒定位失败/低质量节点（含「仅显示失败/低质量」过滤）。
 */
export default function LineageTracePage() {
  // 列表
  const [data, setData] = useState<GovernancePipelineRun[]>([]);
  const [loading, setLoading] = useState(false);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);
  const [fStatus, setFStatus] = useState<string | undefined>(undefined);
  const [fKeyword, setFKeyword] = useState('');

  // 当前选中批次
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [selectedRun, setSelectedRun] = useState<GovernancePipelineRun | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);

  // 低置信项（供节点下钻质量分 + 人工确认）
  const [lowConfidence, setLowConfidence] = useState<LowConfidenceItem[]>([]);

  // 节点下钻抽屉
  const [drillOpen, setDrillOpen] = useState(false);
  const [drillStep, setDrillStep] = useState<GovernancePipelineStep | null>(null);
  const [drillStageKey, setDrillStageKey] = useState<string>('');

  const fetchList = useCallback(async () => {
    setLoading(true);
    try {
      const params: any = { page, page_size: pageSize };
      if (fStatus) params.status = fStatus;
      if (fKeyword.trim()) params.keyword = fKeyword.trim();
      const resp = await governanceApi.listPipelineRuns(params);
      const d = resp.data?.data || {};
      setData(d.items || []);
      setTotal(d.total || 0);
      // 默认选中最近一批次
      if ((d.items || []).length > 0 && !selectedRunId) {
        setSelectedRunId(d.items[0].run_id);
      }
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载治理批次失败');
    } finally {
      setLoading(false);
    }
  }, [page, pageSize, fStatus, fKeyword, selectedRunId]);

  useEffect(() => {
    fetchList();
  }, [fetchList]);

  const fetchDetail = useCallback(async (runId: string) => {
    setDetailLoading(true);
    try {
      const [runRes, lowRes] = await Promise.all([
        governanceApi.getPipelineRun(runId),
        governanceApi.getLowConfidence(runId).catch(() => null),
      ]);
      setSelectedRun(runRes.data?.data || null);
      setLowConfidence(lowRes?.data?.data?.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载批次详情失败');
      setSelectedRun(null);
    } finally {
      setDetailLoading(false);
    }
  }, []);

  useEffect(() => {
    if (selectedRunId) fetchDetail(selectedRunId);
  }, [selectedRunId, fetchDetail]);

  const handleSearch = () => {
    setPage(1);
    setSelectedRunId(null);
    fetchList();
  };

  const handleReset = () => {
    setFStatus(undefined);
    setFKeyword('');
    setSelectedRunId(null);
    setPage(1);
    setTimeout(() => fetchList(), 0);
  };

  const handleNodeClick = (step: GovernancePipelineStep, stageKey: string) => {
    setDrillStep(step);
    setDrillStageKey(stageKey);
    setDrillOpen(true);
  };

  /** 节点下钻质量分：该 run 低置信项（QA/图谱阶段）的平均分与明细 */
  const drillQuality = (() => {
    if (!drillStep) return null;
    if (!['generate_qa', 'build_graph'].includes(drillStageKey)) return null;
    const items = lowConfidence;
    if (items.length === 0) return null;
    const scores = items.map((it) => it.quality_score).filter((s): s is number => s != null);
    const avg = scores.length > 0 ? scores.reduce((a, b) => a + b, 0) / scores.length : null;
    return { avg, items };
  })();

  const hashChanged = drillStep && drillStep.input_hash && drillStep.output_hash && drillStep.input_hash !== drillStep.output_hash;

  const columns = [
    { title: '批次 / 来源', key: 'title', ellipsis: true,
      render: (_: any, r: GovernancePipelineRun) => (
        <div>
          <div style={{ fontWeight: 500, fontSize: 13 }}>{r.source_title || '-'}</div>
          <Text type="secondary" style={{ fontSize: 11, fontFamily: 'var(--font-mono)' }}>{r.run_id}</Text>
        </div>
      ),
    },
    { title: '状态', key: 'status', width: 100,
      render: (_: any, r: GovernancePipelineRun) => (
        <Tag color={RUN_STATUS_COLORS[r.status] || 'default'} style={{ margin: 0 }}>{RUN_STATUS_LABELS[r.status] || r.status}</Tag>
      ),
    },
    { title: '步骤', key: 'steps', width: 140,
      render: (_: any, r: GovernancePipelineRun) => {
        const s = r.step_summary || { success: 0, failed: 0, skipped: 0, pending: 0 };
        return (
          <Space size={4} wrap>
            <Tag color="#2D6A4F" style={{ margin: 0, fontSize: 11 }}>成 {s.success || 0}</Tag>
            {(s.failed || 0) > 0 && <Tag color="#B91C1C" style={{ margin: 0, fontSize: 11 }}>败 {s.failed}</Tag>}
            {(s.pending || 0) > 0 && <Tag color="blue" style={{ margin: 0, fontSize: 11 }}>待 {s.pending}</Tag>}
          </Space>
        );
      },
    },
    { title: '总耗时', key: 'ms', width: 90,
      render: (_: any, r: GovernancePipelineRun) => (
        <span className="font-mono">{(r.step_summary?.total_ms ?? 0) >= 1000 ? `${((r.step_summary?.total_ms ?? 0) / 1000).toFixed(1)}s` : `${r.step_summary?.total_ms ?? 0}ms`}</span>
      ),
    },
    { title: '发布时间', key: 'created_at', width: 150,
      render: (_: any, r: GovernancePipelineRun) => (
        <span style={{ fontSize: 12, fontFamily: 'var(--font-mono)' }}>{fmtTime(r.created_at, 'MM-DD HH:mm:ss')}</span>
      ),
    },
    { title: '发布', key: 'published', width: 80,
      render: (_: any, r: GovernancePipelineRun) =>
        r.published ? <Tag color="green" style={{ margin: 0 }}>已发布</Tag> : <Text type="secondary" style={{ fontSize: 12 }}>-</Text>,
    },
  ];

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>治理链路追踪</h1>
        <Space>
          <Button size="small" icon={<ReloadOutlined />} onClick={() => { setSelectedRunId(null); fetchList(); }} loading={loading}>刷新</Button>
        </Space>
      </div>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16, background: 'rgb(232, 234, 240)', borderColor: 'rgb(214, 218, 228)' }}
        message="任一批次 ≤30 秒定位失败/低质量节点"
        description="选择左侧批次 → 链路图按状态着色（绿=成功 / 红=失败 / 橙=人工确认 / 灰=跳过）；点击「仅失败/确认」过滤或点击节点下钻查看原始→清洗后哈希比对、质量分与错误诊断。"
      />

      <Row gutter={16}>
        {/* 左：PipelineRun 列表 */}
        <Col xs={24} lg={10}>
          <Card size="small" title="PipelineRun 批次" extra={<span className="tag tag-default">共 {total} 批</span>}>
            <Space wrap style={{ marginBottom: 12 }}>
              <Select
                placeholder="全部状态"
                allowClear
                value={fStatus}
                onChange={(v) => setFStatus(v)}
                style={{ width: 120 }}
                options={[
                  { value: 'success', label: '成功' },
                  { value: 'failed', label: '失败' },
                  { value: 'running', label: '运行中' },
                  { value: 'pending', label: '排队中' },
                ]}
              />
              <Input
                allowClear
                placeholder="标题 / run_id 关键词…"
                value={fKeyword}
                onChange={(e) => setFKeyword(e.target.value)}
                onPressEnter={handleSearch}
                prefix={<SearchOutlined />}
                style={{ width: 180 }}
              />
              <Button type="primary" size="small" icon={<SearchOutlined />} onClick={handleSearch} loading={loading}>查询</Button>
              <Button size="small" onClick={handleReset}>重置</Button>
            </Space>
            <Table
              rowKey="run_id"
              size="small"
              columns={columns}
              dataSource={data}
              loading={loading}
              scroll={{ x: 'max-content' }}
              onRow={(record) => ({
                onClick: () => setSelectedRunId(record.run_id),
                style: { cursor: 'pointer', background: selectedRunId === record.run_id ? 'rgba(75,63,227,0.06)' : undefined },
              })}
              pagination={{
                current: page, pageSize, total,
                showSizeChanger: true, showTotal: (t) => `共 ${t} 条`,
                onChange: (p, ps) => { setPage(p); setPageSize(ps); },
              }}
              locale={{ emptyText: loading ? <Spin size="small" /> : <Empty description="暂无治理批次" /> }}
            />
          </Card>
        </Col>

        {/* 右：详情流程图 + 节点下钻 */}
        <Col xs={24} lg={14}>
          {detailLoading ? (
            <Card size="small"><div style={{ textAlign: 'center', padding: 60 }}><Spin tip="加载批次详情…" /></div></Card>
          ) : selectedRun ? (
            <PipelineFlowDiagram
              runId={selectedRun.run_id}
              run={selectedRun}
              lowConfidence={lowConfidence}
              onNodeClick={handleNodeClick}
              filterMode="all"
            />
          ) : (
            <Card size="small">
              <Empty description="选择左侧批次查看治理链路图" />
            </Card>
          )}
        </Col>
      </Row>

      {/* 节点下钻抽屉：原始→清洗后对比 / 质量分 / 错误诊断 */}
      <Drawer
        title={drillStep ? `${STAGE_LABELS[drillStageKey] || drillStageKey} 节点诊断` : '节点诊断'}
        placement="right"
        width={560}
        open={drillOpen}
        onClose={() => setDrillOpen(false)}
        styles={{ body: { padding: 16, background: 'var(--bg-canvas, #FAFAF8)' } }}
      >
        {!drillStep ? (
          <Empty description="无节点数据" />
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            {/* 节点元信息 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                <Tag color={drillStep.status === 'failed' ? 'error' : drillStep.status === 'success' ? 'success' : 'default'} style={{ margin: 0 }}>
                  {drillStep.status === 'success' ? '成功' : drillStep.status === 'failed' ? '失败' : drillStep.status === 'skipped' ? '跳过' : drillStep.status}
                </Tag>
                <Tag style={{ margin: 0 }}>{drillStep.task_type}</Tag>
                <Tag style={{ margin: 0 }} className="font-mono">{drillStep.duration_ms != null ? `${drillStep.duration_ms}ms` : '-'}</Tag>
                <span className="font-mono text-sm" style={{ color: 'var(--text-tertiary, #8E8E9E)' }}>
                  {fmtTime(drillStep.finished_at, 'MM-DD HH:mm:ss')}
                </span>
              </div>
              <Text type="secondary" style={{ fontSize: 12 }}>
                输入哈希 <span className="font-mono">{shortHash(drillStep.input_hash)}</span> → 输出哈希 <span className="font-mono">{shortHash(drillStep.output_hash)}</span>
              </Text>
            </div>

            {/* 原始 → 清洗后 内容对比（哈希级） */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                <ApartmentOutlined style={{ marginRight: 6 }} />原始 → 清洗后 内容比对（哈希级）
              </div>
              <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap' }}>
                <div style={{ flex: 1, minWidth: 200, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '8px 10px' }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)', marginBottom: 4 }}>输入（原始内容）</div>
                  <div className="font-mono" style={{ fontSize: 12, wordBreak: 'break-all' }}>{shortHash(drillStep.input_hash)}</div>
                </div>
                <div style={{ alignSelf: 'center' }}>
                  <Tag color={hashChanged ? 'blue' : 'default'} style={{ margin: 0 }}>{hashChanged ? '已变换' : '未变换'}</Tag>
                </div>
                <div style={{ flex: 1, minWidth: 200, background: 'var(--bg-subtle, #F0EFEB)', borderRadius: 6, padding: '8px 10px' }}>
                  <div style={{ fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)', marginBottom: 4 }}>输出（处理后内容）</div>
                  <div className="font-mono" style={{ fontSize: 12, wordBreak: 'break-all' }}>{shortHash(drillStep.output_hash)}</div>
                </div>
              </div>
              {hashChanged === false && (
                <Text type="secondary" style={{ fontSize: 12, display: 'block', marginTop: 8 }}>
                  哈希一致：该步骤未改变内容（或内容为空）
                </Text>
              )}
            </div>

            {/* 质量分 */}
            {drillQuality && (
              <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
                <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                  <AuditOutlined style={{ marginRight: 6 }} />质量分（低置信项 {drillQuality.items.length} 条）
                </div>
                {drillQuality.avg != null && (
                  <div style={{ marginBottom: 10 }}>
                    <Text style={{ fontSize: 24, fontWeight: 700, color: drillQuality.avg >= 0.6 ? 'var(--status-success, #2D6A4F)' : 'var(--status-error, #B91C1C)' }}>
                      {Math.round(drillQuality.avg * 100)}
                    </Text>
                    <Text type="secondary" style={{ fontSize: 13 }}> / 100 平均分</Text>
                  </div>
                )}
                <div style={{ maxHeight: 240, overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 8 }}>
                  {drillQuality.items.map((it, i) => (
                    <div key={i} style={{ border: '1px solid var(--border-subtle, #E8E6E1)', borderRadius: 6, padding: 8 }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, marginBottom: 4 }}>
                        <Tag color={it.qa_type === 'graph_confirm' ? 'purple' : 'blue'} style={{ margin: 0, fontSize: 11 }}>{it.qa_type}</Tag>
                        {it.quality_score != null && (
                          <span className="font-mono" style={{ fontSize: 11, color: it.quality_score < 0.6 ? 'var(--status-error, #B91C1C)' : 'var(--text-secondary, #5A5A6E)' }}>
                            {Math.round(it.quality_score * 100)}%
                          </span>
                        )}
                      </div>
                      <Paragraph style={{ marginBottom: 0, fontSize: 12 }} ellipsis={{ rows: 2, expandable: true, symbol: '展开' }}>
                        <Text strong>Q: </Text>{it.question}
                      </Paragraph>
                      <Paragraph type="secondary" style={{ marginBottom: 0, fontSize: 12 }} ellipsis={{ rows: 2, expandable: true, symbol: '展开' }}>
                        <Text strong>A: </Text>{it.answer}
                      </Paragraph>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {/* 错误诊断 */}
            <div style={{ background: 'var(--bg-surface, #fff)', border: '1px solid var(--border-default, #E8E6E1)', borderRadius: 'var(--radius-md, 8px)', padding: 14 }}>
              <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8 }}>
                <RobotOutlined style={{ marginRight: 6 }} />错误诊断
              </div>
              {drillStep.error ? (
                <div style={{ background: 'var(--status-error-bg, #FEE2E2)', color: 'var(--status-error, #B91C1C)', borderRadius: 6, padding: '8px 10px', fontSize: 12, whiteSpace: 'pre-wrap', wordBreak: 'break-word' }}>
                  {drillStep.error}
                </div>
              ) : (
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, color: 'var(--status-success, #2D6A4F)', fontSize: 13 }}>
                  <WarningOutlined />该节点无错误记录
                </div>
              )}
            </div>
          </div>
        )}
      </Drawer>
    </div>
  );
}
