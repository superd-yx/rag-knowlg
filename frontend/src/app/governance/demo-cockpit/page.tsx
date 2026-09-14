import { redirect } from 'next/navigation';

/**
 * 旧路由重定向：/governance/demo-cockpit → /governance/demo-center?tab=cockpit
 *
 * 驾驶舱内容已收敛为 demo-center 页内 Tab，避免重复维护。使用 Server Component 的
 * redirect()，不产生 404。
 */
export default function DemoCockpitRedirect() {
  redirect('/governance/demo-center?tab=cockpit');
}
