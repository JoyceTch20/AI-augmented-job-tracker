import { Badge } from "@/components/ui/card";
import type { Origin } from "@/lib/api/knowledge";

const LABELS = {
  user_provided: { text: "Entered by you", tone: "neutral" },
  user_validated: { text: "Confirmed by you", tone: "ok" },
  document_extracted: { text: "From a document — please check", tone: "warn" },
  ai_inferred: { text: "Inferred by AI — please check", tone: "warn" },
} as const;

/** Where a fact came from. Machine-made facts stay marked until the user confirms or edits them. */
export function ProvenanceBadge({ origin }: { origin: Origin }) {
  const { text, tone } = LABELS[origin.provenance];
  const confidence = origin.confidence !== null && !isConfirmed(origin) ? ` (${Math.round(origin.confidence * 100)}%)` : "";
  return (
    <Badge tone={tone} title={origin.validated_at ? `Confirmed ${new Date(origin.validated_at).toLocaleDateString()}` : undefined}>
      {text}
      {confidence}
    </Badge>
  );
}

export function isConfirmed(origin: Origin): boolean {
  return origin.provenance === "user_provided" || origin.provenance === "user_validated";
}
