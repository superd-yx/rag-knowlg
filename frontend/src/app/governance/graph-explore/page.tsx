'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/**
 * 图谱探查（信息架构重构 C3.3 重定向）
 *
 * 原 `/governance/graph-explore` 已并入「图谱与血缘」页（/governance/lineage-trace）graph Tab
 * （角色继承，保留旧链接不 404）。
 */
export default function GraphExploreRedirectPage() {
  const router = useRouter();

  useEffect(() => {
    router.replace('/governance/lineage-trace?tab=graph');
  }, [router]);

  return null;
}