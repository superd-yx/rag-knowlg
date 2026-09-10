'use client';
import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  Card, Table, Button, Space, message, Tag, Modal, Typography, Switch, Select,
  TimePicker, InputNumber, Progress, Tooltip, Row, Col, Alert, Empty,
} from 'antd';
import {
  SaveOutlined, ReloadOutlined, CloudUploadOutlined, SettingOutlined,
  ClockCircleOutlined, DatabaseOutlined, RollbackOutlined, DownloadOutlined,
} from '@ant-design/icons';
import dayjs from 'dayjs';
import { opsApi } from '@/services/api';
import { useAuthStore } from '@/stores';
import { fmtDateTime } from '@/lib/time';

const { Text } = Typography;

const FREQUENCY_OPTIONS = [
  { label: '每日', value: 'daily' },
  { label: '每周', value: 'weekly' },
  { label: '每月', value: 'monthly' },
];

const WEEKDAY_OPTIONS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'].map((label, i) => ({
  label, value: i,
}));

const MONTH_DAY_OPTIONS = Array.from({ length: 31 }, (_, i) => ({
  label: `${i + 1} 日`, value: i + 1,
}));

const STATUS_META: Record<string, { color: string; label: string }> = {
  pending: { color: 'default', label: '等待中' },
  running: { color: 'processing', label: '备份中' },
  success: { color: 'success', label: '成功' },
  failed: { color: 'error', label: '失败' },
};

function formatScope(scope: any): string {
  if (!scope || scope === 'full') return '全库';
  const tables = Array.isArray(scope) ? scope : [scope];
  if (tables.length === 1) return tables[0];
  return `${tables.length} 张表`;
}

function formatDuration(ms: number): string {
  if (!ms) return '-';
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} 秒`;
  const m = Math.floor(s / 60);
  const rs = Math.round(s % 60);
  return `${m} 分 ${rs} 秒`;
}

// 字节数 → {value, unit}（GB/MB，2 位小数）
function splitSize(bytes: number): { value: string; unit: string } {
  if (!bytes || bytes <= 0) return { value: '0', unit: 'B' };
  const mb = bytes / 1024 / 1024;
  if (mb >= 1024) return { value: (mb / 1024).toFixed(2), unit: 'GB' };
  return { value: mb.toFixed(2), unit: 'MB' };
}

export default function BackupPage() {
  // 配置保存仅 admin / super_admin 可用（与后端写端点权限一致）
  const authUser = useAuthStore((s) => s.user);
  const isAdmin = authUser?.role === 'super_admin' || authUser?.role === 'admin';
  const [backups, setBackups] = useState<any[]>([]);
  const [stats, setStats] = useState<any>(null);
  const [loading, setLoading] = useState(false);
  const [config, setConfig] = useState<any>(null);
  const [tables, setTables] = useState<string[]>([]);
  const [saving, setSaving] = useState(false);
  const [triggering, setTriggering] = useState(false);
  const [modalOpen, setModalOpen] = useState(false);
  const [manualScope, setManualScope] = useState<any>('full');
  const [manualTables, setManualTables] = useState<string[]>([]);
  const [manualBackupType, setManualBackupType] = useState<string>('sql');
  const [manualIncludeMinio, setManualIncludeMinio] = useState(false);
  const [cfgScope, setCfgScope] = useState<any>('full');
  const [cfgTables, setCfgTables] = useState<string[]>([]);
  const [restoreRecord, setRestoreRecord] = useState<any>(null);
  const [restoreTargets, setRestoreTargets] = useState<string[]>(['postgres']);
  const [restoreRebuild, setRestoreRebuild] = useState<string[]>([]);
  const [restoring, setRestoring] = useState(false);
  const pollingRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const hasActive = useCallback(
    () => backups.some((b: any) => b.status === 'running' || b.status === 'pending'),
    [backups],
  );

  const loadBackups = useCallback(async () => {
    try {
      const res = await opsApi.getBackups();
      const data = res.data?.data || res.data || {};
      setBackups(data.items || []);
      if (data.stats) setStats(data.stats);
      if (data.config) {
        const c = data.config;
        const time = `${String(c.hour ?? 2).padStart(2, '0')}:${String(c.minute ?? 0).padStart(2, '0')}`;
        setConfig({ ...c, time });
        setCfgScope(c.scope === 'full' ? 'full' : 'custom');
        setCfgTables(Array.isArray(c.scope) ? c.scope : []);
      }
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '加载备份列表失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadBackups();
    opsApi.getBackupTables().then((res: any) => {
      const d = res.data?.data || {};
      setTables(d.tables || []);
    }).catch(() => {});
  }, [loadBackups]);

  // 有进行中任务时轮询进度
  useEffect(() => {
    if (hasActive()) {
      if (!pollingRef.current) {
        pollingRef.current = setInterval(() => {
          loadBackups().catch(() => {});
        }, 2000);
      }
    } else if (pollingRef.current) {
      clearInterval(pollingRef.current);
      pollingRef.current = null;
    }
    return () => {
      if (pollingRef.current) {
        clearInterval(pollingRef.current);
        pollingRef.current = null;
      }
    };
  }, [hasActive, loadBackups]);

  const handleTriggerBackup = async () => {
    setTriggering(true);
    try {
      const scope = manualScope === 'custom' ? manualTables : 'full';
      if (manualScope === 'custom' && manualTables.length === 0) {
        message.warning('请选择要备份的数据表');
        return;
      }
      await opsApi.triggerBackup({
        scope,
        backup_type: manualBackupType,
        include_minio: manualIncludeMinio,
      });
      message.success('备份任务已触发');
      setModalOpen(false);
      setManualTables([]);
      setManualBackupType('sql');
      setManualIncludeMinio(false);
      loadBackups();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '触发备份失败');
    } finally {
      setTriggering(false);
    }
  };

  const handleRestore = async () => {
    if (!restoreRecord) return;
    setRestoring(true);
    try {
      await opsApi.restoreBackup(restoreRecord.id, {
        targets: restoreTargets,
        rebuild: restoreRebuild,
      });
      message.success('恢复任务已派发，恢复完成后请刷新页面查看结果');
      setRestoreRecord(null);
      setRestoreTargets(['postgres']);
      setRestoreRebuild([]);
      loadBackups();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '发起恢复失败');
    } finally {
      setRestoring(false);
    }
  };

  const handleDownload = async (record: any) => {
    try {
      const res = await opsApi.downloadBackup(record.id);
      const blob = res.data instanceof Blob ? res.data : new Blob([res.data]);
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = record.file_name || `backup-${record.id}.sql`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.URL.revokeObjectURL(url);
      message.success('备份文件已开始下载');
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '下载失败');
    }
  };

  const handleSaveConfig = async () => {
    if (!config) return;
    setSaving(true);
    try {
      const scope = cfgScope === 'custom' ? cfgTables : 'full';
      if (cfgScope === 'custom' && cfgTables.length === 0) {
        message.warning('请选择要备份的数据表');
        return;
      }
      const t = dayjs(config.time);
      await opsApi.updateBackupConfig({
        enabled: config.enabled,
        frequency: config.frequency,
        hour: t.hour(),
        minute: t.minute(),
        weekday: config.weekday ?? 0,
        day_of_month: config.day_of_month ?? 1,
        scope,
        backup_type: config.backup_type ?? 'sql',
        include_minio: config.include_minio ?? false,
        auto_cleanup: config.auto_cleanup !== false,
        retention: config.retention ?? 10,
      });
      message.success('定时备份配置已保存');
      loadBackups();
    } catch (err: any) {
      message.error(err?.response?.data?.detail || '保存配置失败');
    } finally {
      setSaving(false);
    }
  };

  const columns = [
    {
      title: '类型',
      dataIndex: 'type',
      key: 'type',
      width: 90,
      render: (_: any, record: any) => {
        const t = record.type ?? (record.scope === 'full' ? 'full' : 'incremental');
        return t === 'full'
          ? <span className="tag-pill primary">全量</span>
          : <span className="tag-pill default">增量</span>;
      },
    },
    {
      title: '备份范围',
      dataIndex: 'scope',
      key: 'scope',
      width: 130,
      render: (v: any) => (
        <Tooltip title={Array.isArray(v) ? v.join(', ') : undefined}>
          <Space><DatabaseOutlined />{formatScope(v)}</Space>
        </Tooltip>
      ),
    },
    {
      title: '备份类型',
      dataIndex: 'backup_type',
      key: 'backup_type',
      width: 110,
      render: (v: string) =>
        v === 'custom' ? <Tag color="#B7791F">压缩快照</Tag> : <Tag color="#2D6A4F">SQL 普通</Tag>,
    },
    {
      title: '状态 / 进度',
      dataIndex: 'status',
      key: 'status',
      width: 170,
      render: (_: string, record: any) => {
        const meta = STATUS_META[record.status] || STATUS_META.pending;
        const pillCls: Record<string, string> = {
          success: 'success', failed: 'error', running: 'info', pending: 'muted',
        };
        if (record.status === 'running') {
          return (
            <div style={{ width: 150 }}>
              <span className="pill-status info">备份中</span>
              <Progress percent={record.progress || 0} size="small" status="active" strokeColor="#1677ff" style={{ marginTop: 4 }} />
            </div>
          );
        }
        return (
          <Space>
            <span className={`pill-status ${pillCls[record.status] || 'muted'}`}>{meta.label}</span>
            {record.status === 'success' && <Text type="secondary" style={{ fontSize: 12 }}>{record.progress}%</Text>}
          </Space>
        );
      },
    },
    {
      title: '备份文件',
      dataIndex: 'file_name',
      key: 'file_name',
      width: 250,
      ellipsis: true,
      render: (v: string) =>
        v ? (
          <Tooltip title={v}>
            <Text code style={{ fontSize: 12 }}>{v}</Text>
          </Tooltip>
        ) : (
          <Text type="secondary">-</Text>
        ),
    },
    {
      title: '大小',
      dataIndex: 'size_display',
      key: 'size_display',
      width: 100,
      render: (v: string) => (v && v !== '0 B' ? v : '-'),
    },
    {
      title: 'MinIO 备份',
      dataIndex: 'minio_file_name',
      key: 'minio_file_name',
      width: 220,
      ellipsis: true,
      render: (v: string, record: any) =>
        v ? (
          <Tooltip title={`${v}（${record.minio_size_display || '-'}）`}>
            <Text code style={{ fontSize: 12 }}>{v}</Text>
          </Tooltip>
        ) : (
          <Text type="secondary" style={{ fontSize: 12 }}>-</Text>
        ),
    },
    {
      title: '完成耗时',
      dataIndex: 'duration_ms',
      key: 'duration_ms',
      width: 110,
      render: (v: number, record: any) =>
        record.status === 'running' ? (
          <Text type="secondary" style={{ fontSize: 12 }}>进行中...</Text>
        ) : formatDuration(v),
    },
    {
      title: '创建时间（北京时间）',
      dataIndex: 'created_at',
      key: 'created_at',
      width: 180,
      render: (v: string) => fmtDateTime(v),
    },
    {
      title: '操作',
      key: 'action',
      width: 130,
      fixed: 'right' as const,
      render: (_: any, record: any) =>
        record.status === 'success' ? (
          <Space size={0}>
            <Button
              size="small"
              type="link"
              icon={<RollbackOutlined />}
              disabled={hasActive()}
              onClick={() => {
                setRestoreRecord(record);
                setRestoreTargets(Array.isArray(record.storage) && record.storage.includes('minio')
                  ? ['postgres', 'minio']
                  : ['postgres']);
                setRestoreRebuild([]);
              }}
            >
              恢复
            </Button>
            <Button
              size="small"
              type="link"
              className="btn-text"
              icon={<DownloadOutlined />}
              onClick={() => handleDownload(record)}
            >
              下载
            </Button>
          </Space>
        ) : null,
    },
  ];

  // 顶部统计（优先后端全量 stats，缺失时从已加载备份计算）
  const successCount = stats?.success ?? backups.filter((b) => b.status === 'success').length;
  const failedCount = stats?.failed ?? backups.filter((b) => b.status === 'failed').length;
  const totalBytes = stats?.total_size_bytes ?? backups.reduce((s, b) => s + (Number(b.file_size) || 0), 0);
  const sizeSplit = splitSize(totalBytes);

  return (
    <div>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 16 }}>
        <h1 style={{ fontSize: 20, fontWeight: 600, margin: 0 }}>
          <SaveOutlined style={{ marginRight: 8 }} />
          备份管理
        </h1>
        <Space>
          <Button icon={<ReloadOutlined />} onClick={loadBackups} loading={loading}>
            刷新
          </Button>
          <Button
            type="primary"
            icon={<CloudUploadOutlined />}
            onClick={() => setModalOpen(true)}
            disabled={hasActive()}
          >
            手动备份
          </Button>
        </Space>
      </div>

      {/* 顶部统计（对齐设计稿 .stat-row） */}
      <div className="stat-row" style={{ marginBottom: 16 }}>
        <div className="stat-card-block">
          <div className="stat-block-label">备份总数</div>
          <div className="stat-block-value">{stats?.total ?? backups.length}</div>
          <div className="stat-block-sub">备份记录数</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot ok sm" />成功</div>
          <div className="stat-block-value" style={{ color: 'var(--status-success)' }}>{successCount}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label"><span className="status-dot error sm" />失败</div>
          <div className="stat-block-value" style={{ color: 'var(--status-error)' }}>{failedCount}</div>
        </div>
        <div className="stat-card-block">
          <div className="stat-block-label">总大小</div>
          <div className="stat-block-value">{sizeSplit.value}</div>
          <div className="stat-block-sub">{sizeSplit.unit}</div>
        </div>
      </div>

      {hasActive() && (
        <Alert
          type="info"
          showIcon
          style={{ marginBottom: 16 }}
          message="有备份任务正在执行，页面将自动刷新进度。备份期间不能同时发起手动备份。"
        />
      )}

      {/* 定时备份配置 */}
      <Card
        style={{ borderRadius: 12, marginBottom: 16 }}
        title={<Space><SettingOutlined />定时备份配置</Space>}
        extra={
          <Space>
            <Switch
              checked={config?.enabled}
              onChange={(v) => setConfig((c: any) => ({ ...c, enabled: v }))}
              checkedChildren="已启用"
              unCheckedChildren="已停用"
            />
            <Button type="primary" size="small" icon={<SaveOutlined />} loading={saving} onClick={handleSaveConfig} disabled={!isAdmin}>
              保存配置
            </Button>
          </Space>
        }
      >
        {!config ? (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="加载配置中..." />
        ) : (
          <Row gutter={24}>
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">备份频率</Text></div>
              <Select
                style={{ width: '100%' }}
                value={config.frequency}
                options={FREQUENCY_OPTIONS}
                onChange={(v) => setConfig((c: any) => ({ ...c, frequency: v }))}
              />
            </Col>
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">备份时间</Text></div>
              <TimePicker
                style={{ width: '100%' }}
                value={config.time ? dayjs(config.time, 'HH:mm') : dayjs('02:00', 'HH:mm')}
                format="HH:mm"
                minuteStep={5}
                onChange={(v) => setConfig((c: any) => ({ ...c, time: v ? v.format('HH:mm') : '02:00' }))}
              />
            </Col>
            {config.frequency === 'weekly' && (
              <Col span={6}>
                <div style={{ marginBottom: 6 }}><Text type="secondary">选择星期</Text></div>
                <Select
                  style={{ width: '100%' }}
                  value={config.weekday ?? 0}
                  options={WEEKDAY_OPTIONS}
                  onChange={(v) => setConfig((c: any) => ({ ...c, weekday: v }))}
                />
              </Col>
            )}
            {config.frequency === 'monthly' && (
              <Col span={6}>
                <div style={{ marginBottom: 6 }}><Text type="secondary">选择日期</Text></div>
                <Select
                  style={{ width: '100%' }}
                  value={config.day_of_month ?? 1}
                  options={MONTH_DAY_OPTIONS}
                  onChange={(v) => setConfig((c: any) => ({ ...c, day_of_month: v }))}
                />
              </Col>
            )}
            <Col span={config.frequency === 'daily' ? 6 : 12}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">备份范围</Text></div>
              <Select
                style={{ width: '100%' }}
                value={cfgScope}
                options={[
                  { label: '全库备份', value: 'full' },
                  { label: '指定数据表', value: 'custom' },
                ]}
                onChange={(v) => setCfgScope(v)}
              />
            </Col>
            {cfgScope === 'custom' && (
              <Col span={config.frequency === 'daily' ? 6 : 12}>
                <div style={{ marginBottom: 6 }}><Text type="secondary">选择数据表</Text></div>
                <Select
                  mode="multiple"
                  style={{ width: '100%' }}
                  placeholder="选择要备份的表"
                  value={cfgTables}
                  options={tables.map((t) => ({ label: t, value: t }))}
                  onChange={(v) => setCfgTables(v)}
                  maxTagCount="responsive"
                />
              </Col>
            )}
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">备份类型</Text></div>
              <Select
                style={{ width: '100%' }}
                value={config.backup_type ?? 'sql'}
                options={[
                  { label: 'SQL 普通（psql 恢复）', value: 'sql' },
                  { label: '压缩快照（pg_restore 恢复）', value: 'custom' },
                ]}
                onChange={(v) => setConfig((c: any) => ({ ...c, backup_type: v }))}
              />
            </Col>
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">同时备份 MinIO 对象存储</Text></div>
              <Switch
                checked={config.include_minio ?? false}
                onChange={(v) => setConfig((c: any) => ({ ...c, include_minio: v }))}
                checkedChildren="包含"
                unCheckedChildren="不包含"
              />
            </Col>
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">过期自动删除</Text></div>
              <Switch
                checked={config.auto_cleanup ?? true}
                onChange={(v) => setConfig((c: any) => ({ ...c, auto_cleanup: v }))}
                checkedChildren="开启"
                unCheckedChildren="关闭"
              />
            </Col>
            <Col span={6}>
              <div style={{ marginBottom: 6 }}><Text type="secondary">保留最近份数（最多 10 份）</Text></div>
              <InputNumber
                style={{ width: '100%' }}
                min={1}
                max={10}
                value={config.retention ?? 10}
                onChange={(v) => setConfig((c: any) => ({ ...c, retention: v ?? 10 }))}
              />
            </Col>
            <Col span={24} style={{ marginTop: 12 }}>
              <Text type="secondary" style={{ fontSize: 12 }}>
                <ClockCircleOutlined style={{ marginRight: 4 }} />
                {config.enabled
                  ? `已启用：${FREQUENCY_OPTIONS.find((o) => o.value === config.frequency)?.label || '每日'} ${config.time || '02:00'} 自动备份${config.frequency === 'weekly' ? `（${WEEKDAY_OPTIONS.find((o) => o.value === config.weekday)?.label}）` : ''}${config.frequency === 'monthly' ? `（${config.day_of_month ?? 1} 日）` : ''}，范围：${cfgScope === 'custom' ? `自定义 ${cfgTables.length} 张表` : '全库'}，类型：${config.backup_type === 'custom' ? '压缩快照' : 'SQL 普通'}${config.include_minio ? '，含 MinIO 对象存储' : ''}${config.auto_cleanup === false ? '' : `，过期备份自动删除，仅保留最近 ${config.retention ?? 10} 份`}`
                  : '定时备份已停用，可在页面配置时间、周期频率、备份范围、备份类型与自动清理策略后启用'}
              </Text>
            </Col>
          </Row>
        )}
      </Card>

      {/* 备份记录 */}
      <Card
        style={{ borderRadius: 12 }}
        title={
          <Space>
            <DatabaseOutlined />
            备份记录
            <Text type="secondary" style={{ fontSize: 12, fontWeight: 400 }}>共 {backups.length} 条</Text>
          </Space>
        }
      >
        <Table
          columns={columns}
          dataSource={backups}
          rowKey={(r) => r.id || r.file_name}
          loading={loading}
          size="small"
          pagination={{ pageSize: 10, showSizeChanger: true, showQuickJumper: true, showTotal: (total, range) => `共 ${total} 条，第 ${Math.ceil(range[1]/10)}/${Math.ceil(total/10)} 页`, pageSizeOptions: ['10', '20', '50'] }}
          locale={{ emptyText: '暂无备份记录，点击"手动备份"创建第一个备份' }}
        />
      </Card>

      {/* 手动备份范围选择 */}
      <Modal
        title="发起手动备份"
        open={modalOpen}
        onOk={handleTriggerBackup}
        onCancel={() => { setModalOpen(false); setManualTables([]); }}
        confirmLoading={triggering}
        okText="开始备份"
        destroyOnClose
      >
        <div style={{ marginBottom: 8 }}>请选择本次备份的范围：</div>
        <Select
          style={{ width: '100%', marginBottom: 12 }}
          value={manualScope}
          options={[
            { label: '全库备份（所有数据表）', value: 'full' },
            { label: '指定数据表', value: 'custom' },
          ]}
          onChange={(v) => setManualScope(v)}
        />
        {manualScope === 'custom' && (
          <Select
            mode="multiple"
            style={{ width: '100%', marginBottom: 12 }}
            placeholder="选择要备份的数据表"
            value={manualTables}
            options={tables.map((t) => ({ label: t, value: t }))}
            onChange={(v) => setManualTables(v)}
            maxTagCount="responsive"
          />
        )}
        <div style={{ marginBottom: 8 }}>备份类型：</div>
        <Select
          style={{ width: '100%', marginBottom: 12 }}
          value={manualBackupType}
          options={[
            { label: 'SQL 普通（psql 恢复）', value: 'sql' },
            { label: '压缩快照（pg_restore 恢复，适合大数据量）', value: 'custom' },
          ]}
          onChange={(v) => setManualBackupType(v)}
        />
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
          <Text type="secondary">同时备份 MinIO 对象存储（图片/文档附件等）</Text>
          <Switch
            checked={manualIncludeMinio}
            onChange={(v) => setManualIncludeMinio(v)}
            checkedChildren="包含"
            unCheckedChildren="不包含"
          />
        </div>
      </Modal>

      {/* 恢复备份弹窗 */}
      <Modal
        title="从备份恢复"
        open={!!restoreRecord}
        onOk={handleRestore}
        onCancel={() => setRestoreRecord(null)}
        confirmLoading={restoring}
        okText="开始恢复"
        okButtonProps={{ danger: true }}
        destroyOnClose
      >
        {restoreRecord && (
          <div>
            <Alert
              type="warning"
              showIcon
              style={{ marginBottom: 12 }}
              message="恢复操作将覆盖目标存储中的现有数据，请谨慎操作！"
            />
            <div style={{ marginBottom: 4 }}>
              <Text type="secondary">备份文件：</Text>
              <Text code style={{ fontSize: 12 }}>{restoreRecord.file_name || '-'}</Text>
              {restoreRecord.minio_file_name && (
                <>
                  <br />
                  <Text type="secondary">MinIO 文件：</Text>
                  <Text code style={{ fontSize: 12 }}>{restoreRecord.minio_file_name}</Text>
                </>
              )}
            </div>
            <div style={{ marginBottom: 8, marginTop: 8 }}>恢复目标存储：</div>
            <Select
              mode="multiple"
              style={{ width: '100%', marginBottom: 12 }}
              value={restoreTargets}
              options={[
                { label: 'PostgreSQL 数据库', value: 'postgres', disabled: !restoreRecord.file_name },
                { label: 'MinIO 对象存储', value: 'minio', disabled: !restoreRecord.minio_file_name },
              ]}
              onChange={(v) => setRestoreTargets(v)}
              maxTagCount="responsive"
            />
            <div style={{ marginBottom: 8 }}>恢复后重建派生数据（可选）：</div>
            <Select
              mode="multiple"
              style={{ width: '100%' }}
              placeholder="选择需要重建的派生数据"
              value={restoreRebuild}
              options={[
                { label: 'Milvus / Elasticsearch 向量索引', value: 'embeddings' },
                { label: 'Neo4j 知识图谱（全量重建）', value: 'graph' },
              ]}
              onChange={(v) => setRestoreRebuild(v)}
              maxTagCount="responsive"
            />
          </div>
        )}
      </Modal>
    </div>
  );
}
