"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { keys } from "./hooks";

export type ActivityEvent = { id: string; type: string; at: string; [key: string]: unknown };
export type StreamState = "connecting" | "open" | "reconnecting";

const MAX_EVENTS = 20;
/** Event types the stream listens to (named SSE events). */
export const LIVE_TYPES = ["run.status", "document.status", "extraction.status", "discovery.status", "matching.status", "builder.status", "tracking.status", "outreach.status"] as const;

/** Apply one server event to the client cache. Exported for tests. */
export function invalidationsFor(type: string): readonly (readonly string[])[] {
  if (type === "run.status") return [keys.runs, ["approvals"]];
  if (type === "document.status") return [["documents"]];
  // A finished extraction brings new suggestions and changes this month's AI spending.
  if (type === "extraction.status") return [["extraction-runs"], ["suggestions"], ["ai-status"]];
  // A finished search brings new jobs and updates each board's last read.
  if (type === "discovery.status") return [["discovery-runs"], ["jobs"], ["job-boards"]];
  // Recomputed compatibility scores change the feed's order and each job's breakdown.
  if (type === "matching.status") return [["jobs"], ["matches"]];
  // A draft was built, re-rendered or changed status.
  if (type === "builder.status") return [["application-drafts"], ["applications"]];
  // An application moved (by you in another tab, or by the builder).
  if (type === "tracking.status") return [["applications"]];
  // A message was drafted, sent or is waiting for your approval.
  if (type === "outreach.status") return [["outreach"], ["approvals"]];
  return [];
}

/**
 * Live activity over Server-Sent Events (GET /api/v1/events/stream through the BFF).
 * EventSource reconnects by itself and resumes from Last-Event-ID, so nothing is missed when
 * the API closes the stream (every 5 minutes) or the network drops.
 */
export function useActivityStream(): { events: ActivityEvent[]; state: StreamState } {
  const qc = useQueryClient();
  const [events, setEvents] = useState<ActivityEvent[]>([]);
  const [state, setState] = useState<StreamState>("connecting");

  useEffect(() => {
    if (typeof EventSource === "undefined") return;
    const source = new EventSource("/api/v1/events/stream");
    const onEvent = (message: MessageEvent<string>) => {
      let data: Record<string, unknown>;
      try {
        data = JSON.parse(message.data) as Record<string, unknown>;
      } catch {
        return;
      }
      const event = { ...data, id: message.lastEventId, type: message.type, at: String(data.at ?? "") };
      setEvents((previous) => [event, ...previous.filter((e) => e.id !== event.id)].slice(0, MAX_EVENTS));
      for (const key of invalidationsFor(message.type)) void qc.invalidateQueries({ queryKey: key });
    };
    for (const type of LIVE_TYPES) source.addEventListener(type, onEvent);
    source.onopen = () => setState("open");
    source.onerror = () => setState("reconnecting");
    return () => {
      for (const type of LIVE_TYPES) source.removeEventListener(type, onEvent);
      source.close();
    };
  }, [qc]);

  return { events, state };
}
