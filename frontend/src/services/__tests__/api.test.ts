import { afterEach, describe, expect, it, vi, beforeEach } from 'vitest';
import { authApi, clearToken, opsApi, setToken } from '../api';
import axios from 'axios';

/** 用 mock adapter 捕获请求，断言拦截器正确注入鉴权/租户头 */
export function installMockAdapter() {
  const calls: any[] = [];
  axios.defaults.adapter = async (config: any) => {
    calls.push(config);
    return { data: { data: {} }, status: 200, statusText: 'OK', headers: {}, config };
  };
  return calls;
}

describe('services/api 拦截器与 token 管理', () => {
  beforeEach(() => {
    localStorage.clear();
    vi.resetModules();
    setToken('token-abc');
  });

  afterEach(() => {
    // 恢复 axios 默认 adapter
    (axios.defaults.adapter as any) = undefined;
  });

  it('authApi.login 请求携带 Authorization + X-Tenant-Id 头', async () => {
    localStorage.setItem('current_tenant_id', 'tenant-1');
    const calls = installMockAdapter();
    await authApi.login('admin', 'secret');
    const config = calls[calls.length - 1];
    expect(config.url).toBe('/auth/login');
    expect(config.headers.Authorization).toBe('Bearer token-abc');
    expect(config.headers['X-Tenant-Id']).toBe('tenant-1');
  });

  it('setToken 持久化到 localStorage，clearToken 清空', () => {
    setToken('new-token');
    expect(localStorage.getItem('access_token')).toBe('new-token');
    clearToken();
    expect(localStorage.getItem('access_token')).toBeNull();
    expect(localStorage.getItem('refresh_token')).toBeNull();
  });

  it('getDoraMetrics 请求 /ops/dora 并带 days 参数', async () => {
    const calls = installMockAdapter();
    await opsApi.getDoraMetrics({ days: 30 });
    const config = calls[calls.length - 1];
    expect(config.method).toBe('get');
    expect(config.url).toBe('/ops/dora');
    expect(config.params.days).toBe(30);
  });

  it('rollbackDeploy 固定 env=prod 并携带回滚镜像 tag', async () => {
    const calls = installMockAdapter();
    await opsApi.rollbackDeploy('sha.0c9fd17');
    const config = calls[calls.length - 1];
    expect(config.method).toBe('post');
    expect(config.url).toBe('/ops/pipeline/deploy');
    expect(JSON.parse(config.data).env).toBe('prod');
    expect(JSON.parse(config.data).image_tag).toBe('sha.0c9fd17');
  });
});