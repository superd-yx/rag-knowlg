'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/**
 * 加工确认（信息架构重构 C1.5 重定向）
 *
 * 原 `/governance/processing-review` 已并入「加工流水线」页（/governance/pipeline）review Tab
 * （批量确认 / 驳回 / 编辑后确认 / 留痕等能力随迁，保留旧链接不 404）。
 */
export default function ProcessingReviewRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace('/governance/pipeline?tab=review');
  }, [router]);

  return null;
}