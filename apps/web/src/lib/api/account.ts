"use client";

import { useMutation, useQuery } from "@tanstack/react-query";

import { api, ApiError, unwrap, type Problem, type Schemas } from "./client";

export type Integration = Schemas["IntegrationOut"];

export function useIntegrations() {
  return useQuery({
    queryKey: ["integrations"],
    queryFn: async () => unwrap(await api.GET("/api/v1/settings/integrations")),
  });
}

export async function problemOf(response: Response): Promise<ApiError> {
  const p = (await response.json().catch(() => ({}))) as Partial<Problem>;
  return new ApiError({
    status: response.status,
    title: p.title ?? response.statusText,
    code: p.code ?? `HTTP_${response.status}`,
    detail: p.detail,
    errors: p.errors,
  });
}

/** Download the export ZIP (the browser saves it; nothing is kept in the page). */
export async function downloadExport(): Promise<string> {
  const response = await fetch("/api/v1/me/export", { credentials: "same-origin" });
  if (!response.ok) throw await problemOf(response);
  const disposition = response.headers.get("content-disposition") ?? "";
  const name = /filename="([^"]+)"/.exec(disposition)?.[1] ?? "careerpilot-export.zip";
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
  return name;
}

export function useExport() {
  return useMutation({ mutationFn: downloadExport });
}

/** Delete the account. Throws REAUTH_REQUIRED first if identity was not confirmed recently. */
export async function deleteAccount(confirmEmail: string): Promise<void> {
  unwrap(await api.POST("/api/v1/me/deletion", { body: { confirm_email: confirmEmail } }));
}
