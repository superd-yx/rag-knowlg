'use client';
import React from 'react';
import { Button, Empty, Space, Typography, Card } from 'antd';
import {
  PlusOutlined, AppstoreAddOutlined, RobotOutlined,
  BookOutlined, FileTextOutlined, DashboardOutlined,
} from '@ant-design/icons';
import { useRouter } from 'next/navigation';

const { Text, Title } = Typography;

interface EmptyGuideProps {
  /** 场景类型 */
  type: 'skill' | 'agent' | 'knowledge' | 'analytics' | 'approval' | 'chat';
  /** 自定义描述 */
  description?: string;
  /** 覆盖默认标题 */
  title?: string;
  /** 自定义操作按钮 */
  actions?: React.ReactNode;
  /** 覆盖默认主操作按钮点击（默认跳转到 defaultAction.href） */
  onCreate?: () => void;
  /** 覆盖次操作按钮点击（skill 的"浏览技能模板"/agent 的"浏览 Agent 模板"） */
  onExplore?: () => void;
}

const GUIDE_CONFIG: Record<string, {
  icon: React.ReactNode;
  title: string;
  description: string;
  defaultAction?: { label: string; href: string; icon: React.ReactNode };
}> = {
  skill: {
    icon: <AppstoreAddOutlined style={{ fontSize: 48, color: 'var(--accent-primary, #2D3B5E)' }} />,
    title: '还没有技能',
    description: '创建您的第一个技能，让 AI 自动执行重复性任务',
    defaultAction: { label: '创建技能', href: '/skill-market', icon: <PlusOutlined /> },
  },
  agent: {
    icon: <RobotOutlined style={{ fontSize: 48, color: 'var(--accent-teal, #2D6A6A)' }} />,
    title: '还没有 Agent',
    description: '创建您的第一个智能体，通过编排多个技能完成复杂任务',
    defaultAction: { label: '创建 Agent', href: '/agent-market', icon: <PlusOutlined /> },
  },
  knowledge: {
    icon: <BookOutlined style={{ fontSize: 48, color: 'var(--status-success, #2D6A4F)' }} />,
    title: '还没有知识库',
    description: '创建知识库，上传文档构建企业知识体系',
    defaultAction: { label: '创建知识库', href: '/knowledge', icon: <PlusOutlined /> },
  },
  analytics: {
    icon: <DashboardOutlined style={{ fontSize: 48, color: 'var(--accent-gold, #B7791F)' }} />,
    title: '暂无数据',
    description: '使用系统后，这里将展示数据分析看板',
    defaultAction: { label: '开始使用', href: '/chat', icon: <FileTextOutlined /> },
  },
  approval: {
    icon: <FileTextOutlined style={{ fontSize: 48, color: 'var(--accent-teal, #2D6A6A)' }} />,
    title: '暂无审批',
    description: '当知识条目提交审批后，这里将展示待审批列表',
    defaultAction: undefined,
  },
  chat: {
    icon: <FileTextOutlined style={{ fontSize: 48, color: 'var(--accent-primary, #2D3B5E)' }} />,
    title: '开始对话',
    description: '与 AI 进行智能对话，获取知识库中的答案',
    defaultAction: { label: '开始对话', href: '/chat', icon: <PlusOutlined /> },
  },
};

export default function EmptyGuide({ type, title, description, actions, onCreate, onExplore }: EmptyGuideProps) {
  const router = useRouter();
  const config = GUIDE_CONFIG[type] || GUIDE_CONFIG.skill;

  const handlePrimary = () => {
    if (onCreate) onCreate();
    else if (config.defaultAction) router.push(config.defaultAction.href);
  };
  const handleExplore = () => {
    if (onExplore) onExplore();
    else router.push(type === 'skill' ? '/skill-market' : '/agent-market');
  };

  return (
    <Card
      style={{
        textAlign: 'center',
        padding: '48px 24px',
        borderRadius: 12,
        background: 'var(--bg-subtle, #F5F4F1)',
        border: '1px dashed var(--border-strong, #D1CFC8)',
      }}
    >
      <div style={{ marginBottom: 16 }}>
        {config.icon}
      </div>
      <Title level={4} style={{ marginBottom: 8, color: 'var(--text-primary, #1A1A2E)' }}>
        {title || config.title}
      </Title>
      <Text type="secondary" style={{ display: 'block', marginBottom: 24, fontSize: 14 }}>
        {description || config.description}
      </Text>
      <Space size="middle">
        {actions || (
          config.defaultAction ? (
            <Button
              type="primary"
              size="large"
              icon={config.defaultAction.icon}
              onClick={handlePrimary}
              style={{ borderRadius: 8 }}
            >
              {config.defaultAction.label}
            </Button>
          ) : null
        )}
        {type === 'skill' && (
          <Button
            size="large"
            icon={<AppstoreAddOutlined />}
            onClick={handleExplore}
            style={{ borderRadius: 8 }}
          >
            浏览技能模板
          </Button>
        )}
        {type === 'agent' && (
          <Button
            size="large"
            icon={<RobotOutlined />}
            onClick={handleExplore}
            style={{ borderRadius: 8 }}
          >
            浏览 Agent 模板
          </Button>
        )}
      </Space>
    </Card>
  );
}