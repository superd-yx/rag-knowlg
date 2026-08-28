import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import KnowledgeTable from '../KnowledgeTable';
import { KnowledgeItem, KnowledgeBase } from '@/types';

const makeBase = (over: Partial<KnowledgeBase> = {}): KnowledgeBase => ({
  id: 'kb-1',
  name: '测试库',
  description: '',
  item_count: 0,
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  ...over,
}) as KnowledgeBase;

const makeItem = (over: Partial<KnowledgeItem> = {}): KnowledgeItem => ({
  id: 'item-1',
  kb_id: 'kb-1',
  kb_name: '测试库',
  title: '测试条目',
  content: '内容',
  content_type: 'text',
  file_type: 'pdf',
  file_size: 1024,
  tags: [],
  status: 'approved',
  version: 1,
  classification: 'public',
  created_at: '2024-01-01T00:00:00Z',
  updated_at: '2024-01-01T00:00:00Z',
  ...over,
});

const defaultProps = {
  items: [],
  loading: false,
  bases: [makeBase()],
  selectedBase: null,
  searchKeyword: '',
  statusFilter: null,
  onBaseChange: vi.fn(),
  onSearchChange: vi.fn(),
  onStatusFilterChange: vi.fn(),
  onUploadClick: vi.fn(),
  onBatchUploadClick: vi.fn(),
  onEdit: vi.fn(),
  onViewVersions: vi.fn(),
  onDelete: vi.fn(),
  onDownload: vi.fn(),
  onResubmit: vi.fn(),
  onReupload: vi.fn(),
};

describe('KnowledgeTable', () => {
  // ============================================================
  // 下载按钮测试（修复：纯文本条目无原文件，下载按钮禁用）
  // ============================================================

  it('test_download_button_enabled_for_item_with_file', () => {
    // 有原文件的条目（file_type 非空），下载按钮应可用
    render(
      <KnowledgeTable
        {...defaultProps}
        items={[makeItem({ id: 'item-with-file', file_type: 'pdf', file_size: 1024 })]}
      />,
    );

    const downloadBtn = screen.getByRole('button', { name: '下载' });
    expect(downloadBtn).not.toBeDisabled();
  });

  it('test_download_button_disabled_for_text_only_item', () => {
    // 纯文本条目（file_type 为空），下载按钮应禁用
    render(
      <KnowledgeTable
        {...defaultProps}
        items={[makeItem({ id: 'item-text-only', file_type: '', file_size: 0 })]}
      />,
    );

    const downloadBtn = screen.getByRole('button', { name: '下载' });
    expect(downloadBtn).toBeDisabled();
    expect(downloadBtn).toHaveAttribute('title', '无原文件可下载');
  });

  it('test_download_button_click_calls_ondownload', () => {
    const onDownload = vi.fn();
    const item = makeItem({ id: 'item-download-test', file_type: 'docx' });
    render(
      <KnowledgeTable
        {...defaultProps}
        items={[item]}
        onDownload={onDownload}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: '下载' }));
    expect(onDownload).toHaveBeenCalledTimes(1);
    expect(onDownload).toHaveBeenCalledWith(
      expect.objectContaining({ id: 'item-download-test' }),
    );
  });

  it('test_download_button_disabled_does_not_call_ondownload', () => {
    const onDownload = vi.fn();
    render(
      <KnowledgeTable
        {...defaultProps}
        items={[makeItem({ id: 'item-disabled', file_type: '' })]}
        onDownload={onDownload}
      />,
    );

    // 禁用按钮点击不应触发 onDownload
    fireEvent.click(screen.getByRole('button', { name: '下载' }));
    expect(onDownload).not.toHaveBeenCalled();
  });
});
