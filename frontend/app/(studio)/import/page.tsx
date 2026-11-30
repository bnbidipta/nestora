import { Suspense } from 'react';
import PlanImport from '@/components/PlanImport';

export const metadata = { title: 'Bring in your existing plan', robots: { index: false } };

export default function ImportPage() {
  return (
    <div className="min-h-screen">
      <Suspense>
        <PlanImport />
      </Suspense>
    </div>
  );
}
