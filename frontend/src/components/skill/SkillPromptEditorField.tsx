'use client';

import React, { useState, useEffect, useRef } from 'react';
import SkillPromptEditor from './SkillPromptEditor';
import type { FormInstance } from 'antd';
import type { SkillPromptConfig } from '@/types';

/**
 * SkillPromptEditor 的 Form 适配组件
 *
 * 核心设计：
 * 1. 使用 useState 惰性初始化从 form 读取值（mount 时）
 * 2. onChange 只更新 React state（不调用 form.setFieldsValue）
 * 3. 通过 useEffect 在渲染后将 state 同步到 form（供 validateFields 使用）
 *
 * 为什么不在 onChange 中直接调用 form.setFieldsValue？
 * → form.setFieldsValue 会触发 Ant Design Form 内部订阅者的同步通知，
 *   可能导致 Form 组件在 React state 更新生效前先重渲染，
 *   使得 SkillPromptEditor 收到旧的 value，输入框内容被"回滚"。
 * → 改为 useEffect 同步，确保 React state 先更新并渲染完成，再写回 form。
 *
 * 外层通过 key 变化（editingSkill/selectedTemplate/editingTemplate 切换）+ Modal destroyOnClose
 * 触发重新 mount，确保 setFieldsValue 后能正确初始化。
 */
export interface SkillPromptEditorFieldProps {
  form: FormInstance;
}

export default function SkillPromptEditorField({ form }: SkillPromptEditorFieldProps) {
  // 惰性初始化：mount 时从 form 读取当前值
  // 注意：prompt_template 和 prompt_config 不是注册的 Form.Item 字段（外层 Form.Item 无 name），
  // 必须使用 getFieldsValue(true) 才能可靠读取未注册字段的值。
  // getFieldValue 对未注册字段可能返回 undefined，会导致状态初始化为空，
  // 后续 useEffect 会把空值写回 form，覆盖原始数据。
  const [promptTemplate, setPromptTemplate] = useState(() => {
    const all = form.getFieldsValue(true) as any;
    return all?.prompt_template || '';
  });
  const [promptConfig, setPromptConfig] = useState<SkillPromptConfig>(() => {
    const all = form.getFieldsValue(true) as any;
    return all?.prompt_config || {};
  });

  // 跳过首次 useEffect，避免 mount 时将 state（可能未初始化）写回 form 覆盖已有值
  const isInitialMount = useRef(true);

  useEffect(() => {
    if (isInitialMount.current) {
      isInitialMount.current = false;
      return;
    }
    form.setFieldsValue({
      prompt_template: promptTemplate,
      prompt_config: promptConfig,
    });
  }, [promptTemplate, promptConfig, form]);

  return (
    <SkillPromptEditor
      value={{
        prompt_template: promptTemplate,
        prompt_config: promptConfig,
      }}
      onChange={(val) => {
        // 只更新 React state，不在此处调用 form.setFieldsValue
        setPromptTemplate(val.prompt_template);
        setPromptConfig(val.prompt_config);
      }}
    />
  );
}
