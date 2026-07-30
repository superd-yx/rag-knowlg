'use client';

import React, { useState, useMemo, useEffect } from 'react';
import { Input, Select, Button, Radio, Space, Tag, Tooltip, Divider, message } from 'antd';
import {
  FormOutlined, CodeOutlined, EyeOutlined, PlusOutlined, DeleteOutlined,
  BulbOutlined, CheckCircleOutlined,
} from '@ant-design/icons';
import type { SkillPromptConfig } from '@/types';

const { TextArea } = Input;

export interface SkillPromptEditorProps {
  value: {
    prompt_template: string;
    prompt_config: SkillPromptConfig;
  };
  onChange: (val: { prompt_template: string; prompt_config: SkillPromptConfig }) => void;
}

/**
 * 技能 Prompt 编辑器 — 简单模式 + 专业模式混合
 *
 * 简单模式：结构化表单（角色/任务/输出格式/约束/示例），系统自动拼装高质量 prompt
 * 专业模式：TextArea + 变量提示 + 实时预览，给高级用户完全控制
 *
 * 设计要点：
 * - 两种模式切换时保留数据：简单模式字段 ↔ 专业模式 prompt_template（通过"生成"同步）
 * - 简单模式实时预览拼装后的 prompt（只读）
 * - 专业模式显示可用变量提示和片段快捷插入
 */
export default function SkillPromptEditor({ value, onChange }: SkillPromptEditorProps) {
  // 模式：simple（简单模式）/ professional（专业模式）
  // 默认使用简单模式（结构化表单），用户可手动切换到专业模式
  const [mode, setMode] = useState<'simple' | 'professional'>('simple');

  const cfg: SkillPromptConfig = value?.prompt_config || {};
  const promptTemplate: string = value?.prompt_template || '';

  // 简单模式字段更新
  const updateCfg = (patch: Partial<SkillPromptConfig>) => {
    onChange({
      prompt_template: promptTemplate,
      prompt_config: { ...cfg, ...patch },
    });
  };

  // 添加约束
  const addConstraint = () => {
    const constraints = [...(cfg.constraints || []), ''];
    updateCfg({ constraints });
  };

  // 更新约束
  const updateConstraint = (idx: number, val: string) => {
    const constraints = [...(cfg.constraints || [])];
    constraints[idx] = val;
    updateCfg({ constraints });
  };

  // 删除约束
  const removeConstraint = (idx: number) => {
    const constraints = (cfg.constraints || []).filter((_, i) => i !== idx);
    updateCfg({ constraints });
  };

  // 添加示例
  const addExample = () => {
    const examples = [...(cfg.examples || []), { input: '', output: '' }];
    updateCfg({ examples });
  };

  // 更新示例
  const updateExample = (idx: number, field: 'input' | 'output', val: string) => {
    const examples = [...(cfg.examples || [])];
    examples[idx] = { ...examples[idx], [field]: val };
    updateCfg({ examples });
  };

  // 删除示例
  const removeExample = (idx: number) => {
    const examples = (cfg.examples || []).filter((_, i) => i !== idx);
    updateCfg({ examples });
  };

  // 简单模式实时预览：拼装最终 prompt（与后端 assemble_prompt_from_config 逻辑对齐）
  const previewPrompt = useMemo(() => {
    const parts: string[] = [];
    parts.push(`你是${cfg.role || '企业知识库助手'}。`);

    if (cfg.task) {
      parts.push(`\n任务：${cfg.task}`);
    }

    const formatDesc = {
      paragraph: '完整段落（不要使用列表、编号、小标题）',
      list: '条目列表（每条一行，带编号）',
      markdown: 'Markdown 格式（可使用标题、列表、加粗）',
      json: 'JSON 对象（必须是合法 JSON，不要输出其他内容）',
    }[cfg.output_format || 'paragraph'] || '完整段落';

    parts.push(`\n输出格式：${formatDesc}`);

    if (cfg.constraints && cfg.constraints.length > 0) {
      parts.push('\n约束：');
      cfg.constraints.filter(c => c).forEach(c => parts.push(`- ${c}`));
    }

    parts.push('\n## 知识库参考');
    parts.push('{{ rag_context }}');

    parts.push('\n## 用户需求');
    parts.push('{{ input }}');

    if (cfg.examples && cfg.examples.length > 0) {
      const validExamples = cfg.examples.filter(e => e.input || e.output);
      if (validExamples.length > 0) {
        parts.push('\n## 示例');
        validExamples.slice(0, 2).forEach(ex => {
          parts.push(`输入：${ex.input}`);
          parts.push(`输出：${ex.output}`);
        });
      }
    }

    parts.push('\n请直接输出结果，不要添加额外说明、前缀或文档标题。');

    return parts.join('\n');
  }, [cfg]);

  // 专业模式：变量快捷插入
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

  // 切换模式
  const switchMode = (newMode: 'simple' | 'professional') => {
    if (newMode === 'professional' && mode === 'simple') {
      // 简单 → 专业：把配置拼装到 prompt_template
      generateFromConfig();
    }
    setMode(newMode);
  };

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
        <Tooltip title="简单模式：填表自动生成规范 prompt；专业模式：自由编辑 Jinja2 模板">
          <BulbOutlined style={{ color: '#1677ff', marginLeft: 8 }} />
        </Tooltip>
      </div>

      {mode === 'simple' ? (
        <>
          {/* 简单模式：结构化表单 */}
          <div className="spe-simple-form">
            <div className="spe-field">
              <label className="spe-label">
                角色定位 <span className="spe-optional">（可选）</span>
              </label>
              <Input
                value={cfg.role || ''}
                onChange={e => updateCfg({ role: e.target.value })}
                placeholder="例如：企业知识库助手、文档总结专家"
                size="small"
              />
            </div>

            <div className="spe-field">
              <label className="spe-label">
                任务描述 <span className="spe-required">*必填</span>
              </label>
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
              <label className="spe-label">
                约束条件 <span className="spe-optional">（可选）</span>
              </label>
              <div className="spe-constraints">
                {(cfg.constraints || []).map((c, idx) => (
                  <div key={idx} className="spe-constraint-row">
                    <Input
                      value={c}
                      onChange={e => updateConstraint(idx, e.target.value)}
                      placeholder="例如：字数控制在 200 字以内"
                      size="small"
                    />
                    <Button
                      type="text"
                      size="small"
                      icon={<DeleteOutlined />}
                      onClick={() => removeConstraint(idx)}
                    />
                  </div>
                ))}
                <Button
                  type="dashed"
                  size="small"
                  icon={<PlusOutlined />}
                  onClick={addConstraint}
                  block
                >
                  添加约束
                </Button>
              </div>
            </div>

            <div className="spe-field">
              <label className="spe-label">
                输出示例 <span className="spe-optional">（可选，有助于提升小模型效果）</span>
              </label>
              <div className="spe-examples">
                {(cfg.examples || []).map((ex, idx) => (
                  <div key={idx} className="spe-example-card">
                    <div className="spe-example-header">
                      <span>示例 {idx + 1}</span>
                      <Button
                        type="text"
                        size="small"
                        icon={<DeleteOutlined />}
                        onClick={() => removeExample(idx)}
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
                >
                  添加示例
                </Button>
              </div>
            </div>
          </div>

          {/* 实时预览 */}
          <Divider style={{ margin: '12px 0 8px' }}>
            <EyeOutlined /> 实时预览（拼装后的 prompt）
          </Divider>
          <pre className="spe-preview">{previewPrompt}</pre>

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
            <Tag color="blue" className="spe-var-tag" onClick={() => insertVariable('{{ input }}')}>
              {'{{ input }}'} 用户输入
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
            placeholder="可用变量：{{ input }} {{ rag_context }}&#10;例如：你是企业知识库助手，请根据以下输入完成任务：&#10;&#10;用户输入：{{ input }}&#10;&#10;{{ rag_context }}&#10;&#10;请按需求输出结果："
            style={{ fontFamily: 'SF Mono, Monaco, Consolas, monospace', fontSize: 12 }}
          />

          <div className="spe-hint">
            <BulbOutlined style={{ color: '#faad14' }} />
            <span>专业模式下，简单模式配置将被清空；切换回简单模式可重新填写</span>
          </div>
        </>
      )}

      <style jsx>{`
        .skill-prompt-editor {
          width: 100%;
        }
        .spe-mode-bar {
          display: flex;
          align-items: center;
          margin-bottom: 10px;
        }
        .spe-simple-form {
          background: #fafbfc;
          border: 1px solid #f0f0f0;
          border-radius: 8px;
          padding: 12px;
        }
        .spe-field {
          margin-bottom: 12px;
        }
        .spe-field:last-child {
          margin-bottom: 0;
        }
        .spe-label {
          display: block;
          font-size: 12px;
          color: #666;
          margin-bottom: 4px;
          font-weight: 500;
        }
        .spe-optional {
          color: #999;
          font-weight: 400;
          font-size: 11px;
        }
        .spe-required {
          color: #ff4d4f;
          font-weight: 400;
          font-size: 11px;
        }
        .spe-constraints, .spe-examples {
          display: flex;
          flex-direction: column;
          gap: 6px;
        }
        .spe-constraint-row {
          display: flex;
          gap: 4px;
          align-items: center;
        }
        .spe-example-card {
          background: #fff;
          border: 1px solid #f0f0f0;
          border-radius: 6px;
          padding: 8px;
        }
        .spe-example-header {
          display: flex;
          justify-content: space-between;
          align-items: center;
          font-size: 11px;
          color: #999;
          margin-bottom: 6px;
        }
        .spe-preview {
          background: #1e1e2e;
          color: #cdd6f4;
          padding: 12px;
          border-radius: 6px;
          font-size: 11px;
          font-family: 'SF Mono', Monaco, Consolas, monospace;
          max-height: 240px;
          overflow: auto;
          white-space: pre-wrap;
          word-break: break-word;
          margin: 0;
        }
        .spe-var-bar {
          display: flex;
          align-items: center;
          flex-wrap: wrap;
          gap: 4px;
          margin-bottom: 8px;
          padding: 6px 8px;
          background: #fafbfc;
          border-radius: 6px;
        }
        .spe-var-label {
          font-size: 11px;
          color: #666;
        }
        .spe-var-tag {
          cursor: pointer;
          font-size: 11px;
          transition: all 0.2s;
        }
        .spe-var-tag:hover {
          transform: translateY(-1px);
          box-shadow: 0 2px 6px rgba(22, 119, 255, 0.2);
        }
        .spe-hint {
          display: flex;
          align-items: center;
          gap: 6px;
          margin-top: 8px;
          padding: 6px 10px;
          background: #f6f8fa;
          border-radius: 4px;
          font-size: 11px;
          color: #666;
        }
      `}</style>
    </div>
  );
}
