'use client';
/**
 * S7 · useMetrics —— per-metric 缓存 + revalidation + AbortController 请求取消
 *
 * 目标：
 * - 相同 key 的调用共享模块级缓存，已加载且未过期的 Tab/指标直接复用，切换 Tab 不重刷。
 * - fetcher 每次调用注入 AbortSignal：切换 Tab / 参数变化触发重取时，取消上一未完成请求，
 *   避免「切换并发重算 5+ 接口」的请求风暴。
 * - force=true（对应手动刷新旁路 refresh=1）时跳过缓存读取，强制重取最新数据。
 * - 与后端趋势接口降采样配合，控制长窗口趋势的传输与渲染开销。
 *
 * deps 由调用方传入（须包含 key / force / 参数的派生值）；auto-poll 的 refreshKey、页码切换等
 * 变化会触发重查：命中未过期缓存则复用（快切 Tab 零额外请求），过期则重取。
 */
import { useEffect, useRef, useState, type DependencyList } from 'react';

export interface MetricSpec<D> {
  /** 唯一缓存键，如 quality_trend:2026-09-01:2026-09-10 */
  key: string;
  /** 取数函数，需接收 AbortSignal 实现请求取消；应返回业务数据（已解包 res.data.data） */
  fetcher: (signal: AbortSignal) => Promise<D>;
  /** 缓存有效期 ms，默认 30s（与看板 30s 自动轮询同频） */
  ttl?: number;
  /** 手动刷新旁路：true 时忽略缓存强制重取（对应后端 refresh=1） */
  force?: boolean;
}

interface CacheEntry { value: unknown; expiry: number; }

/** 模块级 per-metric 缓存：跨组件/跨 Tab 共享，规避重复热点取数 */
const cacheStore = new Map<string, CacheEntry>();

function readCache<D>(key: string): D | null {
  const e = cacheStore.get(key);
  if (!e) return null;
  if (e.expiry < Date.now()) {
    cacheStore.delete(key);
    return null;
  }
  return e.value as D;
}

function writeCache<D>(key: string, value: D, ttl = 30_000): void {
  cacheStore.set(key, { value, expiry: Date.now() + ttl });
}

export function useMetrics<D>(spec: MetricSpec<D>, deps: DependencyList = []) {
  // 通过 ref 持有最新 fetcher，避免每次渲染的闭包变化导致 effect 频繁重跑
  const fetcherRef = useRef(spec.fetcher);
  fetcherRef.current = spec.fetcher;
  const skipCacheRef = useRef(false);
  const abortRef = useRef<AbortController | null>(null);
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState<{ data: D | null; loading: boolean }>(() => {
    const hit = readCache<D>(spec.key);
    return hit && !spec.force ? { data: hit, loading: false } : { data: null, loading: true };
  });

  useEffect(() => {
    const key = spec.key;
    const skip = spec.force || skipCacheRef.current;
    skipCacheRef.current = false;
    const hit = readCache<D>(key);
    // 已加载且未过期 → 直接复用缓存，不重刷
    if (hit && !skip) {
      setState({ data: hit, loading: false });
      return;
    }
    // 取消上一未完成请求，避免切换并发风暴
    abortRef.current?.abort();
    const ctrl = new AbortController();
    abortRef.current = ctrl;
    setState((s) => ({ data: s.data, loading: true }));
    (async () => {
      try {
        const value = await fetcherRef.current(ctrl.signal);
        if (ctrl.signal.aborted) return;
        writeCache(key, value, spec.ttl);
        setState({ data: value, loading: false });
      } catch {
        if (ctrl.signal.aborted) return;
        setState({ data: null, loading: false });
      }
    })();
    return () => ctrl.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, revision]);

  return {
    data: state.data,
    loading: state.loading,
    /** 强制刷新（跳过缓存），对应手动刷新 refresh=1 旁路 */
    refresh: () => {
      skipCacheRef.current = true;
      setRevision((v) => v + 1);
    },
  };
}