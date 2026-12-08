"use client";

import { useId, useState, type FormEvent, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input, Label, Select } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { describeError } from "@/lib/api/client";
import { fromFormState, toFormState, type FieldSpec, type FormState } from "@/lib/forms";
import { cn } from "@/lib/utils";

type Props = {
  specs: FieldSpec[];
  initial?: Record<string, unknown> | null;
  submitLabel: string;
  pending?: boolean;
  error?: unknown;
  onSubmit: (data: Record<string, unknown>) => void;
  onCancel?: () => void;
  /** Extra inputs rendered after the specs (their values are the caller's to manage). */
  children?: ReactNode;
  columns?: 1 | 2;
};

/** A form generated from field specs; the API does the real validation and errors are shown inline. */
export function FieldForm({ specs, initial, submitLabel, pending, error, onSubmit, onCancel, children, columns = 2 }: Props) {
  const [state, setState] = useState<FormState>(() => toFormState(initial, specs));
  const id = useId();
  const set = (name: string, value: FormState[string]) => setState((s) => ({ ...s, [name]: value }));

  const submit = (event: FormEvent) => {
    event.preventDefault();
    onSubmit(fromFormState(state, specs));
  };

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div className={cn("grid gap-4", columns === 2 && "sm:grid-cols-2")}>
        {specs.map((spec) => {
          const fieldId = `${id}-${spec.name}`;
          const wide = spec.type === "textarea" || spec.type === "list" || spec.type === "multi";
          return (
            <div key={spec.name} className={cn("space-y-1", wide && "sm:col-span-2")}>
              {spec.type === "multi" ? (
                <fieldset>
                  <legend className="text-sm font-medium text-slate-700">{spec.label}</legend>
                  <div className="mt-1 flex flex-wrap gap-x-4 gap-y-2">
                    {spec.options?.map((o) => {
                      const chosen = (state[spec.name] as string[]).includes(o.value);
                      return (
                        <label key={o.value} className="flex items-center gap-2 text-sm text-slate-700">
                          <input
                            type="checkbox"
                            checked={chosen}
                            onChange={() =>
                              set(
                                spec.name,
                                chosen
                                  ? (state[spec.name] as string[]).filter((v) => v !== o.value)
                                  : [...(state[spec.name] as string[]), o.value],
                              )
                            }
                          />
                          {o.label}
                        </label>
                      );
                    })}
                  </div>
                </fieldset>
              ) : (
                <>
                  <Label htmlFor={fieldId}>
                    {spec.label}
                    {spec.required && <span aria-hidden className="text-red-600"> *</span>}
                  </Label>
                  <Control spec={spec} id={fieldId} value={state[spec.name] as string} onChange={(v) => set(spec.name, v)} />
                </>
              )}
              {spec.hint && <p className="text-xs text-slate-500">{spec.hint}</p>}
            </div>
          );
        })}
      </div>
      {children}
      {error !== null && error !== undefined && (
        <p role="alert" className="rounded-md bg-red-50 p-3 text-sm text-red-700">
          {describeError(error, Object.fromEntries(specs.map((s) => [s.name, s.label])))}
        </p>
      )}
      <div className="flex gap-2">
        <Button type="submit" disabled={pending}>
          {pending ? "Saving…" : submitLabel}
        </Button>
        {onCancel && (
          <Button variant="ghost" onClick={onCancel}>
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

function Control({ spec, id, value, onChange }: { spec: FieldSpec; id: string; value: string; onChange: (v: string) => void }) {
  const common = { id, value, required: spec.required, placeholder: spec.placeholder };
  switch (spec.type) {
    case "textarea":
      return <Textarea {...common} onChange={(e) => onChange(e.target.value)} />;
    case "list":
      return <Textarea {...common} className="min-h-20" onChange={(e) => onChange(e.target.value)} />;
    case "select":
    case "yesno": {
      const options = spec.type === "yesno" ? [{ value: "yes", label: "Yes" }, { value: "no", label: "No" }] : (spec.options ?? []);
      return (
        <Select {...common} onChange={(e) => onChange(e.target.value)}>
          <option value="">{spec.required ? "Choose…" : "—"}</option>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </Select>
      );
    }
    default:
      return (
        <Input
          {...common}
          type={spec.type}
          min={spec.min}
          max={spec.max}
          onChange={(e) => onChange(e.target.value)}
        />
      );
  }
}
