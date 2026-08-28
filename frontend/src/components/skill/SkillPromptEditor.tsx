'use client';

import React, { useState, useMemo } from 'react';
import {
  Input, Select, Button, Radio, Tabs, Tag, Tooltip, Divider, message,
  Switch, InputNumber, Typography,
} from 'antd';
import {
  FormOutlined, CodeOutlined, EyeOutlined, PlusOutlined, DeleteOutlined,
  BulbOutlined, CheckCircleOutlined, SettingOutlined, ThunderboltOutlined,
  AppstoreOutlined, FileTextOutlined, CheckSquareOutlined, OrderedListOutlined,
} from '@ant-design/icons';
import type { SkillPromptConfig } from '@/types';

const { TextArea } = Input;
const { Text } = Typography;

export interface SkillPromptEditorProps {
  value: {
    prompt_template: string;
    prompt_config: SkillPromptConfig;
  };
  onChange: (val: { prompt_template: string; prompt_config: SkillPromptConfig }) => void;
}

/**
 * 技能 Prompt 编辑器 — 简单模式（6 Tab 结构化表单）+ 专业模式（Jinja2 模板）
 *
 * 简单模式 6 个 Tab（对齐 SKILL_TEMPLATE.md 通用模板）：
 *   1. 基础配置 — role / task / output_format / constraints / examples / metadata
 *   2. 触发条件 — trigger (keywords / required_params / rejection_scenarios)
 *   3. 输入参数 — input_params (数组，含 validation)
 *   4. 执行步骤 — execution_steps (数组，含 checkpoint / safety / error_code)
 *   5. 输出规范 — output_spec (template / required_fields / format)
 *   6. 后续要求 — follow_up (mandatory_actions)
 *
 * 设计要点：
 * - 两种模式切换时保留数据：简单模式字段 → 专业模式 prompt_template（通过"生成"同步）
 * - 简单模式底部实时预览拼装后的 prompt（只读）
 * - 专业模式显示可用变量提示和片段快捷插入
 * - 所有新增字段可选，向后兼容旧 prompt_config
 */
export default function SkillPromptEditor({ value, onChange }: SkillPromptEditorProps) {
  // 模式：simple（简单模式）/ professional（专业模式）
  const [mode, setMode] = useState<'simple' | 'professional'>('simple');
  const [activeTab, setActiveTab] = useState('basic');

  const cfg: SkillPromptConfig = value?.prompt_config || {};
  const promptTemplate: string = value?.prompt_template || '';

  // ===== 通用更新 =====
  const updateCfg = (patch: Partial<SkillPromptConfig>) => {
    onChange({
      prompt_template: promptTemplate,
      prompt_config: { ...cfg, ...patch },
    });
  };

  // ===== 基础配置：约束 =====
  const addConstraint = () => updateCfg({ constraints: [...(cfg.constraints || []), ''] });
  const updateConstraint = (idx: number, val: string) => {
    const constraints = [...(cfg.constraints || [])];
    constraints[idx] = val;
    updateCfg({ constraints });
  };
  const removeConstraint = (idx: number) =>
    updateCfg({ constraints: (cfg.constraints || []).filter((_, i) => i !== idx) });

  // ===== 基础配置：示例 =====
  const addExample = () =>
    updateCfg({ examples: [...(cfg.examples || []), { input: '', output: '' }] });
  const updateExample = (idx: number, field: 'input' | 'output', val: string) => {
    const examples = [...(cfg.examples || [])];
    examples[idx] = { ...examples[idx], [field]: val };
    updateCfg({ examples });
  };
  const removeExample = (idx: number) =>
    updateCfg({ examples: (cfg.examples || []).filter((_, i) => i !== idx) });

  // ===== 基础配置：元信息 metadata =====
  const updateMetadata = (patch: Partial<NonNullable<SkillPromptConfig['metadata']>>) =>
    updateCfg({ metadata: { ...(cfg.metadata || {}), ...patch } });

  // ===== 触发条件 trigger =====
  const updateTrigger = (patch: Partial<NonNullable<SkillPromptConfig['trigger']>>) =>
    updateCfg({ trigger: { ...(cfg.trigger || {}), ...patch } });

  const addTriggerKeyword = () =>
    updateTrigger({ keywords: [...(cfg.trigger?.keywords || []), ''] });
  const updateTriggerKeyword = (idx: number, val: string) => {
    const keywords = [...(cfg.trigger?.keywords || [])];
    keywords[idx] = val;
    updateTrigger({ keywords });
  };
  const removeTriggerKeyword = (idx: number) =>
    updateTrigger({ keywords: (cfg.trigger?.keywords || []).filter((_, i) => i !== idx) });

  const addRequiredParam = () =>
    updateTrigger({ required_params: [...(cfg.trigger?.required_params || []), ''] });
  const updateRequiredParam = (idx: number, val: string) => {
    const required_params = [...(cfg.trigger?.required_params || [])];
    required_params[idx] = val;
    updateTrigger({ required_params });
  };
  const removeRequiredParam = (idx: number) =>
    updateTrigger({
      required_params: (cfg.trigger?.required_params || []).filter((_, i) => i !== idx),
    });

  const addRejectionScenario = () =>
    updateTrigger({ rejection_scenarios: [...(cfg.trigger?.rejection_scenarios || []), ''] });
  const updateRejectionScenario = (idx: number, val: string) => {
    const rejection_scenarios = [...(cfg.trigger?.rejection_scenarios || [])];
    rejection_scenarios[idx] = val;
    updateTrigger({ rejection_scenarios });
  };
  const removeRejectionScenario = (idx: number) =>
    updateTrigger({
      rejection_scenarios: (cfg.trigger?.rejection_scenarios || []).filter((_, i) => i !== idx),
    });

  // ===== 输入参数 input_params =====
  const addInputParam = () =>
    updateCfg({
      input_params: [
        ...(cfg.input_params || []),
        { name: '', label: '', type: 'text', required: false, description: '' },
      ],
    });
  const updateInputParam = (
    idx: number,
    patch: Partial<NonNullable<SkillPromptConfig['input_params']>[0]>
  ) => {
    const params = [...(cfg.input_params || [])];
    params[idx] = { ...params[idx], ...patch };
    updateCfg({ input_params: params });
  };
  const removeInputParam = (idx: number) =>
    updateCfg({ input_params: (cfg.input_params || []).filter((_, i) => i !== idx) });

  // ===== 执行步骤 execution_steps =====
  const addExecutionStep = () =>
    updateCfg({
      execution_steps: [
        ...(cfg.execution_steps || []),
        { step_no: String((cfg.execution_steps?.length || 0) + 1), name: '' },
      ],
    });
  const updateExecutionStep = (
    idx: number,
    patch: Partial<NonNullable<SkillPromptConfig['execution_steps']>[0]>
  ) => {
    const steps = [...(cfg.execution_steps || [])];
    steps[idx] = { ...steps[idx], ...patch };
    updateCfg({ execution_steps: steps });
  };
  const removeExecutionStep = (idx: number) =>
    updateCfg({ execution_steps: (cfg.execution_steps || []).filter((_, i) => i !== idx) });

  // ===== 输出规范 output_spec =====
  const updateOutputSpec = (patch: Partial<NonNullable<SkillPromptConfig['output_spec']>>) =>
    updateCfg({ output_spec: { ...(cfg.output_spec || {}), ...patch } });

  const addRequiredField = () =>
    updateOutputSpec({ required_fields: [...(cfg.output_spec?.required_fields || []), ''] });
  const updateRequiredField = (idx: number, val: string) => {
    const required_fields = [...(cfg.output_spec?.required_fields || [])];
    required_fields[idx] = val;
    updateOutputSpec({ required_fields });
  };
  const removeRequiredField = (idx: number) =>
    updateOutputSpec({
      required_fields: (cfg.output_spec?.required_fields || []).filter((_, i) => i !== idx),
    });

  // ===== 后续要求 follow_up =====
  const addMandatoryAction = () =>
    updateCfg({
      follow_up: {
        ...(cfg.follow_up || {}),
        mandatory_actions: [...(cfg.follow_up?.mandatory_actions || []), ''],
      },
    });
  const updateMandatoryAction = (idx: number, val: string) => {
    const actions = [...(cfg.follow_up?.mandatory_actions || [])];
    actions[idx] = val;
    updateCfg({ follow_up: { ...(cfg.follow_up || {}), mandatory_actions: actions } });
  };
  const removeMandatoryAction = (idx: number) =>
    updateCfg({
      follow_up: {
        ...(cfg.follow_up || {}),
        mandatory_actions: (cfg.follow_up?.mandatory_actions || []).filter(
          (_, i) => i !== idx
        ),
      },
    });

  // ===== 实时预览：拼装最终 prompt（与后端 assemble_prompt_from_config 逻辑对齐）=====
  const previewPrompt = useMemo(() => {
    const parts: string[] = [];
    parts.push(`你是${cfg.role || '企业知识库助手'}。`);

    if (cfg.task) parts.push(`\n任务：${cfg.task}`);

    const formatDesc = {
      paragraph: '完整段落（不要使用列表、编号、小标题）',
      list: '条目列表（每条一行，带编号）',
      markdown: 'Markdown 格式（可使用标题、列表、加粗）',
      json: 'JSON 对象（必须是合法 JSON，不要输出其他内容）',
    }[cfg.output_format || 'paragraph'] || '完整段落';
    parts.push(`\n输出格式：${formatDesc}`);

    if (cfg.constraints?.length) {
      parts.push('\n约束：');
      cfg.constraints.filter(c => c).forEach(c => parts.push(`- ${c}`));
    }

    parts.push('\n## 知识库参考');
    parts.push('{{ rag_context }}');
    parts.push('\n## 用户需求');
    parts.push('{{ input_text }}');

    if (cfg.examples?.length) {
      const valid = cfg.examples.filter(e => e.input || e.output);
      if (valid.length) {
        parts.push('\n## 示例');
        valid.slice(0, 2).forEach(ex => {
          parts.push(`输入：${ex.input}`);
          parts.push(`输出：${ex.output}`);
        });
      }
    }

    // 扩展段（与后端 assemble_prompt_from_config 对齐）
    if (cfg.execution_steps?.length) {
      parts.push('\n## 执行步骤');
      cfg.execution_steps.forEach(step => {
        let line = `步骤 ${step.step_no || ''}：${step.name || ''}`;
        if (step.action) line += ` — ${step.action}`;
        if (step.params) line += `（参数：${step.params}）`;
        parts.push(line);
        if (step.checkpoint) parts.push(`  检查点：${step.checkpoint}`);
        if (step.safety) parts.push(`  安全/合规：${step.safety}`);
        if (step.error_code) parts.push(`  错误码：${step.error_code}`);
      });
    }

    if (cfg.output_spec && (cfg.output_spec.format || cfg.output_spec.template || cfg.output_spec.required_fields?.length)) {
      parts.push('\n## 输出规范');
      if (cfg.output_spec.format) {
        const m = { paragraph: '完整段落', list: '条目列表', markdown: 'Markdown', json: 'JSON' };
        parts.push(`输出格式：${m[cfg.output_spec.format] || cfg.output_spec.format}`);
      }
      if (cfg.output_spec.required_fields?.length)
        parts.push(`必含字段：${cfg.output_spec.required_fields.join(', ')}`);
      if (cfg.output_spec.template) parts.push(`文档结构：\n${cfg.output_spec.template}`);
    }

    if (cfg.follow_up?.mandatory_actions?.length) {
      parts.push('\n## 后续要求');
      cfg.follow_up.mandatory_actions.filter(a => a).forEach(a => parts.push(`- ${a}`));
    }

    parts.push('\n请直接输出结果，不要添加额外说明、前缀或文档标题。');
    return parts.join('\n');
  }, [cfg]);

  // ===== 专业模式：变量快捷插入 =====
  const insertVariable = (varName: string) => {
    const newText = promptTemplate + (promptTemplate.endsWith('\n') ? '' : '\n') + varName;
    onChange({ prompt_template: newText, prompt_config: {} });
    message.success(`已插入变量：${varName}`);
  };

  // 从简单模式生成 prompt_template（切换到专业模式时调用）
  const generateFromConfig = () => {
    onChange({ prompt_template: previewPrompt, prompt_config: cfg });
    message.success('已将简单模式配置生成为 prompt_template');
  };

  const switchMode = (newMode: 'simple' | 'professional') => {
    if (newMode === 'professional' && mode === 'simple') {
      generateFromConfig();
    }
    setMode(newMode);
  };

  // ===== 通用列表行渲染（约束/关键词/必填参数/拒绝场景/必含字段/后续动作）=====
  const renderStringList = (
    items: string[],
    onAdd: () => void,
    onUpdate: (idx: number, val: string) => void,
    onRemove: (idx: number) => void,
    placeholder: string,
    addLabel: string
  ) => (
    <div className="spe-list">
      {items.map((item, idx) => (
        <div key={idx} className="spe-list-row">
          <span className="spe-list-num">{idx + 1}</span>
          <Input
            value={item}
            onChange={e => onUpdate(idx, e.target.value)}
            placeholder={placeholder}
            size="small"
            className="spe-list-input"
          />
          <Button
            type="text"
            size="small"
            icon={<DeleteOutlined />}
            onClick={() => onRemove(idx)}
            className="spe-list-del"
          />
        </div>
      ))}
      <Button type="dashed" size="small" icon={<PlusOutlined />} onClick={onAdd} block className="spe-add-btn">
        <span className="spe-add-btn-text">{addLabel}</span>
      </Button>
    </div>
  );

  // ===== Tab 项配置 =====
  const tabItems = [
    {
      key: 'basic',
      label: <span><FormOutlined /> 基础配置</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="basic">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><FormOutlined /></span>
            <span>核心身份与任务</span>
            <span className="spe-tab-section-desc">定义角色、任务与输出格式</span>
          </div>
          <div className="spe-field">
            <label className="spe-label">角色定位 <span className="spe-optional">可选</span></label>
            <Input
              value={cfg.role || ''}
              onChange={e => updateCfg({ role: e.target.value })}
              placeholder="例如：企业知识库助手、文档总结专家"
              size="small"
            />
          </div>

          <div className="spe-field">
            <label className="spe-label">任务描述 <span className="spe-required">必填</span></label>
            <TextArea
              value={cfg.task || ''}
              onChange={e => updateCfg({ task: e.target.value })}
              placeholder="例如：总结文档核心要点，保留关键流程和重要参数"
              rows={2}
              size="small"
            />
          </div>

          <div className="spe-field">
            <label className="spe-label">输出格式</label>
            <Select
              value={cfg.output_format || 'paragraph'}
              onChange={v => updateCfg({ output_format: v })}
              size="small"
              style={{ width: '100%' }}
              options={[
                { value: 'paragraph', label: '完整段落（推荐用于摘要）' },
                { value: 'list', label: '条目列表' },
                { value: 'markdown', label: 'Markdown 格式' },
                { value: 'json', label: 'JSON 对象' },
              ]}
            />
          </div>

          <div className="spe-field">
            <label className="spe-label">约束条件 <span className="spe-optional">可选</span></label>
            {renderStringList(
              cfg.constraints || [],
              addConstraint,
              updateConstraint,
              removeConstraint,
              '例如：字数控制在 200 字以内',
              '添加约束'
            )}
          </div>

          <div className="spe-field">
            <label className="spe-label">
              输出示例 <span className="spe-optional">可选，有助于提升小模型效果</span>
            </label>
            <div className="spe-list">
              {(cfg.examples || []).map((ex, idx) => (
                <div key={idx} className="spe-example-card">
                  <div className="spe-example-header">
                    <span className="spe-example-badge">EX{idx + 1}</span>
                    <span className="spe-example-label">示例</span>
                    <Button
                      type="text"
                      size="small"
                      icon={<DeleteOutlined />}
                      onClick={() => removeExample(idx)}
                      className="spe-list-del"
                    />
                  </div>
                  <Input.TextArea
                    value={ex.input}
                    onChange={e => updateExample(idx, 'input', e.target.value)}
                    placeholder="示例输入"
                    rows={1}
                    size="small"
                    style={{ marginBottom: 4 }}
                  />
                  <Input.TextArea
                    value={ex.output}
                    onChange={e => updateExample(idx, 'output', e.target.value)}
                    placeholder="示例输出"
                    rows={2}
                    size="small"
                  />
                </div>
              ))}
              <Button
                type="dashed"
                size="small"
                icon={<PlusOutlined />}
                onClick={addExample}
                block
                className="spe-add-btn"
              >
                <span className="spe-add-btn-text">添加示例</span>
              </Button>
            </div>
          </div>

          {/* 元信息 metadata（折叠区，可选项） */}
          <Divider style={{ margin: '16px 0 8px' }}>
            <SettingOutlined /> 元信息（metadata，可选）
          </Divider>
          <div className="spe-metadata-grid">
          <div className="spe-field">
            <label className="spe-label">许可证 license</label>
            <Input
              value={cfg.metadata?.license || ''}
              onChange={e => updateMetadata({ license: e.target.value })}
              placeholder="例如：MIT、Apache-2.0、proprietary"
              size="small"
            />
          </div>
          <div className="spe-field">
            <label className="spe-label">兼容性 compatibility</label>
            <Input
              value={cfg.metadata?.compatibility || ''}
              onChange={e => updateMetadata({ compatibility: e.target.value })}
              placeholder="例如：>= v1.2.0"
              size="small"
            />
          </div>
          <div className="spe-field">
            <label className="spe-label">作者 author</label>
            <Input
              value={cfg.metadata?.author || ''}
              onChange={e => updateMetadata({ author: e.target.value })}
              placeholder="作者标识"
              size="small"
            />
          </div>
          <div className="spe-field">
            <label className="spe-label">标签 tags（逗号分隔）</label>
            <Input
              value={(cfg.metadata?.tags || []).join(', ')}
              onChange={e =>
                updateMetadata({
                  tags: e.target.value
                    .split(',')
                    .map(s => s.trim())
                    .filter(Boolean),
                })
              }
              placeholder="例如：摘要, 文档, 总结"
              size="small"
            />
          </div>
          <div className="spe-field">
            <label className="spe-label">允许工具 allowed_tools（逗号分隔）</label>
            <Input
              value={(cfg.metadata?.allowed_tools || []).join(', ')}
              onChange={e =>
                updateMetadata({
                  allowed_tools: e.target.value
                    .split(',')
                    .map(s => s.trim())
                    .filter(Boolean),
                })
              }
              placeholder="例如：rag, attachment, llm"
              size="small"
            />
          </div>
          </div>
        </div>
      ),
    },
    {
      key: 'trigger',
      label: <span><ThunderboltOutlined /> 触发条件</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="trigger">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><ThunderboltOutlined /></span>
            <span>触发规则</span>
            <span className="spe-tab-section-desc">关键词、必填参数与拒绝场景</span>
          </div>
          <div className="spe-field-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>触发关键词仅用于信息记录，不用于自动触发（保持 /command + UI 选择）。</span>
          </div>

          <div className="spe-field">
            <label className="spe-label">触发关键词 keywords <span className="spe-optional">可选</span></label>
            {renderStringList(
              cfg.trigger?.keywords || [],
              addTriggerKeyword,
              updateTriggerKeyword,
              removeTriggerKeyword,
              '例如：总结、摘要、概括',
              '添加关键词'
            )}
          </div>

          <div className="spe-field">
            <label className="spe-label">最小关键词匹配数 min_keywords_match</label>
            <InputNumber
              value={cfg.trigger?.min_keywords_match ?? 1}
              min={1}
              max={10}
              onChange={v => updateTrigger({ min_keywords_match: (v as number) ?? 1 })}
              size="small"
              style={{ width: '100%' }}
            />
          </div>

          <div className="spe-field">
            <label className="spe-label">
              必填参数 required_params <span className="spe-optional">参数名，可选</span>
            </label>
            {renderStringList(
              cfg.trigger?.required_params || [],
              addRequiredParam,
              updateRequiredParam,
              removeRequiredParam,
              '参数名，例如：doc_name',
              '添加必填参数'
            )}
          </div>

          <div className="spe-field">
            <label className="spe-label">
              拒绝场景 rejection_scenarios <span className="spe-optional">描述性文本，可选</span>
            </label>
            {renderStringList(
              cfg.trigger?.rejection_scenarios || [],
              addRejectionScenario,
              updateRejectionScenario,
              removeRejectionScenario,
              '例如：未提供流程名称或工艺参数',
              '添加拒绝场景'
            )}
          </div>
        </div>
      ),
    },
    {
      key: 'input_params',
      label: <span><AppstoreOutlined /> 输入参数</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="input_params">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><AppstoreOutlined /></span>
            <span>参数定义</span>
            <span className="spe-tab-section-desc">技能接受的输入参数与校验规则</span>
          </div>
          <div className="spe-field-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>定义技能接受的输入参数及其校验规则。</span>
          </div>

          {(cfg.input_params || []).map((p, idx) => (
            <div key={idx} className="spe-card">
              <div className="spe-card-header">
                <div className="spe-card-title">
                  <span className="spe-card-badge spe-card-badge--param">P{idx + 1}</span>
                  <span className="spe-card-name">{p.name || `参数 ${idx + 1}`}</span>
                  {p.required && <Tag color="red" className="spe-card-tag">必填</Tag>}
                </div>
                <Button
                  type="text"
                  size="small"
                  icon={<DeleteOutlined />}
                  onClick={() => removeInputParam(idx)}
                  className="spe-list-del"
                />
              </div>
              <div className="spe-card-grid">
                <div className="spe-field spe-field-half">
                  <label className="spe-label">参数名 name</label>
                  <Input
                    value={p.name}
                    onChange={e => updateInputParam(idx, { name: e.target.value })}
                    placeholder="例如：doc_name"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-half">
                  <label className="spe-label">显示名 label</label>
                  <Input
                    value={p.label}
                    onChange={e => updateInputParam(idx, { label: e.target.value })}
                    placeholder="例如：文档名称"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-half">
                  <label className="spe-label">类型 type</label>
                  <Select
                    value={p.type}
                    onChange={v => updateInputParam(idx, { type: v })}
                    size="small"
                    style={{ width: '100%' }}
                    options={[
                      { value: 'text', label: '文本 text' },
                      { value: 'number', label: '数值 number' },
                      { value: 'select', label: '下拉选择 select' },
                      { value: 'file', label: '文件 file' },
                    ]}
                  />
                </div>
                <div className="spe-field spe-field-half">
                  <label className="spe-label">是否必填 required</label>
                  <Switch
                    checked={!!p.required}
                    onChange={checked => updateInputParam(idx, { required: checked })}
                  />
                </div>
                {p.type === 'select' && (
                  <div className="spe-field spe-field-full">
                    <label className="spe-label">选项 options（逗号分隔）</label>
                    <Input
                      value={(p.options || []).join(', ')}
                      onChange={e =>
                        updateInputParam(idx, {
                          options: e.target.value
                            .split(',')
                            .map(s => s.trim())
                            .filter(Boolean),
                        })
                      }
                      placeholder="例如：选项1, 选项2, 选项3"
                      size="small"
                    />
                  </div>
                )}
                <div className="spe-field spe-field-full">
                  <label className="spe-label">描述 description</label>
                  <Input
                    value={p.description || ''}
                    onChange={e => updateInputParam(idx, { description: e.target.value })}
                    placeholder="参数说明"
                    size="small"
                  />
                </div>
                <div className="spe-field">
                  <label className="spe-label">校验规则 rule</label>
                  <Input
                    value={p.validation?.rule || ''}
                    onChange={e =>
                      updateInputParam(idx, {
                        validation: { ...p.validation, rule: e.target.value },
                      })
                    }
                    placeholder="max_length:200 / min_length:5 / regex:... / range:0,100"
                    size="small"
                  />
                </div>
                <div className="spe-field">
                  <label className="spe-label">错误消息 error_msg</label>
                  <Input
                    value={p.validation?.error_msg || ''}
                    onChange={e =>
                      updateInputParam(idx, {
                        validation: { ...p.validation, error_msg: e.target.value },
                      })
                    }
                    placeholder="校验失败时提示"
                    size="small"
                  />
                </div>
              </div>
            </div>
          ))}

          <Button
            type="dashed"
            size="small"
            icon={<PlusOutlined />}
            onClick={addInputParam}
            block
            className="spe-add-btn"
          >
            <span className="spe-add-btn-text">添加输入参数</span>
          </Button>
        </div>
      ),
    },
    {
      key: 'execution_steps',
      label: <span><OrderedListOutlined /> 执行步骤</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="execution_steps">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><OrderedListOutlined /></span>
            <span>执行流程</span>
            <span className="spe-tab-section-desc">步骤序列、检查点与安全约束</span>
          </div>
          <div className="spe-field-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>定义技能执行的步骤序列，含检查点、安全约束与错误码。</span>
          </div>

          {(cfg.execution_steps || []).map((s, idx) => (
            <div key={idx} className="spe-card spe-card--step">
              <div className="spe-card-header">
                <div className="spe-card-title">
                  <span className="spe-card-badge spe-card-badge--step">{s.step_no || idx + 1}</span>
                  <span className="spe-card-name">{s.name || `步骤 ${idx + 1}`}</span>
                </div>
                <Button
                  type="text"
                  size="small"
                  icon={<DeleteOutlined />}
                  onClick={() => removeExecutionStep(idx)}
                  className="spe-list-del"
                />
              </div>
              <div className="spe-card-grid">
                <div className="spe-field spe-field-half">
                  <label className="spe-label">步骤号 step_no</label>
                  <Input
                    value={s.step_no}
                    onChange={e => updateExecutionStep(idx, { step_no: e.target.value })}
                    placeholder="例如：1 / 1.1 / S1"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-half">
                  <label className="spe-label">名称 name</label>
                  <Input
                    value={s.name}
                    onChange={e => updateExecutionStep(idx, { name: e.target.value })}
                    placeholder="步骤名称"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-full">
                  <label className="spe-label">动作 action</label>
                  <Input
                    value={s.action || ''}
                    onChange={e => updateExecutionStep(idx, { action: e.target.value })}
                    placeholder="动作描述"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-full">
                  <label className="spe-label">参数 params</label>
                  <Input
                    value={s.params || ''}
                    onChange={e => updateExecutionStep(idx, { params: e.target.value })}
                    placeholder="参数说明"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-full">
                  <label className="spe-label">检查点 checkpoint</label>
                  <Input
                    value={s.checkpoint || ''}
                    onChange={e => updateExecutionStep(idx, { checkpoint: e.target.value })}
                    placeholder="进入下一步前的检查点"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-full">
                  <label className="spe-label">安全/合规 safety</label>
                  <Input
                    value={s.safety || ''}
                    onChange={e => updateExecutionStep(idx, { safety: e.target.value })}
                    placeholder="安全/合规约束"
                    size="small"
                  />
                </div>
                <div className="spe-field spe-field-full">
                  <label className="spe-label">错误码 error_code</label>
                  <Input
                    value={s.error_code || ''}
                    onChange={e => updateExecutionStep(idx, { error_code: e.target.value })}
                    placeholder="例如：E001、E_SUMMARY_FAIL"
                    size="small"
                  />
                </div>
              </div>
            </div>
          ))}

          <Button
            type="dashed"
            size="small"
            icon={<PlusOutlined />}
            onClick={addExecutionStep}
            block
            className="spe-add-btn"
          >
            <span className="spe-add-btn-text">添加执行步骤</span>
          </Button>
        </div>
      ),
    },
    {
      key: 'output_spec',
      label: <span><FileTextOutlined /> 输出规范</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="output_spec">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><FileTextOutlined /></span>
            <span>输出结构</span>
            <span className="spe-tab-section-desc">必含字段与文档模板</span>
          </div>
          <div className="spe-field-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>定义输出结构、必含字段与文档模板（与"输出格式"互补，更具体）。</span>
          </div>

          <div className="spe-field">
            <label className="spe-label">输出格式 format</label>
            <Select
              value={cfg.output_spec?.format || ''}
              onChange={v => updateOutputSpec({ format: v })}
              size="small"
              style={{ width: '100%' }}
              allowClear
              placeholder="不指定则沿用基础配置的 output_format"
              options={[
                { value: 'paragraph', label: '完整段落' },
                { value: 'list', label: '条目列表' },
                { value: 'markdown', label: 'Markdown 格式' },
                { value: 'json', label: 'JSON 对象' },
              ]}
            />
          </div>

          <div className="spe-field">
            <label className="spe-label">必含字段 required_fields</label>
            {renderStringList(
              cfg.output_spec?.required_fields || [],
              addRequiredField,
              updateRequiredField,
              removeRequiredField,
              '字段名，例如：summary',
              '添加必含字段'
            )}
          </div>

          <div className="spe-field">
            <label className="spe-label">文档结构模板 template</label>
            <Input.TextArea
              value={cfg.output_spec?.template || ''}
              onChange={e => updateOutputSpec({ template: e.target.value })}
              placeholder={'例如：\n## 摘要\n{{ summary }}\n## 关键要点\n{{ key_points }}'}
              rows={4}
              size="small"
              style={{ fontFamily: 'SF Mono, Monaco, Consolas, monospace', fontSize: 12 }}
            />
          </div>
        </div>
      ),
    },
    {
      key: 'follow_up',
      label: <span><CheckSquareOutlined /> 后续要求</span>,
      children: (
        <div className="spe-tab-body" data-tab-key="follow_up">
          <div className="spe-tab-section-title">
            <span className="spe-tab-section-icon"><CheckSquareOutlined /></span>
            <span>后续动作</span>
            <span className="spe-tab-section-desc">技能执行完成后必须执行的步骤</span>
          </div>
          <div className="spe-field-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>技能执行完成后必须执行的后续动作（会追加到输出末尾作为提示）。</span>
          </div>

          <div className="spe-field">
            <label className="spe-label">必须执行的后续动作 mandatory_actions</label>
            {renderStringList(
              cfg.follow_up?.mandatory_actions || [],
              addMandatoryAction,
              updateMandatoryAction,
              removeMandatoryAction,
              '例如：执行结果需人工复核后方可发布',
              '添加后续动作'
            )}
          </div>
        </div>
      ),
    },
  ];

  return (
    <div className="skill-prompt-editor">
      {/* 模式切换 */}
      <div className="spe-mode-bar">
        <Radio.Group value={mode} onChange={e => switchMode(e.target.value)} size="small">
          <Radio.Button value="simple">
            <FormOutlined /> 简单模式
          </Radio.Button>
          <Radio.Button value="professional">
            <CodeOutlined /> 专业模式
          </Radio.Button>
        </Radio.Group>
        <Tooltip title="简单模式：6 Tab 结构化表单自动生成规范 prompt；专业模式：自由编辑 Jinja2 模板">
          <BulbOutlined style={{ color: '#1677ff', marginLeft: 8 }} />
        </Tooltip>
      </div>

      {mode === 'simple' ? (
        <>
          <Tabs
            activeKey={activeTab}
            onChange={setActiveTab}
            size="small"
            items={tabItems}
            type="card"
            className="spe-tabs"
          />

          {/* 实时预览 */}
          <Divider style={{ margin: '14px 0 10px' }}>
            <EyeOutlined style={{ color: '#722ed1' }} /> 实时预览（拼装后的 prompt）
          </Divider>
          <div className="spe-preview-wrap">
            <div className="spe-preview-header">
              <span className="spe-preview-dot" style={{ background: '#ff5f56' }} />
              <span className="spe-preview-dot" style={{ background: '#ffbd2e' }} />
              <span className="spe-preview-dot" style={{ background: '#27c93f' }} />
              <span className="spe-preview-title">prompt preview</span>
            </div>
            <pre className="spe-preview">{previewPrompt}</pre>
          </div>

          <div className="spe-hint">
            <CheckCircleOutlined style={{ color: '#52c41a' }} />
            <span>此配置将自动拼装为优化 prompt，多文档模式下也会生效</span>
          </div>
        </>
      ) : (
        <>
          {/* 专业模式：TextArea + 变量提示 */}
          <div className="spe-var-bar">
            <span className="spe-var-label">可用变量（点击插入）：</span>
            <Tag color="blue" className="spe-var-tag" onClick={() => insertVariable('{{ input_text }}')}>
              {'{{ input_text }}'} 用户输入
            </Tag>
            <Tag color="purple" className="spe-var-tag" onClick={() => insertVariable('{{ rag_context }}')}>
              {'{{ rag_context }}'} RAG 检索结果
            </Tag>
            <Tag color="cyan" className="spe-var-tag" onClick={() => insertVariable('{{ params.xxx }}')}>
              {'{{ params.xxx }}'} 参数
            </Tag>
          </div>

          <TextArea
            value={promptTemplate}
            onChange={e => onChange({ prompt_template: e.target.value, prompt_config: {} })}
            rows={8}
            placeholder="可用变量：{{ input_text }} {{ rag_context }}&#10;例如：你是企业知识库助手，请根据以下输入完成任务：&#10;&#10;用户输入：{{ input_text }}&#10;&#10;{{ rag_context }}&#10;&#10;请按需求输出结果："
            style={{ fontFamily: 'SF Mono, Monaco, Consolas, monospace', fontSize: 12 }}
          />

          <div className="spe-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>专业模式下，简单模式配置将被清空；切换回简单模式可重新填写</span>
          </div>
        </>
      )}

      <style jsx global>{`
        .skill-prompt-editor {
          width: 100%;
          --spe-accent: var(--accent-primary);
          --spe-accent-2: var(--accent-primary-hover);
          --spe-accent-soft: var(--accent-primary-soft);
          --spe-accent-soft-2: var(--accent-primary-soft);
          --spe-accent-border: var(--accent-primary-border);
        }

        /* ===== 统一强调色（对齐高保真设计 token，所有 Tab 共用品牌主色）===== */
        .spe-tab-body[data-tab-key] {
          --spe-accent: var(--accent-primary);
          --spe-accent-2: var(--accent-primary-hover);
          --spe-accent-soft: var(--accent-primary-soft);
          --spe-accent-soft-2: var(--accent-primary-soft);
          --spe-accent-border: var(--accent-primary-border);
        }

        /* ===== 模式切换栏 ===== */
        .spe-mode-bar {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 14px;
          padding: 10px 14px;
          background: var(--bg-subtle);
          border: 1px solid var(--border-default);
          border-radius: var(--radius-md);
        }
        .spe-tabs :global(.ant-tabs-nav) {
          margin-bottom: 14px;
        }
        .spe-tabs :global(.ant-tabs-tab) {
          padding: 6px 14px !important;
          border-radius: var(--radius-sm) var(--radius-sm) 0 0 !important;
          transition: all 0.2s;
        }
        .spe-tabs :global(.ant-tabs-tab-active) {
          background: var(--accent-primary) !important;
        }
        .spe-tabs :global(.ant-tabs-tab-active .ant-tabs-tab-btn),
        .spe-tabs :global(.ant-tabs-tab-active .ant-tabs-tab-btn span) {
          color: var(--accent-on-primary) !important;
        }

        /* ===== Tab 内容区 ===== */
        .spe-tab-body {
          background: var(--bg-surface);
          border: 1px solid var(--border-default);
          border-left: 3px solid var(--spe-accent);
          border-radius: var(--radius-md);
          padding: 20px;
          position: relative;
        }
        .spe-tab-body :global(.ant-tabs-tab-btn),
        .spe-tab-body :global(input),
        .spe-tab-body :global(textarea),
        .spe-tab-body :global(.ant-select-selection-item),
        .spe-tab-body :global(.ant-select-selection-placeholder) {
          color: var(--text-primary);
        }

        /* ===== Tab 内区块标题 ===== */
        .spe-tab-section-title {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 16px;
          padding-bottom: 12px;
          border-bottom: 1px dashed var(--spe-accent-border);
        }
        .spe-tab-section-icon {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          width: 26px;
          height: 26px;
          border-radius: var(--radius-sm);
          background: var(--spe-accent);
          color: var(--accent-on-primary);
          font-size: 13px;
          box-shadow: var(--shadow-sm);
        }
        .spe-tab-section-title > span:nth-child(2) {
          font-size: 14px;
          font-weight: 700;
          color: var(--text-primary);
          letter-spacing: 0.3px;
        }
        .spe-tab-section-desc {
          margin-left: auto;
          font-size: 11px;
          color: var(--text-tertiary);
          font-weight: 400;
        }

        /* ===== 字段块（左侧色条 + 微妙背景） ===== */
        .spe-field {
          margin-bottom: 14px;
          flex: 1 1 100%;
          min-width: 0;
          padding: 10px 12px;
          background: var(--bg-subtle);
          border: 1px solid var(--border-subtle);
          border-left: 3px solid var(--spe-accent);
          border-radius: var(--radius-sm);
          transition: all 0.2s;
        }
        .spe-field:hover {
          border-left-color: var(--spe-accent-2);
          box-shadow: var(--shadow-sm);
          transform: translateY(-1px);
        }
        .spe-field-full {
          flex: 1 1 100% !important;
          min-width: 100% !important;
        }
        .spe-field:last-child {
          margin-bottom: 0;
        }
        .spe-label {
          display: flex;
          align-items: center;
          gap: 6px;
          font-size: 12px;
          color: var(--text-secondary);
          margin-bottom: 6px;
          font-weight: 600;
          letter-spacing: 0.2px;
        }
        .spe-optional {
          font-weight: 400;
          font-size: 10px;
          padding: 1px 7px;
          background: var(--spe-accent-soft);
          color: var(--spe-accent);
          border-radius: var(--radius-full);
          border: 1px solid var(--spe-accent-border);
        }
        .spe-required {
          color: var(--status-error);
          font-weight: 500;
          font-size: 10px;
          padding: 1px 7px;
          background: var(--status-error-bg);
          border-radius: var(--radius-full);
          border: 1px solid var(--status-error-border);
        }

        /* ===== metadata 网格（单列，避免挤在一起） ===== */
        .spe-metadata-grid {
          display: flex;
          flex-direction: column;
          gap: 10px;
        }
        .spe-metadata-grid .spe-field {
          margin-bottom: 0;
        }

        /* ===== 提示信息 ===== */
        .spe-field-hint {
          display: flex;
          align-items: center;
          gap: 8px;
          margin-bottom: 14px;
          padding: 8px 12px;
          background: var(--status-warning-bg);
          border: 1px solid var(--status-warning-border);
          border-left: 3px solid var(--status-warning);
          border-radius: var(--radius-sm);
          font-size: 11px;
          color: var(--status-warning);
        }

        /* ===== 列表（约束/关键词等） ===== */
        .spe-list {
          display: flex;
          flex-direction: column;
          gap: 12px;
        }
        .spe-list-row {
          display: flex;
          align-items: center;
          gap: 12px;
          padding: 10px 14px;
          background: var(--bg-surface);
          border: 1px solid var(--border-default);
          border-left: 3px solid var(--spe-accent);
          border-radius: var(--radius-sm);
          transition: all 0.2s;
        }
        .spe-list-row:hover {
          border-left-color: var(--spe-accent-2);
          box-shadow: var(--shadow-sm);
          transform: translateY(-1px);
        }
        .spe-list-num {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          flex-shrink: 0;
          width: 26px;
          height: 26px;
          border-radius: var(--radius-sm);
          background: var(--spe-accent);
          color: var(--accent-on-primary);
          font-size: 12px;
          font-weight: 700;
          font-family: var(--font-mono);
          box-shadow: var(--shadow-sm);
        }
        .spe-list-input {
          flex: 1;
          min-width: 0;
        }
        .spe-list-row :global(.ant-input) {
          background: var(--bg-subtle);
          border: 1px solid var(--border-default);
          border-radius: var(--radius-sm);
          padding: 6px 12px;
          height: 32px;
          transition: all 0.2s;
        }
        .spe-list-row :global(.ant-input:hover) {
          border-color: var(--spe-accent-border);
        }
        .spe-list-row :global(.ant-input:focus),
        .spe-list-row :global(.ant-input-focused) {
          background: var(--bg-surface);
          border-color: var(--spe-accent);
          box-shadow: var(--shadow-focus);
        }
        .spe-list-del {
          flex-shrink: 0;
          width: 32px;
          height: 32px;
          border: 1px solid var(--border-default) !important;
          background: var(--bg-surface) !important;
          color: var(--text-tertiary) !important;
          border-radius: var(--radius-sm);
          display: inline-flex;
          align-items: center;
          justify-content: center;
          transition: all 0.18s;
        }
        .spe-list-del:hover {
          color: var(--status-error) !important;
          background: var(--status-error-bg) !important;
          border-color: var(--status-error-border) !important;
        }

        /* ===== 添加按钮 ===== */
        .spe-add-btn {
          margin-top: 4px;
          height: 32px !important;
          border-radius: var(--radius-sm) !important;
          border-style: dashed !important;
          border-color: var(--spe-accent-border) !important;
          background: var(--spe-accent-soft) !important;
          color: var(--spe-accent) !important;
          font-weight: 500;
          transition: all 0.2s !important;
        }
        .spe-add-btn:hover {
          background: var(--spe-accent) !important;
          border-color: transparent !important;
          border-style: solid !important;
          color: var(--accent-on-primary) !important;
          transform: translateY(-1px);
          box-shadow: var(--shadow-md);
        }
        .spe-add-btn :global(.anticon) {
          transition: transform 0.2s;
        }
        .spe-add-btn:hover :global(.anticon) {
          transform: rotate(90deg);
        }

        /* ===== 卡片（input_params / execution_steps） ===== */
        .spe-card {
          background: var(--bg-surface);
          border: 1px solid var(--border-default);
          border-left: 3px solid var(--spe-accent);
          border-radius: var(--radius-md);
          padding: 14px;
          margin-bottom: 12px;
          box-shadow: var(--shadow-xs);
          transition: all 0.22s;
        }
        .spe-card:hover {
          box-shadow: var(--shadow-md);
          border-left-color: var(--spe-accent-2);
          transform: translateY(-1px);
        }
        .spe-card--step {
          border-left: 3px solid var(--spe-accent);
        }
        .spe-card-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          margin-bottom: 12px;
          padding-bottom: 10px;
          border-bottom: 1px dashed var(--spe-accent-border);
        }
        .spe-card-title {
          display: flex;
          align-items: center;
          gap: 8px;
          min-width: 0;
        }
        .spe-card-badge {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          min-width: 28px;
          height: 24px;
          padding: 0 8px;
          border-radius: var(--radius-sm);
          background: var(--spe-accent);
          color: var(--accent-on-primary);
          font-size: 11px;
          font-weight: 700;
          font-family: var(--font-mono);
          box-shadow: var(--shadow-sm);
          letter-spacing: 0.3px;
        }
        .spe-card-badge--param { background: var(--status-info); }
        .spe-card-badge--step { background: var(--status-success); }
        .spe-card-name {
          font-size: 13px;
          font-weight: 600;
          color: var(--text-primary);
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          max-width: 240px;
        }
        .spe-card-tag {
          margin: 0 !important;
          font-size: 10px !important;
          line-height: 1.4 !important;
          padding: 0 6px !important;
        }
        .spe-card-grid {
          display: flex;
          flex-wrap: wrap;
          gap: 10px 14px;
        }
        .spe-card-grid .spe-field {
          flex: 1 1 100%;
          margin-bottom: 0;
        }
        .spe-card-grid .spe-field-half {
          flex: 1 1 calc(50% - 14px);
          min-width: 200px;
        }

        /* ===== 示例卡片 ===== */
        .spe-example-card {
          background: var(--status-info-bg);
          border: 1px solid var(--status-info-border);
          border-left: 3px solid var(--status-info);
          border-radius: var(--radius-md);
          padding: 12px;
          margin-bottom: 8px;
          transition: all 0.2s;
        }
        .spe-example-card:hover {
          box-shadow: var(--shadow-sm);
        }
        .spe-example-header {
          display: flex;
          align-items: center;
          gap: 8px;
          font-size: 11px;
          color: var(--status-info);
          margin-bottom: 10px;
          font-weight: 600;
        }
        .spe-example-badge {
          display: inline-flex;
          align-items: center;
          justify-content: center;
          padding: 2px 7px;
          border-radius: var(--radius-sm);
          background: var(--status-info);
          color: var(--accent-on-primary);
          font-size: 10px;
          font-weight: 700;
          font-family: var(--font-mono);
          letter-spacing: 0.3px;
        }
        .spe-example-label {
          flex: 1;
        }

        /* ===== 预览区（深色 + macOS 风格标题栏） ===== */
        .spe-preview-wrap {
          border: 1px solid #313244;
          border-radius: 8px;
          overflow: hidden;
          box-shadow: 0 4px 16px rgba(30, 30, 46, 0.15);
        }
        .spe-preview-header {
          display: flex;
          align-items: center;
          gap: 6px;
          padding: 8px 12px;
          background: #181825;
          border-bottom: 1px solid #313244;
        }
        .spe-preview-dot {
          display: inline-block;
          width: 11px;
          height: 11px;
          border-radius: 50%;
        }
        .spe-preview-title {
          margin-left: 8px;
          font-size: 11px;
          color: #6c7086;
          font-family: 'SF Mono', Monaco, Consolas, monospace;
          letter-spacing: 0.5px;
        }
        .spe-preview {
          background: #1e1e2e;
          color: #cdd6f4;
          padding: 14px 16px;
          border-radius: 0;
          font-size: 11px;
          font-family: 'SF Mono', Monaco, Consolas, 'Courier New', monospace;
          max-height: 260px;
          overflow: auto;
          white-space: pre-wrap;
          word-break: break-word;
          margin: 0;
          border: none;
          box-shadow: inset 0 2px 8px rgba(0, 0, 0, 0.2);
          line-height: 1.6;
        }

        /* ===== 变量栏 ===== */
        .spe-var-bar {
          display: flex;
          align-items: center;
          flex-wrap: wrap;
          gap: 6px;
          margin-bottom: 10px;
          padding: 8px 12px;
          background: var(--bg-subtle);
          border: 1px solid var(--border-default);
          border-radius: var(--radius-sm);
        }
        .spe-var-label {
          font-size: 11px;
          color: var(--text-secondary);
          font-weight: 600;
        }
        .spe-var-tag {
          cursor: pointer;
          font-size: 11px;
          transition: all 0.2s;
          border-radius: var(--radius-sm);
        }
        .spe-var-tag:hover {
          transform: translateY(-2px);
          box-shadow: var(--shadow-md);
        }

        /* ===== 底部提示 ===== */
        .spe-hint {
          display: flex;
          align-items: center;
          gap: 6px;
          margin-top: 10px;
          padding: 8px 12px;
          background: var(--status-info-bg);
          border: 1px solid var(--status-info-border);
          border-left: 3px solid var(--status-info);
          border-radius: var(--radius-sm);
          font-size: 11px;
          color: var(--status-info);
        }

        /* ===== 暗色模式 ===== */
        [data-theme="dark"] .spe-mode-bar,
        [data-theme="dark"] .spe-tab-body,
        [data-theme="dark"] .spe-var-bar,
        [data-theme="dark"] .spe-list-row,
        [data-theme="dark"] .spe-card {
          background: var(--bg-surface);
        }
        [data-theme="dark"] .spe-field {
          background: var(--bg-subtle);
        }
        [data-theme="dark"] .spe-tab-body :global(input),
        [data-theme="dark"] .spe-tab-body :global(textarea) {
          color: var(--text-primary);
        }
      `}</style>
    </div>
  );
}
