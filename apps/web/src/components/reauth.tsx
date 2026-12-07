"use client";

import { usePathname } from "next/navigation";
import { createContext, useCallback, useContext, useRef, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { ApiError } from "@/lib/api/client";
import { reauthWithPassword, useMe, useProviders } from "@/lib/api/hooks";

export type Guard = <T>(action: () => Promise<T>) => Promise<T>;

const ReauthContext = createContext<Guard | null>(null);

/** Run a sensitive action; if the API asks for re-authentication, ask the user, then retry once. */
export function useReauthGuard(): Guard {
  const guard = useContext(ReauthContext);
  if (!guard) throw new Error("useReauthGuard must be used inside <ReauthProvider>");
  return guard;
}

export function isReauthRequired(error: unknown): boolean {
  return error instanceof ApiError && error.problem.code === "REAUTH_REQUIRED";
}

type Pending = { resolve: (confirmed: boolean) => void };

export function ReauthProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const pending = useRef<Pending | null>(null);

  const guard = useCallback<Guard>(async (action) => {
    try {
      return await action();
    } catch (error) {
      if (!isReauthRequired(error)) throw error;
      const confirmed = await new Promise<boolean>((resolve) => {
        pending.current = { resolve };
        setOpen(true);
      });
      if (!confirmed) throw error;
      return action();
    }
  }, []);

  const close = (confirmed: boolean) => {
    setOpen(false);
    pending.current?.resolve(confirmed);
    pending.current = null;
  };

  return (
    <ReauthContext.Provider value={guard}>
      {children}
      {open && <ReauthDialog onDone={close} />}
    </ReauthContext.Provider>
  );
}

function ReauthDialog({ onDone }: { onDone: (confirmed: boolean) => void }) {
  const me = useMe();
  const providers = useProviders();
  const pathname = usePathname();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const methods = me.data?.sign_in_methods ?? [];
  const canUsePassword = methods.includes("password");
  const canUseGoogle = methods.includes("google") && (providers.data ?? []).includes("google");

  async function onSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await reauthWithPassword(String(new FormData(event.currentTarget).get("password") ?? ""));
      onDone(true);
    } catch (e) {
      setError(e instanceof ApiError && e.problem.code === "INVALID_CREDENTIALS" ? "That password is not correct." : "Could not confirm. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  const googleHref = `/api/v1/auth/google/start?${new URLSearchParams({ intent: "reauth", next: pathname })}`;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="reauth-title"
        className="w-full max-w-sm rounded-lg bg-white p-6 shadow-lg"
        onKeyDown={(e) => e.key === "Escape" && onDone(false)}
      >
        <h2 id="reauth-title" className="text-lg font-semibold">Confirm it&apos;s you</h2>
        <p className="mt-1 text-sm text-slate-600">This change affects what CareerPilot may do on your behalf.</p>
        {canUsePassword && (
          <form className="mt-4 space-y-3" onSubmit={onSubmit}>
            <div className="space-y-1">
              <Label htmlFor="reauth-password">Password</Label>
              <Input id="reauth-password" name="password" type="password" autoComplete="current-password" autoFocus required />
            </div>
            {error && (
              <p role="alert" className="rounded-md bg-red-50 p-2 text-sm text-red-700">{error}</p>
            )}
            <Button type="submit" className="w-full" disabled={busy}>{busy ? "Checking…" : "Confirm"}</Button>
          </form>
        )}
        {canUseGoogle && (
          <div className="mt-4 space-y-2">
            <a href={googleHref} className="flex h-10 w-full items-center justify-center rounded-md border border-slate-300 text-sm font-medium hover:bg-slate-100">
              Confirm with Google
            </a>
            <p className="text-xs text-slate-500">You will come back here; then make your change again.</p>
          </div>
        )}
        {!canUsePassword && !canUseGoogle && !me.isPending && (
          <p className="mt-4 text-sm text-slate-600">No way to confirm your identity is available right now.</p>
        )}
        <Button variant="ghost" className="mt-3 w-full" onClick={() => onDone(false)}>Cancel</Button>
      </div>
    </div>
  );
}
