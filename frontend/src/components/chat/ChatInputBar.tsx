'use client';
import React, { useState, useEffect, useRef, useCallback } from 'react';
import Link from 'next/link';
import { Input, Button, Upload, Popover, List, Empty, Spin, message, Tooltip, Tag } from 'antd';
import {
  ArrowUpOutlined, PaperClipOutlined, CloseOutlined, FileTextOutlined,
  ThunderboltOutlined, SearchOutlined, ThunderboltFilled, RobotOutlined,
} from '@ant-design/icons';
import { skillApi, knowledgeApi, agentApi } from '@/services/api';
import { Skill, AgentTemplate } from '@/types';
import { showErrorMessage } from '@/utils/errorMessage';
import { CHAT_THEME } from './theme';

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
  onStop?: () => void;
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
  // Agent 模板选择
  selectedAgentTemplate: AgentTemplate | null;
  onSelectedAgentTemplateChange: (a: AgentTemplate | null) => void;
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

type PickerKind = 'skill' | 'knowledge' | 'agent' | null;

export default function ChatInputBar({
  inputValue,
  onInputChange,
  onSend,
  loading,
  onStop,
  attachments,
  onUploadAttachment,
  onRemoveAttachment,
  uploadingAttachment,
  selectedSkill,
  onSelectedSkillChange,
  selectedKnowledgeItems,
  onSelectedKnowledgeItemsChange,
  selectedAgentTemplate,
  onSelectedAgentTemplateChange,
  placeholder = '输入您的问题，按 Enter 发送…',
}: ChatInputBarProps) {
  const [activePicker, setActivePicker] = useState<PickerKind>(null);
  const [focused, setFocused] = useState(false);
  const [dragOver, setDragOver] = useState(false);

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

  // Agent 模板列表
  const [agentList, setAgentList] = useState<AgentTemplate[]>([]);
  const [agentLoading, setAgentLoading] = useState(false);
  const agentPickerLoadedRef = useRef(false);

  const textareaRef = useRef<any>(null);

  // ===== 输入框触发逻辑：仅在输入框为空时键入 / 或 # 或 @ 触发选择器 =====
  const handleInputChange = (e: React.ChangeEvent<HTMLTextAreaElement>) => {
    const val = e.target.value;
    if (inputValue === '' && val === '/') {
      openSkillPicker();
      return;
    }
    if (inputValue === '' && val === '#') {
      openKnowledgePicker();
      return;
    }
    if (inputValue === '' && val === '@') {
      openAgentPicker();
      return;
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
        showErrorMessage(err, '加载技能列表失败');
      } finally {
        setSkillLoading(false);
      }
    }
  };

  const handleSelectSkill = (skill: Skill) => {
    onSelectedSkillChange(skill);
    setActivePicker(null);
    setTimeout(() => textareaRef.current?.focus(), 100);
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
  };

  const handleRemoveKnowledgeItem = (id: string) => {
    onSelectedKnowledgeItemsChange(selectedKnowledgeItems.filter(i => i.id !== id));
  };

  // ===== Agent 模板选择器 =====
  const openAgentPicker = async () => {
    setActivePicker('agent');
    if (!agentPickerLoadedRef.current) {
      setAgentLoading(true);
      try {
        const res = await agentApi.listMarketTemplates();
        // 后端 /agent/templates/market 返回 ApiResponse(data={items,total,page,page_size})，
        // 取 data.items 作为 Agent 列表（res.data 为 axios 响应体）
        setAgentList(res.data?.data?.items || []);
        agentPickerLoadedRef.current = true;
      } catch (err: any) {
        showErrorMessage(err, '加载 Agent 列表失败');
      } finally {
        setAgentLoading(false);
      }
    }
  };

  const handleSelectAgent = (agent: AgentTemplate) => {
    onSelectedAgentTemplateChange(agent);
    setActivePicker(null);
    setTimeout(() => textareaRef.current?.focus(), 100);
  };

  const handleRemoveAgent = () => {
    onSelectedAgentTemplateChange(null);
  };

  // 清理 debounce
  useEffect(() => {
    return () => {
      if (knowledgeDebounceRef.current) {
        clearTimeout(knowledgeDebounceRef.current);
      }
    };
  }, []);

  // ===== 拖拽上传 =====
  const handleDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(true);
  };

  const handleDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
  };

  const handleDrop = async (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setDragOver(false);
    const files = Array.from(e.dataTransfer.files);
    for (const file of files) {
      await onUploadAttachment(file);
    }
  };

  // ===== Popover 内容 =====
  const skillPopoverContent = (
    <div style={{ width: 360, maxHeight: 400, overflow: 'auto' }}>
      <Spin spinning={skillLoading}>
        {skillList.length === 0 && !skillLoading ? (
          <Empty description="暂无可用技能" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <List
            dataSource={skillList}
            renderItem={(skill) => (
              <List.Item
                style={{ cursor: 'pointer', padding: '8px 12px', borderRadius: 6, transition: 'all 0.15s' }}
                onMouseEnter={(e) => { e.currentTarget.style.background = CHAT_THEME.surfaceHover; e.currentTarget.style.borderLeft = `2px solid ${CHAT_THEME.primary}`; e.currentTarget.style.paddingLeft = '10px'; }}
                onMouseLeave={(e) => { e.currentTarget.style.background = ''; e.currentTarget.style.borderLeft = ''; e.currentTarget.style.paddingLeft = '12px'; }}
                onClick={() => handleSelectSkill(skill)}
              >
                <List.Item.Meta
                  avatar={getIcon(skill.icon)}
                  title={
                    <span>
                      <span style={{ fontWeight: 500 }}>{skill.display_name}</span>
                      <span style={{ marginLeft: 8, fontSize: 11, fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace', color: 'var(--accent-gold, #B7791F)', background: 'var(--accent-gold-soft, #FEF6E4)', padding: '0 4px', borderRadius: 3 }}>/ {skill.skill_name}</span>
                    </span>
                  }
                  description={
                    <span style={{ fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>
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

  const knowledgePopoverContent = (
    <div style={{ width: 360 }}>
      <Input
        ref={knowledgeSearchRef as any}
        placeholder="输入条目名称或 ID 搜索…"
        prefix={<SearchOutlined style={{ color: 'var(--text-tertiary, #8E8E9E)' }} />}
        value={knowledgeKeyword}
        onChange={(e) => handleKnowledgeKeywordChange(e.target.value)}
        allowClear
        variant="borderless"
        style={{ marginBottom: 8, borderBottom: '1px solid var(--border-subtle, #F0EEE9)', borderRadius: 0 }}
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
                    style={{ cursor: 'pointer', padding: '8px 12px', borderRadius: 6, transition: 'all 0.15s', background: selected ? 'var(--accent-primary-soft, #E8EAF0)' : undefined }}
                    onMouseEnter={(e) => { if (!selected) e.currentTarget.style.background = CHAT_THEME.surfaceHover; }}
                    onMouseLeave={(e) => { if (!selected) e.currentTarget.style.background = ''; }}
                    onClick={() => handleSelectKnowledgeItem(item)}
                  >
                    <List.Item.Meta
                      title={
                        <span>
                          <span style={{ fontWeight: 500 }}>{item.title}</span>
                          {item.kb_name && (
                            <span style={{ marginLeft: 8, fontSize: 11, color: 'var(--text-tertiary, #8E8E9E)' }}>{item.kb_name}</span>
                          )}
                          {selected && <span style={{ marginLeft: 4, fontSize: 11, color: 'var(--accent-primary, #2D3B5E)' }}>已选</span>}
                        </span>
                      }
                      description={
                        <span style={{ fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>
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

  const agentPopoverContent = (
    <div style={{ width: 360, maxHeight: 400, overflow: 'auto' }}>
      <Spin spinning={agentLoading}>
        {agentList.length === 0 && !agentLoading ? (
          <Empty description="暂无可用 Agent" image={Empty.PRESENTED_IMAGE_SIMPLE} />
        ) : (
          <List
            dataSource={agentList}
            renderItem={(agent) => (
              <List.Item
                style={{ cursor: 'pointer', padding: '8px 12px', borderRadius: 6, transition: 'all 0.15s' }}
                onMouseEnter={(e) => { e.currentTarget.style.background = CHAT_THEME.surfaceHover; e.currentTarget.style.borderLeft = '2px solid var(--accent-teal, #2D6A6A)'; e.currentTarget.style.paddingLeft = '10px'; }}
                onMouseLeave={(e) => { e.currentTarget.style.background = ''; e.currentTarget.style.borderLeft = ''; e.currentTarget.style.paddingLeft = '12px'; }}
                onClick={() => handleSelectAgent(agent)}
              >
                <List.Item.Meta
                  avatar={<RobotOutlined style={{ color: 'var(--accent-teal, #2D6A6A)', fontSize: 18 }} />}
                  title={
                    <span>
                      <span style={{ fontWeight: 500 }}>{agent.display_name || agent.name}</span>
                      <span style={{ marginLeft: 8, fontSize: 11, fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace', color: 'var(--accent-teal, #2D6A6A)', background: 'var(--accent-teal-soft, #E0EDED)', padding: '0 4px', borderRadius: 3 }}>@ {agent.name}</span>
                    </span>
                  }
                  description={
                    <span style={{ fontSize: 12, color: 'var(--text-tertiary, #8E8E9E)' }}>
                      {agent.description || '暂无描述'}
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

  const popoverContent = activePicker === 'skill' ? skillPopoverContent : activePicker === 'knowledge' ? knowledgePopoverContent : activePicker === 'agent' ? agentPopoverContent : null;

  const hasContext = selectedSkill || selectedKnowledgeItems.length > 0 || selectedAgentTemplate;

  // 工具栏按钮（附件/技能/引用/Agent）基础样式与 hover，对齐设计稿 .chat-tool-btn：
  // 默认 text-tertiary，hover 变 bg-hover 底 + text-secondary 文字 + border-default 边框
  const toolBtnStyle: React.CSSProperties = {
    display: 'flex',
    alignItems: 'center',
    gap: 4,
    padding: '4px 8px',
    height: 28,
    borderRadius: 'var(--radius-md, 8px)',
    border: '1px solid transparent',
    color: 'var(--text-tertiary, #8E8E9E)',
    fontSize: 12,
    fontWeight: 500,
    background: 'none',
    transition: 'background 120ms cubic-bezier(0.4,0,0.2,1), color 120ms cubic-bezier(0.4,0,0.2,1), border-color 120ms cubic-bezier(0.4,0,0.2,1)',
  };
  const toolBtnHoverIn = (e: React.MouseEvent<HTMLElement>) => {
    e.currentTarget.style.background = 'var(--bg-hover, #F0EFEB)';
    e.currentTarget.style.color = 'var(--text-secondary, #5A5A6E)';
    e.currentTarget.style.borderColor = 'var(--border-default, #E8E6E1)';
  };
  const toolBtnHoverOut = (e: React.MouseEvent<HTMLElement>) => {
    e.currentTarget.style.background = 'none';
    e.currentTarget.style.color = 'var(--text-tertiary, #8E8E9E)';
    e.currentTarget.style.borderColor = 'transparent';
  };

  return (
    <div>
      {/* ===== 统一圆角容器 ===== */}
      <div
        onDragOver={handleDragOver}
        onDragLeave={handleDragLeave}
        onDrop={handleDrop}
        style={{
          borderRadius: 'var(--radius-lg, 12px)',
          border: dragOver
            ? `2px dashed ${CHAT_THEME.primary}`
            : focused
              ? `1px solid var(--border-focus, ${CHAT_THEME.primary})`
              : '1px solid var(--border-default, #E8E6E1)',
          background: dragOver ? 'var(--accent-primary-soft, #E8EAF0)' : 'var(--bg-surface, #FFFFFF)',
          boxShadow: focused
            ? 'var(--shadow-md, 0 4px 12px rgba(26,26,46,0.06)), 0 0 0 3px var(--accent-primary-border, #C5CAD8)'
            : 'var(--shadow-md, 0 4px 12px rgba(26,26,46,0.06))',
          transition: 'all var(--transition-fast, 120ms)',
          overflow: 'hidden',
          padding: '12px 16px 0 16px',
        }}
      >
        {/* ===== 上下文芯片行（技能 / 知识条目） ===== */}
        {hasContext && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>
            {selectedSkill && (
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '3px 10px',
                  background: 'var(--accent-gold-soft, #FEF6E4)',
                  border: '1px solid var(--accent-gold, #B7791F)',
                  borderRadius: 'var(--radius-full, 9999px)',
                  color: 'var(--accent-gold, #B7791F)',
                  fontSize: 12,
                  fontWeight: 500,
                  animation: 'chatChipIn 0.2s ease',
                }}
              >
                {getIcon(selectedSkill.icon)}
                <span style={{ maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {selectedSkill.display_name}
                </span>
                <CloseOutlined
                  style={{ fontSize: 10, cursor: 'pointer', opacity: 0.5, marginLeft: 2 }}
                  onClick={handleRemoveSkill}
                  onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.opacity = '0.5'; }}
                />
              </span>
            )}
            {selectedKnowledgeItems.map((item) => (
              <span
                key={item.id}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '3px 10px',
                  background: 'var(--accent-primary-soft, #E8EAF0)',
                  border: '1px solid var(--accent-primary-border, #C5CAD8)',
                  borderRadius: 'var(--radius-full, 9999px)',
                  color: CHAT_THEME.primary,
                  fontSize: 12,
                  fontWeight: 500,
                  animation: 'chatChipIn 0.2s ease',
                }}
              >
                <FileTextOutlined style={{ fontSize: 12 }} />
                <span style={{ maxWidth: 100, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {item.title}
                </span>
                <CloseOutlined
                  style={{ fontSize: 10, cursor: 'pointer', opacity: 0.5, marginLeft: 2 }}
                  onClick={() => handleRemoveKnowledgeItem(item.id)}
                  onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.opacity = '0.5'; }}
                />
              </span>
            ))}
            {selectedAgentTemplate && (
              <span
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '3px 10px',
                  background: 'var(--accent-teal-soft, #E0EDED)',
                  border: '1px solid var(--accent-teal, #2D6A6A)',
                  borderRadius: 'var(--radius-full, 9999px)',
                  color: 'var(--accent-teal, #2D6A6A)',
                  fontSize: 12,
                  fontWeight: 500,
                  animation: 'chatChipIn 0.2s ease',
                }}
              >
                <RobotOutlined style={{ fontSize: 12 }} />
                <span style={{ maxWidth: 120, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {selectedAgentTemplate.display_name || selectedAgentTemplate.name}
                </span>
                <CloseOutlined
                  style={{ fontSize: 10, cursor: 'pointer', opacity: 0.5, marginLeft: 2 }}
                  onClick={handleRemoveAgent}
                  onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.opacity = '0.5'; }}
                />
              </span>
            )}
          </div>
        )}

        {/* ===== 附件预览行 ===== */}
        {attachments.length > 0 && (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>
            {attachments.map((file, idx) => (
              <span
                key={idx}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 4,
                  padding: '2px 8px',
                  background: 'var(--bg-subtle, #F5F4F1)',
                  border: '1px solid var(--border-default, #E8E6E1)',
                  borderRadius: 6,
                  color: 'var(--text-secondary, #5A5A6E)',
                  fontSize: 12,
                }}
              >
                <FileTextOutlined style={{ fontSize: 12 }} />
                <span style={{ maxWidth: 140, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                  {file.name}
                </span>
                <CloseOutlined
                  style={{ fontSize: 10, cursor: 'pointer', opacity: 0.5, marginLeft: 2 }}
                  onClick={() => onRemoveAttachment(idx)}
                  onMouseEnter={(e) => { e.currentTarget.style.opacity = '1'; }}
                  onMouseLeave={(e) => { e.currentTarget.style.opacity = '0.5'; }}
                />
              </span>
            ))}
          </div>
        )}

        {/* ===== 文本输入区 ===== */}
        <Popover
          content={popoverContent}
          open={activePicker !== null}
          onOpenChange={(open) => { if (!open) setActivePicker(null); }}
          trigger="click"
          placement="topLeft"
          styles={{ body: { padding: 8, borderRadius: 10, boxShadow: '0 6px 24px rgba(0,0,0,0.12)' } }}
        >
          <TextArea
            ref={textareaRef}
            data-chat-input
            value={inputValue}
            onChange={handleInputChange}
            onPressEnter={(e) => { if (!e.shiftKey) { e.preventDefault(); onSend(); } }}
            onFocus={() => setFocused(true)}
            onBlur={() => setFocused(false)}
            placeholder={placeholder}
            maxLength={2000}
            autoSize={{ minRows: 1, maxRows: 4 }}
            disabled={loading}
            autoComplete="off"
            variant="borderless"
            style={{
              padding: 0,
              fontSize: 14,
              resize: 'none',
              background: 'transparent',
            }}
          />
        </Popover>

        {/* ===== 底部操作栏 ===== */}
        <div
          style={{
            borderTop: '1px solid var(--border-subtle, #F0EEE9)',
            margin: '8px -16px 0 -16px',
            padding: '8px 16px',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
          }}
        >
          {/* 左侧：操作按钮组 */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 4 }}>
            <Upload
              showUploadList={false}
              beforeUpload={onUploadAttachment}
              accept=".txt,.csv,.json,.md,.pdf,.docx,.doc,.xlsx,.xls,.pptx,.ppt"
              multiple
              disabled={uploadingAttachment}
            >
              <Tooltip title="上传附件（TXT/CSV/JSON/MD/PDF/DOCX/DOC/XLSX/XLS · 10MB）">
                <Button
                  type="text"
                  icon={<PaperClipOutlined />}
                  loading={uploadingAttachment}
                  size="small"
                  style={toolBtnStyle}
                  onMouseEnter={toolBtnHoverIn}
                  onMouseLeave={toolBtnHoverOut}
                />
              </Tooltip>
            </Upload>
            <Tooltip title="输入框为空时键入 / 选择技能">
              <Button
                type="text"
                size="small"
                data-trigger="skill"
                onClick={() => { if (inputValue === '') openSkillPicker(); }}
                style={toolBtnStyle}
                onMouseEnter={toolBtnHoverIn}
                onMouseLeave={toolBtnHoverOut}
              >
                <ThunderboltOutlined />
                <span style={{ fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace', background: 'var(--accent-gold-soft, #FEF6E4)', color: 'var(--accent-gold, #B7791F)', padding: '0 4px', borderRadius: 3, fontSize: 11 }}>/</span>
                技能
              </Button>
            </Tooltip>
            <Tooltip title="输入框为空时键入 # 搜索引用知识条目">
              <Button
                type="text"
                size="small"
                onClick={() => { if (inputValue === '') openKnowledgePicker(); }}
                style={toolBtnStyle}
                onMouseEnter={toolBtnHoverIn}
                onMouseLeave={toolBtnHoverOut}
              >
                <FileTextOutlined />
                <span style={{ fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace', background: 'var(--accent-primary-soft, #E8EAF0)', color: 'var(--accent-primary, #2D3B5E)', padding: '0 4px', borderRadius: 3, fontSize: 11 }}>#</span>
                引用
              </Button>
            </Tooltip>
            <Tooltip title="输入框为空时键入 @ 调用 Agent">
              <Button
                type="text"
                size="small"
                data-trigger="agent"
                onClick={() => { if (inputValue === '') openAgentPicker(); }}
                style={toolBtnStyle}
                onMouseEnter={toolBtnHoverIn}
                onMouseLeave={toolBtnHoverOut}
              >
                <RobotOutlined />
                <span style={{ fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace', background: 'var(--accent-teal-soft, #E0EDED)', color: 'var(--accent-teal, #2D6A6A)', padding: '0 4px', borderRadius: 3, fontSize: 11 }}>@</span>
                Agent
              </Button>
            </Tooltip>
          </div>

          {/* 右侧：字符计数 + 发送 / 停止按钮（v2 send-btn: 34px 圆形主色；char-hint 等宽 0/2000） */}
          <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
            <span
              style={{
                fontSize: 12,
                color: inputValue.length >= 2000 ? CHAT_THEME.danger : 'var(--text-tertiary, #8E8E9E)',
                fontFamily: 'SF Mono, JetBrains Mono, Consolas, monospace',
                fontVariantNumeric: 'tabular-nums',
                whiteSpace: 'nowrap',
              }}
            >
              {inputValue.length} / 2000
            </span>
            {loading && onStop ? (
              <Tooltip title="停止生成">
                <Button
                  type="primary"
                  onClick={onStop}
                  size="small"
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 'var(--radius-full, 9999px)',
                    background: CHAT_THEME.danger,
                    border: 'none',
                    boxShadow: `0 2px 6px ${CHAT_THEME.dangerWeak}`,
                    transition: 'all var(--transition-fast, 120ms)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.transform = 'scale(1.05)'; e.currentTarget.style.boxShadow = `0 4px 12px ${CHAT_THEME.dangerWeak}`; }}
                  onMouseLeave={(e) => { e.currentTarget.style.transform = 'scale(1)'; e.currentTarget.style.boxShadow = `0 2px 6px ${CHAT_THEME.dangerWeak}`; }}
                >
                  <span style={{ display: 'inline-block', width: 10, height: 10, background: 'var(--bg-elevated, #FFFFFF)', borderRadius: 2 }} />
                </Button>
              </Tooltip>
            ) : (
              <Tooltip title="发送">
                <Button
                  type="primary"
                  icon={<ArrowUpOutlined />}
                  onClick={onSend}
                  loading={loading}
                  size="small"
                  style={{
                    width: 34,
                    height: 34,
                    borderRadius: 'var(--radius-full, 9999px)',
                    background: CHAT_THEME.primary,
                    border: 'none',
                    boxShadow: `0 2px 6px ${CHAT_THEME.primaryWeak}`,
                    transition: 'all var(--transition-fast, 120ms)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'center',
                    flexShrink: 0,
                  }}
                  onMouseEnter={(e) => { e.currentTarget.style.transform = 'scale(1.05)'; e.currentTarget.style.boxShadow = `0 4px 12px ${CHAT_THEME.primaryWeak}`; }}
                  onMouseLeave={(e) => { e.currentTarget.style.transform = 'scale(1)'; e.currentTarget.style.boxShadow = `0 2px 6px ${CHAT_THEME.primaryWeak}`; }}
                />
              </Tooltip>
            )}
          </div>
        </div>
      </div>

      {/* 底部快捷提示行 */}
      <div style={{ marginTop: 8, fontSize: 12, display: 'flex', alignItems: 'center', gap: 16, flexWrap: 'wrap', color: 'var(--text-tertiary, #8E8E9E)' }}>
        <span>
          <PaperClipOutlined style={{ marginRight: 4 }} />
          拖拽文件到输入框可直接上传
        </span>
        <Link style={{ color: CHAT_THEME.primary, marginLeft: 'auto' }} href="/skill-market">查看技能市场 →</Link>
      </div>

      {/* 芯片进入动画 keyframes */}
      <style>{`
        @keyframes chatChipIn {
          from { opacity: 0; transform: translateY(-6px); }
          to { opacity: 1; transform: translateY(0); }
        }
      `}</style>
    </div>
  );
}
