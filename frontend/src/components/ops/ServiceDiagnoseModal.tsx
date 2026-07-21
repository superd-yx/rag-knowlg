'use client';
import React, { useState, useEffect, useRef } from 'react';
import { Modal, Spin, Alert, Typography, Tag, Space, Button, message, Empty } from 'antd';
import { RobotOutlined, CopyOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const { Paragraph, Text } = Typography;

export interface ServiceDiagnoseModalProps {
  open: boolean;
  serviceName: string;
  serviceInfo?: {
    name?: string;
    service?: string;
    status?: string;
    health_label?: string;
    image?: string;
  } | null;
  onClose: () => void;
}

/**
 * AI 诊断 Modal：通过 SSE 流式接收本地 LLM 分析结果
 * 后端端点：GET /ops/monitoring/services/{name}/diagnose
 */
export default function ServiceDiagnoseModal({ open, serviceName, serviceInfo, onClose }: ServiceDiagnoseModalProps) {
  const [streaming, setStreaming] = useState(false);
  const [content, setContent] = useState('');
  const [error, setError] = useState('');
  const [meta, setMeta] = useState<any>(null);
  const abortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    if (!open || !serviceName) return;
    // 重置状态
    setContent('');
    setError('');
    setMeta(null);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;
    const url = opsApi.diagnoseServiceStreamUrl(serviceName, 500);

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
            // 解析 data: 行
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
  }, [open, serviceName]);

  const handleCopy = () => {
    navigator.clipboard.writeText(content);
    message.success('已复制诊断结果到剪贴板');
  };

  const healthLabel = meta?.health_label || serviceInfo?.health_label;
  const healthColor: Record<string, string> = {
    running: 'green',
    failed: 'red',
    unhealthy: 'volcano',
    starting: 'blue',
    restarting: 'orange',
    paused: 'default',
    created: 'default',
  };

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={880}
      title={
        <Space>
          <RobotOutlined style={{ color: '#1677ff' }} />
          <span>AI 诊断 - {serviceInfo?.service || serviceName}</span>
          {healthLabel && (
            <Tag color={healthColor[healthLabel] || 'default'}>{healthLabel}</Tag>
          )}
        </Space>
      }
    >
      <Alert
        type="info"
        message="本地 LLM 智能诊断"
        description="基于最近 500 行容器日志，调用本地 Qwen2.5-1.5B 模型分析问题并给出处理建议。结果仅供参考。"
        style={{ marginBottom: 16 }}
        showIcon
      />

      {meta && (
        <div style={{ marginBottom: 12, padding: 12, background: '#fafafa', borderRadius: 4, fontSize: 13 }}>
          <Space split={<span style={{ color: '#ccc' }}>|</span>} wrap>
            <span><Text type="secondary">容器：</Text>{meta.container_name || '-'}</span>
            <span><Text type="secondary">状态：</Text>{meta.status || '-'}</span>
            <span><Text type="secondary">分析行数：</Text>{meta.log_lines_analyzed || 0}</span>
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
          maxHeight: 480,
          overflow: 'auto',
          padding: 16,
          background: '#fff',
          border: '1px solid #f0f0f0',
          borderRadius: 4,
        }}
      >
        {streaming && !content && (
          <div style={{ textAlign: 'center', padding: 24 }}>
            <Spin tip="AI 正在分析日志…" />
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
        {!streaming && !content && !error && (
          <Empty description="无诊断结果" />
        )}
      </div>

      <div style={{ marginTop: 12, textAlign: 'right' }}>
        <Space>
          <Button
            icon={<CopyOutlined />}
            disabled={!content}
            onClick={handleCopy}
          >
            复制结果
          </Button>
          <Button onClick={onClose}>关闭</Button>
        </Space>
      </div>
    </Modal>
  );
}
