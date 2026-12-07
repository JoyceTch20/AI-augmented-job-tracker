"use client";

import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { keys } from "./hooks";

export type ActivityEvent = { id: string; type: string; at: string; [key: string]: unknown };
export type StreamState = "connecting" | "open" | "reconnecting";

const MAX_EVENTS = 20;

/** Apply one server event to the client cache. Exported for tests. */
export function invalidationsFor(type: string): readonly (readonly string[])[] {
  if (type === "run.status") return [keys.runs, ["approvals"]];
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
    source.addEventListener("run.status", onEvent);
    source.onopen = () => setState("open");
    source.onerror = () => setState("reconnecting");
    return () => {
      source.removeEventListener("run.status", onEvent);
      source.close();
    };
  }, [qc]);

  return { events, state };
}
