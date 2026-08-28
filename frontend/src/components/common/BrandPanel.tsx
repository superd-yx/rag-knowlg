'use client';
import React from 'react';
import { Typography } from 'antd';
import { CheckCircleOutlined, RobotOutlined } from '@ant-design/icons';

const { Text } = Typography;

/**
 * v2 分屏登录/注册 左侧品牌区（对齐 login.html / register.html：深墨蓝渐变 + Logo + 功能列表）
 */
export default function BrandPanel() {
  const features = [
    '多租户知识库，密级访问控制',
    'RAG 智能问答与溯源',
    '可编排技能与 Agent 自动化',
    '运营数据看板与审批审计',
  ];
  return (
    <div className="login-brand" style={{
      flex: '1 1 45%',
      minWidth: 380,
      display: 'flex',
      flexDirection: 'column',
      justifyContent: 'center',
      padding: 48,
      color: '#fff',
      background: 'linear-gradient(160deg, #2D3B5E 0%, #1E2A45 55%, #141B2E 100%)',
    }}>
      <div style={{ display: 'flex', alignItems: 'center', gap: 12, marginBottom: 24 }}>
        <span style={{
          width: 44, height: 44, display: 'inline-flex', alignItems: 'center', justifyContent: 'center',
          borderRadius: 12, background: 'rgba(255,255,255,0.14)',
        }}>
          <RobotOutlined style={{ fontSize: 24 }} />
        </span>
        <span style={{ fontFamily: 'var(--font-display, Georgia, serif)', fontSize: 24, fontWeight: 700, letterSpacing: '0.02em' }}>
          企业智能助手
        </span>
      </div>
      <h1 style={{ color: '#fff', fontSize: 30, fontWeight: 700, lineHeight: 1.3, marginBottom: 12 }}>
        智能知识管理<br />Agent 系统
      </h1>
      <Text style={{ color: 'rgba(255,255,255,0.82)', fontSize: 15, marginBottom: 32 }}>
        统一管理企业知识，让 AI 精准回答、自动执行任务。
      </Text>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
        {features.map((f) => (
          <div key={f} style={{ display: 'flex', alignItems: 'center', gap: 10, fontSize: 14, color: 'rgba(255,255,255,0.92)' }}>
            <CheckCircleOutlined style={{ color: '#7C9BD1' }} />
            {f}
          </div>
        ))}
      </div>
    </div>
  );
}