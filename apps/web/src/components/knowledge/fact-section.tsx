"use client";

import { useState, type ReactNode } from "react";

import { FieldForm } from "@/components/knowledge/field-form";
import { HistoryList } from "@/components/knowledge/history-list";
import { isConfirmed, ProvenanceBadge } from "@/components/knowledge/provenance-badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { describeError } from "@/lib/api/client";
import {
  useCreateFact,
  useDeleteFact,
  useHistory,
  useUpdateFact,
  useValidateFact,
  type Fact,
} from "@/lib/api/knowledge";
import { FACT_FIELDS, FACT_LABELS, factSummary, type FactKind } from "@/lib/forms";

type SectionProps = {
  kind: FactKind;
  facts: Fact[];
  /** Rendered under each fact (achievements under an experience). */
  renderChildren?: (fact: Fact) => ReactNode;
  intro?: string;
};

export function FactSection({ kind, facts, renderChildren, intro }: SectionProps) {
  const [adding, setAdding] = useState(false);
  const labels = FACT_LABELS[kind];
  return (
    <section aria-labelledby={`section-${kind}`} className="space-y-3">
      <div className="flex items-center justify-between gap-4">
        <h2 id={`section-${kind}`} className="text-lg font-semibold">
          {labels.title}
        </h2>
        {!adding && (
          <Button variant="secondary" size="sm" onClick={() => setAdding(true)}>
            Add {labels.one}
          </Button>
        )}
      </div>
      {intro && <p className="text-sm text-slate-600">{intro}</p>}
      {adding && (
        <Card>
          <NewFactForm kind={kind} onDone={() => setAdding(false)} />
        </Card>
      )}
      {facts.length === 0 && !adding && <p className="text-sm text-slate-500">Nothing yet.</p>}
      <ul className="space-y-3">
        {facts.map((fact) => (
          <li key={fact.id}>
            <FactItem fact={fact}>{renderChildren?.(fact)}</FactItem>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function NewFactForm({ kind, extra, onDone }: { kind: FactKind; extra?: Record<string, unknown>; onDone: () => void }) {
  const create = useCreateFact();
  return (
    <FieldForm
      specs={FACT_FIELDS[kind]}
      submitLabel={`Add ${FACT_LABELS[kind].one}`}
      pending={create.isPending}
      error={create.error}
      columns={kind === "achievement" ? 1 : 2}
      onSubmit={(data) => create.mutate({ kind, data: { ...data, ...extra } }, { onSuccess: onDone })}
      onCancel={onDone}
    />
  );
}

export function FactItem({ fact, children, compact }: { fact: Fact; children?: ReactNode; compact?: boolean }) {
  const [mode, setMode] = useState<"view" | "edit" | "history">("view");
  const update = useUpdateFact();
  const validate = useValidateFact();
  const remove = useDeleteFact();
  const history = useHistory("fact", fact.id, mode === "history");
  const summary = factSummary(fact.kind, fact.data);
  const confirmed = isConfirmed(fact.origin);
  const actionError = validate.error ?? remove.error;

  const onDelete = () => {
    const extra = fact.kind === "experience" ? " Its achievements will be deleted too." : "";
    if (window.confirm(`Delete “${summary.title}”?${extra}`)) remove.mutate({ kind: fact.kind, id: fact.id });
  };

  const body = (
    <>
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="font-medium break-words">{summary.title}</p>
          {summary.detail && <p className="text-sm text-slate-600">{summary.detail}</p>}
          <ProvenanceBadge origin={fact.origin} />
          {!confirmed && typeof fact.origin.source_span?.quote === "string" && (
            <blockquote className="border-l-2 border-amber-300 pl-2 text-xs text-slate-600 italic">
              “{fact.origin.source_span.quote}”
            </blockquote>
          )}
        </div>
        {mode === "view" && (
          <div className="flex flex-wrap gap-1">
            {!confirmed && (
              <Button size="sm" onClick={() => validate.mutate({ kind: fact.kind, id: fact.id })} disabled={validate.isPending}>
                Confirm
              </Button>
            )}
            <Button size="sm" variant="ghost" onClick={() => setMode("edit")}>
              Edit
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setMode("history")}>
              History
            </Button>
            <Button size="sm" variant="ghost" className="text-red-700" onClick={onDelete} disabled={remove.isPending}>
              Delete
            </Button>
          </div>
        )}
      </div>
      {mode === "view" && fact.kind === "experience" && typeof fact.data.description === "string" && (
        <p className="mt-2 text-sm whitespace-pre-line text-slate-700">{fact.data.description}</p>
      )}
      {actionError !== null && (
        <p role="alert" className="mt-2 text-sm text-red-700">
          {describeError(actionError)}
        </p>
      )}
      {mode === "edit" && (
        <div className="mt-4">
          <FieldForm
            specs={FACT_FIELDS[fact.kind]}
            initial={fact.data}
            submitLabel="Save"
            pending={update.isPending}
            error={update.error}
            columns={fact.kind === "achievement" ? 1 : 2}
            onSubmit={(data) =>
              update.mutate(
                // An achievement keeps its experience: the form does not show that link.
                { kind: fact.kind, id: fact.id, data: { ...data, ...(fact.kind === "achievement" ? { experience_id: fact.data.experience_id } : {}) } },
                { onSuccess: () => setMode("view") },
              )
            }
            onCancel={() => {
              update.reset();
              setMode("view");
            }}
          />
        </div>
      )}
      {mode === "history" && (
        <div className="mt-4 space-y-2">
          {history.isPending ? <p className="text-sm text-slate-500">Loading…</p> : <HistoryList revisions={history.data ?? []} />}
          <Button size="sm" variant="ghost" onClick={() => setMode("view")}>
            Close history
          </Button>
        </div>
      )}
      {children}
    </>
  );

  return compact ? <div className="rounded-md border border-slate-200 p-3">{body}</div> : <Card>{body}</Card>;
}
