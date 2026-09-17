'use client';
import React from 'react';
import { Tabs } from 'antd';
import QARecordList from '@/components/governance/QARecordList';
import ReviewActionTraceTab from '@/components/governance/ReviewActionTraceTab';

/**
 * 审计追溯页（P0-04 / Task 0.3.2 消费端）
 *
 * 合规审计视角，两个 Tab（信息架构重构 3.4：血缘视图已迁往「血缘追溯」页）：
 * 1) 审计追溯：QA 记录检索（复用共享 QARecordList，含提问人筛选 / 保留标记 / 证据链引用）
 * 2) 治理处置留痕：加工确认与文档处置动作的留痕（GET /governance/review-actions）
 *
 * 「证据链」页（/governance/evidence）复用同一 QARecordList，但面向单次问答的可解释性。
 */
export default function GovernanceAuditPage() {
  return (
    <Tabs
      defaultActiveKey="qa"
      items={[
        {
          key: 'qa',
          label: '审计追溯',
          children: (
            <QARecordList
              variant="audit"
              title="审计追溯"
              subtitle="合规审计视角：按提问人 / 时间 / 关键词检索问答记录，并回溯命中文档、命中段落、证据链引用与推理链。"
              scopeNotice="数据来源：问答级审计（qa-records）。审计追溯用于合规核查，可按提问人筛选并查看保留标记；如需从单次问答的可解释性视角查看证据链，请前往「证据链」页。"
              keywordPlaceholder="搜索问题 / 答案 / 提问人…"
              emptyText="暂无 QA 审计记录"
            />
          ),
        },
        { key: 'trace', label: '治理处置留痕', children: <ReviewActionTraceTab /> },
      ]}
    />
  );
}