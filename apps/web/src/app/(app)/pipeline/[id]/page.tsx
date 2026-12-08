"use client";

import { useParams } from "next/navigation";

import { ApplicationView } from "@/components/tracking/application-view";
import { describeError } from "@/lib/api/client";
import { useApplication } from "@/lib/api/tracking";

export default function ApplicationPage() {
  const { id } = useParams<{ id: string }>();
  const app = useApplication(id);
  if (app.isPending) return <p className="text-sm text-slate-500">Loading…</p>;
  if (app.error) return <p role="alert" className="text-sm text-red-700">{describeError(app.error)}</p>;
  return <ApplicationView app={app.data} />;
}
