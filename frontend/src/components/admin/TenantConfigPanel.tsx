'use client';
import React, { useEffect, useState } from 'react';
import {
  Form, Input, InputNumber, Switch, Select, Button, Card, Spin, Row, Col, Tag, Space, message, Divider, Typography,
} from 'antd';
import { SaveOutlined, ReloadOutlined } from '@ant-design/icons';
import { adminApi } from '@/services/api';

const { Text } = Typography;

interface Props {
  tenantId: string;
  tenantName?: string;
}

/**
 * 租户级配置中心面板
 * 展示/编辑租户独占配置（LLM 模型、嵌入模型、上传限制、会话超时、自动审批、密码策略、语义缓存阈值等）。
 */
export default function TenantConfigPanel({ tenantId, tenantName }: Props) {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [semanticThreshold, setSemanticThreshold] = useState<number | null>(null);

  const load = async () => {
    setLoading(true);
    try {
      const res = await adminApi.getTenantConfig(tenantId);
      const data = res.data?.data;
      const cfg = data?.config || {};
      form.setFieldsValue({
        llm_model: cfg.llm_model,
        embedding_model: cfg.embedding_model,
        max_upload_size_mb: cfg.max_upload_size_mb,
        session_timeout_seconds: cfg.session_timeout_seconds,
        auto_approve_enabled: cfg.auto_approve_enabled,
        password_min_length: cfg.password_min_length,
        allowed_extensions: cfg.allowed_extensions || [],
      });
      setSemanticThreshold(data?.semantic_cache_threshold ?? null);
    } catch {
      message.error('加载租户配置失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId]);

  const handleSave = async () => {
    try {
      const values = await form.validateFields();
      setSaving(true);
      await adminApi.updateTenantConfig(tenantId, {
        config: {
          llm_model: values.llm_model,
          embedding_model: values.embedding_model,
          max_upload_size_mb: values.max_upload_size_mb,
          session_timeout_seconds: values.session_timeout_seconds,
          auto_approve_enabled: values.auto_approve_enabled,
          password_min_length: values.password_min_length,
          allowed_extensions: values.allowed_extensions || [],
        },
        semantic_cache_threshold: semanticThreshold,
      });
      message.success('租户配置已保存，即时生效');
    } catch (err: any) {
      if (err?.errorFields) return;
      message.error(err?.response?.data?.detail || '保存失败');
    } finally {
      setSaving(false);
    }
  };

  return (
    <Spin spinning={loading}>
      <div style={{ marginBottom: 16 }}>
        <Text type="secondary">
          以下配置仅对租户 <Tag color="blue">{tenantName}</Tag> 生效，优先于全局默认值。修改后即时生效，无需重启。
        </Text>
      </div>

      <Form form={form} layout="vertical" style={{ maxWidth: 760 }}>
        <Divider orientation="left" style={{ fontSize: 13, color: '#4B3FE3', fontWeight: 600 }}>模型配置</Divider>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="llm_model" label="LLM 模型" extra="该租户对话使用的语言模型">
              <Input placeholder="如 qwen2.5:1.5b" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="embedding_model" label="嵌入模型" extra="知识向量化使用的嵌入模型">
              <Input placeholder="如 bge-m3" />
            </Form.Item>
          </Col>
        </Row>

        <Divider orientation="left" style={{ fontSize: 13, color: '#4B3FE3', fontWeight: 600 }}>文件管理</Divider>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="max_upload_size_mb" label="最大上传大小 (MB)">
              <InputNumber min={1} max={512} style={{ width: '100%' }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="allowed_extensions" label="允许的文件类型">
              <Select
                mode="tags"
                placeholder="输入文件扩展名后回车，如 pdf / docx"
                tokenSeparators={[',', '，', ' ']}
                open={false}
                suffixIcon={null}
              />
            </Form.Item>
          </Col>
        </Row>

        <Divider orientation="left" style={{ fontSize: 13, color: '#4B3FE3', fontWeight: 600 }}>安全策略</Divider>
        <Row gutter={16}>
          <Col span={12}>
            <Form.Item name="session_timeout_seconds" label="会话超时（秒）">
              <InputNumber min={60} max={86400} style={{ width: '100%' }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="password_min_length" label="密码最小长度">
              <InputNumber min={6} max={32} style={{ width: '100%' }} />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item name="auto_approve_enabled" label="自动审批" valuePropName="checked">
              <Switch checkedChildren="开启" unCheckedChildren="关闭" />
            </Form.Item>
          </Col>
          <Col span={12}>
            <Form.Item label="语义缓存相似度阈值" tooltip="留空使用全局默认值，取值 0.0~1.0">
              <InputNumber
                min={0}
                max={1}
                step={0.01}
                placeholder="留空使用全局默认"
                style={{ width: '100%' }}
                value={semanticThreshold ?? undefined}
                onChange={(v) => setSemanticThreshold(v ?? null)}
              />
            </Form.Item>
          </Col>
        </Row>

        <Space style={{ marginTop: 8 }}>
          <Button type="primary" icon={<SaveOutlined />} loading={saving} onClick={handleSave}>
            保存配置
          </Button>
          <Button icon={<ReloadOutlined />} onClick={load}>
            重新加载
          </Button>
        </Space>
      </Form>
    </Spin>
  );
}