'use client';

import React, { useEffect, useState } from 'react';
import { Alert, Button, Input, Modal, Select, Table } from 'antd';
import { ReloadOutlined, SafetyCertificateOutlined } from '@ant-design/icons';
import type {
  EnqueueGraphRelationsPayload,
  EnqueueGraphRelationsResult,
  GraphEntitySource,
  GraphHealth,
  GraphRelationInput,
} from '@/types';

interface StatRowProps {
  label: string;
  value: number | null | undefined;
  /** 不可用（null/undefined）时展示占位而非 0 */
  unavailableText?: string;
  tone?: 'default' | 'warning';
  hint?: string;
}

function StatRow({ label, value, unavailableText = '图谱不可用，无法统计', tone = 'default', hint }: StatRowProps) {
  const unavailable = value === null || value === undefined;
  return (
    <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', gap: 'var(--space-2)' }} title={hint}>
      <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)' }}>{label}</span>
      {unavailable ? (
        <span style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>{unavailableText}</span>
      ) : (
        <span
          style={{
            fontSize: 'var(--text-lg)',
            fontWeight: 'var(--font-semibold)',
            fontVariantNumeric: 'tabular-nums',
            color: tone === 'warning' && value > 0 ? 'var(--status-warning)' : 'var(--text-primary)',
          }}
        >
          {value}
        </span>
      )}
    </div>
  );
}

interface GraphHealthPanelProps {
  health: GraphHealth | null;
  loading: boolean;
  error: string | null;
  /** 当前账号无治理角色（403），操作只读 */
  forbidden: boolean;
  /** 低置信关系候选来源实体（仅用于展示与文案） */
  entityName: string | null;
  /** 待入队的低置信关系（来自当前实体详情，已按阈值过滤） */
  candidates: GraphRelationInput[];
  /** 可关联知识条目（knowledge_id 选项） */
  sources: GraphEntitySource[];
  enqueuing: boolean;
  onRefresh: () => void;
  onSubmit: (payload: EnqueueGraphRelationsPayload) => Promise<EnqueueGraphRelationsResult | null>;
}

/**
 * 图谱健康度面板：孤立实体 / 低置信关系 / 待确认项 + 一键转入确认队列。
 * 低置信关系为 null 时展示「图谱不可用，无法统计」；转入前弹确认框列出关系，提交后逐条反馈。
 */
export default function GraphHealthPanel({
  health,
  loading,
  error,
  forbidden,
  entityName,
  candidates,
  sources,
  enqueuing,
  onRefresh,
  onSubmit,
}: GraphHealthPanelProps) {
  const [modalOpen, setModalOpen] = useState(false);
  const [step, setStep] = useState<'confirm' | 'result'>('confirm');
  const [knowledgeId, setKnowledgeId] = useState<string | undefined>(undefined);
  const [note, setNote] = useState('');
  const [result, setResult] = useState<EnqueueGraphRelationsResult | null>(null);

  useEffect(() => {
    setKnowledgeId(sources[0]?.knowledge_id);
  }, [sources]);

  const available = health?.available === true;
  const disabledReason = forbidden
    ? '需治理角色'
    : !available
      ? '图谱不可用，无法统计低置信关系'
      : !entityName
        ? '请先在画布点击实体节点加载详情'
        : sources.length === 0
          ? '该实体无可关联知识条目（sources 为空）'
          : candidates.length === 0
            ? '当前实体暂无低于阈值的低置信关系'
            : '';

  const openModal = () => {
    setStep('confirm');
    setResult(null);
    setNote('');
    setKnowledgeId(sources[0]?.knowledge_id);
    setModalOpen(true);
  };

  const handleConfirm = async () => {
    if (!knowledgeId || candidates.length === 0) return;
    const payload: EnqueueGraphRelationsPayload = {
      relations: candidates,
      knowledge_id: knowledgeId,
      note: note.trim() || null,
    };
    const res = await onSubmit(payload);
    if (res) {
      setResult(res);
      setStep('result');
    }
  };

  const duplicates = result?.results.filter((r) => r.duplicate).length ?? 0;
  const failures = result?.results.filter((r) => !r.success) ?? [];

  const candidateColumns = [
    { title: '主实体', dataIndex: 'subject', key: 'subject', ellipsis: true },
    { title: '关系', dataIndex: 'predicate', key: 'predicate', ellipsis: true },
    { title: '客实体', dataIndex: 'object', key: 'object', ellipsis: true },
    {
      title: '置信度',
      dataIndex: 'confidence',
      key: 'confidence',
      width: 80,
      render: (v: number | null | undefined) => (
        <span className="pill-status warning">{typeof v === 'number' ? v.toFixed(2) : '—'}</span>
      ),
    },
  ];

  return (
    <div className="section-card">
      <div className="section-card-header">
        <div className="section-card-title">
          <SafetyCertificateOutlined />
          图谱健康度
          {typeof health?.graph_confirm_threshold === 'number' ? (
            <span className="tag-pill default" title="图谱确认阈值">
              阈值 {health.graph_confirm_threshold.toFixed(2)}
            </span>
          ) : null}
        </div>
        <button type="button" className="btn-text" onClick={onRefresh} disabled={loading} title="刷新健康度">
          <ReloadOutlined />
        </button>
      </div>

      <div className="section-card-body">
        {error ? (
          <Alert type="warning" showIcon style={{ marginBottom: 'var(--space-3)' }} message="图谱健康度加载失败" description={error} />
        ) : null}

        {loading && !health ? (
          <div className="loading-state" style={{ padding: 'var(--space-4) 0' }}>
            <span className="loading-spinner" />
            <span className="loading-text">加载健康度…</span>
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-2)', marginBottom: 'var(--space-3)' }}>
            <StatRow label="孤立实体数" value={health?.isolated_entities} />
            <StatRow
              label="低置信关系数"
              value={health?.low_confidence_relations}
              tone="warning"
              hint="低于图谱确认阈值的关系数"
            />
            <StatRow label="待确认图谱项数" value={health?.pending_graph_confirms} unavailableText="—" />
          </div>
        )}

        {!available && !loading ? (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginBottom: 'var(--space-2)' }}>
            {health?.error || '知识图谱未启用/不可用'}
          </div>
        ) : null}

        <Button
          type="primary"
          block
          disabled={Boolean(disabledReason) || enqueuing}
          loading={enqueuing}
          onClick={openModal}
          title={disabledReason || undefined}
        >
          一键转入确认队列
        </Button>
        {disabledReason ? (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 'var(--space-1)' }}>
            {disabledReason}
            {entityName ? `（当前实体：${entityName}）` : ''}
          </div>
        ) : (
          <div style={{ fontSize: 'var(--text-xs)', color: 'var(--text-tertiary)', marginTop: 'var(--space-1)' }}>
            将当前实体「{entityName}」的 {candidates.length} 条低置信关系转入确认队列
          </div>
        )}
      </div>

      <Modal
        open={modalOpen}
        title={step === 'confirm' ? '转入确认队列' : '入队结果'}
        onCancel={() => setModalOpen(false)}
        confirmLoading={enqueuing}
        footer={
          step === 'confirm'
            ? [
                <Button key="cancel" onClick={() => setModalOpen(false)}>
                  取消
                </Button>,
                <Button
                  key="ok"
                  type="primary"
                  loading={enqueuing}
                  disabled={!knowledgeId || candidates.length === 0}
                  onClick={handleConfirm}
                >
                  确认转入（{candidates.length}）
                </Button>,
              ]
            : [
                <Button key="close" type="primary" onClick={() => setModalOpen(false)}>
                  关闭
                </Button>,
              ]
        }
      >
        {step === 'confirm' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <Alert
              type="warning"
              showIcon
              message={`将以下 ${candidates.length} 条低置信关系转入确认队列`}
              description="确认后写入待确认图谱项（qa_type=graph_confirm），逐条反馈入队结果。"
            />
            <div>
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginBottom: 'var(--space-1)' }}>
                关联知识条目
              </div>
              <Select
                style={{ width: '100%' }}
                value={knowledgeId}
                onChange={setKnowledgeId}
                options={sources.map((s) => ({ value: s.knowledge_id, label: s.title || s.knowledge_id }))}
                placeholder="选择关联知识条目"
              />
            </div>
            <div>
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-secondary)', marginBottom: 'var(--space-1)' }}>
                备注（可选）
              </div>
              <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="填写入队备注" maxLength={200} />
            </div>
            <Table
              rowKey={(_, i) => String(i)}
              size="small"
              columns={candidateColumns}
              dataSource={candidates}
              pagination={false}
              scroll={{ y: 240 }}
            />
          </div>
        ) : (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 'var(--space-3)' }}>
            <div style={{ display: 'flex', gap: 'var(--space-2)' }}>
              <span className="pill-status success">新建 {result?.created ?? 0} 项</span>
              <span className={`pill-status ${duplicates > 0 ? 'info' : 'muted'}`}>重复跳过 {duplicates} 项</span>
              <span className={`pill-status ${failures.length > 0 ? 'error' : 'muted'}`}>失败 {failures.length} 项</span>
            </div>
            {failures.length > 0 ? (
              <Table
                rowKey={(_, i) => String(i)}
                size="small"
                columns={[
                  { title: '主实体', dataIndex: ['relation', 'subject'], key: 'subject', ellipsis: true },
                  { title: '关系', dataIndex: ['relation', 'predicate'], key: 'predicate', ellipsis: true },
                  { title: '客实体', dataIndex: ['relation', 'object'], key: 'object', ellipsis: true },
                  { title: '失败原因', dataIndex: 'error', key: 'error', ellipsis: true },
                ]}
                dataSource={failures}
                pagination={false}
                scroll={{ y: 200 }}
              />
            ) : (
              <div style={{ fontSize: 'var(--text-sm)', color: 'var(--text-tertiary)' }}>
                全部关系已成功入队{duplicates > 0 ? '（含重复跳过）' : ''}。
              </div>
            )}
          </div>
        )}
      </Modal>
    </div>
  );
}
