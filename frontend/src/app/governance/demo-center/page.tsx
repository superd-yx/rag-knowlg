'use client';

import { useEffect } from 'react';
import { useRouter, useSearchParams } from 'next/navigation';

/**
 * 演示中心（信息架构重构 C4.6 重定向）
 *
 * 原 `/governance/demo-center` 已并入「运营中心」hub（/analytics）演示中心 Tab，
 * 保留旧链接不 404；原页内 `?tab={key}`（overview/cockpit/pipeline/xinchuang）映射为
 * /analytics?tab=demo&dtab={key}，保证驾驶舱 / 治理链路 / 信创适配等旧深链仍直达对应演示槽。
 */
const TAB_KEYS = ['overview', 'cockpit', 'pipeline', 'xinchuang'];

export default function DemoCenterRedirectPage() {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    const rawTab = searchParams.get('tab');
    const dtab = TAB_KEYS.includes(rawTab || '') ? rawTab : '';
    const params = new URLSearchParams();
    params.set('tab', 'demo');
    if (dtab) params.set('dtab', dtab);
    router.replace(`/analytics?${params.toString()}`);
  }, [router, searchParams]);

  return null;
}