'use client';
import React, { useEffect, useState } from 'react';
import { Card, Select, Input, Button, Tag, Space, Modal, message, Descriptions, Row, Col, Typography } from 'antd';
import { SaveOutlined, UndoOutlined, EyeOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

const { TextArea } = Input;
const { Text } = Typography;

interface PromptItem {
  key: string;
  name: string;
  description: string;
  template: string;
  default_template: string;
  required_vars: string[];
  optional_vars: string[];
}

export default function PromptConfigForm() {
  const [prompts, setPrompts] = useState<PromptItem[]>([]);
  const [selectedKey, setSelectedKey] = useState<string>('');
  const [template, setTemplate] = useState<string>('');
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [previewOpen, setPreviewOpen] = useState(false);
  const [previewVars, setPreviewVars] = useState<string>('{}');
  const [previewResult, setPreviewResult] = useState<string>('');
  const [previewing, setPreviewing] = useState(false);

  const fetchPrompts = async () => {
    setLoading(true);
    try {
      const res = await opsApi.getPromptTemplates();
      const items: PromptItem[] = res.data.data.items || [];
      setPrompts(items);
      if (items.length > 0 && !selectedKey) {
        setSelectedKey(items[0].key);
        setTemplate(items[0].template);
      }
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchPrompts();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const onSelectChange = (key: string) => {
    setSelectedKey(key);
    const p = prompts.find((p) => p.key === key);
    setTemplate(p?.template || '');
  };

  // 当 selectedKey 变化时，根据 prompt 定义自动生成 previewVars 默认值
  useEffect(() => {
    if (!selectedKey) return;
    const promptDef = prompts.find((p) => p.key === selectedKey);
    if (!promptDef) return;

    let requiredVars: string[] = promptDef.required_vars || [];
    let optionalVars: string[] = promptDef.optional_vars || [];

    // 兜底：若后端未返回变量定义，则从模板解析 {{ var }} 提取所有变量
    if (requiredVars.length === 0 && optionalVars.length === 0) {
      const tpl = promptDef.template || '';
      const matches = tpl.match(/\{\{\s*(\w+)\s*\}\}/g) || [];
      const allVars = Array.from(
        new Set(matches.map((m) => m.replace(/\{\{\s*|\s*\}\}/g, ''))),
      );
      // 无法区分必填/可选，全部当作必填
      requiredVars = allVars;
    }

    // 必填变量预填示例值，可选变量预填空字符串
    const exampleVars: Record<string, string> = {};
    requiredVars.forEach((v) => {
      exampleVars[v] = `示例${v}`;
    });
    optionalVars.forEach((v) => {
      exampleVars[v] = '';
    });

    setPreviewVars(JSON.stringify(exampleVars, null, 2));
  }, [selectedKey, prompts]);

  const current = prompts.find((p) => p.key === selectedKey);

  const onSave = async () => {
    setSaving(true);
    try {
      await opsApi.updatePromptTemplate(selectedKey, template);
      message.success(`Prompt ${current?.name} 已保存并生效`);
      // 刷新当前模板
      await fetchPrompts();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  const onReset = async () => {
    try {
      const res = await opsApi.resetPromptTemplate(selectedKey);
      const defaultTpl = res.data.data.template;
      setTemplate(defaultTpl);
      message.success(`Prompt ${current?.name} 已重置为默认`);
      await fetchPrompts();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重置失败');
    }
  };

  const onPreview = async () => {
    setPreviewing(true);
    try {
      let vars: Record<string, any> = {};
      try {
        vars = JSON.parse(previewVars);
      } catch {
        message.error('变量 JSON 格式错误');
        setPreviewing(false);
        return;
      }
      const res = await opsApi.previewPromptTemplate(selectedKey, template, vars);
      setPreviewResult(res.data.data.rendered);
      setPreviewOpen(true);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '预览失败');
    } finally {
      setPreviewing(false);
    }
  };

  const isDirty = current && template !== current.template;

  return (
    <div>
      <Card loading={loading}>
        <Row gutter={16}>
          <Col span={8}>
            <label style={{ display: 'block', marginBottom: 8 }}>选择 Prompt：</label>
            <Select
              style={{ width: '100%' }}
              value={selectedKey}
              onChange={onSelectChange}
              options={prompts.map((p) => ({ label: p.name, value: p.key }))}
            />
          </Col>
          <Col span={16}>
            {current && (
              <Descriptions size="small" column={1}>
                <Descriptions.Item label="说明">{current.description}</Descriptions.Item>
                <Descriptions.Item label="必需变量">
                  <Space wrap>
                    {current.required_vars.map((v) => (
                      <Tag color="red" key={v}>{`{{ ${v} }}`}</Tag>
                    ))}
                  </Space>
                </Descriptions.Item>
                <Descriptions.Item label="可选变量">
                  <Space wrap>
                    {current.optional_vars.length > 0 ? (
                      current.optional_vars.map((v) => (
                        <Tag color="blue" key={v}>{`{{ ${v} }}`}</Tag>
                      ))
                    ) : (
                      <Text type="secondary">无</Text>
                    )}
                  </Space>
                </Descriptions.Item>
              </Descriptions>
            )}
          </Col>
        </Row>
      </Card>

      {current && (
        <Card
          title={`模板编辑：${current.name}`}
          style={{ marginTop: 16 }}
          extra={
            <Space>
              <Button
                type="primary"
                icon={<SaveOutlined />}
                onClick={onSave}
                loading={saving}
                disabled={!isDirty}
              >
                保存
              </Button>
              <Button icon={<UndoOutlined />} onClick={onReset}>
                重置为默认
              </Button>
              <Button icon={<EyeOutlined />} onClick={onPreview} loading={previewing}>
                预览渲染
              </Button>
            </Space>
          }
        >
          <TextArea
            value={template}
            onChange={(e) => setTemplate(e.target.value)}
            rows={20}
            style={{
              fontFamily: 'Consolas, Monaco, "Courier New", monospace',
              fontSize: 13,
            }}
            placeholder="输入 Jinja2 模板，使用 {{ variable }} 引用变量"
          />
          {isDirty && (
            <div style={{ marginTop: 8 }}>
              <Text type="warning">● 有未保存的修改</Text>
            </div>
          )}
          <div style={{ marginTop: 8, color: '#999', fontSize: 12 }}>
            <Text type="secondary">
              模板语法：Jinja2。必需变量必须被引用。保存后立即生效（60 秒内存缓存）。
            </Text>
          </div>
        </Card>
      )}

      <Modal
        title="预览渲染结果"
        open={previewOpen}
        onCancel={() => setPreviewOpen(false)}
        footer={null}
        width={900}
      >
        <Row gutter={16}>
          <Col span={10}>
            <Text strong>变量（JSON）：</Text>
            <TextArea
              value={previewVars}
              onChange={(e) => setPreviewVars(e.target.value)}
              rows={15}
              style={{
                fontFamily: 'Consolas, Monaco, "Courier New", monospace',
                fontSize: 12,
                marginTop: 8,
              }}
              placeholder={'必填变量已预填示例值，可选变量留空将渲染为空串。\n格式：{"var_name": "value"}'}
            />
            <Button
              type="primary"
              icon={<EyeOutlined />}
              onClick={onPreview}
              loading={previewing}
              style={{ marginTop: 8 }}
            >
              重新渲染
            </Button>
          </Col>
          <Col span={14}>
            <Text strong>渲染结果：</Text>
            <pre
              style={{
                background: '#f5f5f5',
                padding: 12,
                borderRadius: 4,
                minHeight: 300,
                fontFamily: 'Consolas, Monaco, "Courier New", monospace',
                fontSize: 12,
                whiteSpace: 'pre-wrap',
                marginTop: 8,
              }}
            >
              {previewResult || '（点击"重新渲染"查看结果）'}
            </pre>
          </Col>
        </Row>
      </Modal>
    </div>
  );
}
