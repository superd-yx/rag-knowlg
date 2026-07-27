import { redirect } from 'next/navigation';

export default function CasesPage() {
  redirect('/ops/tests?tab=cases');
}
