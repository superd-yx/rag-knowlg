'use client';

import React from 'react';

export interface ProgressData {
  completed: number;
  total: number;
  doc_name: string;
  status: string; // "started" | "completed" | "all_done"
}

export interface ProgressCardProps {
  progress: ProgressData;
}

/**
 * 多文档处理进度卡片 — 「Clean Glass」白色玻璃拟态设计
 *
 * 设计语言：白底玻璃拟态 + 亮蓝渐变进度条 + 流光动画
 * - 白色半透明容器 + backdrop-blur 营造轻盈悬浮质感
 * - 亮蓝（#1677ff → #4096ff）渐变进度条，表面流光循环
 * - 呼吸光点指示当前处理文档
 * - SVG 环形旋转图标 + 等宽数字计数
 * - 与浅色主题页面风格一致
 */
export default function ProgressCard({ progress }: ProgressCardProps) {
  const { completed, total, doc_name, status } = progress;
  const percent = total > 0 ? Math.round((completed / total) * 100) : 0;
  const isProcessing = completed < total;
  const isStarting = status === 'started' && completed === 0;

  return (
    <>
      <div className="aurora-progress-card">
        <div className="aurora-header">
          <div className="aurora-status">
            {/* 旋转环形图标 */}
            <svg className="aurora-spinner" viewBox="0 0 24 24" width="15" height="15">
              <circle
                cx="12" cy="12" r="9"
                fill="none"
                stroke="rgba(148, 163, 184, 0.25)"
                strokeWidth="2.5"
              />
              <circle
                cx="12" cy="12" r="9"
                fill="none"
                stroke="url(#aurora-grad-light)"
                strokeWidth="2.5"
                strokeLinecap="round"
                strokeDasharray="42 100"
              />
              <defs>
                <linearGradient id="aurora-grad-light" x1="0%" y1="0%" x2="100%" y2="100%">
                  <stop offset="0%" stopColor="#1677ff" />
                  <stop offset="50%" stopColor="#4096ff" />
                  <stop offset="100%" stopColor="#69B1FF" />
                </linearGradient>
              </defs>
            </svg>
            <span className="aurora-status-text">
              {isStarting ? '准备处理' : isProcessing ? '正在处理文档' : '整理输出中'}
            </span>
          </div>
          <div className="aurora-counter">
            <span className="aurora-num aurora-num-done">{completed}</span>
            <span className="aurora-num-sep">/</span>
            <span className="aurora-num aurora-num-total">{total}</span>
          </div>
        </div>

        {/* 极光进度条 */}
        <div className="aurora-track">
          <div
            className="aurora-fill"
            style={{ width: `${percent}%` }}
          >
            <div className="aurora-shimmer" />
          </div>
        </div>

        {/* 当前文档名 */}
        <div className="aurora-doc-row">
          <span className={`aurora-pulse-dot ${isProcessing ? 'active' : ''}`} />
          <span className="aurora-doc-label">
            {isProcessing
              ? (doc_name || '...')
              : isStarting
                ? '即将开始'
                : '即将完成'}
          </span>
          <span className="aurora-percent">{percent}%</span>
        </div>
      </div>

      <style jsx>{`
        .aurora-progress-card {
          position: relative;
          margin-bottom: 10px;
          padding: 13px 15px 12px;
          /* 白色玻璃拟态：半透明白 + backdrop-blur */
          background: linear-gradient(135deg, rgba(255, 255, 255, 0.92), rgba(248, 250, 252, 0.92));
          border: 1px solid rgba(22, 119, 255, 0.18);
          border-radius: 12px;
          box-shadow:
            0 4px 16px rgba(15, 23, 42, 0.06),
            0 1px 3px rgba(15, 23, 42, 0.04),
            inset 0 1px 0 rgba(255, 255, 255, 0.8);
          backdrop-filter: blur(14px) saturate(140%);
          -webkit-backdrop-filter: blur(14px) saturate(140%);
          overflow: hidden;
          animation: aurora-enter 0.42s cubic-bezier(0.16, 1, 0.3, 1);
        }

        /* 顶部细微光带装饰 */
        .aurora-progress-card::before {
          content: '';
          position: absolute;
          top: 0; left: 0; right: 0;
          height: 1px;
          background: linear-gradient(90deg,
            transparent 0%,
            rgba(22, 119, 255, 0.5) 25%,
            rgba(64, 150, 255, 0.6) 50%,
            rgba(105, 177, 255, 0.5) 75%,
            transparent 100%);
          opacity: 0.8;
        }

        @keyframes aurora-enter {
          from {
            opacity: 0;
            transform: translateY(-6px) scale(0.98);
          }
          to {
            opacity: 1;
            transform: translateY(0) scale(1);
          }
        }

        .aurora-header {
          display: flex;
          align-items: center;
          justify-content: space-between;
          margin-bottom: 10px;
        }

        .aurora-status {
          display: flex;
          align-items: center;
          gap: 8px;
        }

        .aurora-spinner {
          animation: aurora-spin 1.4s linear infinite;
        }

        @keyframes aurora-spin {
          to { transform: rotate(360deg); }
        }

        .aurora-status-text {
          font-size: 12.5px;
          font-weight: 500;
          color: #334155;
          letter-spacing: 0.2px;
        }

        .aurora-counter {
          font-variant-numeric: tabular-nums;
          font-feature-settings: 'tnum';
          line-height: 1;
        }

        .aurora-num {
          font-size: 14px;
          font-weight: 600;
          letter-spacing: 0.5px;
        }

        .aurora-num-done {
          color: #1677ff;
          text-shadow: 0 0 12px rgba(22, 119, 255, 0.35);
        }

        .aurora-num-sep {
          color: rgba(100, 116, 139, 0.5);
          margin: 0 2px;
          font-size: 13px;
          font-weight: 400;
        }

        .aurora-num-total {
          color: rgba(71, 85, 105, 0.7);
          font-size: 13px;
        }

        /* 进度条轨道 — 浅灰底 */
        .aurora-track {
          position: relative;
          height: 5px;
          background: rgba(15, 23, 42, 0.06);
          border-radius: 999px;
          overflow: hidden;
          box-shadow: inset 0 1px 2px rgba(15, 23, 42, 0.06);
        }

        /* 进度条填充 — 亮蓝渐变 */
        .aurora-fill {
          position: relative;
          height: 100%;
          background: linear-gradient(90deg,
            #1677ff 0%,
            #4096ff 50%,
            #69B1FF 100%);
          border-radius: 999px;
          box-shadow:
            0 0 10px rgba(22, 119, 255, 0.4),
            0 0 3px rgba(64, 150, 255, 0.3);
          transition: width 0.5s cubic-bezier(0.4, 0, 0.2, 1);
          overflow: hidden;
        }

        /* 流光动画 */
        .aurora-shimmer {
          position: absolute;
          top: 0; left: 0; bottom: 0;
          width: 40%;
          background: linear-gradient(90deg,
            transparent 0%,
            rgba(255, 255, 255, 0.0) 20%,
            rgba(255, 255, 255, 0.6) 50%,
            rgba(255, 255, 255, 0.0) 80%,
            transparent 100%);
          animation: aurora-shimmer 1.8s ease-in-out infinite;
        }

        @keyframes aurora-shimmer {
          0% { transform: translateX(-100%); }
          100% { transform: translateX(250%); }
        }

        /* 文档名行 */
        .aurora-doc-row {
          display: flex;
          align-items: center;
          gap: 7px;
          margin-top: 9px;
        }

        .aurora-pulse-dot {
          width: 6px;
          height: 6px;
          border-radius: 50%;
          background: rgba(148, 163, 184, 0.5);
          flex-shrink: 0;
        }

        .aurora-pulse-dot.active {
          background: #1677ff;
          box-shadow: 0 0 0 0 rgba(22, 119, 255, 0.6);
          animation: aurora-pulse 1.6s ease-in-out infinite;
        }

        @keyframes aurora-pulse {
          0%, 100% {
            box-shadow: 0 0 0 0 rgba(22, 119, 255, 0.5);
            transform: scale(1);
          }
          50% {
            box-shadow: 0 0 0 5px rgba(22, 119, 255, 0);
            transform: scale(1.15);
          }
        }

        .aurora-doc-label {
          flex: 1;
          font-size: 11.5px;
          color: #475569;
          letter-spacing: 0.1px;
          overflow: hidden;
          text-overflow: ellipsis;
          white-space: nowrap;
          font-variant-numeric: tabular-nums;
        }

        .aurora-percent {
          font-size: 11px;
          font-weight: 600;
          color: #1677ff;
          font-variant-numeric: tabular-nums;
          letter-spacing: 0.3px;
        }

        /* ===== 深色模式适配（[data-theme="dark"] 时覆盖浅色玻璃态） ===== */
        :global([data-theme="dark"]) .aurora-progress-card {
          background: linear-gradient(135deg, rgba(38, 38, 54, 0.92), rgba(30, 30, 44, 0.92));
          border: 1px solid rgba(92, 111, 168, 0.4);
          box-shadow:
            0 4px 16px rgba(0, 0, 0, 0.4),
            0 1px 3px rgba(0, 0, 0, 0.35),
            inset 0 1px 0 rgba(255, 255, 255, 0.06);
        }
        :global([data-theme="dark"]) .aurora-status-text,
        :global([data-theme="dark"]) .aurora-doc-label {
          color: #E8E8F0;
        }
        :global([data-theme="dark"]) .aurora-num-sep {
          color: rgba(166, 166, 184, 0.5);
        }
        :global([data-theme="dark"]) .aurora-num-total {
          color: rgba(166, 166, 184, 0.7);
        }
        :global([data-theme="dark"]) .aurora-track {
          background: rgba(255, 255, 255, 0.08);
          box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.4);
        }
      `}</style>
    </>
  );
}
