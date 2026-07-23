'use client';
import React, { useEffect, useState } from 'react';
import { Card, Row, Col, Table, Tag, Button, Modal, Input, Radio, Statistic, message } from 'antd';
import { ReloadOutlined, RocketOutlined } from '@ant-design/icons';
import { opsApi } from '@/services/api';

export default function PipelinePage() {
  const [runs, setRuns] = useState<any[]>([]);
  const [deployHistory, setDeployHistory] = useState<any[]>([]);
  const [loading, setLoading] = useState(false);
  const [deployModalOpen, setDeployModalOpen] = useState(false);
  const [deployEnv, setDeployEnv] = useState('dev');
  const [imageTag, setImageTag] = useState('latest');
  const [deploying, setDeploying] = useState(false);

  const fetchData = async () => {
    setLoading(true);
    try {
      const [r, h] = await Promise.all([
        opsApi.getPipelineRuns({ per_page: 20 }),
        opsApi.getDeployHistory({ page_size: 10 }),
      ]);
      setRuns(r.data.data.items || []);
      setDeployHistory(h.data.data.items || []);
    } catch (err: any) {
      message.error(err.response?.data?.detail || '加载失败');
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    fetchData();
  }, []);

  const handleDeploy = async () => {
    setDeploying(true);
    try {
      await opsApi.deploy({ env: deployEnv, image_tag: imageTag });
      message.success('部署已触发');
      setDeployModalOpen(false);
      fetchData();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '部署失败');
    } finally {
      setDeploying(false);
    }
  };

  const handleRerun = async (runId: number) => {
    try {
      await opsApi.rerunPipeline(runId);
      message.success('重跑已触发');
      fetchData();
    } catch (err: any) {
      message.error(err.response?.data?.detail || '重跑失败');
    }
  };

  const lastRun = runs[0];
  const todayRuns = runs.filter((r) => r.created_at?.startsWith(new Date().toISOString().slice(0, 10))).length;
  const successCount = runs.filter((r) => r.conclusion === 'success').length;
  const successRate = runs.length ? ((successCount / runs.length) * 100).toFixed(1) : '0';

  return (
    <div>
      <Row gutter={16} style={{ marginBottom: 16 }}>
        <Col span={6}>
          <Card>
            <Statistic
              title="最近构建"
              value={lastRun?.conclusion || lastRun?.status || '--'}
              valueStyle={{ color: lastRun?.conclusion === 'success' ? '#52c41a' : lastRun?.conclusion === 'failure' ? '#ff4d4f' : '#1890ff' }}
            />
          </Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="今日构建数" value={todayRuns} /></Card>
        </Col>
        <Col span={6}>
          <Card><Statistic title="成功率（近 20 次）" value={successRate} suffix="%" /></Card>
        </Col>
        <Col span={6}>
          <Card>
            <Statistic
              title="部署总数"
              value={deployHistory.length}
            />
          </Card>
        </Col>
      </Row>

      <Card
        title="GitHub Actions Workflow Runs"
        size="small"
        style={{ marginBottom: 16 }}
        extra={<Button icon={<ReloadOutlined />} onClick={fetchData} loading={loading}>刷新</Button>}
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={runs}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: 'Run ID', dataIndex: 'id', key: 'id', width: 100 },
            { title: '分支', dataIndex: 'head_branch', key: 'head_branch', width: 100 },
            { title: 'Commit', dataIndex: ['head_commit', 'message'], key: 'commit', ellipsis: true },
            {
              title: '状态',
              key: 'status',
              render: (_, r) => {
                const s = r.conclusion || r.status;
                const color = s === 'success' ? 'green' : s === 'failure' ? 'red' : 'blue';
                return <Tag color={color}>{s}</Tag>;
              },
            },
            { title: '触发时间', dataIndex: 'created_at', key: 'created_at' },
            {
              title: '操作',
              key: 'action',
              render: (_, r) => (
                <Button size="small" onClick={() => handleRerun(r.id)}>重跑</Button>
              ),
            },
          ]}
        />
      </Card>

      <Card
        title="部署操作"
        size="small"
        extra={<Button type="primary" icon={<RocketOutlined />} onClick={() => setDeployModalOpen(true)}>触发部署</Button>}
      >
        <Table
          size="small"
          rowKey="id"
          dataSource={deployHistory}
          pagination={{ pageSize: 10 }}
          columns={[
            { title: '环境', dataIndex: 'environment', key: 'environment' },
            { title: '镜像 Tag', dataIndex: 'image_tag', key: 'image_tag' },
            {
              title: '状态',
              dataIndex: 'status',
              key: 'status',
              render: (s: string) => {
                const color = s === 'success' ? 'green' : s === 'failed' ? 'red' : 'blue';
                return <Tag color={color}>{s}</Tag>;
              },
            },
            { title: '开始时间', dataIndex: 'started_at', key: 'started_at' },
            { title: '完成时间', dataIndex: 'finished_at', key: 'finished_at' },
          ]}
        />
      </Card>

      <Modal
        title="触发部署"
        open={deployModalOpen}
        onCancel={() => setDeployModalOpen(false)}
        onOk={handleDeploy}
        confirmLoading={deploying}
        okText="确认部署"
      >
        <div style={{ marginBottom: 16 }}>
          <label>部署环境：</label>
          <Radio.Group value={deployEnv} onChange={(e) => setDeployEnv(e.target.value)} style={{ marginLeft: 8 }}>
            <Radio.Button value="dev">dev</Radio.Button>
            <Radio.Button value="staging">staging</Radio.Button>
            <Radio.Button value="prod">prod</Radio.Button>
          </Radio.Group>
        </div>
        <div>
          <label>镜像 Tag：</label>
          <Input value={imageTag} onChange={(e) => setImageTag(e.target.value)} style={{ width: 240, marginLeft: 8 }} />
        </div>
        <p style={{ marginTop: 16, color: '#888' }}>部署将通过 SSH 在目标服务器执行 docker compose pull + up</p>
      </Modal>
    </div>
  );
}
