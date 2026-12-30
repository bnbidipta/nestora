'use client';

import { Suspense, useEffect, useState } from 'react';
import Link from 'next/link';
import { useRouter, useSearchParams } from 'next/navigation';
import { completeSignIn } from '@/lib/auth';

/** Back from Cognito sign-in: finish it, then return to where the person was. */
function Callback() {
  const router = useRouter();
  const params = useSearchParams();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    completeSignIn(new URLSearchParams(params.toString()))
      .then((next) => (next ? router.replace(next) : setFailed(true)))
      .catch(() => setFailed(true));
  }, [params, router]);
  return (
    <div className="mx-auto max-w-sm py-16 text-center">
      {failed ? (
        <p role="alert" className="text-ink">Sign-in didn&apos;t finish. <Link href="/login" className="underline">Try again</Link>.</p>
      ) : (
        <p role="status" className="text-muted">Signing you in…</p>
      )}
    </div>
  );
}

export default function CallbackPage() {
  return <Suspense><Callback /></Suspense>;
}
