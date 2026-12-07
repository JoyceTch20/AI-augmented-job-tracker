"use client";

import { useState } from "react";

import { FactItem, FactSection, NewFactForm } from "@/components/knowledge/fact-section";
import { SuggestionsPanel } from "@/components/knowledge/suggestions-panel";
import { Button } from "@/components/ui/button";
import { useFacts, type Fact, type FactGroups } from "@/lib/api/knowledge";
import { FACT_KINDS } from "@/lib/forms";

export default function ExperiencePage() {
  const facts = useFacts();

  return (
    <div className="space-y-8">
      <div className="space-y-1">
        <h1 className="text-2xl font-semibold">Your background</h1>
        <p className="text-sm text-slate-600">
          Everything CareerPilot knows about your career. Applications are written only from what is here, so keep it
          accurate. Items marked “please check” were not entered by you: confirm or correct them.
        </p>
      </div>
      <SuggestionsPanel />
      {facts.isPending && <p className="text-sm text-slate-500">Loading…</p>}
      {facts.isError && (
        <p role="alert" className="text-sm text-red-700">
          Could not load your background. Please retry.
        </p>
      )}
      {facts.data &&
        FACT_KINDS.filter((k) => k !== "achievement").map((kind) => (
          <FactSection
            key={kind}
            kind={kind}
            facts={facts.data[kind]}
            renderChildren={kind === "experience" ? (exp) => <Achievements experience={exp} groups={facts.data} /> : undefined}
          />
        ))}
    </div>
  );
}

function Achievements({ experience, groups }: { experience: Fact; groups: FactGroups }) {
  const [adding, setAdding] = useState(false);
  const items = groups.achievement.filter((a) => a.data.experience_id === experience.id);
  return (
    <div className="mt-4 space-y-2 border-t border-slate-100 pt-3">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium text-slate-700">Achievements</h3>
        {!adding && (
          <Button size="sm" variant="ghost" onClick={() => setAdding(true)}>
            Add achievement
          </Button>
        )}
      </div>
      {adding && <NewFactForm kind="achievement" extra={{ experience_id: experience.id }} onDone={() => setAdding(false)} />}
      {items.length === 0 && !adding && <p className="text-xs text-slate-500">None yet.</p>}
      <ul className="space-y-2">
        {items.map((a) => (
          <li key={a.id}>
            <FactItem fact={a} compact />
          </li>
        ))}
      </ul>
    </div>
  );
}
