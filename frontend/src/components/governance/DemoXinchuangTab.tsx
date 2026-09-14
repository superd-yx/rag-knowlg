'use client';

import React from 'react';
import { Card, Table, Tag, Space, Typography, Alert } from 'antd';
import { SafetyCertificateOutlined, CheckCircleOutlined, ClockCircleOutlined, DatabaseOutlined, RobotOutlined } from '@ant-design/icons';

const { Text, Title, Paragraph } = Typography;

// 信创适配地图（原 /governance/xinchuang 静态页，已收敛为 demo-center 页内 Tab）。
// 数据来源：docs/xinchuang/deployment-guide.md（适配矩阵）与 model-templates.md（国产模型模板）。
// 状态徽标：已适配 / 需适配·真机验证 / 当前生产 / 规划中。

type AdaptStatus = '已适配' | '需适配·真机验证' | '当前生产' | '规划中';

const STATUS_COLOR: Record<AdaptStatus, string> = {
  '已适配': 'green',
  '需适配·真机验证': 'orange',
  '当前生产': 'blue',
  '规划中': 'default',
};

const statusBadge = (s: AdaptStatus) => (
  <Tag color={STATUS_COLOR[s]} style={{ margin: 0 }}>
    {s === '已适配' && <CheckCircleOutlined />} {s}
  </Tag>
);

const MATRIX = {
  芯片: [
    { 组件: '鲲鹏 920（ARM64）', 结论: '已适配', 说明: '应用层纯 Python + Docker 多架构镜像；PG/Redis/ES/MinIO/Neo4j 均有 ARM64 镜像' },
    { 组件: '海光（x86_64，C86 指令集）', 结论: '已适配', 说明: 'x86_64 原生，与现有部署无差异' },
    { 组件: '昇腾 910B（NPU）', 结论: '需适配·真机验证', 说明: '通用服务跑在鲲鹏/海光 CPU 上，LLM 推理走昇腾 vLLM-Ascend / MindIE（OpenAI 兼容端点）' },
  ],
  操作系统: [
    { 组件: '麒麟 V10（银河麒麟/中标麒麟）', 结论: '已适配', 说明: 'Docker/容器运行时承载，无宿主绑定；需 Docker CE（或 iSulad）与内网镜像仓库' },
    { 组件: '统信 UOS', 结论: '已适配', 说明: '同上；桌面版可用于运维端浏览器访问' },
  ],
  数据库: [
    { 组件: 'PostgreSQL 16 + pgvector', 结论: '当前生产', 说明: '默认配置，已含 pgvector 镜像' },
    { 组件: '人大金仓 KingbaseES V8', 结论: '需适配·真机验证', 说明: 'PG 协议兼容；切换驱动串（config.py 国产化替换点），需真机验证 pgvector 向量检索与 Alembic 迁移' },
    { 组件: '达梦 DM8', 结论: '需适配·真机验证', 说明: '安装 dmPython + sqlalchemy-dm；需真机验证 JSON/UUID/向量列类型映射' },
  ],
  大模型: [
    { 组件: 'Qwen2.5（Ollama / vLLM）', 结论: '已适配', 说明: 'OpenAI 兼容协议接入，模板见 model-templates.md（qwen2.5:7b/14b-instruct-q4_K_M）' },
    { 组件: 'DeepSeek-R1-Distill', 结论: '已适配', 说明: 'deepseek-r1:7b/14b/32b（Ollama）或 deepseek-ai/DeepSeek-R1-Distill-Qwen-7B（vLLM）' },
    { 组件: 'GLM-4', 结论: '已适配', 说明: 'glm4:9b-chinese（Ollama）或 THUDM/glm-4-9b-chat（vLLM）' },
  ],
  浏览器: [
    { 组件: '奇安信 / 360 安全浏览器 / 红莲花', 结论: '已适配', 说明: '前端为标准 Web（Next.js），无 ActiveX/私有插件依赖' },
    { 组件: 'Chrome / Edge', 结论: '已适配', 说明: '建议以 Chromium 内核国产浏览器验证 SSE 流式对话' },
  ],
  中间件: [
    { 组件: 'Redis / Elasticsearch / Milvus / MinIO / Neo4j', 结论: '已适配', 说明: '均走 config.py 环境变量收口，信创现场按内网地址覆盖即可' },
  ],
};

const MODEL_TEMPLATES = [
  { 推理服务: 'Ollama（Qwen2.5-7B）', LLM_BASE_URL: 'http://ollama:11434/v1', LLM_MODEL: 'qwen2.5:7b-instruct-q4_K_M', LLM_API_KEY: 'ollama' },
  { 推理服务: 'vLLM（DeepSeek-R1-Distill-7B）', LLM_BASE_URL: 'http://vllm:8000/v1', LLM_MODEL: 'deepseek-r1-distill-qwen-7b', LLM_API_KEY: 'vllm' },
  { 推理服务: 'vLLM（GLM-4-9B）', LLM_BASE_URL: 'http://vllm:8000/v1', LLM_MODEL: 'glm-4-9b-chat', LLM_API_KEY: 'vllm' },
  { 推理服务: '昇腾 vLLM-Ascend（NPU）', LLM_BASE_URL: 'http://vllm-ascend:8000/v1', LLM_MODEL: 'qwen2.5:7b-instruct', LLM_API_KEY: 'vllm' },
];

const sectionCard = (title: string, icon: React.ReactNode, rows: any[]) => (
  <Card
    size="small"
    title={<Space>{icon}<span>{title}</span></Space>}
    style={{ marginBottom: 'var(--space-4)' }}
  >
    <Table
      rowKey="组件"
      size="small"
      pagination={false}
      dataSource={rows}
      columns={[
        { title: '组件', dataIndex: '组件', width: 220 },
        { title: '适配状态', dataIndex: '结论', width: 150, render: (v: AdaptStatus) => statusBadge(v) },
        { title: '说明 / 替换点', dataIndex: '说明' },
      ]}
    />
  </Card>
);

export default function DemoXinchuangTab() {
  return (
    <div>
      <Title level={4} style={{ marginTop: 0 }}>信创适配地图</Title>
      <Paragraph type="secondary" style={{ marginBottom: 'var(--space-4)' }}>
        面向信创环境（国产 CPU/OS/数据库/模型）的适配状态总览。数据来源：
        仓库 <Text code>docs/xinchuang/</Text>（适配矩阵 / 部署指南 / 国产模型模板），真机适配验证由信创环境执行。
      </Paragraph>

      <Alert
        type="info"
        showIcon
        style={{ marginBottom: 'var(--space-4)' }}
        message="适配结论口径"
        description="已适配 = 软件层面完成兼容（无需改动或已有镜像）；需适配·真机验证 = 已完成替换点编码，待信创环境真机验证；当前生产 = 现有部署默认使用。"
      />

      {sectionCard('芯片', <SafetyCertificateOutlined style={{ color: 'var(--accent-primary)' }} />, MATRIX.芯片)}
      {sectionCard('操作系统', <SafetyCertificateOutlined style={{ color: 'var(--accent-teal)' }} />, MATRIX.操作系统)}
      {sectionCard('数据库', <DatabaseOutlined style={{ color: 'var(--accent-gold)' }} />, MATRIX.数据库)}
      {sectionCard('大模型', <RobotOutlined style={{ color: 'var(--status-error)' }} />, MATRIX.大模型)}
      {sectionCard('浏览器', <SafetyCertificateOutlined style={{ color: 'var(--status-info)' }} />, MATRIX.浏览器)}
      {sectionCard('中间件', <DatabaseOutlined style={{ color: 'var(--accent-primary-hover)' }} />, MATRIX.中间件)}

      <Card
        size="small"
        title={<Space><ClockCircleOutlined />国产模型本地化部署模板（OpenAI 兼容协议切换）</Space>}
        style={{ marginBottom: 'var(--space-4)' }}
      >
        <Paragraph type="secondary" style={{ fontSize: 'var(--text-base)' }}>
          只需修改 4 个环境变量（LLM_PROVIDER=openai / LLM_BASE_URL / LLM_MODEL / LLM_API_KEY）即可切换任意国产模型推理服务。
        </Paragraph>
        <Table
          rowKey="推理服务"
          size="small"
          pagination={false}
          dataSource={MODEL_TEMPLATES}
          columns={[
            { title: '推理服务', dataIndex: '推理服务', width: 220 },
            { title: 'LLM_BASE_URL', dataIndex: 'LLM_BASE_URL', render: (v: string) => <Text code style={{ fontSize: 'var(--text-sm)' }}>{v}</Text> },
            { title: 'LLM_MODEL', dataIndex: 'LLM_MODEL', render: (v: string) => <Text code style={{ fontSize: 'var(--text-sm)' }}>{v}</Text> },
            { title: 'LLM_API_KEY', dataIndex: 'LLM_API_KEY', render: (v: string) => <Text code style={{ fontSize: 'var(--text-sm)' }}>{v}</Text> },
          ]}
        />
      </Card>

      <Card size="small" title={<Space><SafetyCertificateOutlined />真机验证清单（信创环境执行）</Space>}>
        <ul style={{ margin: 0, paddingLeft: 20, color: 'var(--text-secondary)', fontSize: 'var(--text-base)', lineHeight: 2 }}>
          <li>鲲鹏/海光服务器上 <Text code>docker compose up -d</Text> 全栈启动、后端健康检查通过</li>
          <li><Text code>alembic current</Text> 为最新 head，<Text code>alembic upgrade head</Text> 幂等</li>
          <li><Text code>py scripts/regression_core.py</Text> 全 PASS（核心链路可用）</li>
          <li>金仓/达梦：驱动安装、URL 切换、Alembic 迁移、向量检索（pgvector 等价物）验证</li>
          <li>昇腾：vLLM-Ascend 端点 + LLM_BASE_URL 切换后对话有回复</li>
          <li>国产浏览器（奇安信/360/红莲花）前端页面与 SSE 流式对话正常</li>
        </ul>
      </Card>
    </div>
  );
}
