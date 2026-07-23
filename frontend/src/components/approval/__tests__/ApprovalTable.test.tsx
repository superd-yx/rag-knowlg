import { describe, it, expect, vi } from 'vitest';
import React from 'react';
import { render, screen } from '@testing-library/react';
import ApprovalTable from '../ApprovalTable';

// mock @/stores，避免依赖 zustand 真实状态
vi.mock('@/stores', () => ({
  useAuthStore: (selector: (s: { user: any }) => any) => selector({ user: null }),
}));

describe('ApprovalTable', () => {
  it('test_renders_table_headers', () => {
    render(<ApprovalTable dataSource={[]} loading={false} />);

    // 验证核心表头列标题渲染
    expect(screen.getByText('审批电子流ID')).toBeInTheDocument();
    expect(screen.getByText('类型')).toBeInTheDocument();
    expect(screen.getByText('知识条目/QA对所属')).toBeInTheDocument();
    expect(screen.getByText('QA数量')).toBeInTheDocument();
    expect(screen.getByText('提交人')).toBeInTheDocument();
    expect(screen.getByText('状态')).toBeInTheDocument();
    expect(screen.getByText('当前步骤')).toBeInTheDocument();
    expect(screen.getByText('当前处理人')).toBeInTheDocument();
    expect(screen.getByText('提交时间')).toBeInTheDocument();
    expect(screen.getByText('操作')).toBeInTheDocument();
  });
});
