'use client';

import DashboardLayout from '@/app/layout-dashboard';

export default function AnalyticsLayout({ children }: { children: React.ReactNode }) {
  return <DashboardLayout>{children}</DashboardLayout>;
}