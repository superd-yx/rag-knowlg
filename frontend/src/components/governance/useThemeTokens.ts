'use client';

import { useEffect, useState } from 'react';

/**
 * 设计 token 运行时解析（供图表库等无法直接使用 CSS 变量的场景）。
 * 仅从 globals.css 的 :root / [data-theme="dark"] 读取，不新增字面量色值。
 */
export interface ThemeTokens {
  brand: string;
  brandHover: string;
  teal: string;
  gold: string;
  success: string;
  warning: string;
  error: string;
  info: string;
  border: string;
  borderStrong: string;
  textPrimary: string;
  textSecondary: string;
}

const EMPTY: ThemeTokens = {
  brand: '', brandHover: '', teal: '', gold: '', success: '', warning: '',
  error: '', info: '', border: '', borderStrong: '', textPrimary: '', textSecondary: '',
};

function resolve(): ThemeTokens {
  if (typeof window === 'undefined') return EMPTY;
  const cs = getComputedStyle(document.documentElement);
  const v = (name: string) => cs.getPropertyValue(name).trim();
  return {
    brand: v('--accent-primary'),
    brandHover: v('--accent-primary-hover'),
    teal: v('--accent-teal'),
    gold: v('--accent-gold'),
    success: v('--status-success'),
    warning: v('--status-warning'),
    error: v('--status-error'),
    info: v('--status-info'),
    border: v('--border-default'),
    borderStrong: v('--border-strong'),
    textPrimary: v('--text-primary'),
    textSecondary: v('--text-secondary'),
  };
}

export function useThemeTokens(): ThemeTokens {
  const [tokens, setTokens] = useState<ThemeTokens>(EMPTY);
  useEffect(() => {
    setTokens(resolve());
    // 主题切换（data-theme 变化）时重新解析，确保图表配色跟随暗色模式
    const observer = new MutationObserver(() => setTokens(resolve()));
    observer.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });
    return () => observer.disconnect();
  }, []);
  return tokens;
}
