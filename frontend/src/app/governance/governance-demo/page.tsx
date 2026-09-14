import { redirect } from 'next/navigation';

/**
 * 旧路由重定向：/governance/governance-demo → /governance/demo-center?tab=pipeline
 *
 * 治理链路演示内容已收敛为 demo-center 页内 Tab（不再存在独立的「治理工作台」页）。
 * 使用 Server Component 的 redirect()，不产生 404。
 */
export default function GovernanceDemoRedirect() {
  redirect('/governance/demo-center?tab=pipeline');
}
