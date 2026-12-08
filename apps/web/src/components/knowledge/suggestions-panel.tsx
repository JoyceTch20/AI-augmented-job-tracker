"use client";

import { useState } from "react";

import { FieldForm } from "@/components/knowledge/field-form";
import { Badge, Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { describeError } from "@/lib/api/client";
import { useDecideSuggestion, useSuggestions, type Suggestion } from "@/lib/api/knowledge";
import { FACT_FIELDS, FACT_LABELS, factSummary, type FactKind } from "@/lib/forms";

/** Pending suggestions as a tree: an experience first, the achievements found under it after. */
export function groupSuggestions(items: Suggestion[]): { parent: Suggestion; children: Suggestion[] }[] {
  const ids = new Set(items.map((s) => s.id));
  const children = new Map<string, Suggestion[]>();
  for (const s of items) {
    if (s.parent_suggestion_id && ids.has(s.parent_suggestion_id)) {
      children.set(s.parent_suggestion_id, [...(children.get(s.parent_suggestion_id) ?? []), s]);
    }
  }
  return items
    .filter((s) => !(s.parent_suggestion_id && ids.has(s.parent_suggestion_id)))
    .map((parent) => ({ parent, children: children.get(parent.id) ?? [] }));
}

/** Facts proposed by the assistant: nothing enters the knowledge base until the user accepts it. */
export function SuggestionsPanel() {
  const suggestions = useSuggestions();
  const decide = useDecideSuggestion();
  const [editing, setEditing] = useState<string | null>(null);
  const items = suggestions.data ?? [];
  if (items.length === 0) return null;

  const accept = (s: Suggestion, data?: Record<string, unknown>) => {
    // An achievement proposed under an existing experience keeps that link when edited.
    const link = typeof s.proposed.experience_id === "string" ? { experience_id: s.proposed.experience_id } : {};
    decide.mutate(
      { id: s.id, decision: "accept", data: data ? { ...data, ...link } : undefined },
      { onSuccess: () => setEditing(null) },
    );
  };

  const renderItem = (s: Suggestion, waitingForParent: boolean) => {
    const kind = s.kind as FactKind;
    const summary = factSummary(kind, s.proposed);
    if (editing === s.id) {
      return (
        <Card className="space-y-3">
          <p className="text-xs text-slate-500 uppercase">Edit, then accept</p>
          <FieldForm
            specs={FACT_FIELDS[kind]}
            initial={s.proposed}
            submitLabel="Accept"
            pending={decide.isPending}
            error={decide.error}
            onSubmit={(data) => accept(s, data)}
            onCancel={() => setEditing(null)}
          />
        </Card>
      );
    }
    return (
      <Card className="space-y-2">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="min-w-0">
            <p className="text-xs text-slate-500 uppercase">
              {s.target_id ? "Change to" : "New"} {FACT_LABELS[kind].one}
              {s.confidence !== null && s.confidence < 0.6 && (
                <Badge tone="warn" className="ml-2 normal-case">
                  Unsure
                </Badge>
              )}
            </p>
            <p className="font-medium">{summary.title}</p>
            {summary.detail && <p className="text-sm text-slate-600">{summary.detail}</p>}
            {typeof s.source_span?.quote === "string" && (
              <blockquote className="mt-1 border-l-2 border-amber-300 pl-2 text-xs text-slate-600 italic">
                “{s.source_span.quote}”
              </blockquote>
            )}
            <p className="mt-1 text-xs text-slate-500">
              {s.reason}
              {waitingForParent && " · Accept the experience above first."}
            </p>
          </div>
          <div className="flex gap-1">
            <Button size="sm" disabled={decide.isPending || waitingForParent} onClick={() => accept(s)}>
              Accept
            </Button>
            <Button size="sm" variant="secondary" disabled={decide.isPending} onClick={() => setEditing(s.id)}>
              Edit
            </Button>
            <Button
              size="sm"
              variant="ghost"
              disabled={decide.isPending}
              onClick={() => decide.mutate({ id: s.id, decision: "reject" })}
            >
              Reject
            </Button>
          </div>
        </div>
      </Card>
    );
  };

  return (
    <section aria-labelledby="suggestions" className="space-y-3">
      <h2 id="suggestions" className="text-lg font-semibold">
        To review <Badge tone="warn">{items.length}</Badge>
      </h2>
      <p className="text-sm text-slate-600">
        Proposed by the assistant from your documents, each with the passage it comes from. Nothing is added until you
        accept it. Rejecting an experience also rejects the achievements under it.
      </p>
      {decide.error !== null && editing === null && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {describeError(decide.error)}
        </p>
      )}
      <ul className="space-y-3">
        {groupSuggestions(items).map(({ parent, children }) => (
          <li key={parent.id} className="space-y-2">
            {renderItem(parent, false)}
            {children.length > 0 && (
              <ul className="ml-6 space-y-2 border-l border-slate-200 pl-4" aria-label="Achievements">
                {children.map((child) => (
                  <li key={child.id}>{renderItem(child, true)}</li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
