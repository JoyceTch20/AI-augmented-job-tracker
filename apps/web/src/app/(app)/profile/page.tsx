"use client";

import { useState } from "react";

import { FieldForm } from "@/components/knowledge/field-form";
import { HistoryList } from "@/components/knowledge/history-list";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Label } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import {
  useHistory,
  usePreferences,
  useProfile,
  useSavePreferences,
  useSaveProfile,
  type Preferences,
  type Profile,
} from "@/lib/api/knowledge";
import { locationsToText, PREFERENCE_FIELDS, PROFILE_FIELDS, textToLocations } from "@/lib/forms";

export default function ProfilePage() {
  const profile = useProfile();
  const preferences = usePreferences();

  return (
    <div className="space-y-8">
      <h1 className="text-2xl font-semibold">Profile and job search</h1>
      <Card className="space-y-4">
        <SectionTitle title="About you" entity="profile" />
        {profile.data ? <ProfileForm initial={profile.data} /> : <p className="text-sm text-slate-500">Loading…</p>}
      </Card>
      <Card id="preferences" className="scroll-mt-20 space-y-4">
        <SectionTitle title="What you are looking for" entity="preferences" />
        {preferences.data ? <PreferencesForm initial={preferences.data} /> : <p className="text-sm text-slate-500">Loading…</p>}
      </Card>
    </div>
  );
}

function SectionTitle({ title, entity }: { title: string; entity: "profile" | "preferences" }) {
  const [open, setOpen] = useState(false);
  const history = useHistory(entity, undefined, open);
  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between">
        <h2 className="text-lg font-semibold">{title}</h2>
        <Button size="sm" variant="ghost" onClick={() => setOpen((o) => !o)} aria-expanded={open}>
          {open ? "Hide history" : "History"}
        </Button>
      </div>
      {open && (history.isPending ? <p className="text-sm text-slate-500">Loading…</p> : <HistoryList revisions={history.data ?? []} />)}
    </div>
  );
}

function Saved({ show }: { show: boolean }) {
  return show ? (
    <p role="status" className="text-sm text-emerald-700">
      Saved.
    </p>
  ) : null;
}

function ProfileForm({ initial }: { initial: Profile }) {
  const save = useSaveProfile();
  return (
    <>
      <FieldForm
        specs={PROFILE_FIELDS}
        initial={initial}
        submitLabel="Save profile"
        pending={save.isPending}
        error={save.error}
        onSubmit={(data) => save.mutate(data as Profile)}
      />
      <Saved show={save.isSuccess} />
    </>
  );
}

function PreferencesForm({ initial }: { initial: Preferences }) {
  const save = useSavePreferences();
  const [locations, setLocations] = useState(locationsToText(initial.locations));
  return (
    <>
      <FieldForm
        specs={PREFERENCE_FIELDS}
        initial={initial}
        submitLabel="Save preferences"
        pending={save.isPending}
        error={save.error}
        onSubmit={(data) =>
          save.mutate({
            ...(data as Preferences),
            salary_currency: (data.salary_currency as string | null) ?? "EUR",
            locations: textToLocations(locations),
          })
        }
      >
        <div className="space-y-1">
          <Label htmlFor="pref-locations">Where you want to work</Label>
          <Textarea id="pref-locations" className="min-h-20" value={locations} onChange={(e) => setLocations(e.target.value)} />
          <p className="text-xs text-slate-500">One place per line, with an optional radius in km: “Lyon, 30”.</p>
        </div>
      </FieldForm>
      <Saved show={save.isSuccess} />
    </>
  );
}
