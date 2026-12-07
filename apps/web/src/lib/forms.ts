/**
 * Declarative forms for the knowledge base: each kind of fact (and the profile and
 * preferences) is a list of field specs, converted to and from the API's JSON here.
 * The API validates everything again; these conversions only shape the input.
 */

export type Option = { value: string; label: string };

export type FieldSpec = {
  name: string;
  label: string;
  type: "text" | "textarea" | "month" | "select" | "number" | "url" | "email" | "tel" | "list" | "multi" | "yesno";
  options?: Option[];
  required?: boolean;
  hint?: string;
  placeholder?: string;
  min?: number;
  max?: number;
};

/** What an input holds: text for most fields, the chosen values for "multi". */
export type FormValue = string | string[];
export type FormState = Record<string, FormValue>;

const opts = (pairs: [string, string][]): Option[] => pairs.map(([value, label]) => ({ value, label }));

export function toFormState(data: Record<string, unknown> | null | undefined, specs: FieldSpec[]): FormState {
  const state: FormState = {};
  for (const spec of specs) {
    const value = data?.[spec.name];
    if (spec.type === "multi") state[spec.name] = Array.isArray(value) ? value.map(String) : [];
    else if (spec.type === "list") state[spec.name] = Array.isArray(value) ? value.map(String).join("\n") : "";
    else if (spec.type === "yesno") state[spec.name] = value === true ? "yes" : value === false ? "no" : "";
    else state[spec.name] = value === null || value === undefined ? "" : String(value);
  }
  return state;
}

/** Empty fields become null (or [] for lists); numbers are parsed; lists split on lines or commas. */
export function fromFormState(state: FormState, specs: FieldSpec[]): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const spec of specs) {
    const raw = state[spec.name];
    if (spec.type === "multi") {
      out[spec.name] = Array.isArray(raw) ? raw : [];
      continue;
    }
    const text = (Array.isArray(raw) ? raw.join("\n") : (raw ?? "")).trim();
    if (spec.type === "list") {
      out[spec.name] = splitList(text);
    } else if (spec.type === "yesno") {
      out[spec.name] = text === "yes" ? true : text === "no" ? false : null;
    } else if (spec.type === "number") {
      const n = Number(text);
      out[spec.name] = text === "" || Number.isNaN(n) ? null : n;
    } else {
      out[spec.name] = text === "" ? null : text;
    }
  }
  return out;
}

export function splitList(text: string): string[] {
  const seen = new Set<string>();
  for (const item of text.split(/[\n,]/)) {
    const value = item.trim();
    if (value) seen.add(value);
  }
  return [...seen];
}

// --- the knowledge base ------------------------------------------------------------------

export const FACT_KINDS = [
  "experience",
  "achievement",
  "education",
  "project",
  "skill",
  "certification",
  "language",
] as const;
export type FactKind = (typeof FACT_KINDS)[number];

/** URL segment of each kind's routes (/api/v1/facts/<slug>). */
export const FACT_SLUGS: Record<FactKind, string> = {
  experience: "experiences",
  achievement: "achievements",
  education: "education",
  project: "projects",
  skill: "skills",
  certification: "certifications",
  language: "languages",
};

const LANGUAGE_LEVELS = opts([
  ["A1", "A1 – beginner"],
  ["A2", "A2 – elementary"],
  ["B1", "B1 – intermediate"],
  ["B2", "B2 – upper intermediate"],
  ["C1", "C1 – advanced"],
  ["C2", "C2 – proficient"],
  ["native", "Native"],
]);

export const LANGUAGES = opts([
  ["fr", "French"],
  ["en", "English"],
  ["es", "Spanish"],
  ["de", "German"],
  ["it", "Italian"],
  ["pt", "Portuguese"],
  ["nl", "Dutch"],
  ["ar", "Arabic"],
  ["zh", "Chinese"],
  ["ja", "Japanese"],
  ["ru", "Russian"],
  ["pl", "Polish"],
]);

const MONTH_HINT = "Year and month";

export const FACT_FIELDS: Record<FactKind, FieldSpec[]> = {
  experience: [
    { name: "title", label: "Job title", type: "text", required: true },
    { name: "company", label: "Company", type: "text", required: true },
    {
      name: "employment_type",
      label: "Type",
      type: "select",
      options: opts([
        ["full_time", "Full time"],
        ["part_time", "Part time"],
        ["contract", "Contract"],
        ["freelance", "Freelance"],
        ["internship", "Internship"],
        ["apprenticeship", "Apprenticeship"],
        ["other", "Other"],
      ]),
    },
    { name: "location", label: "Location", type: "text" },
    { name: "start_ym", label: "Start", type: "month", hint: MONTH_HINT },
    { name: "end_ym", label: "End", type: "month", hint: "Leave empty if ongoing" },
    { name: "description", label: "Description", type: "textarea" },
  ],
  achievement: [{ name: "text", label: "Achievement", type: "textarea", required: true, hint: "One result, ideally measurable" }],
  education: [
    { name: "institution", label: "Institution", type: "text", required: true },
    { name: "degree", label: "Degree", type: "text" },
    { name: "field", label: "Field of study", type: "text" },
    { name: "start_ym", label: "Start", type: "month", hint: MONTH_HINT },
    { name: "end_ym", label: "End", type: "month", hint: MONTH_HINT },
    { name: "grade", label: "Grade or honours", type: "text" },
  ],
  project: [
    { name: "name", label: "Project", type: "text", required: true },
    {
      name: "context",
      label: "Context",
      type: "select",
      options: opts([
        ["professional", "Professional"],
        ["academic", "Academic"],
        ["personal", "Personal"],
      ]),
    },
    { name: "description", label: "Description", type: "textarea" },
    { name: "url", label: "Link", type: "url", placeholder: "https://" },
    { name: "start_ym", label: "Start", type: "month", hint: MONTH_HINT },
    { name: "end_ym", label: "End", type: "month", hint: MONTH_HINT },
  ],
  skill: [
    { name: "name", label: "Skill", type: "text", required: true },
    { name: "proficiency", label: "Level (1–5)", type: "number", min: 1, max: 5 },
    { name: "years", label: "Years of practice", type: "number", min: 0, max: 60 },
    { name: "last_used_ym", label: "Last used", type: "month", hint: MONTH_HINT },
  ],
  certification: [
    { name: "name", label: "Certification", type: "text", required: true },
    { name: "issuer", label: "Issued by", type: "text" },
    { name: "issued_ym", label: "Issued", type: "month", hint: MONTH_HINT },
    { name: "expires_ym", label: "Expires", type: "month", hint: MONTH_HINT },
    { name: "credential_url", label: "Credential link", type: "url", placeholder: "https://" },
  ],
  language: [
    { name: "language", label: "Language", type: "select", options: LANGUAGES, required: true },
    { name: "level", label: "Level", type: "select", options: LANGUAGE_LEVELS },
  ],
};

export const FACT_LABELS: Record<FactKind, { title: string; one: string }> = {
  experience: { title: "Experience", one: "experience" },
  achievement: { title: "Achievements", one: "achievement" },
  education: { title: "Education", one: "education" },
  project: { title: "Projects", one: "project" },
  skill: { title: "Skills", one: "skill" },
  certification: { title: "Certifications", one: "certification" },
  language: { title: "Languages", one: "language" },
};

const label = (options: Option[] | undefined, value: unknown) =>
  options?.find((o) => o.value === value)?.label ?? String(value);

const period = (start: unknown, end: unknown, ongoing = "present") =>
  start || end ? `${start ?? "?"} – ${end ?? ongoing}` : "";

/** One line describing a fact, for lists. */
export function factSummary(kind: FactKind, data: Record<string, unknown>): { title: string; detail: string } {
  const join = (...parts: unknown[]) => parts.filter((p) => p !== null && p !== undefined && p !== "").join(" · ");
  switch (kind) {
    case "experience":
      return { title: `${data.title} — ${data.company}`, detail: join(period(data.start_ym, data.end_ym), data.location) };
    case "achievement":
      return { title: String(data.text), detail: "" };
    case "education":
      return {
        title: String(data.institution),
        detail: join(data.degree, data.field, period(data.start_ym, data.end_ym, "?"), data.grade),
      };
    case "project":
      return { title: String(data.name), detail: join(data.context, period(data.start_ym, data.end_ym, "?")) };
    case "skill":
      return {
        title: String(data.name),
        detail: join(data.proficiency ? `level ${data.proficiency}/5` : null, data.years ? `${data.years} yrs` : null),
      };
    case "certification":
      return { title: String(data.name), detail: join(data.issuer, data.issued_ym, data.expires_ym ? `expires ${data.expires_ym}` : null) };
    case "language":
      return {
        title: label(LANGUAGES, data.language),
        detail: data.level ? label(LANGUAGE_LEVELS, data.level) : "",
      };
  }
}

// --- profile and preferences ---------------------------------------------------------------

export const PROFILE_FIELDS: FieldSpec[] = [
  { name: "first_name", label: "First name", type: "text" },
  { name: "last_name", label: "Last name", type: "text" },
  { name: "headline", label: "Headline", type: "text", placeholder: "e.g. Backend engineer, Python & data" },
  { name: "summary", label: "Summary", type: "textarea" },
  { name: "email_public", label: "Email shown on applications", type: "email" },
  { name: "phone", label: "Phone", type: "tel" },
  { name: "linkedin_url", label: "LinkedIn profile", type: "url", placeholder: "https://www.linkedin.com/in/…" },
  { name: "website_url", label: "Website", type: "url", placeholder: "https://" },
  { name: "city", label: "City", type: "text" },
  { name: "country", label: "Country", type: "text", placeholder: "FR", hint: "Two-letter code (FR, BE, CH…)" },
  { name: "willing_to_relocate", label: "Open to relocating", type: "yesno" },
  { name: "relocation_regions", label: "Regions you would move to", type: "list", hint: "One per line" },
  { name: "work_authorized_countries", label: "Countries where you may work", type: "list", hint: "Two-letter codes, one per line" },
];

export const PREFERENCE_FIELDS: FieldSpec[] = [
  { name: "objectives", label: "What you are looking for", type: "textarea" },
  { name: "target_titles", label: "Target job titles", type: "list", hint: "One per line" },
  { name: "industries", label: "Industries", type: "list", hint: "One per line" },
  {
    name: "seniority",
    label: "Seniority",
    type: "multi",
    options: opts([
      ["intern", "Intern"],
      ["junior", "Junior"],
      ["mid", "Mid-level"],
      ["senior", "Senior"],
      ["lead", "Lead"],
      ["executive", "Executive"],
    ]),
  },
  {
    name: "contract_types",
    label: "Contracts",
    type: "multi",
    options: opts([
      ["cdi", "CDI (permanent)"],
      ["cdd", "CDD (fixed term)"],
      ["freelance", "Freelance"],
      ["internship", "Internship"],
      ["apprenticeship", "Apprenticeship"],
      ["interim", "Interim"],
    ]),
  },
  {
    name: "remote_policy",
    label: "Remote work",
    type: "select",
    options: opts([
      ["onsite", "On site"],
      ["hybrid", "Hybrid"],
      ["remote", "Fully remote"],
      ["any", "No preference"],
    ]),
  },
  { name: "salary_min", label: "Minimum salary", type: "number", min: 0 },
  { name: "salary_currency", label: "Currency", type: "text", placeholder: "EUR" },
  {
    name: "salary_period",
    label: "Per",
    type: "select",
    required: true,
    options: opts([
      ["year", "Year"],
      ["month", "Month"],
      ["day", "Day"],
      ["hour", "Hour"],
    ]),
  },
  { name: "preferred_companies", label: "Companies you would like", type: "list", hint: "One per line" },
  { name: "excluded_companies", label: "Companies to avoid", type: "list", hint: "One per line" },
];

/** Locations are a list of {label, radius_km}: edited as lines like "Paris, 30". */
export function locationsToText(locations: { label: string; radius_km?: number | null }[]): string {
  return locations.map((l) => (l.radius_km ? `${l.label}, ${l.radius_km}` : l.label)).join("\n");
}

export function textToLocations(text: string): { label: string; radius_km: number | null }[] {
  return text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean)
    .map((line) => {
      const match = /^(.*?),\s*(\d{1,4})\s*(km)?$/i.exec(line);
      return match ? { label: (match[1] ?? "").trim(), radius_km: Number(match[2]) } : { label: line, radius_km: null };
    });
}
