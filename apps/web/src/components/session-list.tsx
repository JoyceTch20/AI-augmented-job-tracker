import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/card";
import type { UserSession } from "@/lib/api/client";

/** A short, human label from a User-Agent string (display only, never used for decisions). */
export function describeUserAgent(ua: string | null | undefined): string {
  if (!ua) return "Unknown device";
  const browser = /Edg\//.test(ua) ? "Edge" : /Firefox\//.test(ua) ? "Firefox" : /Chrome\//.test(ua) ? "Chrome" : /Safari\//.test(ua) ? "Safari" : "Browser";
  const os = /iPhone|iPad/.test(ua) ? "iOS" : /Android/.test(ua) ? "Android" : /Mac OS X/.test(ua) ? "macOS" : /Windows/.test(ua) ? "Windows" : /Linux/.test(ua) ? "Linux" : "";
  return os ? `${browser} on ${os}` : browser;
}

type Props = { sessions: UserSession[]; onRevoke: (id: string) => void; busy?: boolean };

export function SessionList({ sessions, onRevoke, busy = false }: Props) {
  return (
    <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 bg-white">
      {sessions.map((s) => (
        <li key={s.id} className="flex flex-wrap items-center gap-3 px-4 py-3 text-sm">
          <div className="min-w-0 flex-1">
            <div className="font-medium">
              {describeUserAgent(s.user_agent)} {s.current && <Badge tone="ok">This device</Badge>}
            </div>
            <div className="text-xs text-slate-500">
              Signed in {new Date(s.created_at).toLocaleString()} · last active {new Date(s.last_seen_at).toLocaleString()}
            </div>
          </div>
          {!s.current && (
            <Button variant="secondary" size="sm" disabled={busy} onClick={() => onRevoke(s.id)} aria-label={`Sign out ${describeUserAgent(s.user_agent)}`}>
              Sign out
            </Button>
          )}
        </li>
      ))}
    </ul>
  );
}
