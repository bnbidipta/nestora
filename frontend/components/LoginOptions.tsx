'use client';

import { signIn } from '@/lib/auth';

/** Google first; an emailed sign-in code (Cognito's page) as a small fallback. `next` is the in-site address to return to. */
export default function LoginOptions({ next }: { next: string }) {
  return (
    <div>
      <button type="button" onClick={() => void signIn(next, 'google')}
        className="w-full rounded-full bg-terra px-4 py-3 text-sm font-semibold text-white hover:bg-terra-dark">
        Continue with Google
      </button>
      <button type="button" onClick={() => void signIn(next, 'email')} className="mt-3 w-full text-center text-xs text-muted underline">
        No Google account? Use email
      </button>
    </div>
  );
}
