import { redirect } from 'next/navigation';

/**
 * 旧路由重定向：/governance/xinchuang → /governance/demo-center?tab=xinchuang
 *
 * 信创适配地图内容已搬入 demo-center 页内 Tab（原为无 UI 入口的孤儿页，现随 Tab 可达）。
 * 使用 Server Component 的 redirect()，不产生 404。
 */
export default function XinchuangRedirect() {
  redirect('/governance/demo-center?tab=xinchuang');
}
