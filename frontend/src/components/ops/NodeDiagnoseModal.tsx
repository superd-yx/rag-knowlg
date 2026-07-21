'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Modal, Spin, Alert, Typography, Tag, Space, Button, message, Empty, Descriptions } from 'antd';
import { RobotOutlined, CopyOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';
import type { ChatTraceNode } from '@/types';

const { Text } = Typography;

export interface NodeDiagnoseModalProps {
  open: boolean;
  traceId: string | null;
  nodeName: string | null;
  nodeInfo?: ChatTraceNode | null;
  onClose: () => void;
}

const STATUS_TAG_COLOR: Record<string, string> = {
  success: 'success',
  failed: 'error',
  skipped: 'default',
};

const STATUS_LABEL: Record<string, string> = {
  success: '成功',
  failed: '失败',
  skipped: '跳过',
};

/**
 * 节点级 AI 诊断 Modal：通过 SSE 流式接收本地 LLM 分析结果
 * 后端端点：GET /ops/traces/{trace_id}/nodes/{node_name}/diagnose
 * 与 ServiceDiagnoseModal 同一 SSE 协议（meta / chunk / error / done）
 */
export default function NodeDiagnoseModal({
  open,
  traceId,
  nodeName,
  nodeInfo,
  onClose,
}: NodeDiagnoseModalProps) {
  const [streaming, setStreaming] = useState(false);
  const [content, setContent] = useState('');
  const [error, setError] = useState('');
  const [meta, setMeta] = useState<any>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open || !traceId || !nodeName) return;
    // 重置状态
    setContent('');
    setError('');
    setMeta(null);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
    const url = opsApi.diagnoseTraceNodeStreamUrl(traceId, nodeName);

    (async () => {
      try {
        const resp = await fetch(url, {
          method: 'GET',
          headers: token ? { Authorization: `Bearer ${token}` } : {},
          signal: controller.signal,
        });
        if (!resp.ok) {
          const txt = await resp.text();
          setError(`HTTP ${resp.status}: ${txt.slice(0, 200)}`);
          setStreaming(false);
          return;
        }
        if (!resp.body) {
          setError('响应无 body 流');
          setStreaming(false);
          return;
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          // SSE 以 \n\n 分隔事件
          let idx: number;
          while ((idx = buffer.indexOf('\n\n')) >= 0) {
            const eventStr = buffer.slice(0, idx);
            buffer = buffer.slice(idx + 2);
            for (const line of eventStr.split('\n')) {
              if (!line.startsWith('data: ')) continue;
              const payload = line.slice(6).trim();
              try {
                const msg = JSON.parse(payload);
                if (msg.type === 'meta') {
                  setMeta(msg.data);
                } else if (msg.type === 'chunk') {
                  setContent((prev) => prev + msg.data);
                } else if (msg.type === 'error') {
                  setError(msg.data || 'LLM 调用错误');
                  setStreaming(false);
                  return;
                } else if (msg.type === 'done') {
                  setStreaming(false);
                  return;
                }
              } catch {
                // ignore parse errors
              }
            }
          }
        }
        setStreaming(false);
      } catch (err: any) {
        if (err?.name === 'AbortError') {
          setStreaming(false);
          return;
        }
        setError(err?.message || '诊断请求失败');
        setStreaming(false);
      }
    })();

    return () => {
      controller.abort();
    };
  }, [open, traceId, nodeName]);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    message.success('已复制诊断结果到剪贴板');
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={920}
      title={
        <Space>
          <RobotOutlined style={{ color: '#1677ff' }} />
          <span>节点 AI 诊断 - {nodeInfo?.node_label || nodeName}</span>
          {nodeInfo?.status && (
            <Tag color={STATUS_TAG_COLOR[nodeInfo.status] || 'default'}>
              {STATUS_LABEL[nodeInfo.status] || nodeInfo.status}
            </Tag>
          )}
        </Space>
      }
    >
      <Alert
        type="info"
        message="本地 LLM 智能诊断"
        description="基于该节点的错误信息、上下游节点上下文，调用本地 Qwen2.5-1.5B 模型分析问题原因并给出处理建议。结果仅供参考。"
        style={{ marginBottom: 16 }}
        showIcon
      />

      {/* 节点元信息 */}
      {nodeInfo && (
        <Descriptions
          size="small"
          bordered
          column={2}
          style={{ marginBottom: 16, background: '#fafafa' }}
          labelStyle={{ width: 100, color: '#666' }}
        >
          <Descriptions.Item label="节点名称">{nodeInfo.node_label}</Descriptions.Item>
          <Descriptions.Item label="节点序号">#{nodeInfo.node_order}</Descriptions.Item>
          <Descriptions.Item label="耗时">
            {nodeInfo.duration_ms != null ? `${nodeInfo.duration_ms}ms` : '-'}
          </Descriptions.Item>
          <Descriptions.Item label="状态">
            <Tag color={STATUS_TAG_COLOR[nodeInfo.status] || 'default'}>
              {STATUS_LABEL[nodeInfo.status] || nodeInfo.status}
            </Tag>
          </Descriptions.Item>
          {nodeInfo.error_message && (
            <Descriptions.Item label="错误信息" span={2}>
              <Text type="danger" style={{ whiteSpace: 'pre-wrap', fontFamily: 'monospace' }}>
                {nodeInfo.error_message}
              </Text>
            </Descriptions.Item>
          )}
        </Descriptions>
      )}

      {meta && (
        <div style={{ marginBottom: 12, padding: 10, background: '#fafafa', borderRadius: 4, fontSize: 13 }}>
          <Space split={<span style={{ color: '#ccc' }}>|</span>} wrap>
            <span><Text type="secondary">模型：</Text>{meta.model || '-'}</span>
            <span><Text type="secondary">Trace：</Text>{meta.trace_id?.slice(0, 8) || '-'}…</span>
            <span><Text type="secondary">节点：</Text>{meta.node_name || '-'}</span>
          </Space>
        </div>
      )}

      {error && (
        <Alert
          type="error"
          message="诊断失败"
          description={error}
          style={{ marginBottom: 16 }}
          showIcon
        />
      )}

      <div
        style={{
          maxHeight: 460,
          overflow: 'auto',
          padding: 16,
          background: '#fff',
          border: '1px solid #f0f0f0',
          borderRadius: 4,
        }}
      >
        {streaming && !content && (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin tip="AI 正在分析节点…" />
          </div>
        )}
        {content ? (
          <div style={{ position: 'relative' }}>
            <div className="markdown-body" style={{ fontSize: 14, lineHeight: 1.7 }}>
              <pre style={{ whiteSpace: 'pre-wrap', wordBreak: 'break-word', margin: 0, fontFamily: 'inherit' }}>
                {content}
              </pre>
            </div>
            {streaming && <span style={{ color: '#1677ff' }}>▍</span>}
          </div>
        ) : null}
        {!streaming && !content && !error && <Empty description="无诊断结果" />}
      </div>

      <div style={{ marginTop: 12, textAlign: 'right' }}>
        <Space>
          <Button icon={<CopyOutlined />} disabled={!content} onClick={handleCopy}>
            复制结果
          </Button>
          <Button onClick={onClose}>关闭</Button>
        </Space>
      </div>
    </Modal>
  );
}
