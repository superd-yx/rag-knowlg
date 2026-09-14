'use client';

import { useEffect } from 'react';
import { useRouter } from 'next/navigation';

/**
 * 旧路由重定向：/knowledge/graph-explore → /governance/graph-explore
 *
 * 图谱探查已迁入治理域（治理域统一 /governance 前缀）。该文件为 'use client' 组件，
 * redirect() 仅适用于 Server Component，故在 useEffect 中用 router.replace() 跳转，
 * 渲染期展示轻量加载态，避免 404。
 */
export default function GraphExploreRedirect() {
  const router = useRouter();

  useEffect(() => {
    router.replace('/governance/graph-explore');
  }, [router]);

  return (
    <div className="loading-state">
      <span className="loading-spinner" />
      <span className="loading-text">正在跳转到「图谱探查」…</span>
    </div>
  );
}
