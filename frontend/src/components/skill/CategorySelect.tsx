'use client';

import React, { useState, useMemo } from 'react';
import { Select, Input, Button, Tag } from 'antd';
import { PlusOutlined } from '@ant-design/icons';
import { SKILL_CATEGORY_LABELS, SKILL_CATEGORY_COLORS } from '@/types';

export interface CategoryOption {
  value: string;
  label: string;
  icon?: string;
}

export interface CategorySelectProps {
  value?: string;
  onChange?: (value: string) => void;
  options: CategoryOption[];
  placeholder?: string;
}

/**
 * 分类选择器 — 支持从预置分类选择，也支持输入自定义分类
 *
 * - 预置分类来自后端 SKILL_CATEGORIES（document_processing / knowledge_qa 等）
 * - 自定义分类：在下拉底部输入框中填写新分类名，回车或点"添加"追加到选项
 * - 自定义分类的 value 自动生成（拼音/时间戳），label 为用户输入的中文
 * - 自定义分类在选项列表中用 Tag 标注"自定义"，颜色统一为 default
 * - 自定义分类仅存在于当前会话的组件 state，不持久化（后端 SKILL_CATEGORIES 仍是硬编码）
 */
export default function CategorySelect({
  value,
  onChange,
  options,
  placeholder = '请选择分类',
}: CategorySelectProps) {
  // 自定义分类列表（本次会话内追加的）
  const [customCategories, setCustomCategories] = useState<CategoryOption[]>([]);
  const [newCategoryLabel, setNewCategoryLabel] = useState('');
  const [inputVisible, setInputVisible] = useState(false);

  // 合并预置 + 自定义分类
  const mergedOptions = useMemo(() => {
    const existingValues = new Set(options.map(o => o.value));
    const filteredCustom = customCategories.filter(c => !existingValues.has(c.value));
    return [...options, ...filteredCustom];
  }, [options, customCategories]);

  const handleAddCategory = () => {
    const label = newCategoryLabel.trim();
    if (!label) return;
    // 已存在同名分类（label 或 value 冲突）则不重复添加，直接选中
    const existed = mergedOptions.find(
      o => o.label === label || o.value === label
    );
    if (existed) {
      onChange?.(existed.value);
      setNewCategoryLabel('');
      setInputVisible(false);
      return;
    }
    // 生成 value：优先用 label 本身（支持中文），后端 skill.category 是字符串字段，无枚举约束
    const newOption: CategoryOption = {
      value: label,
      label: label,
    };
    setCustomCategories(prev => [...prev, newOption]);
    onChange?.(newOption.value);
    setNewCategoryLabel('');
    setInputVisible(false);
  };

  // 当前选中项是否为自定义分类
  const isCustom = customCategories.some(c => c.value === value);

  // 自定义渲染选中项（显示"自定义"标记）
  const labelInValue = useMemo(() => {
    const opt = mergedOptions.find(o => o.value === value);
    if (!opt) return value;
    return opt.label;
  }, [value, mergedOptions]);

  return (
    <Select
      value={value}
      onChange={onChange}
      placeholder={placeholder}
      style={{ width: '100%' }}
      optionLabelProp="label"
      dropdownRender={menu => (
        <div>
          {menu}
          <div
            style={{
              padding: '8px 12px',
              borderTop: '1px dashed #e8e8e8',
              marginTop: 4,
            }}
          >
            {inputVisible ? (
              <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                <Input
                  size="small"
                  autoFocus
                  placeholder="输入新分类名称"
                  value={newCategoryLabel}
                  onChange={e => setNewCategoryLabel(e.target.value)}
                  onPressEnter={handleAddCategory}
                  style={{ flex: 1 }}
                  maxLength={20}
                />
                <Button
                  size="small"
                  type="primary"
                  icon={<PlusOutlined />}
                  onClick={handleAddCategory}
                >
                  添加
                </Button>
                <Button
                  size="small"
                  type="text"
                  onClick={() => {
                    setInputVisible(false);
                    setNewCategoryLabel('');
                  }}
                >
                  取消
                </Button>
              </div>
            ) : (
              <Button
                size="small"
                type="dashed"
                icon={<PlusOutlined />}
                onClick={() => setInputVisible(true)}
                block
              >
                新增自定义分类
              </Button>
            )}
          </div>
        </div>
      )}
      options={mergedOptions.map(opt => {
        const isCustomOpt = customCategories.some(c => c.value === opt.value);
        return {
          value: opt.value,
          label: (
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <span>{opt.label}</span>
              {isCustomOpt && (
                <Tag
                  color="purple"
                  style={{
                    margin: 0,
                    fontSize: 10,
                    lineHeight: '16px',
                    padding: '0 6px',
                    borderRadius: 4,
                  }}
                >
                  自定义
                </Tag>
              )}
            </div>
          ),
        };
      })}
    />
  );
}
