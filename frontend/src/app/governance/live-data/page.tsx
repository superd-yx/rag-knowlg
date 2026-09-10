'use client';
import React, { useState, useRef } from 'react';
import { Card, Button, Space, Typography, Tag, Alert, Spin, Divider, message } from 'antd';
import {
  DatabaseOutlined, PlayCircleOutlined, ArrowRightOutlined, ThunderboltOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';
import { chatApi } from '@/services/api';
import { useChatStore } from '@/stores';
import { DataResult } from '@/types';
import DataResultBlock from '@/components/chat/DataResultBlock';

const { Text, Title, Paragraph } = Typography;

// P1-17 Task 13.3：ERP / 活数据联动可视化
// 「自然语言问业务库 → 表格/图表」演示块：内联调用对话链路 data_query（与对话页同一 SSE 接口），
// 复用 Task 11 的 DataResultBlock 渲染表格/图表；同时提供 3 个演示问题模板 + 引导到对话页。

const DEMO_TEMPLATES = [
  {
    label: '工单总数',
    question: '本季度工单总数是多少？',
    desc: '自然语言 → Text-to-SQL → 工单表聚合计数',
    color: 'blue' as const,
  },
  {
    label: '按状态分布',
    question: '工单按状态分布情况如何？',
    desc: '按状态分组统计，柱状图可视化',
    color: 'cyan' as const,
  },
  {
    label: '台账金额汇总',
    question: '设备台账金额汇总',
    desc: '台账金额字段聚合汇总',
    color: 'purple' as const,
  },
];

interface DemoOutput {
  content: string;
  dataResult: DataResult | null;
  error?: string;
}

export default function LiveDataPage() {
  const router = useRouter();
  const [running, setRunning] = useState<string | null>(null);
  const [outputs, setOutputs] = useState<Record<string, DemoOutput>>({});
  const abortRef = useRef<AbortController | null>(null);

  const goChat = (question: string) => {
    // 与对话页共享输入区状态：预填问题后跳转 /chat
    useChatStore.getState().setInputValue(question);
    router.push('/chat');
  };

  const runDemo = async (question: string) => {
    setRunning(question);
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    try {
      const res = await chatApi.createSession('数据演示');
      const sessionId = res.data.data.session_id || res.data.data.id;
      const token = typeof window !== 'undefined' ? localStorage.getItem('access_token') : null;

      const response = await fetch(chatApi.getChatStreamUrl(sessionId), {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
        body: JSON.stringify({ content: question }),
        signal: controller.signal,
      });

      if (!response.ok) {
        setOutputs((o) => ({ ...o, [question]: { content: '', dataResult: null, error: `HTTP ${response.status}` } }));
        setRunning(null);
        return;
      }

      const reader = response.body?.getReader();
      const decoder = new TextDecoder();
      let sseBuffer = '';
      let content = '';
      let dataResult: DataResult | null = null;

      while (reader) {
        const { done, value } = await reader.read();
        if (done) break;
        sseBuffer += decoder.decode(value, { stream: true });
        const events = sseBuffer.split('\n\n');
        sseBuffer = events.pop() || '';
        for (const evt of events) {
          if (!evt.trim()) continue;
          let eventType = '';
          let dataStr = '';
          for (const line of evt.split('\n')) {
            if (line.startsWith('event: ')) eventType = line.slice(7).trim();
            else if (line.startsWith('data: ')) dataStr += line.slice(6);
          }
          if (!dataStr) continue;
          try {
            const data = JSON.parse(dataStr);
            if (eventType === 'token' && data.content) {
              content += data.content;
            } else if (eventType === 'done') {
              dataResult = data.data_result ?? dataResult ?? null;
              setOutputs((o) => ({ ...o, [question]: { content, dataResult } }));
            }
          } catch { /* 忽略无法解析的事件 */ }
        }
      }
      setOutputs((o) => ({ ...o, [question]: { content, dataResult } }));
    } catch (err: any) {
      if (err?.name === 'AbortError') return;
      setOutputs((o) => ({ ...o, [question]: { content: '', dataResult: null, error: err?.message || '演示执行失败' } }));
    } finally {
      setRunning(null);
    }
  };

  return (
    <div style={{ maxWidth: 1100, margin: '0 auto' }}>
      <Title level={4} style={{ marginTop: 0 }}>ERP / 活数据联动演示</Title>
      <Paragraph type="secondary" style={{ marginBottom: 16 }}>
        自然语言直接查询业务库，返回结构化表格与图表。本页与对话页共用同一 data_query 链路
        （会话 SSE 接口），并复用研发可视化的 DataResultBlock 组件渲染，不重复拉数逻辑。
      </Paragraph>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 16, background: 'rgb(232, 234, 240)', borderColor: 'rgb(214, 218, 228)' }}
        message="演示前提"
        description="需在管理端配置并启用数据源（ERP/台账类），data_query 意图才能命中。未配置时返回降级话术，可点击模板下方按钮前往对话页体验同一问题。"
      />

      {/* 演示模板 */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 16 }}>
        {DEMO_TEMPLATES.map((tpl) => {
          const out = outputs[tpl.question];
          return (
            <Card key={tpl.question} size="small">
              <Space direction="vertical" size={8} style={{ width: '100%' }}>
                <Space>
                  <Tag color={tpl.color}>{tpl.label}</Tag>
                  <DatabaseOutlined style={{ color: '#4B3FE3' }} />
                </Space>
                <Text strong>{tpl.question}</Text>
                <Text type="secondary" style={{ fontSize: 12 }}>{tpl.desc}</Text>
                <Space>
                  <Button
                    type="primary"
                    size="small"
                    icon={<PlayCircleOutlined />}
                    loading={running === tpl.question}
                    onClick={() => runDemo(tpl.question)}
                  >
                    {running === tpl.question ? '执行中...' : '内联演示'}
                  </Button>
                  <Button size="small" icon={<ArrowRightOutlined />} onClick={() => goChat(tpl.question)}>
                    去对话页提问
                  </Button>
                </Space>

                {running === tpl.question && (
                  <div style={{ textAlign: 'center', padding: 12 }}>
                    <Spin tip="Text-to-SQL 执行中..." size="small" />
                  </div>
                )}

                {out && !(running === tpl.question) && (
                  <div style={{ marginTop: 4, width: '100%' }}>
                    {out.error ? (
                      <Alert type="error" showIcon message="演示执行失败" description={out.error} />
                    ) : (
                      <>
                        {out.content && (
                          <div style={{ fontSize: 13, color: 'var(--text-secondary, #55556B)', whiteSpace: 'pre-wrap', marginBottom: 4 }}>
                            {out.content}
                          </div>
                        )}
                        {out.dataResult ? (
                          <DataResultBlock data={out.dataResult} />
                        ) : (
                          <Text type="secondary" style={{ fontSize: 12 }}>
                            未返回结构化数据结果（可能未命中 data_query 意图或数据源未配置）
                          </Text>
                        )}
                      </>
                    )}
                  </div>
                )}
              </Space>
            </Card>
          );
        })}
      </div>

      <Divider />
      <div style={{ textAlign: 'center' }}>
        <Button icon={<ThunderboltOutlined />} onClick={() => goChat('')}>
          前往对话页，输入任意业务数据问题
        </Button>
      </div>
    </div>
  );
}
