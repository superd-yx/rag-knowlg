'use client';
import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/**
 * 安全设置已统一在 /profile 的"安全设置"Tab 内。
 * 此页面作为重定向保留，避免旧链接失效。
 */
export default function SecurityPageRedirect() {
  const router = useRouter();

  useEffect(() => {
    router.replace('/profile');
  }, [router]);

  return null;
}