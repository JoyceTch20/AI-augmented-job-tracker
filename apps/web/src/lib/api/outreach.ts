"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { problemOf } from "./account";
import { api, unwrap, type Schemas } from "./client";

export type Message = Schemas["MessageOut"];
export type MessageDetail = Schemas["MessageDetailOut"];
export type MessageEdit = Schemas["EditIn"];
export type MessageCreate = Schemas["CreateIn"];
export type Channel = Schemas["Channel"];
export type MessageStatus = Schemas["MessageStatus"];
export type Gmail = Schemas["GmailOut"];

export const outreachKeys = {
  all: ["outreach"] as const,
  list: (appId: string) => ["outreach", "list", appId] as const,
  one: (id: string) => ["outreach", "one", id] as const,
  recipients: (appId: string) => ["outreach", "recipients", appId] as const,
  gmail: ["gmail"] as const,
};

export const CHANNEL_LABELS: Record<Channel, string> = {
  email: "Email",
  follow_up: "Follow-up email",
  linkedin_note: "LinkedIn connection note",
  linkedin_message: "LinkedIn message",
};

export const MESSAGE_STATUS_LABELS: Record<MessageStatus, string> = {
  draft: "Draft",
  awaiting_approval: "Waiting for your approval",
  sending: "Sending",
  gmail_draft: "In your Gmail drafts",
  sent: "Sent with Gmail",
  sent_manually: "Sent by you",
  failed: "Not sent",
};

export const MESSAGE_STATUS_TONES: Record<MessageStatus, "ok" | "warn" | "neutral" | "danger"> = {
  draft: "neutral",
  awaiting_approval: "warn",
  sending: "warn",
  gmail_draft: "neutral",
  sent: "ok",
  sent_manually: "ok",
  failed: "danger",
};

export const SOURCE_LABELS = { posting: "Found in the job posting", user: "Entered by you" } as const;

export function isEmail(channel: Channel): boolean {
  return channel === "email" || channel === "follow_up";
}

export function isLocked(status: MessageStatus): boolean {
  return status === "awaiting_approval" || status === "sending";
}

export function isSent(status: MessageStatus): boolean {
  return status === "sent" || status === "sent_manually";
}

export function useMessages(appId: string) {
  return useQuery({
    queryKey: outreachKeys.list(appId),
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/applications/{app_id}/outreach", { params: { path: { app_id: appId } } })),
  });
}

export function useMessage(id: string | null) {
  return useQuery({
    queryKey: outreachKeys.one(id ?? ""),
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/outreach/{message_id}", { params: { path: { message_id: id ?? "" } } })),
  });
}

export function useRecipients(appId: string) {
  return useQuery({
    queryKey: outreachKeys.recipients(appId),
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/applications/{app_id}/outreach/recipients", { params: { path: { app_id: appId } } }),
      ),
  });
}

function useOutreachMutation<V, R>(fn: (vars: V) => Promise<R>) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: fn,
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: outreachKeys.all });
      void qc.invalidateQueries({ queryKey: ["approvals"] });
    },
  });
}

export function useCreateMessage(appId: string) {
  return useOutreachMutation(async (body: MessageCreate) =>
    unwrap(await api.POST("/api/v1/applications/{app_id}/outreach", { params: { path: { app_id: appId } }, body })),
  );
}

export function useEditMessage(id: string) {
  return useOutreachMutation(async (body: MessageEdit) =>
    unwrap(await api.PATCH("/api/v1/outreach/{message_id}", { params: { path: { message_id: id } }, body })),
  );
}

export function useDeleteMessage() {
  return useOutreachMutation(async (id: string) => {
    unwrap(await api.DELETE("/api/v1/outreach/{message_id}", { params: { path: { message_id: id } } }));
  });
}

type Action = "copied" | "sent-manually" | "gmail-draft" | "send-request" | "cancel";

/** One of the message's actions. None of them sends: a send request becomes an approval. */
export function useMessageAction(id: string) {
  return useOutreachMutation(async (action: Action) => {
    const params = { params: { path: { message_id: id } } };
    switch (action) {
      case "copied":
        return unwrap(await api.POST("/api/v1/outreach/{message_id}/copied", params));
      case "sent-manually":
        return unwrap(await api.POST("/api/v1/outreach/{message_id}/sent-manually", params));
      case "gmail-draft":
        return unwrap(await api.POST("/api/v1/outreach/{message_id}/gmail-draft", params));
      case "send-request":
        return unwrap(await api.POST("/api/v1/outreach/{message_id}/send-request", params));
      case "cancel":
        return unwrap(await api.POST("/api/v1/outreach/{message_id}/cancel", params));
    }
  });
}

/** Save the email as a .eml file to open in your own mail app. */
export async function downloadEml(id: string): Promise<void> {
  const response = await fetch(`/api/v1/outreach/${encodeURIComponent(id)}/eml`, { credentials: "same-origin" });
  if (!response.ok) throw await problemOf(response);
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "message.eml";
  const url = URL.createObjectURL(await response.blob());
  try {
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
  } finally {
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export function useGmail() {
  return useQuery({
    queryKey: outreachKeys.gmail,
    queryFn: async () => unwrap(await api.GET("/api/v1/integrations/gmail")),
  });
}

export function useDisconnectGmail() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => {
      unwrap(await api.DELETE("/api/v1/integrations/gmail"));
    },
    onSettled: () => {
      void qc.invalidateQueries({ queryKey: outreachKeys.gmail });
      void qc.invalidateQueries({ queryKey: ["integrations"] });
    },
  });
}

/** The OAuth flow is a browser navigation, not an API call. */
export const GMAIL_CONNECT_URL = "/api/v1/integrations/gmail/connect";

export const GMAIL_ERRORS: Record<string, string> = {
  SCOPE_NOT_GRANTED: "Google did not give access to create and send email. Tick the Gmail box and try again.",
  OAUTH_DENIED: "The connection was cancelled at Google.",
  OAUTH_STATE_MISMATCH: "The connection request expired or did not match. Try again.",
  OAUTH_CODE_REFUSED: "Google refused the request. Try again.",
  NO_REFRESH_TOKEN: "Google did not give a lasting access. Remove CareerPilot in your Google account, then connect again.",
  MAIL_NOT_CONFIGURED: "Gmail is not set up on this server.",
  MAIL_PROVIDER_ERROR: "Google did not answer correctly. Try again later.",
};

export function useApproval(id: string | null) {
  return useQuery({
    queryKey: ["approvals", "one", id ?? ""],
    enabled: id !== null,
    queryFn: async () =>
      unwrap(await api.GET("/api/v1/approvals/{approval_id}", { params: { path: { approval_id: id ?? "" } } })),
  });
}
