"use client";

import { Badge, Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { describeError } from "@/lib/api/client";
import { useDecideSuggestion, useSuggestions } from "@/lib/api/knowledge";
import { FACT_LABELS, factSummary, type FactKind } from "@/lib/forms";

/** Facts proposed by the assistant: nothing enters the knowledge base until the user accepts it. */
export function SuggestionsPanel() {
  const suggestions = useSuggestions();
  const decide = useDecideSuggestion();
  const items = suggestions.data ?? [];
  if (items.length === 0) return null;

  return (
    <section aria-labelledby="suggestions" className="space-y-3">
      <h2 id="suggestions" className="text-lg font-semibold">
        To review <Badge tone="warn">{items.length}</Badge>
      </h2>
      <p className="text-sm text-slate-600">
        Proposed by the assistant from your documents. Nothing is added until you accept it.
      </p>
      {decide.error !== null && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {describeError(decide.error)}
        </p>
      )}
      <ul className="space-y-3">
        {items.map((s) => {
          const kind = s.kind as FactKind;
          const summary = factSummary(kind, s.proposed);
          return (
            <li key={s.id}>
              <Card className="space-y-2">
                <div className="flex flex-wrap items-start justify-between gap-3">
                  <div className="min-w-0">
                    <p className="text-xs text-slate-500 uppercase">
                      {s.target_id ? "Change to" : "New"} {FACT_LABELS[kind].one}
                    </p>
                    <p className="font-medium">{summary.title}</p>
                    {summary.detail && <p className="text-sm text-slate-600">{summary.detail}</p>}
                    {typeof s.source_span?.quote === "string" && (
                      <blockquote className="mt-1 border-l-2 border-amber-300 pl-2 text-xs text-slate-600 italic">
                        “{s.source_span.quote}”
                      </blockquote>
                    )}
                    <p className="mt-1 text-xs text-slate-500">{s.reason}</p>
                  </div>
                  <div className="flex gap-1">
                    <Button size="sm" disabled={decide.isPending} onClick={() => decide.mutate({ id: s.id, decision: "accept" })}>
                      Accept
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
            </li>
          );
        })}
      </ul>
    </section>
  );
}
