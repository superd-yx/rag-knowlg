'use client';
import React, { useState, useEffect, useRef, useCallback } from 'react';
import { Input, Button, Upload, Tag, Popover, List, Empty, Spin, message, Tooltip } from 'antd';
import {
  SendOutlined, PaperClipOutlined, CloseOutlined, FileTextOutlined,
  ThunderboltOutlined, SearchOutlined, ThunderboltFilled,
} from '@ant-design/icons';
import { skillApi, knowledgeApi } from '@/services/api';
import { Skill } from '@/types';

const { TextArea } = Input;

export interface SelectedKnowledgeItem {
  id: string;
  title: string;
  kb_name?: string;
}

export interface ChatInputBarProps {
  inputValue: string;
  onInputChange: (v: string) => void;
  onSend: () => void;
  loading: boolean;
  // 附件
  attachments: Array<{ id: string; name: string; type: string }>;
  onUploadAttachment: (file: File) => Promise<boolean>;
  onRemoveAttachment: (index: number) => void;
  uploadingAttachment: boolean;
  // 技能选择
  selectedSkill: Skill | null;
  onSelectedSkillChange: (s: Skill | null) => void;
  // 知识条目引用
  selectedKnowledgeItems: SelectedKnowledgeItem[];
  onSelectedKnowledgeItemsChange: (items: SelectedKnowledgeItem[]) => void;
  // 占位符（欢迎页/会话页可定制）
  placeholder?: string;
}

// 后端图标字符串 → antd 组件
const ICON_MAP: Record<string, React.ReactNode> = {
  ToolOutlined: <ThunderboltOutlined />,
  FileTextOutlined: <FileTextOutlined />,
  SearchOutlined: <SearchOutlined />,
};

function getIcon(name?: string): React.ReactNode {
  return ICON_MAP[name || ''] || <ThunderboltOutlined />;
}

type PickerKind = 'skill' | 'knowledge' | null;

export default function ChatInputBar({
  inputValue,
  onInputChange,
  onSend,
  loading,
  attachments,
  onUploadAttachment,
  onRemoveAttachment,
  uploadingAttachment,
  selectedSkill,
  onSelectedSkillChange,
  selectedKnowledgeItems,
  onSelectedKnowledgeItemsChange,
  placeholder = '输入您的问题，按 Enter 发送…',
}: ChatInputBarProps) {
  // 当前打开的选择器：null=关闭，'skill'=技能，'knowledge'=知识条目
  const [activePicker, setActivePicker] = useState<PickerKind>(null);

  // 技能列表
  const [skillList, setSkillList] = useState<Skill[]>([]);
  const [skillLoading, setSkillLoading] = useState(false);
  const skillPickerLoadedRef = useRef(false);

  // 知识条目搜索
  const [knowledgeKeyword, setKnowledgeKeyword] = useState('');
  const [knowledgeResults, setKnowledgeResults] = useState<any[]>([]);
  const [knowledgeLoading, setKnowledgeLoading] = useState(false);
  const knowledgeDebounceRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const knowledgeSearchRef = useRef<HTMLInputElement>(null);

  // ===== 输入框触发逻辑：仅在输入框为空时键入 / 或 # 触发选择器 =====
  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    if (inputValue === '' && val === '/') {
      openSkillPicker();
      return;  // 不把 / 写入输入框
    }
    if (inputValue === '' && val === '#') {
      openKnowledgePicker();
      return;  // 不把 # 写入输入框
    }
    onInputChange(val);
  };

  // ===== 技能选择器 =====
  const openSkillPicker = async () => {
    setActivePicker('skill');
    if (!skillPickerLoadedRef.current) {
      setSkillLoading(true);
      try {
        const res = await skillApi.listMySkills();
        setSkillList(res.data || []);
        skillPickerLoadedRef.current = true;
      } catch (err: any) {
        message.error(err.response?.data?.detail || '加载技能列表失败');
      } finally {
        setSkillLoading(false);
      }
    }
  };

  const handleSelectSkill = (skill: Skill) => {
    onSelectedSkillChange(skill);
    setActivePicker(null);
  };

  const handleRemoveSkill = () => {
    onSelectedSkillChange(null);
  };

  // ===== 知识条目选择器 =====
  const openKnowledgePicker = () => {
    setActivePicker('knowledge');
    setKnowledgeKeyword('');
    setKnowledgeResults([]);
    setTimeout(() => {
      knowledgeSearchRef.current?.focus();
    }, 100);
  };

  const searchKnowledge = useCallback(async (keyword: string) => {
    if (!keyword.trim()) {
      setKnowledgeResults([]);
      return;
    }
    setKnowledgeLoading(true);
    try {
      const res = await knowledgeApi.search(keyword, { page_size: 20 });
      setKnowledgeResults(res.data?.data?.items || []);
    } catch {
      setKnowledgeResults([]);
    } finally {
      setKnowledgeLoading(false);
    }
  }, []);

  const handleKnowledgeKeywordChange = (v: string) => {
    setKnowledgeKeyword(v);
    if (knowledgeDebounceRef.current) {
      clearTimeout(knowledgeDebounceRef.current);
    }
    knowledgeDebounceRef.current = setTimeout(() => {
      searchKnowledge(v);
    }, 300);
  };

  const handleSelectKnowledgeItem = (item: any) => {
    const exists = selectedKnowledgeItems.find(i => i.id === item.id);
    if (exists) {
      message.warning('该条目已选择');
      return;
    }
    onSelectedKnowledgeItemsChange([
      ...selectedKnowledgeItems,
      { id: item.id, title: item.title, kb_name: item.kb_name },
    ]);
    // 不关闭 Popover，支持继续选择
  };

  const handleRemoveKnowledgeItem = (id: string) => {
    onSelectedKnowledgeItemsChange(selectedKnowledgeItems.filter(i => i.id !== id));
  };

  // 清理 debounce
  useEffect(() => {
    return () => {
      if (knowledgeDebounceRef.current) {
        clearTimeout(knowledgeDebounceRef.current);
      }
    };
  }, []);

  const getFileIcon = (file: { name: string; type: string }) => {
    return <FileTextOutlined />;
  };

  // 技能 Popover 内容
  const skillPopoverContent = (
    <div style={{ width: 320, maxHeight: 400, overflow: 'auto' }}>
      <Spin spinning={skillLoading}>
        {skillList.length === 0 && !skillLoading ? (
          <Empty description="暂无可用技能" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <List
            dataSource={skillList}
            renderItem={(skill) => (
              <List.Item
                style={{ cursor: 'pointer', padding: '8px 12px' }}
                onClick={() => handleSelectSkill(skill)}
              >
                <List.Item.Meta
                  avatar={getIcon(skill.icon)}
                  title={
                    <span>
                      <span style={{ fontWeight: 500 }}>{skill.display_name}</span>
                      <Tag style={{ marginLeft: 8, fontSize: 11 }}>/ {skill.skill_name}</Tag>
                    </span>
                  }
                  description={
                    <span style={{ fontSize: 12, color: '#999' }}>
                      {skill.description || '暂无描述'}
                    </span>
                  }
                />
              </List.Item>
            )}
          />
        )}
      </Spin>
    </div>
  );

  // 知识条目 Popover 内容
  const knowledgePopoverContent = (
    <div style={{ width: 380 }}>
      <Input
        ref={knowledgeSearchRef as any}
        placeholder="输入条目名称或 ID 搜索…"
        prefix={<SearchOutlined />}
        value={knowledgeKeyword}
        onChange={(e) => handleKnowledgeKeywordChange(e.target.value)}
        allowClear
        style={{ marginBottom: 8 }}
      />
      {selectedKnowledgeItems.length > 0 && (
        <div style={{ marginBottom: 8, display: 'flex', flexWrap: 'wrap', gap: 4 }}>
          {selectedKnowledgeItems.map((item) => (
            <Tag
              key={item.id}
              color="blue"
              closable
              closeIcon={<CloseOutlined />}
              onClose={(e) => { e.preventDefault(); handleRemoveKnowledgeItem(item.id); }}
            >
              {item.title}
            </Tag>
          ))}
        </div>
      )}
      <div style={{ maxHeight: 280, overflow: 'auto' }}>
        <Spin spinning={knowledgeLoading}>
          {!knowledgeKeyword.trim() ? (
            <Empty description="输入关键词搜索知识条目" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          ) : knowledgeResults.length === 0 && !knowledgeLoading ? (
            <Empty description="未找到匹配条目" image={Empty.PRESENTED_IMAGE_SIMPLE} />
          ) : (
            <List
              dataSource={knowledgeResults}
              renderItem={(item: any) => {
                const selected = selectedKnowledgeItems.find(i => i.id === item.id);
                return (
                  <List.Item
                    style={{ cursor: 'pointer', padding: '8px 12px', background: selected ? '#f6ffed' : undefined }}
                    onClick={() => handleSelectKnowledgeItem(item)}
                  >
                    <List.Item.Meta
                      title={
                        <span>
                          <span style={{ fontWeight: 500 }}>{item.title}</span>
                          {item.kb_name && (
                            <Tag style={{ marginLeft: 8, fontSize: 11 }}>{item.kb_name}</Tag>
                          )}
                          {selected && <Tag color="success" style={{ marginLeft: 4, fontSize: 11 }}>已选</Tag>}
                        </span>
                      }
                      description={
                        <span style={{ fontSize: 12, color: '#999' }}>
                          {(item.content || '').slice(0, 60)}
                          {(item.content || '').length > 60 ? '…' : ''}
                        </span>
                      }
                    />
                  </List.Item>
                );
              }}
            />
          )}
        </Spin>
      </div>
    </div>
  );

  // 根据当前激活的选择器返回对应内容
  const popoverContent = activePicker === 'skill' ? skillPopoverContent : activePicker === 'knowledge' ? knowledgePopoverContent : null;

  return (
    <div>
      <div style={{ display: 'flex', width: '100%', gap: 0, alignItems: 'flex-end' }}>
        <Upload
          showUploadList={false}
          beforeUpload={onUploadAttachment}
          accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls"
          multiple
          disabled={uploadingAttachment}
        >
          <Button
            icon={<PaperClipOutlined />}
            size="large"
            loading={uploadingAttachment}
            style={{ height: 40, borderRadius: '6px 0 0 6px', flexShrink: 0 }}
          />
        </Upload>

        {/* 技能块 / 知识条目 Tag 作为 TextArea 前缀 */}
        {(selectedSkill || selectedKnowledgeItems.length > 0) && (
          <div
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 4,
              padding: '0 8px',
              background: '#fafafa',
              border: '1px solid #d9d9d9',
              borderRight: 'none',
              flexShrink: 0,
              maxWidth: 420,
              overflow: 'hidden',
              height: 40,
            }}
          >
            {selectedSkill && (
              <Tag
                color="purple"
                closable
                closeIcon={<CloseOutlined />}
                onClose={(e) => { e.preventDefault(); handleRemoveSkill(); }}
                style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 4 }}
              >
                {getIcon(selectedSkill.icon)}
                <span style={{ maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {selectedSkill.display_name}
                </span>
              </Tag>
            )}
            {selectedKnowledgeItems.map((item) => (
              <Tag
                key={item.id}
                color="blue"
                closable
                closeIcon={<CloseOutlined />}
                onClose={(e) => { e.preventDefault(); handleRemoveKnowledgeItem(item.id); }}
                style={{ margin: 0, display: 'flex', alignItems: 'center', gap: 4 }}
              >
                <FileTextOutlined />
                <span style={{ maxWidth: 100, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {item.title}
                </span>
              </Tag>
            ))}
          </div>
        )}

        {/* 单个 Popover 包裹 TextArea，通过 activePicker 切换内容 */}
        <Popover
          content={popoverContent}
          open={activePicker !== null}
          onOpenChange={(open) => { if (!open) setActivePicker(null); }}
          trigger="click"
          placement="topLeft"
          styles={{ body: { padding: 8 } }}
        >
          <TextArea
            value={inputValue}
            onChange={handleInputChange}
            onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); onSend(); } }}
            placeholder={placeholder}
            autoSize={{ minRows: 1, maxRows: 4 }}
            disabled={loading}
            autoComplete="off"
            size="large"
            style={{ flex: 1, minHeight: 40, resize: 'none', borderRadius: 0 }}
          />
        </Popover>
        <Button
          type="primary"
          icon={<SendOutlined />}
          onClick={onSend}
          loading={loading}
          size="large"
          style={{ height: 40, borderRadius: '0 6px 6px 0', flexShrink: 0 }}
        />
      </div>
      <div style={{ marginTop: 4, color: '#999', fontSize: 12 }}>
        支持格式: TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS，单个文件最大 10MB
      </div>
      <div style={{ marginTop: 2, fontSize: 12, display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <Tooltip title="输入框为空时键入 / 选择技能">
          <span style={{ color: '#722ed1', cursor: 'help' }}>
            <ThunderboltFilled /> 输入 <code style={{ background: '#f5f5f5', padding: '0 4px', borderRadius: 2 }}>/</code> 选技能
          </span>
        </Tooltip>
        <Tooltip title="输入框为空时键入 # 搜索引用知识条目">
          <span style={{ color: '#1677ff', cursor: 'help' }}>
            <FileTextOutlined /> 输入 <code style={{ background: '#f5f5f5', padding: '0 4px', borderRadius: 2 }}>#</code> 引用知识条目
          </span>
        </Tooltip>
        <a style={{ color: '#722ed1' }} href="/skill-market" rel="noopener">查看技能市场 →</a>
      </div>
    </div>
  );
}
