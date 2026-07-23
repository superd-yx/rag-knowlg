'use client';
import React from 'react';
import { Handle, Position } from 'reactflow';
import { Tooltip, Tag } from 'antd';
import { WarningOutlined } from '@ant-design/icons';
import type { ChatTraceNode } from '@/types';

export interface TraceNodeData {
  node: ChatTraceNode;
  onDiagnose?: (nodeName: string) => void;
}

const STATUS_COLOR: Record<string, string> = {
  success: '#52c41a', // green
  failed: '#ff4d4f', // red
  skipped: '#bfbfbf', // gray
};

const STATUS_LABEL: Record<string, string> = {
  success: '成功',
  failed: '失败',
  skipped: '跳过',
};

/**
 * reactflow 自定义节点：展示对话链路单节点状态
 * 顶部圆形状态点（success=绿 / failed=红 / skipped=灰）
 * 节点标签（中文）+ 耗时（如 120ms）
 * 失败节点显示警告图标，hover 显示 error_message
 * 失败节点可点击触发 AI 诊断（onDiagnose 回调）
 */
export default function TraceNode({ data }: { data: TraceNodeData }) {
  const { node, onDiagnose } = data;
  const color = STATUS_COLOR[node.status] || '#bfbfbf';
  const isFailed = node.status === 'failed';

  return (
    <div
      style={{
        width: 180,
        padding: '10px 12px',
        borderRadius: 8,
        border: `2px solid ${color}`,
        background: isFailed ? '#fff1f0' : '#fafafa',
        boxShadow: isFailed ? '0 2px 8px rgba(255,77,79,0.25)' : '0 1px 4px rgba(0,0,0,0.08)',
        position: 'relative',
        cursor: isFailed && onDiagnose ? 'pointer' : 'default',
        transition: 'all 0.2s',
      }}
      onClick={() => {
        if (isFailed && onDiagnose) onDiagnose(node.node_name);
      }}
    >
      <Handle
        type="target"
        position={Position.Left}
        style={{ background: '#555', width: 8, height: 8 }}
      />

      {/* 顶部状态点 */}
      <div style={{ display: 'flex', alignItems: 'center', marginBottom: 6 }}>
        <span
          style={{
            display: 'inline-block',
            width: 10,
            height: 10,
            borderRadius: '50%',
            background: color,
            marginRight: 8,
            boxShadow: isFailed ? '0 0 6px rgba(255,77,79,0.6)' : 'none',
          }}
        />
        <span style={{ fontSize: 12, color: '#888' }}>#{node.node_order}</span>
        {isFailed && (
          <WarningOutlined style={{ color: '#ff4d4f', marginLeft: 'auto' }} />
        )}
      </div>

      {/* 节点标签 */}
      <div style={{ fontSize: 14, fontWeight: 500, color: '#333', marginBottom: 4 }}>
        {node.node_label}
      </div>

      {/* 耗时 + 状态标签 */}
      <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
        <Tag
          color={node.status === 'success' ? 'success' : node.status === 'failed' ? 'error' : 'default'}
          style={{ marginRight: 0, fontSize: 11 }}
        >
          {STATUS_LABEL[node.status] || node.status}
        </Tag>
        {node.duration_ms != null && (
          <span style={{ fontSize: 12, color: '#666' }}>{node.duration_ms}ms</span>
        )}
      </div>

      {/* 失败节点：hover 显示 error_message */}
      {isFailed && node.error_message && (
        <Tooltip
          title={<div style={{ maxWidth: 320, whiteSpace: 'pre-wrap' }}>{node.error_message}</div>}
          placement="top"
        >
          <div
            style={{
              marginTop: 6,
              fontSize: 11,
              color: '#ff4d4f',
              overflow: 'hidden',
              textOverflow: 'ellipsis',
              whiteSpace: 'nowrap',
            }}
          >
            {node.error_message}
          </div>
        </Tooltip>
      )}

      {isFailed && onDiagnose && (
        <div style={{ marginTop: 4, fontSize: 11, color: '#1677ff' }}>点击 AI 诊断 →</div>
      )}

      <Handle
        type="source"
        position={Position.Right}
        style={{ background: '#555', width: 8, height: 8 }}
      />
    </div>
  );
}
