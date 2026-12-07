"use client";

import { useMutation, useQueryClient } from "@tanstack/react-query";

import { isReauthRequired, useReauthGuard } from "@/components/reauth";
import { SessionList } from "@/components/session-list";
import { Button } from "@/components/ui/button";
import { revokeOtherSessions, keys, useRevokeSession, useSessions } from "@/lib/api/hooks";

export default function SessionsPage() {
  const sessions = useSessions();
  const revoke = useRevokeSession();
  const guard = useReauthGuard();
  const qc = useQueryClient();
  const revokeOthers = useMutation({
    mutationFn: () => guard(revokeOtherSessions),
    onSettled: () => qc.invalidateQueries({ queryKey: keys.sessions }),
  });
  const others = (sessions.data ?? []).filter((s) => !s.current).length;

  return (
    <div className="space-y-4">
      <h1 className="text-2xl font-semibold">Where you&apos;re signed in</h1>
      <p className="text-sm text-slate-600">
        Sign out any device you don&apos;t recognise. Sessions also end after 14 days without use, and after 30 days at most.
      </p>
      {sessions.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {sessions.data && (
        <SessionList sessions={sessions.data} onRevoke={(id) => revoke.mutate(id)} busy={revoke.isPending} />
      )}
      {others > 0 && (
        <Button variant="danger" onClick={() => revokeOthers.mutate()} disabled={revokeOthers.isPending}>
          Sign out all other sessions
        </Button>
      )}
      {revokeOthers.isSuccess && (
        <p role="status" className="text-sm text-emerald-700">
          Signed out {revokeOthers.data} other session{revokeOthers.data === 1 ? "" : "s"}.
        </p>
      )}
      {revokeOthers.isError && !isReauthRequired(revokeOthers.error) && (
        <p role="alert" className="text-sm text-red-700">{revokeOthers.error.message}</p>
      )}
    </div>
  );
}
