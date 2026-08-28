'use client';
import React, { useState, useEffect, useRef } from 'react';
import {
  Modal, Spin, Alert, Typography, Tag, Space, Button, message, Empty, Tabs, Descriptions,
  Table, Popconfirm, Tooltip, Card,
} from 'antd';
import {
  RobotOutlined, CopyOutlined, ReloadOutlined, CheckCircleOutlined,
  CloseCircleOutlined, MedicineBoxOutlined, BranchesOutlined, FileTextOutlined,
} from '@ant-design/icons';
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

const HEALTH_LABEL_MAP: Record<string, { color: string; text: string }> = {
  running: { color: 'green', text: '运行中' },
  failed: { color: 'red', text: '启动失败/已停止' },
  unhealthy: { color: 'volcano', text: '健康检查失败' },
  starting: { color: 'blue', text: '启动中' },
  restarting: { color: 'orange', text: '重启中' },
  paused: { color: 'default', text: '已暂停' },
  created: { color: 'default', text: '已创建' },
};

/**
 * 服务诊断 Modal：双 Tab
 * - AI 诊断：通过 SSE 流式接收本地 LLM 分析结果（GET /ops/monitoring/services/{name}/diagnose）
 * - 结构式检查：健康检查 + 依赖检查 + 错误日志 + 重启（GET .../structured + POST .../restart）
 */
export default function ServiceDiagnoseModal({ open, serviceName, serviceInfo, onClose }: ServiceDiagnoseModalProps) {
  // ===== AI 诊断（原有逻辑） =====
  const [streaming, setStreaming] = useState(false);
  const [content, setContent] = useState('');
  const [error, setError] = useState('');
  const [meta, setMeta] = useState<any>(null);
  const abortRef = useRef<AbortController | null>(null);

  // ===== 结构式检查 =====
  const [structured, setStructured] = useState<any>(null);
  const [structuredLoading, setStructuredLoading] = useState(false);
  const [structuredError, setStructuredError] = useState('');
  const [restarting, setRestarting] = useState(false);

  const loadStructured = async () => {
    if (!serviceName) return;
    setStructuredLoading(true);
    setStructuredError('');
    try {
      const res = await opsApi.getStructuredDiagnose(serviceName, 200);
      setStructured(res.data.data);
    } catch (err: any) {
      setStructuredError(err.response?.data?.detail || '结构式检查加载失败');
    } finally {
      setStructuredLoading(false);
    }
  };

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

  const handleRestart = async () => {
    if (!serviceName) return;
    setRestarting(true);
    try {
      const res = await opsApi.restartService(serviceName);
      message.success(res.data.message || '已触发重启');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重启失败');
    } finally {
      setRestarting(false);
    }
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

  // ===== 结构式检查面板 =====
  const structuredPanel = (
    <div>
      {structuredLoading ? (
        <div style={{ textAlign: 'center', padding: 40 }}><Spin tip="正在执行结构式检查…" /></div>
      ) : structuredError ? (
        <Alert type="error" message="结构式检查失败" description={structuredError} showIcon />
      ) : structured ? (
        <div>
          {/* 健康检查 */}
          <Card size="small" title={<Space><CheckCircleOutlined /> 健康检查</Space>} style={{ marginBottom: 16 }}>
            <Descriptions column={2} size="small" bordered>
              <Descriptions.Item label="健康状态">
                <Tag color={structured.health.color}>
                  {HEALTH_LABEL_MAP[structured.health.label]?.text || structured.health.label}
                </Tag>
              </Descriptions.Item>
              <Descriptions.Item label="结论">
                {structured.health.healthy ? (
                  <span style={{ color: '#52c41a' }}><CheckCircleOutlined /> 服务运行正常</span>
                ) : (
                  <span style={{ color: '#ff4d4f' }}><CloseCircleOutlined /> 服务存在异常，请结合错误日志排查</span>
                )}
              </Descriptions.Item>
              <Descriptions.Item label="容器状态">{structured.container.status_text || structured.container.status || '-'}</Descriptions.Item>
              <Descriptions.Item label="镜像">{structured.container.image || '-'}</Descriptions.Item>
              <Descriptions.Item label="启动时间">
                {structured.container.started_at ? new Date(structured.container.started_at).toLocaleString('zh-CN') : '-'}
              </Descriptions.Item>
              <Descriptions.Item label="端口">
                {structured.container.ports?.length ? structured.container.ports.join(', ') : '-'}
              </Descriptions.Item>
            </Descriptions>
          </Card>

          {/* 依赖检查 */}
          <Card size="small" title={<Space><BranchesOutlined /> 依赖检查</Space>} style={{ marginBottom: 16 }}>
            <div style={{ marginBottom: 8 }}>
              <Text type="secondary">该服务依赖的下游：</Text>
              <div style={{ marginTop: 4 }}>
                {structured.dependencies.downstream?.length ? (
                  structured.dependencies.downstream.map((n: string) => <Tag key={n} color="blue" style={{ marginBottom: 4 }}>{n}</Tag>)
                ) : (
                  <Tag style={{ marginBottom: 4 }}>无（独立服务）</Tag>
                )}
              </div>
            </div>
            <div>
              <Text type="secondary">依赖该服务的上游：</Text>
              <div style={{ marginTop: 4 }}>
                {structured.dependencies.upstream?.length ? (
                  structured.dependencies.upstream.map((n: string) => <Tag key={n} color="geekblue" style={{ marginBottom: 4 }}>{n}</Tag>)
                ) : (
                  <Tag style={{ marginBottom: 4 }}>无</Tag>
                )}
              </div>
            </div>
          </Card>

          {/* 错误日志 */}
          <Card
            size="small"
            title={<Space><FileTextOutlined /> 错误日志</Space>}
            extra={
              <Space>
                <Tooltip title="刷新结构式检查">
                  <Button size="small" icon={<ReloadOutlined />} onClick={loadStructured} />
                </Tooltip>
              </Space>
            }
            style={{ marginBottom: 16 }}
          >
            <div style={{ marginBottom: 8 }}>
              <Tag color={structured.error_logs.total_filtered > 0 ? 'red' : 'green'}>
                近 {structured.error_logs.sampled_lines} 行中检出 {structured.error_logs.total_filtered} 条异常
              </Tag>
            </div>
            {structured.error_logs.items?.length ? (
              <Table
                size="small"
                rowKey={(r: any) => r.line}
                dataSource={structured.error_logs.items}
                pagination={{ pageSize: 10, size: 'small', showSizeChanger: true, pageSizeOptions: ['10', '20', '50'] }}
                columns={[
                  { title: '行号', dataIndex: 'line', key: 'line', width: 80 },
                  { title: '内容', dataIndex: 'content', key: 'content', render: (v: string) => (
                    <code style={{ fontSize: 12, wordBreak: 'break-all' }}>{v}</code>
                  ) },
                ]}
              />
            ) : (
              <Alert type="success" message="最近日志中未发现 ERROR/WARN/EXCEPTION 异常行" showIcon />
            )}
          </Card>

          {/* 重启 */}
          <div style={{ textAlign: 'right' }}>
            <Popconfirm
              title="确认重启该服务容器？"
              description="重启期间服务可能短暂不可用，请谨慎操作。"
              okText="重启"
              cancelText="取消"
              okButtonProps={{ danger: true }}
              onConfirm={handleRestart}
            >
              <Button danger icon={<MedicineBoxOutlined />} loading={restarting}>重启服务</Button>
            </Popconfirm>
          </div>
        </div>
      ) : (
        <Empty description="暂无结构式检查数据" />
      )}
    </div>
  );

  return (
    <Modal
      open={open}
      onCancel={onClose}
      footer={null}
      width={880}
      title={
        <Space>
          <RobotOutlined style={{ color: '#1677ff' }} />
          <span>服务诊断 - {serviceInfo?.service || serviceName}</span>
          {healthLabel && (
            <Tag color={healthColor[healthLabel] || 'default'}>{healthLabel}</Tag>
          )}
        </Space>
      }
    >
      <Tabs
        size="small"
        defaultActiveKey="ai"
        items={[
          {
            key: 'ai',
            label: <Space><RobotOutlined /> AI 诊断</Space>,
            children: (
              <div>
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
                  </Space>
                </div>
              </div>
            ),
          },
          {
            key: 'structured',
            label: <Space><MedicineBoxOutlined /> 结构式检查</Space>,
            children: structuredPanel,
          },
        ]}
        onChange={(key) => {
          if (key === 'structured' && !structured) {
            loadStructured();
          }
        }}
      />
    </Modal>
  );
}
