'use client';

import React from 'react';
import DashboardLayout from '@/app/layout-dashboard';

/**
 * 个人中心布局外壳。
 * 侧边导航由 profile/page.tsx 内的"个人中心"导航（对齐 profile.html）统一负责，
 * 此处仅提供 DashboardLayout 外壳，避免出现两套重复的"个人资料/安全设置"菜单嵌套。
 */
export default function ProfileLayout({ children }: { children: React.ReactNode }) {
  return (
    <DashboardLayout>
      {children}
    </DashboardLayout>
  );
}