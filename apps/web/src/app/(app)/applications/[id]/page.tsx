"use client";

import { useParams } from "next/navigation";

import { DraftView } from "@/components/applications/draft-view";

export default function ApplicationDraftPage() {
  const { id } = useParams<{ id: string }>();
  return <DraftView id={id} />;
}
