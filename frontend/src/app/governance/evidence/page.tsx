'use client';
import React from 'react';
import { useAuthStore } from '@/stores';
import QARecordList from '@/components/governance/QARecordList';

/**
 * 证据链页（P0-03）
 *
 * 面向「问答结果的可信来源」：输入/输出、命中切片、证据链追踪，聚焦单次问答的可解释性。
 * 与审计追溯同源（/analytics/qa-records）并复用共享 QARecordList：
 * - 系统管理员（super_admin/admin）：查看当前租户下所有用户提问的证据链
 * - 其他角色：仅查看自己提问的问题证据链（后端强制隔离）
 * 详情抽屉复用 ChainTraceView 展示 问题→路由→召回→融合→重排→生成 全链路。
 */
export default function EvidencePage() {
  const authUser = useAuthStore((s) => s.user);
  const isAdmin = authUser?.role === 'super_admin' || authUser?.role === 'admin';

  return (
    <div style={{ padding: 'var(--space-6)', maxWidth: 1200, margin: '0 auto' }}>
      <QARecordList
        variant="evidence"
        title="证据链"
        subtitle={isAdmin ? '可解释性视角：查看当前租户下所有用户提问的证据链（输入/输出、命中切片与检索推理链）' : '可解释性视角：仅展示您本人提问的问题证据链（输入/输出、命中切片与检索推理链）'}
        scopeNotice={
          isAdmin
            ? '数据来源：问答级审计（qa-records）。当前为管理员视角，可查看本租户全部用户的问答证据链。'
            : '数据来源：问答级审计（qa-records）。当前为非管理员视角，仅可见本人提问的证据链（后端强制隔离）。'
        }
        keywordPlaceholder="搜索问题 / 答案…"
        emptyText="暂无证据链记录"
        requireChainToOpen
      />
    </div>
  );
}
