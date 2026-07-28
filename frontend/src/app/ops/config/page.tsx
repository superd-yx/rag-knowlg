'use client';
import React, { useEffect, useState } from 'react';
import { Card, Tabs, Form, Input, InputNumber, Button, message, Row, Col } from 'antd';
import { opsApi } from '@/services/api';
import PromptConfigForm from './PromptConfigForm';
import ChatConfigTab from '@/components/admin/ChatConfigTab';

export default function ConfigPage() {
  return (
    <Card>
      <Tabs
        items={[
          { key: 'monitoring', label: '监控配置', children: <MonitoringConfigForm /> },
          { key: 'pipeline', label: '流水线配置', children: <PipelineConfigForm /> },
          { key: 'tests', label: '测试配置', children: <TestConfigForm /> },
          { key: 'prompts', label: 'Prompt 模板', children: <PromptConfigForm /> },
          { key: 'chat-config', label: '对话配置', children: <ChatConfigTab /> },
        ]}
      />
    </Card>
  );
}

function MonitoringConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    opsApi.getMonitoringConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载监控配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updateMonitoringConfig(values);
      message.success('监控配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  const onTestAlert = async () => {
    try {
      await opsApi.testAlert();
      message.success('测试告警已触发');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '触发失败');
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="HighTTFT 阈值（秒）" name="ttft_threshold_sec">
            <InputNumber min={1} max={60} step={0.5} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="HighErrorRate 阈值（0~1）" name="error_rate_threshold">
            <InputNumber min={0} max={1} step={0.01} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="LowCacheHitRate 阈值（0~1）" name="cache_hit_rate_threshold">
            <InputNumber min={0} max={1} step={0.01} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="CeleryTaskBacklog 阈值" name="celery_backlog_threshold">
            <InputNumber min={1} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
      </Row>
      <Row gutter={16}>
        <Col span={12}>
          <Form.Item label="HighDBConnections 阈值" name="db_connections_threshold">
            <InputNumber min={1} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
        <Col span={12}>
          <Form.Item label="采集间隔（秒）" name="collect_interval_sec">
            <InputNumber min={10} max={3600} style={{ width: '100%' }} />
          </Form.Item>
        </Col>
      </Row>
      <Button type="primary" onClick={onSave} loading={loading}>保存</Button>
      <Button style={{ marginLeft: 8 }} onClick={onTestAlert}>测试告警</Button>
    </Form>
  );
}

function PipelineConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    opsApi.getPipelineConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载流水线配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updatePipelineConfig(values);
      message.success('流水线配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <Form.Item label="Docker Registry 地址" name="docker_registry">
        <Input placeholder="如 registry.example.com/rag" />
      </Form.Item>
      <Form.Item label="部署目标 SSH 主机" name="deploy_ssh_host">
        <Input placeholder="如 prod-server.example.com" />
      </Form.Item>
      <Form.Item label="部署 SSH 用户" name="deploy_ssh_user">
        <Input placeholder="如 deploy" />
      </Form.Item>
      <Form.Item label="环境变量（JSON）" name="env_vars">
        <Input.TextArea rows={4} placeholder='{"KEY":"value"}' />
      </Form.Item>
      <Button type="primary" onClick={onSave} loading={loading}>保存</Button>
    </Form>
  );
}

function TestConfigForm() {
  const [form] = Form.useForm();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    opsApi.getTestConfig().then((res) => {
      form.setFieldsValue(res.data.data);
    }).catch(() => message.error('加载测试配置失败'));
  }, [form]);

  const onSave = async () => {
    try {
      const values = await form.validateFields();
      setLoading(true);
      await opsApi.updateTestConfig(values);
      message.success('测试配置已保存');
    } catch (err: any) {
      message.error(err.response?.data?.detail || '保存失败');
    } finally {
      setLoading(false);
    }
  };

  return (
    <Form form={form} layout="vertical" style={{ maxWidth: 600 }}>
      <Form.Item label="测试范围（逗号分隔：backend,frontend）" name="scope">
        <Input placeholder="backend,frontend" />
      </Form.Item>
      <Form.Item label="并发数" name="concurrency">
        <InputNumber min={1} max={10} style={{ width: '100%' }} />
      </Form.Item>
      <Form.Item label="超时（秒）" name="timeout">
        <InputNumber min={60} max={3600} style={{ width: '100%' }} />
      </Form.Item>
      <Button type="primary" onClick={onSave} loading={loading}>保存</Button>
    </Form>
  );
}
