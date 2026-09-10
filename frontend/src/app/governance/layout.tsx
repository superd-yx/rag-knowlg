'use client';

import DashboardLayout from '@/app/layout-dashboard';

export default function GovernanceLayout({ children }: { children: React.ReactNode }) {
  return <DashboardLayout>{children}</DashboardLayout>;
}
